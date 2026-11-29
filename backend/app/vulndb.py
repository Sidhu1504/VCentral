"""Vulnerability management without scanning: match each VM's installed packages against public advisories.

Sources (downloaded by the worker once a day, only for the distributions the fleet actually runs):
* OSV.dev ecosystem dumps: Ubuntu, Debian, AlmaLinux, Rocky Linux, Red Hat (CVE per package with fixed versions).
* CISA Known Exploited Vulnerabilities (KEV) catalog.
* Windows: the agent asks Windows Update which updates are missing; each carries its CVEs and Microsoft severity.
* Package managers (dnf/yum security advisories) for Linux distributions OSV does not cover.

Agents already send their package list with each inventory; the worker re-matches a VM when its inventory or the
advisory data changes, and keeps findings open / fixed over time (so "fixed in the last 30 days" works).
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session

from .agents import representative_agents
from .config import get_settings
from .cvss import band, cvss3_score, normalize, worst
from .db import iso, utcnow
from .models import VM, Agent, VulnAdvisory, VulnAffected, VulnDaily, VulnFinding
from .state import get_state, set_state
from .vercmp import compare

log = logging.getLogger(__name__)

OSV_URL = "https://osv-vulnerabilities.storage.googleapis.com/{family}/all.zip"
KEV_URL = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
USER_AGENT = "vCentral-vulnerability-feed/1.0"
# Records that duplicate per-CVE records (Ubuntu USNs, Debian DSA/DLA) or are not security fixes (bug / enhancement).
SKIP_PREFIXES = ("USN-", "DSA-", "DLA-", "DTSA-", "ALBA-", "ALEA-", "RLBA-", "RLEA-", "RHBA-", "RHEA-")
CVE_RE = re.compile(r"CVE-\d{4}-\d{4,}")
STATE_SOURCES = "vuln_sources"
STATE_KEV = "vuln_kev"


# -- which distribution is this VM? -------------------------------------------------------------------

def distro_of(agent: Agent) -> dict | None:
    """{"family", "prefix", "kind", "label"} for OSV matching, or None when OSV has no data for this OS."""
    inv = agent.inventory or {}
    rel = inv.get("os_release") or {}
    os_id = (rel.get("id") or "").lower()
    ver = rel.get("version_id") or ""
    if not os_id:  # agents before 0.7.0: gopsutil platform / version
        os_id = (agent.os_name or "").split()[0].lower() if agent.os_name else ""
        ver = agent.os_version or ""
    major = ver.split(".")[0]
    if os_id == "ubuntu" and ver:
        return {"family": "Ubuntu", "prefix": f"Ubuntu:{'.'.join(ver.split('.')[:2])}", "kind": "dpkg", "label": f"Ubuntu {ver}"}
    if os_id == "debian" and major:
        return {"family": "Debian", "prefix": f"Debian:{major}", "kind": "dpkg", "label": f"Debian {major}"}
    if os_id == "almalinux" and major:
        return {"family": "AlmaLinux", "prefix": f"AlmaLinux:{major}", "kind": "rpm", "label": f"AlmaLinux {major}"}
    if os_id == "rocky" and major:
        return {"family": "Rocky Linux", "prefix": f"Rocky Linux:{major}", "kind": "rpm", "label": f"Rocky Linux {major}"}
    if os_id == "rhel" and major:
        return {"family": "Red Hat", "prefix": f"Red Hat:enterprise_linux:{major}", "kind": "rpm", "label": f"RHEL {major}"}
    return None


KERNEL_SOURCES = ("linux-hwe", "linux-oem", "linux-aws", "linux-azure", "linux-gcp", "linux-gke", "linux-lowlatency",
                  "linux-kvm", "linux-oracle", "linux-ibm", "linux-nvidia", "linux-raspi", "linux-realtime", "linux-intel",
                  "linux-signed", "linux-meta", "linux-lts")
RPM_KERNEL = re.compile(r"^kernel(-uek|-rt)?(-core|-modules(-core|-extra)?|-devel|-tools(-libs)?)?$")


def _is_kernel(kind: str, name: str, source: str) -> bool:
    if kind == "dpkg":
        src = source or name
        return src == "linux" or src.startswith(KERNEL_SOURCES)
    return bool(RPM_KERNEL.match(name))


def _running_kernel_match(kind: str, running: str | None):
    """Predicate: is this kernel package version the kernel that is running? Installed-but-unused old kernels are
    skipped (they would otherwise add thousands of findings that rebooting into the new kernel already fixed)."""
    if not running:
        return lambda version: True
    if kind == "dpkg":
        m = re.match(r"(\d+\.\d+\.\d+-\d+)", running)  # 7.0.0-38-generic -> 7.0.0-38
        abi = m.group(1) if m else None
        return lambda version: bool(abi) and version.split(":")[-1].startswith(abi + ".")
    release = re.sub(r"\.(x86_64|aarch64|i686|ppc64le|s390x|noarch)$", "", running.strip())
    return lambda version: version.split(":")[-1] == release


def _eco_matches(ecosystem: str, prefix: str) -> bool:
    return ecosystem == prefix or ecosystem.startswith(prefix + ":")


def fleet(db: Session) -> dict[str, dict]:
    """prefix -> {"family", "names": set of package names (binary and source)} over all linked agents."""
    out: dict[str, dict] = {}
    for agent in representative_agents(db).values():
        d = distro_of(agent)
        if not d:
            continue
        entry = out.setdefault(d["prefix"], {"family": d["family"], "names": set()})
        for sw in (agent.inventory or {}).get("software") or []:
            for n in (sw.get("name"), sw.get("source")):
                if n:
                    entry["names"].add(n)
    return out


# -- downloads ---------------------------------------------------------------------------------------

def _request(url: str, headers: dict | None = None):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    return urllib.request.urlopen(req, timeout=120)


def _download(url: str, etag: str | None) -> tuple[str | None, str | None]:
    """Download to a temp file. Returns (path, etag); path None when unchanged since etag."""
    try:
        resp = _request(url, {"If-None-Match": etag} if etag else None)
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return None, etag
        raise
    fd, path = tempfile.mkstemp(prefix="vcentral-osv-", suffix=".zip")
    with resp, os.fdopen(fd, "wb") as out:
        while chunk := resp.read(1 << 20):
            out.write(chunk)
    return path, resp.headers.get("ETag")


# -- parsing OSV records -------------------------------------------------------------------------------

def _parse_time(v) -> datetime | None:
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).astimezone(timezone.utc).replace(tzinfo=None)
    except ValueError:
        return None


def _cves(rec: dict) -> list[str]:
    """CVE IDs an advisory is about. Per-CVE records (UBUNTU-CVE-..., DEBIAN-CVE-...) are about their own CVE only;
    security advisories (ALSA, RLSA, RHSA) list theirs in aliases / upstream / related."""
    rid = rec.get("id") or ""
    own = CVE_RE.search(rid)
    sources = [rid] + list(rec.get("aliases") or []) + list(rec.get("upstream") or [])
    if not own:
        sources += list(rec.get("related") or [])
    found: list[str] = []
    for v in sources:
        for c in CVE_RE.findall(str(v)):
            if c not in found:
                found.append(c)
    return found


def _severity_words(obj, out: list) -> None:
    """Collect vendor severity words from nested database_specific / ecosystem_specific data."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, str) and any(x in k.lower() for x in ("severity", "urgency", "priority")):
                out.append(v)
            elif isinstance(v, (dict, list)):
                _severity_words(v, out)
    elif isinstance(obj, list):
        for x in obj:
            _severity_words(x, out)


