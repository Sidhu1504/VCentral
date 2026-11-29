"""Public details of one CVE, fetched on demand when someone opens it on the Vulnerabilities page.

Sources (only the CVE number is sent; nothing about your VMs leaves vCentral):
  * NVD (NIST): description, CVSS v4 / v3.x / v2 scores and vectors, weakness (CWE), references.
  * OSV.dev: fallback for the description, severity vector and references when NVD is unreachable or rate-limited.
  * FIRST EPSS: probability that the CVE is exploited in the next 30 days.
Results are cached in the database for a week, so a CVE is looked up at most once a week however often it is opened.
"""
from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import timedelta

from sqlalchemy.orm import Session

from .db import utcnow
from .models import CveInfo

log = logging.getLogger(__name__)

CVE_RE = re.compile(r"^CVE-\d{4}-\d{4,8}$")
TTL = timedelta(days=7)
RETRY_FAILED = timedelta(hours=1)
USER_AGENT = "vCentral-vulnerability-feed/1.0"
NVD_URL = "https://services.nvd.nist.gov/rest/json/cves/2.0?cveId={}"
OSV_URL = "https://api.osv.dev/v1/vulns/{}"
EPSS_URL = "https://api.first.org/data/v1/epss?cve={}"

# Plain-language names for the CVSS v3 / v4 vector parts shown in the UI.
METRICS = {
    "AV": ("Attack vector", {"N": "Network", "A": "Adjacent network", "L": "Local", "P": "Physical access"}),
    "AC": ("Attack complexity", {"L": "Low", "H": "High"}),
    "AT": ("Attack requirements", {"N": "None", "P": "Present"}),
    "PR": ("Privileges required", {"N": "None", "L": "Low", "H": "High"}),
    "UI": ("User interaction", {"N": "None", "R": "Required", "P": "Passive", "A": "Active"}),
    "S": ("Scope", {"U": "Unchanged", "C": "Changed"}),
    "C": ("Confidentiality impact", {"N": "None", "L": "Low", "H": "High"}),
    "I": ("Integrity impact", {"N": "None", "L": "Low", "H": "High"}),
    "A": ("Availability impact", {"N": "None", "L": "Low", "H": "High"}),
    "VC": ("Confidentiality impact", {"N": "None", "L": "Low", "H": "High"}),
    "VI": ("Integrity impact", {"N": "None", "L": "Low", "H": "High"}),
    "VA": ("Availability impact", {"N": "None", "L": "Low", "H": "High"}),
}


class CveLookupError(Exception):
    pass


def valid(cve: str) -> bool:
    return bool(CVE_RE.match(cve or ""))


def _get_json(url: str, timeout: int = 15) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed https URLs
        return json.loads(resp.read(5_000_000))


def explain_vector(vector: str | None) -> list[dict]:
    """'CVSS:3.1/AV:N/AC:L/...' -> [{"metric": "Attack vector", "value": "Network"}, ...]."""
    out = []
    for part in (vector or "").split("/"):
        k, _, v = part.partition(":")
        if k in METRICS and v:
            name, values = METRICS[k]
            out.append({"key": k, "metric": name, "value": values.get(v, v)})
    return out


REF_ORDER = ("Patch", "FIX", "Vendor Advisory", "ADVISORY", "Exploit", "Mitigation")


def _ref_rank(r: dict) -> int:
    """Patches and vendor advisories first, then exploits; everything else after."""
    return min((REF_ORDER.index(t) for t in r.get("tags") or [] if t in REF_ORDER), default=len(REF_ORDER))


def _web(url) -> bool:
    return isinstance(url, str) and url.lower().startswith(("https://", "http://"))


def _severity(score: float | None) -> str:
    if score is None:
        return "unknown"
    return "critical" if score >= 9 else "high" if score >= 7 else "medium" if score >= 4 else "low" if score > 0 else "unknown"


