"""Vulnerability management pages: overview, vulnerabilities, hosts, packages, data sources, and per VM."""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import Integer, String, case, cast, func, or_, select
from sqlalchemy.orm import Session

from ..agents import representative_agents
from ..audit import audit
from ..config import get_settings
from ..cveinfo import CveLookupError, lookup as cve_lookup, valid as cve_valid
from ..db import get_db, iso, utcnow
from ..models import VM, User, VulnAdvisory, VulnDaily, VulnFinding
from ..security import require_admin, require_viewer
from ..state import get_state, set_state
from ..vulndb import STATE_SOURCES, distro_of, kev_items

router = APIRouter(prefix="/api", tags=["vulnerabilities"])

SEVERITIES = ("critical", "high", "medium", "low", "unknown")
RANK = case((VulnFinding.severity == "critical", 4), (VulnFinding.severity == "high", 3),
            (VulnFinding.severity == "medium", 2), (VulnFinding.severity == "low", 1), else_=0)
NAMES = {4: "critical", 3: "high", 2: "medium", 1: "low", 0: "unknown"}
OPEN = VulnFinding.status == "open"


def _filters(q, search: str | None, severity: str | None, kev: bool, fix: str | None, source: str | None):
    q = q.where(OPEN)
    if severity in SEVERITIES:
        q = q.where(VulnFinding.severity == severity)
    if kev:
        q = q.where(VulnFinding.kev.is_(True))
    if fix == "available":
        q = q.where(VulnFinding.fixed_version.is_not(None))
    elif fix == "none":
        q = q.where(VulnFinding.fixed_version.is_(None))
    if source in ("osv", "windows-update", "package-manager"):
        q = q.where(VulnFinding.source == source)
    if search:
        like = f"%{search.strip()}%"
        q = q.where(or_(VulnFinding.vuln_id.ilike(like), VulnFinding.package.ilike(like), VulnFinding.title.ilike(like),
                        VulnFinding.advisory_id.ilike(like), cast(VulnFinding.cves, String).ilike(like)))
    return q


def _updates(agent) -> dict | None:
    u = (agent.inventory or {}).get("updates") if agent else None
    if not u:
        return None
    items = u.get("items") or []
    return {"manager": u.get("manager"), "checked_at": u.get("checked_at"), "error": u.get("error"),
            "available": len(items), "security": sum(1 for i in items if i.get("security"))}