def _record_severity(rec: dict) -> tuple[str, float | None]:
    words, score = [], None
    for s in rec.get("severity") or []:
        t, v = str(s.get("type", "")), str(s.get("score", ""))
        if t.startswith("CVSS_V3"):
            score = cvss3_score(v) if score is None else max(score, cvss3_score(v) or 0)
        elif t not in ("CVSS_V2", "CVSS_V4"):
            words.append(v)
    _severity_words(rec.get("database_specific"), words)
    vendor = [w for w in (normalize(x) for x in words) if w]
    if vendor:
        return worst(*vendor), score
    return band(score), score


def _ranges(aff: dict) -> list[list]:
    out = []
    for r in aff.get("ranges") or []:
        if r.get("type") != "ECOSYSTEM":
            continue
        intro, fixed, last = None, None, None
        for ev in r.get("events") or []:
            if "introduced" in ev:
                if intro is not None:
                    out.append([intro, fixed, last])
                intro, fixed, last = ev["introduced"], None, None
            elif "fixed" in ev:
                fixed = ev["fixed"]
            elif "last_affected" in ev:
                last = ev["last_affected"]
        if intro is not None:
            out.append([intro, fixed, last])
    return out


def parse_record(rec: dict, wanted: dict[str, set]) -> tuple[dict, list[dict]] | None:
    """Advisory row + affected rows restricted to the fleet's distribution releases and package names."""
    rid = rec.get("id") or ""
    if not rid or rid.startswith(SKIP_PREFIXES) or rec.get("withdrawn"):
        return None
    affected = []
    for aff in rec.get("affected") or []:
        pkg = aff.get("package") or {}
        eco, name = pkg.get("ecosystem") or "", pkg.get("name") or ""
        names = next((n for p, n in wanted.items() if _eco_matches(eco, p)), None)
        if names is None or name not in names:
            continue
        ranges = _ranges(aff)
        words = []
        _severity_words(aff.get("ecosystem_specific"), words)
        _severity_words(aff.get("database_specific"), words)
        sev = next((w for w in (normalize(x) for x in words) if w), None)
        affected.append({"advisory_id": rid, "ecosystem": eco[:80], "package": name[:255], "ranges": ranges,
                         "versions": None if ranges else list(aff.get("versions") or [])[:2000], "severity": sev})
    if not affected:
        return None
    severity, score = _record_severity(rec)
    if severity == "unknown":
        severity = worst(*(a["severity"] for a in affected))
    advisory = {"id": rid[:80], "cves": _cves(rec), "summary": (rec.get("summary") or rec.get("details") or "")[:2000],
                "severity": severity, "cvss": score, "published": _parse_time(rec.get("published")),
                "modified": _parse_time(rec.get("modified"))}
    return advisory, affected


