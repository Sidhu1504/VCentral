"""Phase 2: patching (install updates), the software library (deploy MSI / EXE / DEB / RPM / pkg / scripts), the
approval queue for both, and each VM's patch policy."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import signing
from ..agents import is_online, representative_agents
from ..audit import audit
from ..config import get_settings
from ..db import SessionLocal, get_db, iso, utcnow
from ..models import VM, SoftwarePackage, Task, TaskRun, User, VulnFinding
from ..notify import email_configured, send_email
from ..patching import MODES, REBOOTS, PatchError, clean_excludes, policy_for, scripts as patch_scripts
from ..runtime import runtime
from ..security import require_admin, require_operator, require_viewer
from ..software import KINDS, SoftwareError, clean_filename, guess_kind, install_scripts, path_of, store_stream
from ..tasks import TaskError, approve_task, create_task, reject_task, resolve_targets, summarize
from .tasks_api import Targets, task_out

router = APIRouter(prefix="/api", tags=["patching"])


def _need_signing() -> None:
    try:
        signing.private_key()
    except signing.SigningUnavailable as exc:
        raise HTTPException(503, str(exc))


def _when(v: datetime | None) -> datetime | None:
    if v is None:
        return None
    if v.tzinfo is not None:
        v = v.astimezone(timezone.utc).replace(tzinfo=None)
    return v


def _notify_approvers(db: Session, task: Task, what: str) -> None:
    s = get_settings()
    if not (email_configured() and s.admin_email_list):
        return
    send_email(db, s.admin_email_list, f"vCentral: approval needed for {what}",
               f"{task.created_by} asked to run \"{task.name}\" ({what}).\n\nOpen vCentral > Approvals to approve or reject it."
               + (f"\nIt will not start before {iso(task.not_before)} (UTC)." if task.not_before else ""),
               kind="approval")


def _needs_approval() -> bool:
    return bool(runtime()["approval_required"])


# -- patching ------------------------------------------------------------------------------------------

class PatchIn(BaseModel):
    targets: Targets
    mode: str = Field("security", pattern="^(security|all|packages)$")
    packages: list[str] = Field(default_factory=list, max_length=100)  # mode "packages": names / KBs to update
    reboot: str = Field("if-needed", pattern="^(never|if-needed|always)$")
    exclude: list[str] = Field(default_factory=list, max_length=100)
    not_before: datetime | None = None  # maintenance window start
    timeout_minutes: int = Field(120, ge=10, le=360)
    name: str = Field("", max_length=200)
    force_appliance: bool = False  # admins only: patch vendor appliances anyway


def _plan(db: Session, body: PatchIn) -> list[dict]:
    try:
        extra = clean_excludes(body.exclude)
    except PatchError as exc:
        raise HTTPException(400, str(exc))
    fixable = dict(db.execute(select(VulnFinding.vm_id, func.count()).where(
        VulnFinding.status == "open", VulnFinding.fixed_version.is_not(None)).group_by(VulnFinding.vm_id)).all())
    out = []
    for vm, agent in resolve_targets(db, body.targets.as_dict()):
        pol = policy_for(vm, agent)
        exclude = pol["exclude"] + [e for e in extra if e not in pol["exclude"]]
        upd = ((agent.inventory or {}).get("updates") or {}) if agent else {}
        items = upd.get("items") or []
        reason = None
        if agent is None:
            reason = "No vCentral agent"
        elif not pol["allowed"] and not body.force_appliance:
            reason = pol["reason"]
        out.append({"vm": vm, "agent": agent, "exclude": exclude, "reason": reason, "products": pol["products"],
                    "manager": upd.get("manager"), "pending": len(items), "pending_security": sum(1 for i in items if i.get("security")),
                    "fixable_findings": fixable.get(vm.id, 0), "online": bool(agent and is_online(agent))})
    return out


@router.post("/patch/preview")
def patch_preview(body: PatchIn, db: Session = Depends(get_db), _: User = Depends(require_operator)):
    plan = _plan(db, body)
    return {"needs_approval": _needs_approval(), "items": [
        {"vm_id": p["vm"].id, "name": p["vm"].name, "os_family": p["vm"].os_family, "will_run": p["reason"] is None,
         "reason": p["reason"], "products": p["products"], "exclude": p["exclude"], "manager": p["manager"],
         "pending": p["pending"], "pending_security": p["pending_security"], "fixable_findings": p["fixable_findings"],
         "online": p["online"]} for p in plan]}


@router.post("/patch", status_code=201)
def patch(body: PatchIn, request: Request, db: Session = Depends(get_db), user: User = Depends(require_operator)):
    _need_signing()
    if body.force_appliance and user.role != "admin":
        raise HTTPException(403, "Only admins can patch vendor appliances")
    plan = _plan(db, body)
    if not any(p["reason"] is None for p in plan):
        raise HTTPException(400, "None of these VMs can be patched: " + "; ".join(
            sorted({f"{p['vm'].name}: {p['reason']}" for p in plan})[:5]))
    try:
        unix, win = patch_scripts(body.mode, body.reboot, clean_excludes(body.exclude), body.force_appliance, body.packages)
    except PatchError as exc:
        raise HTTPException(400, str(exc))
    needs = _needs_approval()
    label = {"security": "security updates", "all": "all updates"}.get(body.mode) or "updates for " + ", ".join(body.packages[:5])
    name = body.name.strip() or f"Install {label}"
    try:
        task = create_task(db, name=name, created_by=user.username, targets=body.targets.as_dict(), linux_script=unix,
                           windows_script=win, timeout=body.timeout_minutes * 60, purpose="patch",
                           options={"mode": body.mode, "reboot": body.reboot, "exclude": clean_excludes(body.exclude),
                                    "packages": clean_excludes(body.packages),
                                    "exclude_by_vm": {str(p["vm"].id): p["exclude"] for p in plan},
                                    "force_appliance": body.force_appliance},
                           not_before=_when(body.not_before), needs_approval=needs,
                           skip={p["vm"].id: p["reason"] for p in plan if p["reason"]})
    except TaskError as exc:
        db.rollback()
        raise HTTPException(400, str(exc))
    runs = list(db.scalars(select(TaskRun).where(TaskRun.task_id == task.id)))
    audit(db, request, user.username, "patch_request", target=name, task_id=task.id, mode=body.mode, reboot=body.reboot,
          packages=body.packages or None,
          vms=len(runs), will_run=sum(1 for r in runs if r.status == "pending"), not_before=iso(task.not_before),
          force_appliance=body.force_appliance or None)
    if needs:
        _notify_approvers(db, task, label)
    db.commit()
    return task_out(task, runs, False) | approval_out(task)


# -- approvals -----------------------------------------------------------------------------------------

def approval_out(t: Task) -> dict:
    return {"purpose": t.purpose, "options": t.options, "files": t.files, "not_before": iso(t.not_before),
            "approval": t.approval, "approved_by": t.approved_by, "approved_at": iso(t.approved_at),
            "approval_note": t.approval_note}


@router.get("/approvals")
def approvals(status: str = Query("pending", pattern="^(pending|approved|rejected|all)$"),
              db: Session = Depends(get_db), user: User = Depends(require_viewer)):
    q = select(Task).where(Task.approval.is_not(None))
    if status != "all":
        q = q.where(Task.approval == status)
    tasks = list(db.scalars(q.order_by(Task.created_at.desc()).limit(200)))
    runs: dict[int, list[TaskRun]] = {}
    for r in db.scalars(select(TaskRun).where(TaskRun.task_id.in_([t.id for t in tasks]))) if tasks else []:
        runs.setdefault(r.task_id, []).append(r)
    self_ok = bool(runtime()["approval_self_allowed"])
    items = []
    for t in tasks:
        rs = runs.get(t.id, [])
        items.append({**task_out(t, rs, user.role == "admin"), **approval_out(t),
                      "vms": [r.vm_name for r in rs if r.status == "pending"][:50],
                      "can_decide": t.approval == "pending" and user.role == "admin" and (self_ok or t.created_by != user.username)})
    return {"items": items, "self_approval": self_ok,
            "pending": db.scalar(select(func.count()).select_from(Task).where(Task.approval == "pending")) or 0}


class DecisionIn(BaseModel):
    note: str = Field("", max_length=500)


def _decidable(db: Session, task_id: int, user: User) -> Task:
    task = db.get(Task, task_id)
    if task is None:
        raise HTTPException(404, "Task not found")
    if task.created_by == user.username and not runtime()["approval_self_allowed"]:
        raise HTTPException(403, "Another admin must approve this (you requested it). "
                                 "An admin can allow self-approval on the Settings page.")
    return task


@router.post("/tasks/{task_id}/approve")
def approve(task_id: int, body: DecisionIn, request: Request, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    task = _decidable(db, task_id, user)
    try:
        approve_task(db, task, user.username, body.note.strip())
    except TaskError as exc:
        raise HTTPException(409, str(exc))
    audit(db, request, user.username, "task_approve", target=task.name, task_id=task.id, note=body.note.strip() or None)
    db.commit()
    return approval_out(task)


@router.post("/tasks/{task_id}/reject")
def reject(task_id: int, body: DecisionIn, request: Request, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    task = _decidable(db, task_id, user)
    try:
        n = reject_task(db, task, user.username, body.note.strip())
    except TaskError as exc:
        raise HTTPException(409, str(exc))
    audit(db, request, user.username, "task_reject", target=task.name, task_id=task.id, runs=n, note=body.note.strip() or None)
    db.commit()
    return approval_out(task)


# -- VM patch policy -----------------------------------------------------------------------------------

class PolicyIn(BaseModel):
    policy: str = Field(pattern="^(auto|allow|block)$")
    exclude: list[str] = Field(default_factory=list, max_length=100)


@router.get("/vms/{vm_id}/patch-policy")
def get_policy(vm_id: int, db: Session = Depends(get_db), _: User = Depends(require_viewer)):
    vm = db.get(VM, vm_id)
    if vm is None:
        raise HTTPException(404, "VM not found")
    pol = policy_for(vm, representative_agents(db).get(vm.id))
    return {**pol, "own_exclude": vm.patch_exclude or []}


@router.put("/vms/{vm_id}/patch-policy")
def put_policy(vm_id: int, body: PolicyIn, request: Request, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    vm = db.get(VM, vm_id)
    if vm is None:
        raise HTTPException(404, "VM not found")
    try:
        vm.patch_policy, vm.patch_exclude = body.policy, clean_excludes(body.exclude) or None
    except PatchError as exc:
        raise HTTPException(400, str(exc))
    audit(db, request, user.username, "patch_policy", target=vm.name, policy=body.policy, exclude=vm.patch_exclude)
    db.commit()
    return get_policy(vm_id, db, user)


# -- software library ------------------------------------------------------------------------------------

def software_out(p: SoftwarePackage) -> dict:
    return {"id": p.id, "name": p.name, "version": p.version, "platform": p.platform, "kind": p.kind,
            "kind_label": KINDS.get(p.kind, ("", p.kind, False))[1], "filename": p.filename, "size": p.size,
            "sha256": p.sha256, "install_args": p.install_args, "install_command": p.install_command,
            "description": p.description, "uploaded_by": p.uploaded_by, "created_at": iso(p.created_at)}


@router.get("/software")
def software_list(db: Session = Depends(get_db), _: User = Depends(require_operator)):
    return {"items": [software_out(p) for p in db.scalars(select(SoftwarePackage).order_by(SoftwarePackage.name))],
            "kinds": {k: {"platform": v[0], "label": v[1], "needs_args": v[2]} for k, v in KINDS.items()},
            "max_mb": get_settings().software_max_mb}


@router.post("/software/upload", status_code=201)
async def software_upload(request: Request, filename: str = Query(..., max_length=255),
                          user: User = Depends(require_admin)):
    """Raw request body = the file (streamed to disk; up to VCENTRAL_SOFTWARE_MAX_MB).
    No database connection is held while the file streams in (minutes for a large installer), and the database
    work afterwards runs in a worker thread, never on the event loop."""
    name = clean_filename(filename)
    kind = guess_kind(name)
    try:
        stored_as, size, sha = await store_stream(request.stream(), get_settings().software_max_mb * 1048576)
    except SoftwareError as exc:
        raise HTTPException(413 if "limit" in str(exc) else 400, str(exc))

    def save() -> dict:
        with SessionLocal() as db:
            stem = name.rsplit(".", 1)[0]
            pkg = SoftwarePackage(name=stem[:128], filename=name, stored_as=stored_as, size=size, sha256=sha, kind=kind,
                                  platform=KINDS[kind][0], uploaded_by=user.username, created_at=utcnow())
            db.add(pkg)
            db.flush()
            audit(db, request, user.username, "software_upload", target=name, size=size, sha256=sha)
            db.commit()
            return software_out(pkg)
    return await run_in_threadpool(save)


class SoftwareIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    version: str | None = Field(None, max_length=64)
    platform: str = Field(pattern="^(windows|linux|bsd)$")
    kind: str = Field(max_length=16)
    install_args: str | None = Field(None, max_length=1000)
    install_command: str | None = Field(None, max_length=50_000)
    description: str | None = Field(None, max_length=2000)


@router.put("/software/{pkg_id}")
def software_update(pkg_id: int, body: SoftwareIn, request: Request, db: Session = Depends(get_db),
                    user: User = Depends(require_admin)):
    pkg = db.get(SoftwarePackage, pkg_id)
    if pkg is None:
        raise HTTPException(404, "Package not found")
    if body.kind not in KINDS:
        raise HTTPException(400, f"Unknown kind; use one of {', '.join(KINDS)}")
    for k, v in body.model_dump().items():
        setattr(pkg, k, v.strip() if isinstance(v, str) else v)
    try:
        install_scripts(pkg)
    except SoftwareError as exc:
        raise HTTPException(400, str(exc))
    audit(db, request, user.username, "software_update", target=pkg.filename)
    db.commit()
    return software_out(pkg)


@router.get("/software/{pkg_id}/script")
def software_script(pkg_id: int, db: Session = Depends(get_db), _: User = Depends(require_operator)):
    pkg = db.get(SoftwarePackage, pkg_id)
    if pkg is None:
        raise HTTPException(404, "Package not found")
    try:
        unix, win = install_scripts(pkg)
    except SoftwareError as exc:
        return {"error": str(exc)}
    return {"linux_script": unix, "windows_script": win}


@router.delete("/software/{pkg_id}", status_code=204)
def software_delete(pkg_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    pkg = db.get(SoftwarePackage, pkg_id)
    if pkg is None:
        raise HTTPException(404, "Package not found")
    active = db.scalars(select(Task).join(TaskRun, TaskRun.task_id == Task.id).where(
        Task.purpose == "software", TaskRun.status.in_(("pending", "sent", "running")))).unique()
    if any(any(f.get("software_id") == pkg.id for f in t.files or []) for t in active):
        raise HTTPException(409, "A deployment of this package is still waiting or running; cancel it first")
    try:
        path_of(pkg.stored_as).unlink(missing_ok=True)
    except SoftwareError:
        pass
    audit(db, request, user.username, "software_delete", target=pkg.filename)
    db.delete(pkg)
    db.commit()


class DeployIn(BaseModel):
    targets: Targets
    not_before: datetime | None = None
    timeout_minutes: int = Field(60, ge=5, le=360)


@router.post("/software/{pkg_id}/deploy", status_code=201)
def software_deploy(pkg_id: int, body: DeployIn, request: Request, db: Session = Depends(get_db),
                    user: User = Depends(require_operator)):
    _need_signing()
    pkg = db.get(SoftwarePackage, pkg_id)
    if pkg is None:
        raise HTTPException(404, "Package not found")
    try:
        unix, win = install_scripts(pkg)
    except SoftwareError as exc:
        raise HTTPException(400, str(exc))
    if not path_of(pkg.stored_as).is_file():
        raise HTTPException(409, "The package file is missing on the vCentral server; upload it again")
    skip = {}
    for vm, agent in resolve_targets(db, body.targets.as_dict()):
        family = (agent.os_family if agent else None) or vm.os_family
        if pkg.platform == "windows" and family != "windows":
            skip[vm.id] = f"{pkg.filename} is for Windows"
        elif pkg.platform in ("linux", "bsd") and family == "windows":
            skip[vm.id] = f"{pkg.filename} is for Linux / Unix"
        elif pkg.platform == "bsd" and family not in ("bsd", None):
            skip[vm.id] = f"{pkg.filename} is a FreeBSD package"
        elif pkg.kind in ("deb", "rpm") and family == "bsd":
            skip[vm.id] = f"{pkg.filename} is a Linux package"
    needs = _needs_approval()
    name = f"Install {pkg.name}" + (f" {pkg.version}" if pkg.version else "")
    try:
        task = create_task(db, name=name, created_by=user.username, targets=body.targets.as_dict(), linux_script=unix,
                           windows_script=win, timeout=body.timeout_minutes * 60, purpose="software",
                           options={"package_id": pkg.id, "package": pkg.filename},
                           files=[{"software_id": pkg.id, "name": pkg.filename, "sha256": pkg.sha256, "size": pkg.size}],
                           not_before=_when(body.not_before), needs_approval=needs, skip=skip)
    except TaskError as exc:
        db.rollback()
        raise HTTPException(400, str(exc))
    runs = list(db.scalars(select(TaskRun).where(TaskRun.task_id == task.id)))
    audit(db, request, user.username, "software_deploy", target=pkg.filename, task_id=task.id, sha256=pkg.sha256,
          vms=len(runs), will_run=sum(1 for r in runs if r.status == "pending"), not_before=iso(task.not_before))
    if needs:
        _notify_approvers(db, task, f"installing {pkg.filename}")
    db.commit()
    return task_out(task, runs, False) | approval_out(task)