@router.get("/vulns/overview")
def overview(db: Session = Depends(get_db), _: User = Depends(require_viewer)):
    now = utcnow()
    by_sev = {s: 0 for s in SEVERITIES}
    for sev, n in db.execute(select(VulnFinding.severity, func.count()).where(OPEN).group_by(VulnFinding.severity)):
        by_sev[sev if sev in by_sev else "unknown"] += n
    total = sum(by_sev.values())
    kev_cves = kev_items(db)
    kev_rows = db.execute(select(VulnFinding.cves).where(OPEN, VulnFinding.kev.is_(True))).all()
    today = now.date().isoformat()
    past_due = sum(1 for (cves,) in kev_rows if any((kev_cves.get(c) or {}).get("due", "9999") < today for c in cves or []))
    agents = representative_agents(db)
    updates = [u for u in (_updates(a) for a in agents.values()) if u]

    top_hosts = []
    q = (select(VulnFinding.vm_id, VM.name, func.count().label("total"),
                *[func.sum(cast(VulnFinding.severity == s, Integer)).label(s) for s in ("critical", "high")],
                func.sum(cast(VulnFinding.kev, Integer)).label("kev"))
         .join(VM, VM.id == VulnFinding.vm_id).where(OPEN).group_by(VulnFinding.vm_id, VM.name))
    for r in db.execute(q).all():
        top_hosts.append({"vm_id": r.vm_id, "name": r.name, "total": r.total, "critical": r.critical or 0,
                          "high": r.high or 0, "kev": r.kev or 0})
    top_hosts.sort(key=lambda h: (h["kev"], h["critical"], h["high"], h["total"]), reverse=True)

    top_pkgs = [{"package": r.package, "findings": r.n, "hosts": r.hosts, "severity": NAMES[r.rank or 0]}
                for r in db.execute(select(VulnFinding.package, func.count().label("n"),
                                           func.count(func.distinct(VulnFinding.vm_id)).label("hosts"),
                                           func.max(RANK).label("rank"))
                                    .where(OPEN).group_by(VulnFinding.package)
                                    .order_by(func.count(func.distinct(VulnFinding.vm_id)).desc(), func.count().desc()).limit(10))]
    trend = [{"day": d.day.isoformat(), **d.counts} for d in
             db.scalars(select(VulnDaily).where(VulnDaily.day >= (now - timedelta(days=30)).date()).order_by(VulnDaily.day))]
    fixed = lambda days: db.scalar(select(func.count()).where(VulnFinding.status == "fixed",  # noqa: E731
                                                               VulnFinding.fixed_at >= now - timedelta(days=days))) or 0
    sources = get_state(db, STATE_SOURCES)
    return {
        "open": total, "by_severity": by_sev, "kev": len(kev_rows), "kev_past_due": past_due,
        "fix_available": db.scalar(select(func.count()).where(OPEN, VulnFinding.fixed_version.is_not(None))) or 0,
        "fixed_30d": fixed(30), "fixed_7d": fixed(7),
        "hosts_affected": db.scalar(select(func.count(func.distinct(VulnFinding.vm_id))).where(OPEN)) or 0,
        "hosts_with_agent": len(agents), "hosts_matched": sum(1 for a in agents.values() if a.vuln_matched_at),
        "packages_affected": db.scalar(select(func.count(func.distinct(VulnFinding.package))).where(OPEN)) or 0,
        "updates": {"hosts_reporting": len(updates), "available": sum(u["available"] for u in updates),
                    "security": sum(u["security"] for u in updates),
                    "hosts_pending": sum(1 for u in updates if u["available"])},
        "top_hosts": top_hosts[:8], "top_packages": top_pkgs, "trend": trend,
        "data_updated_at": sources.get("updated_at"),
    }