def import_family(db: Session, family: str, zip_path: str, wanted: dict[str, set]) -> dict:
    """Replace one OSV family's data with the records in zip_path that matter for the fleet."""
    advisories, affected = [], []
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            if not info.filename.endswith(".json"):
                continue
            try:
                rec = json.loads(z.read(info))
            except (ValueError, KeyError):
                continue
            parsed = parse_record(rec, wanted)
            if parsed:
                advisories.append({**parsed[0], "family": family})
                affected.extend(parsed[1])
    ids = select(VulnAdvisory.id).where(VulnAdvisory.family == family)
    db.execute(delete(VulnAffected).where(VulnAffected.advisory_id.in_(ids)))
    db.execute(delete(VulnAdvisory).where(VulnAdvisory.family == family))
    seen = set()
    advisories = [a for a in advisories if not (a["id"] in seen or seen.add(a["id"]))]
    for i in range(0, len(advisories), 2000):
        db.execute(insert(VulnAdvisory), advisories[i:i + 2000])
    for i in range(0, len(affected), 5000):
        db.execute(insert(VulnAffected), affected[i:i + 5000])
    db.commit()
    return {"advisories": len(advisories), "affected": len(affected)}


def fill_unknown_severity(db: Session) -> None:
    """Debian often has no severity; reuse what other distributions say about the same CVE."""
    by_cve: dict[str, str] = {}
    for cves, sev in db.execute(select(VulnAdvisory.cves, VulnAdvisory.severity).where(VulnAdvisory.severity != "unknown")):
        for c in cves or []:
            by_cve[c] = worst(by_cve.get(c), sev)
    for adv in db.scalars(select(VulnAdvisory).where(VulnAdvisory.severity == "unknown")):
        known = [by_cve[c] for c in adv.cves or [] if c in by_cve]
        if known:
            adv.severity = worst(*known)
    db.commit()