def _from_nvd(cve: str) -> dict | None:
    data = _get_json(NVD_URL.format(urllib.parse.quote(cve)))
    vulns = data.get("vulnerabilities") or []
    if not vulns:
        return None
    c = vulns[0].get("cve") or {}
    desc = next((d.get("value") for d in c.get("descriptions") or [] if d.get("lang") == "en"), None)
    scores = []
    metrics = c.get("metrics") or {}
    for key, version in (("cvssMetricV40", "4.0"), ("cvssMetricV31", "3.1"), ("cvssMetricV30", "3.0"), ("cvssMetricV2", "2.0")):
        for m in metrics.get(key) or []:
            d = m.get("cvssData") or {}
            scores.append({"version": version, "source": m.get("source"), "primary": m.get("type") == "Primary",
                           "score": d.get("baseScore"), "severity": (d.get("baseSeverity") or m.get("baseSeverity") or "").lower() or _severity(d.get("baseScore")),
                           "vector": d.get("vectorString"), "parts": explain_vector(d.get("vectorString")),
                           "exploitability": m.get("exploitabilityScore"), "impact": m.get("impactScore")})
    # Primary (NVD's own) score first, newest CVSS version first.
    scores.sort(key=lambda s: (not s["primary"], -float(s["version"])))
    cwes = sorted({d.get("value") for w in c.get("weaknesses") or [] for d in w.get("description") or []
                   if (d.get("value") or "").startswith("CWE-")})
    refs = [{"url": r.get("url"), "tags": r.get("tags") or []} for r in c.get("references") or [] if _web(r.get("url"))]
    refs.sort(key=_ref_rank)
    return {"source": "nvd", "description": desc, "published": c.get("published"), "modified": c.get("lastModified"),
            "status": c.get("vulnStatus"), "scores": scores, "cwes": cwes, "references": refs[:60],
            "public_exploit": any("Exploit" in r["tags"] for r in refs),
            "references_total": len(refs)}


def _from_osv(cve: str) -> dict | None:
    try:
        v = _get_json(OSV_URL.format(urllib.parse.quote(cve)))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    scores = [{"version": (s.get("type") or "").replace("CVSS_V", ""), "source": "osv", "primary": True, "score": None,
               "severity": "unknown", "vector": s.get("score"), "parts": explain_vector(s.get("score"))}
              for s in v.get("severity") or [] if (s.get("type") or "").startswith("CVSS")]
    refs = [{"url": r.get("url"), "tags": [r.get("type")] if r.get("type") else []} for r in v.get("references") or [] if _web(r.get("url"))]
    refs.sort(key=_ref_rank)
    cwes = (v.get("database_specific") or {}).get("cwe_ids") or []
    return {"source": "osv", "description": v.get("details") or v.get("summary"), "published": v.get("published"),
            "modified": v.get("modified"), "status": None, "scores": scores, "cwes": cwes, "references": refs[:60],
            "public_exploit": False,
            "references_total": len(refs)}


def _epss(cve: str) -> dict | None:
    try:
        rows = _get_json(EPSS_URL.format(urllib.parse.quote(cve)), timeout=10).get("data") or []
    except Exception as e:  # noqa: BLE001 - EPSS is a nice-to-have
        log.info("EPSS lookup for %s failed: %s", cve, e)
        return None
    if not rows:
        return None
    r = rows[0]
    try:
        return {"probability": round(float(r["epss"]) * 100, 2), "percentile": round(float(r["percentile"]) * 100, 1), "date": r.get("date")}
    except (KeyError, TypeError, ValueError):
        return None


def lookup(db: Session, cve: str, refresh: bool = False) -> dict:
    """Public details for a CVE, from the cache when fresh. Raises CveLookupError only when nothing is known."""
    if not valid(cve):
        raise CveLookupError("Not a CVE number")
    row = db.get(CveInfo, cve)
    now = utcnow()
    if row:
        # "Refresh" still waits 10 minutes between lookups, so NVD's public rate limit is never hit from here.
        ttl = timedelta(minutes=10) if refresh else RETRY_FAILED if row.data.get("error") else TTL
        if row.fetched_at > now - ttl:
            return {**row.data, "fetched_at": row.fetched_at}
    info, errors = None, []
    for name, fn in (("NVD", _from_nvd), ("OSV.dev", _from_osv)):
        try:
            info = fn(cve)
            if info:
                break
        except Exception as e:  # noqa: BLE001 - try the next source
            errors.append(f"{name}: {getattr(e, 'reason', None) or e}")
            log.info("CVE lookup for %s via %s failed: %s", cve, name, e)
    if info is None:
        if row and not row.data.get("error"):
            return {**row.data, "fetched_at": row.fetched_at, "stale": True}  # keep showing the last good copy
        info = {"error": ("Could not reach NVD or OSV.dev (" + "; ".join(errors) + ")") if errors
                else "NVD and OSV.dev have no record of this CVE yet (it may be reserved or very new)."}
    else:
        info["epss"] = _epss(cve)
    if row is None:
        row = CveInfo(id=cve)
        db.add(row)
    row.data, row.fetched_at = info, now
    db.commit()
    return {**info, "fetched_at": now}