@router.get("/vulns/list")
def vuln_list(search: str | None = None, severity: str | None = None, kev: bool = False,
              fix: str | None = Query(None, pattern="^(available|none)$"), source: str | None = None,
              page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=500),
              db: Session = Depends(get_db), _: User = Depends(require_viewer)):
    base = _filters(select(VulnFinding.vuln_id.label("vuln_id"), func.max(RANK).label("rank"),
                           func.count(func.distinct(VulnFinding.vm_id)).label("hosts"), func.count().label("findings"),
                           func.max(cast(VulnFinding.kev, Integer)).label("kev"),
                           func.sum(cast(VulnFinding.fixed_version.is_not(None), Integer)).label("fixable"),
                           func.min(VulnFinding.first_seen).label("first_seen"),
                           func.max(VulnFinding.advisory_id).label("advisory_id"),
                           func.max(VulnFinding.source).label("source")),
                    search, severity, kev, fix, source).group_by(VulnFinding.vuln_id)
    total = db.scalar(select(func.count()).select_from(base.subquery()))
    rows = db.execute(base.order_by(func.max(cast(VulnFinding.kev, Integer)).desc(), func.max(RANK).desc(),
                                    func.count(func.distinct(VulnFinding.vm_id)).desc(), VulnFinding.vuln_id)
                      .offset((page - 1) * page_size).limit(page_size)).all()
    ids = [r.vuln_id for r in rows]
    titles, packages = {}, {}
    if ids:
        for vid, pkg, title, cves in db.execute(select(VulnFinding.vuln_id, VulnFinding.package, VulnFinding.title,
                                                       VulnFinding.cves).where(OPEN, VulnFinding.vuln_id.in_(ids))):
            packages.setdefault(vid, set()).add(pkg)
            if title and vid not in titles:
                titles[vid] = (title, cves)
    kev_cves = kev_items(db)
    items = []
    for r in rows:
        title, cves = titles.get(r.vuln_id, (None, []))
        kev_info = next((kev_cves[c] for c in cves or [] if c in kev_cves), None)
        items.append({"vuln_id": r.vuln_id, "severity": NAMES[r.rank or 0], "hosts": r.hosts, "findings": r.findings,
                      "kev": bool(r.kev), "kev_due": kev_info.get("due") if kev_info else None,
                      "fix_available": (r.fixable or 0) > 0, "first_seen": iso(r.first_seen),
                      "advisory_id": r.advisory_id, "source": r.source, "title": title, "cves": cves or [],
                      "packages": sorted(packages.get(r.vuln_id, set()))[:10]})
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/vulns/item/{vuln_id:path}")
def vuln_item(vuln_id: str, db: Session = Depends(get_db), _: User = Depends(require_viewer)):
    rows = db.execute(select(VulnFinding, VM.name).join(VM, VM.id == VulnFinding.vm_id)
                      .where(VulnFinding.vuln_id == vuln_id).order_by(VulnFinding.status.desc(), VM.name)).all()
    if not rows:
        raise HTTPException(404, "No VM has this vulnerability")
    first = rows[0][0]
    adv = db.get(VulnAdvisory, first.advisory_id) if first.advisory_id else None
    kev_cves = kev_items(db)
    links = [{"label": c, "url": f"https://nvd.nist.gov/vuln/detail/{c}"} for c in first.cves or []]
    if first.source == "osv" and first.advisory_id:
        links.insert(0, {"label": f"OSV {first.advisory_id}", "url": f"https://osv.dev/vulnerability/{first.advisory_id}"})
    if first.source == "windows-update" and first.vuln_id.startswith("KB"):
        links.insert(0, {"label": first.vuln_id, "url": f"https://support.microsoft.com/help/{first.vuln_id[2:]}"})
    return {
        "vuln_id": vuln_id, "title": first.title, "summary": adv.summary if adv else first.title,
        "severity": max((f.severity for f, _ in rows), key=lambda s: SEVERITIES[::-1].index(s) if s in SEVERITIES else 0),
        "cvss": adv.cvss if adv else None, "published": iso(adv.published) if adv else None,
        "cves": first.cves or [], "advisory_id": first.advisory_id, "source": first.source,
        "kev": [{"cve": c, **kev_cves[c]} for c in first.cves or [] if c in kev_cves],
        "links": links,
        "hosts": [{"vm_id": f.vm_id, "vm_name": name, "package": f.package, "installed_version": f.installed_version,
                   "fixed_version": f.fixed_version, "status": f.status, "first_seen": iso(f.first_seen),
                   "fixed_at": iso(f.fixed_at), "severity": f.severity} for f, name in rows],
    }