def refresh_kev(db: Session) -> int:
    with _request(KEV_URL) as r:
        data = json.loads(r.read())
    items = {v["cveID"]: {"added": v.get("dateAdded"), "due": v.get("dueDate"), "name": v.get("vulnerabilityName"),
                          "ransomware": v.get("knownRansomwareCampaignUse") == "Known"}
             for v in data.get("vulnerabilities", []) if v.get("cveID")}
    set_state(db, STATE_KEV, {"updated_at": iso(utcnow()), "items": items})
    db.commit()
    return len(items)


def refresh_feeds(db: Session, force: bool = False) -> dict:
    """Download and import advisory data for the fleet's distributions, and the KEV list."""
    status = get_state(db, STATE_SOURCES)
    families = status.setdefault("families", {})
    want = fleet(db)
    by_family: dict[str, dict[str, set]] = defaultdict(dict)
    for prefix, entry in want.items():
        by_family[entry["family"]][prefix] = entry["names"]
    for family, wanted in by_family.items():
        st = families.setdefault(family, {})
        prefixes = sorted(wanted)
        unchanged_scope = st.get("prefixes") == prefixes and st.get("package_count") == sum(len(n) for n in wanted.values())
        started = time.monotonic()
        try:
            path, etag = _download(OSV_URL.format(family=urllib.parse.quote(family)),
                                   None if force or not unchanged_scope else st.get("etag"))
            if path:
                try:
                    counts = import_family(db, family, path, wanted)
                finally:
                    os.unlink(path)
                st.update(counts, etag=etag, imported_at=iso(utcnow()), prefixes=prefixes,
                          package_count=sum(len(n) for n in wanted.values()))
            st.update(checked_at=iso(utcnow()), error=None, seconds=round(time.monotonic() - started, 1))
            log.info("Vulnerability feed %s: %s", family, "unchanged" if not path else f"{st.get('advisories')} advisories")
        except Exception as exc:  # noqa: BLE001 - keep the previous data; report the problem on the page
            log.warning("Vulnerability feed %s failed: %s", family, exc)
            db.rollback()
            st.update(checked_at=iso(utcnow()), error=str(exc)[:300])
    fill_unknown_severity(db)
    try:
        status["kev"] = {"count": refresh_kev(db), "checked_at": iso(utcnow()), "error": None}
    except Exception as exc:  # noqa: BLE001
        log.warning("KEV download failed: %s", exc)
        db.rollback()
        status["kev"] = {**(status.get("kev") or {}), "checked_at": iso(utcnow()), "error": str(exc)[:300]}
    status["updated_at"] = iso(utcnow())
    status["refresh_requested"] = False
    status["unsupported"] = unsupported_systems(db)
    set_state(db, STATE_SOURCES, status)
    db.commit()
    return status


def unsupported_systems(db: Session) -> list[str]:
    seen = set()
    for agent in representative_agents(db).values():
        if agent.os_family == "linux" and not distro_of(agent):
            rel = (agent.inventory or {}).get("os_release") or {}
            seen.add(rel.get("pretty_name") or f"{agent.os_name or '?'} {agent.os_version or ''}".strip())
    return sorted(seen)


def feeds_due(db: Session) -> bool:
    status = get_state(db, STATE_SOURCES)
    if status.get("refresh_requested"):
        return True
    last = status.get("updated_at")
    if not last or datetime.fromisoformat(last.replace("Z", "")) < utcnow() - timedelta(hours=24):
        return True
    imported = {p for st in (status.get("families") or {}).values() for p in st.get("prefixes") or []}
    return bool(set(fleet(db)) - imported)  # a new distribution release appeared


# -- matching ------------------------------------------------------------------------------------------

def kev_items(db: Session) -> dict:
    return get_state(db, STATE_KEV).get("items") or {}