@router.get("/vulns/cve/{cve}")
def cve_detail(cve: str, refresh: bool = False, db: Session = Depends(get_db), _: User = Depends(require_viewer)):
    """Everything about one CVE: public details (NVD / OSV.dev / EPSS, cached) plus where it is in this estate."""
    cve = cve.strip().upper()
    if not cve_valid(cve):
        raise HTTPException(400, "Not a CVE number (expected CVE-YYYY-NNNN)")
    public, lookup_error = None, None
    if get_settings().vuln_enabled:
        try:
            public = cve_lookup(db, cve, refresh=refresh)
        except CveLookupError as e:
            lookup_error = str(e)
        if public and public.get("error"):
            lookup_error, public = public["error"], None
    else:
        lookup_error = "Online CVE lookups are turned off (VULN_ENABLED=false)."
    # Where it is here: findings that list this CVE, or are this CVE.
    rows = db.execute(select(VulnFinding, VM.name).join(VM, VM.id == VulnFinding.vm_id).where(
        or_(VulnFinding.vuln_id == cve, cast(VulnFinding.cves, String).like(f'%"{cve}"%')))
        .order_by(VulnFinding.status.desc(), VM.name)).all()
    advisories = [{"id": a.id, "family": a.family, "summary": a.summary, "severity": a.severity, "cvss": a.cvss}
                  for a in db.scalars(select(VulnAdvisory).where(or_(VulnAdvisory.id.like(f"%{cve}"),
                                                                     cast(VulnAdvisory.cves, String).like(f'%"{cve}"%'))).limit(20))]
    kev = kev_items(db).get(cve)
    return {
        "cve": cve, "public": public and {k: (iso(v) if k == "fetched_at" else v) for k, v in public.items()},
        "lookup_error": lookup_error, "kev": kev and {"cve": cve, **kev}, "advisories": advisories,
        "hosts": [{"vm_id": f.vm_id, "vm_name": name, "package": f.package, "installed_version": f.installed_version,
                   "fixed_version": f.fixed_version, "status": f.status, "severity": f.severity, "vuln_id": f.vuln_id,
                   "first_seen": iso(f.first_seen), "fixed_at": iso(f.fixed_at)} for f, name in rows],
        "links": [{"label": "NVD", "url": f"https://nvd.nist.gov/vuln/detail/{cve}"},
                  {"label": "CVE.org", "url": f"https://www.cve.org/CVERecord?id={cve}"},
                  {"label": "OSV.dev", "url": f"https://osv.dev/vulnerability/{cve}"}]
                 + ([{"label": "CISA KEV", "url": "https://www.cisa.gov/known-exploited-vulnerabilities-catalog"}] if kev else []),
    }


@router.get("/vulns/hosts")
def vuln_hosts(search: str | None = None, db: Session = Depends(get_db), _: User = Depends(require_viewer)):
    counts = {r.vm_id: r for r in db.execute(
        select(VulnFinding.vm_id, func.count().label("total"),
               *[func.sum(cast(VulnFinding.severity == s, Integer)).label(s) for s in SEVERITIES],
               func.sum(cast(VulnFinding.kev, Integer)).label("kev"),
               func.sum(cast(VulnFinding.fixed_version.is_not(None), Integer)).label("fixable"))
        .where(OPEN).group_by(VulnFinding.vm_id))}
    agents = representative_agents(db)
    ids = set(counts) | set(agents)
    vms = {v.id: v for v in db.scalars(select(VM).where(VM.id.in_(ids), VM.is_deleted.is_(False)))} if ids else {}
    out = []
    for vm_id, vm in vms.items():
        if search and search.lower() not in vm.name.lower():
            continue
        c, a = counts.get(vm_id), agents.get(vm_id)
        d = distro_of(a) if a else None
        out.append({"vm_id": vm_id, "name": vm.name, "os": vm.guest_os, "os_family": vm.os_family,
                    "coverage": "windows-update" if vm.os_family == "windows" else (d["label"] if d else "package manager only"),
                    "total": c.total if c else 0, **{s: (getattr(c, s) or 0) if c else 0 for s in SEVERITIES},
                    "kev": (c.kev or 0) if c else 0, "fixable": (c.fixable or 0) if c else 0,
                    "updates": _updates(a), "matched_at": iso(a.vuln_matched_at) if a else None,
                    "inventory_at": iso(a.inventory_at) if a else None})
    out.sort(key=lambda h: (h["kev"], h["critical"], h["high"], h["total"]), reverse=True)
    return {"items": out}