def _affected(kind: str, version: str, row: VulnAffected) -> tuple[bool, str | None]:
    if row.ranges:
        for intro, fixed, last in row.ranges:
            try:
                if intro not in (None, "0") and compare(kind, version, intro) < 0:
                    continue
                if fixed and compare(kind, version, fixed) >= 0:
                    continue
                if last and compare(kind, version, last) > 0:
                    continue
            except (ValueError, AttributeError):
                continue
            return True, fixed
        return False, None
    return (version in (row.versions or [])), None


class Matcher:
    """Advisory data cached for one matching run (many VMs share distributions and packages)."""

    def __init__(self, db: Session):
        self.db = db
        self.rows: dict[str, dict[str, list[VulnAffected]]] = {}
        self.advisories: dict[str, VulnAdvisory] = {}
        self.kev = kev_items(db)
        # Severity of distribution advisories as the VMs' own package managers report them (dnf updateinfo):
        # fills the gap for feeds without severity (AlmaLinux).
        self.advisory_severity: dict[str, str] = {}
        for agent in representative_agents(db).values():
            for item in ((agent.inventory or {}).get("updates") or {}).get("items") or []:
                sev = normalize(item.get("severity"))
                if item.get("advisory") and sev:
                    self.advisory_severity[item["advisory"]] = sev

    def _load(self, prefix: str) -> dict[str, list[VulnAffected]]:
        if prefix not in self.rows:
            by_pkg: dict[str, list[VulnAffected]] = defaultdict(list)
            q = select(VulnAffected).where((VulnAffected.ecosystem == prefix) | VulnAffected.ecosystem.like(prefix + ":%"))
            for row in self.db.scalars(q):
                by_pkg[row.package].append(row)
            self.rows[prefix] = by_pkg
            ids = {r.advisory_id for rows in by_pkg.values() for r in rows} - set(self.advisories)
            for i in range(0, len(ids), 900):
                chunk = list(ids)[i:i + 900]
                for adv in self.db.scalars(select(VulnAdvisory).where(VulnAdvisory.id.in_(chunk))):
                    self.advisories[adv.id] = adv
        return self.rows[prefix]

    def findings_for(self, agent: Agent) -> list[dict]:
        inv = agent.inventory or {}
        out: dict[str, dict] = {}
        d = distro_of(agent)
        rows = self._load(d["prefix"]) if d else {}
        if rows:
            running = _running_kernel_match(d["kind"], agent.kernel_version)
            for sw in inv.get("software") or []:
                name, src = sw.get("name") or "", sw.get("source") or ""
                if _is_kernel(d["kind"], name, src) and not running(sw.get("version") or ""):
                    continue
                for pkg, version in ((src, sw.get("source_version") or sw.get("version")), (name, sw.get("version"))):
                    if not pkg or not version or pkg not in rows:
                        continue
                    for row in rows[pkg]:
                        hit, fixed = _affected(d["kind"], version, row)
                        adv = self.advisories.get(row.advisory_id)
                        if not hit or adv is None:
                            continue
                        vuln_id = adv.cves[0] if len(adv.cves or []) == 1 else adv.id
                        key = f"{pkg}|{vuln_id}"
                        if key in out:
                            continue
                        out[key] = {"key": key[:400], "vuln_id": vuln_id[:80], "advisory_id": adv.id, "cves": adv.cves or [],
                                    "package": pkg, "installed_version": version[:255],
                                    "fixed_version": (fixed or None) and fixed[:255],
                                    "severity": row.severity or (adv.severity if adv.severity != "unknown"
                                                                 else self.advisory_severity.get(adv.id, "unknown")),
                                    "source": "osv", "title": adv.summary[:500] if adv.summary else None}
        updates = inv.get("updates") or {}
        for item in updates.get("items") or []:
            if not item.get("security"):
                continue
            cves = [c for c in item.get("cves") or [] if CVE_RE.fullmatch(c)]
            sev = normalize(item.get("severity")) or "unknown"
            if updates.get("manager") == "windows-update":
                kb = item.get("kb") or item.get("available_version") or item.get("title") or "update"
                key = f"{kb}|{kb}"
                out[key[:400]] = {"key": key[:400], "vuln_id": kb[:80], "advisory_id": kb[:80], "cves": cves,
                                  "package": (item.get("title") or kb)[:255], "installed_version": None,
                                  "fixed_version": kb[:255], "severity": sev, "source": "windows-update",
                                  "title": item.get("title")}
            elif not rows and item.get("advisory"):
                # No advisory data for this OS (CentOS, Oracle Linux, or a feed that failed): use the package
                # manager's own security advisories instead.
                adv_id = item["advisory"]
                key = f"{item.get('name')}|{adv_id}"
                out[key[:400]] = {"key": key[:400], "vuln_id": adv_id[:80], "advisory_id": adv_id[:80], "cves": cves,
                                  "package": (item.get("name") or "?")[:255],
                                  "installed_version": (item.get("current_version") or "")[:255] or None,
                                  "fixed_version": (item.get("available_version") or "")[:255] or None,
                                  "severity": sev, "source": "package-manager", "title": item.get("title")}
        for f in out.values():
            f["kev"] = any(c in self.kev for c in f["cves"])
        return list(out.values())