@router.get("/vulns/packages")
def vuln_packages(search: str | None = None, db: Session = Depends(get_db), _: User = Depends(require_viewer)):
    q = _filters(select(VulnFinding.package, func.count().label("findings"),
                        func.count(func.distinct(VulnFinding.vm_id)).label("hosts"),
                        func.count(func.distinct(VulnFinding.vuln_id)).label("vulns"), func.max(RANK).label("rank"),
                        func.max(cast(VulnFinding.kev, Integer)).label("kev"),
                        func.max(VulnFinding.fixed_version).label("fixed_version")),
                 search, None, False, None, None).group_by(VulnFinding.package)
    rows = db.execute(q.order_by(func.max(RANK).desc(), func.count(func.distinct(VulnFinding.vm_id)).desc()).limit(1000)).all()
    vm_ids: dict[str, set] = {}
    for pkg, vm_id, source in db.execute(select(VulnFinding.package, VulnFinding.vm_id, VulnFinding.source).where(
            VulnFinding.status == "open", VulnFinding.package.in_([r.package for r in rows]))) if rows else []:
        vm_ids.setdefault(pkg, set()).add(vm_id)
    sources = dict(db.execute(select(VulnFinding.package, func.max(VulnFinding.source)).where(VulnFinding.status == "open")
                              .group_by(VulnFinding.package)).all())
    return {"items": [{"package": r.package, "findings": r.findings, "hosts": r.hosts, "vulns": r.vulns,
                       "severity": NAMES[r.rank or 0], "kev": bool(r.kev), "fixed_version": r.fixed_version,
                       "vm_ids": sorted(vm_ids.get(r.package, ())), "source": sources.get(r.package)} for r in rows]}


@router.get("/vulns/sources")
def sources(db: Session = Depends(get_db), _: User = Depends(require_viewer)):
    s = get_state(db, STATE_SOURCES)
    agents = representative_agents(db)
    coverage: dict[str, int] = {}
    for a in agents.values():
        d = distro_of(a)
        label = d["label"] if d else ("Windows (Windows Update)" if a.os_family == "windows" else "Other Linux (package manager)")
        coverage[label] = coverage.get(label, 0) + 1
    return {**s, "coverage": [{"system": k, "vms": v} for k, v in sorted(coverage.items(), key=lambda x: -x[1])],
            "agents_without_new_data": sum(1 for a in agents.values()
                                           if a.inventory and "os_release" not in (a.inventory or {}))}


@router.post("/vulns/sources/refresh")
def refresh(request: Request, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    s = get_state(db, STATE_SOURCES)
    s["refresh_requested"] = True
    set_state(db, STATE_SOURCES, s)
    audit(db, request, user.username, "vuln_feeds_refresh")
    db.commit()
    return {"ok": True, "message": "The worker downloads the latest advisory data within a few minutes."}


@router.get("/vms/{vm_id}/vulns")
def vm_vulns(vm_id: int, status: str = Query("open", pattern="^(open|fixed|all)$"),
             db: Session = Depends(get_db), _: User = Depends(require_viewer)):
    vm = db.get(VM, vm_id)
    if vm is None:
        raise HTTPException(404, "VM not found")
    q = select(VulnFinding).where(VulnFinding.vm_id == vm_id)
    if status != "all":
        q = q.where(VulnFinding.status == status)
    rows = list(db.scalars(q.order_by(VulnFinding.kev.desc(), RANK.desc(), VulnFinding.package)))
    agent = representative_agents(db).get(vm_id)
    upd = (agent.inventory or {}).get("updates") if agent else None
    return {
        "findings": [{"vuln_id": f.vuln_id, "package": f.package, "installed_version": f.installed_version,
                      "fixed_version": f.fixed_version, "severity": f.severity, "kev": f.kev, "source": f.source,
                      "title": f.title, "cves": f.cves, "status": f.status, "first_seen": iso(f.first_seen),
                      "fixed_at": iso(f.fixed_at)} for f in rows],
        "updates": {**(_updates(agent) or {}), "items": (upd or {}).get("items", [])[:2000]} if upd else None,
        "coverage": ("windows-update" if vm.os_family == "windows" else
                     (distro_of(agent)["label"] if agent and distro_of(agent) else None)),
        "has_agent": agent is not None, "matched_at": iso(agent.vuln_matched_at) if agent else None,
    }