def apply_findings(db: Session, vm_id: int, found: list[dict], now: datetime | None = None) -> dict:
    """Upsert one VM's findings: new ones open, missing ones are marked fixed, re-appearing ones reopen."""
    now = now or utcnow()
    existing = {f.key: f for f in db.scalars(select(VulnFinding).where(VulnFinding.vm_id == vm_id))}
    stats = {"new": 0, "fixed": 0, "open": len(found)}
    for f in found:
        row = existing.pop(f["key"], None)
        if row is None:
            db.add(VulnFinding(vm_id=vm_id, status="open", first_seen=now, last_seen=now, **f))
            stats["new"] += 1
            continue
        for k, v in f.items():
            setattr(row, k, v)
        if row.status != "open":
            row.status, row.fixed_at = "open", None
            stats["new"] += 1
        row.last_seen = now
    for row in existing.values():
        if row.status == "open":
            row.status, row.fixed_at = "fixed", now
            stats["fixed"] += 1
    return stats


def match_due(db: Session, limit: int = 400) -> int:
    """Match VMs whose inventory or the advisory data changed since their last match."""
    feeds_at = get_state(db, STATE_SOURCES).get("updated_at")
    feeds_dt = datetime.fromisoformat(feeds_at.replace("Z", "")) if feeds_at else None
    matcher, done = None, 0
    for agent in representative_agents(db).values():
        if not agent.inventory_at:
            continue
        m = agent.vuln_matched_at
        if m and m >= agent.inventory_at and (feeds_dt is None or m >= feeds_dt):
            continue
        matcher = matcher or Matcher(db)
        apply_findings(db, agent.vm_id, matcher.findings_for(agent))
        agent.vuln_matched_at = utcnow()
        done += 1
        if done % 25 == 0:
            db.commit()
        if done >= limit:
            break
    if done:
        db.commit()
        snapshot(db)
    return done


def snapshot(db: Session, day: date | None = None) -> dict:
    day = day or utcnow().date()
    counts = {k: 0 for k in ("critical", "high", "medium", "low", "unknown")}
    for sev, n in db.execute(select(VulnFinding.severity, func.count()).where(VulnFinding.status == "open")
                             .group_by(VulnFinding.severity)):
        counts[sev if sev in counts else "unknown"] += n
    counts["total"] = sum(counts.values())
    counts["hosts"] = db.scalar(select(func.count(func.distinct(VulnFinding.vm_id))).where(VulnFinding.status == "open")) or 0
    row = db.get(VulnDaily, day)
    if row is None:
        db.add(VulnDaily(day=day, counts=counts))
    else:
        row.counts = counts
    db.commit()
    return counts


def drop_deleted_vms(db: Session) -> None:
    db.execute(delete(VulnFinding).where(VulnFinding.vm_id.in_(select(VM.id).where(VM.is_deleted.is_(True)))))
    db.commit()


def enabled() -> bool:
    return get_settings().vuln_enabled
