"""Fleet breakdown (Deep dive page) and right-sizing recommendations.

Right-sizing works without an agent: it uses the hourly CPU / memory figures vCenter reports for every VM. When the
VM has an agent, its memory figure (used memory without cache) replaces vCenter's "active memory", which tends to
understate how much memory a VM needs.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .agents import is_online, is_outdated, latest_agent_version, representative_agents
from .db import utcnow
from .health import tools_state
from .models import VM, Agent, AgentMetricHourly, VMHistory, VMMetricHourly
from .state import get_state

# Thresholds on the 95th percentile of hourly averages over the period.
CPU_HIGH, CPU_LOW, CPU_TARGET = 80.0, 20.0, 60.0
MEM_HIGH, MEM_LOW, MEM_TARGET = 90.0, 30.0, 70.0
IDLE_CPU = 3.0
MIN_HOURS = 72  # need at least 3 days of data before recommending anything
RAM_STEPS_GB = [1, 2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64, 96, 128, 192, 256, 384, 512]


def _p95(values: list[float]) -> float | None:
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    return round(vals[min(len(vals) - 1, math.ceil(0.95 * len(vals)) - 1)], 1)


def _ram_step(gb: float) -> int:
    return next((s for s in RAM_STEPS_GB if s >= gb), RAM_STEPS_GB[-1])


def os_label(vm: VM, agent: Agent | None) -> str:
    rel = ((agent.inventory or {}).get("os_release") or {}) if agent else {}
    if rel.get("pretty_name"):
        return rel["pretty_name"]
    return vm.guest_os or "Unknown"


def fleet(db: Session) -> dict:
    now = utcnow()
    vms = list(db.scalars(select(VM).where(VM.is_deleted.is_(False))))
    agents = representative_agents(db)
    latest = latest_agent_version()
    power = Counter(v.power_state for v in vms)
    family = Counter(v.os_family or "other" for v in vms)
    distros: dict[str, dict] = {}
    for v in vms:
        label = os_label(v, agents.get(v.id))
        d = distros.setdefault(label, {"os": label, "family": v.os_family or "other", "total": 0, "on": 0})
        d["total"] += 1
        d["on"] += v.power_state == "poweredOn"
    agent_counts = Counter()
    versions = Counter()
    for v in vms:
        a = agents.get(v.id)
        on = v.power_state == "poweredOn"
        if a is None:
            agent_counts["none_on" if on else "none_off"] += 1
            continue
        versions[a.agent_version or "unknown"] += 1
        if is_online(a):
            agent_counts["online"] += 1
        elif on:
            agent_counts["stopped"] += 1  # VM is running but its agent is not reporting
        else:
            agent_counts["vm_off"] += 1
        if is_outdated(a.agent_version, latest):
            agent_counts["outdated"] += 1
    revoked = db.scalar(select(Agent.id).where(Agent.status == "revoked").limit(1)) is not None
    tools = Counter(tools_state(v) for v in vms)
    hosts = Counter(v.esxi_host or "unknown" for v in vms)
    clusters = Counter(v.cluster or "standalone" for v in vms)
    off_ids = [v.id for v in vms if v.power_state in ("poweredOff", "suspended")]
    last_off = {}
    if off_ids:
        for vm_id, ts in db.execute(select(VMHistory.vm_id, VMHistory.ts).where(
                VMHistory.vm_id.in_(off_ids), VMHistory.kind.in_(("powered_off", "suspended")))):
            if vm_id not in last_off or ts > last_off[vm_id]:
                last_off[vm_id] = ts
    off_age = Counter()
    for v in vms:
        if v.id in off_ids:
            days = (now - (last_off.get(v.id) or v.first_seen_at)).days
            for limit in (10, 15, 30, 90):
                if days >= limit:
                    off_age[f"{limit}+"] += 1
    created = lambda d: sum(1 for v in vms if (v.vcenter_created_at or v.first_seen_at) >= now - timedelta(days=d))  # noqa: E731
    return {
        "total": len(vms), "templates": len(get_state(db, "templates").get("items", [])),
        "power": {"on": power.get("poweredOn", 0), "off": power.get("poweredOff", 0), "suspended": power.get("suspended", 0)},
        "family": dict(family),
        "distros": sorted(distros.values(), key=lambda d: -d["total"]),
        "agents": {"installed": len(agents), "online": agent_counts["online"], "stopped": agent_counts["stopped"],
                   "vm_off": agent_counts["vm_off"], "missing_on": agent_counts["none_on"], "missing_off": agent_counts["none_off"],
                   "outdated": agent_counts["outdated"], "latest": latest, "any_revoked": revoked,
                   "versions": [{"version": k, "count": n} for k, n in versions.most_common()]},
        "tools": dict(tools),
        "hosts": [{"host": k, "vms": n} for k, n in hosts.most_common()],
        "clusters": [{"cluster": k, "vms": n} for k, n in clusters.most_common()],
        "resources": {"vcpu": sum(v.num_cpu or 0 for v in vms), "vcpu_on": sum(v.num_cpu or 0 for v in vms if v.power_state == "poweredOn"),
                      "ram_gb": round(sum(v.memory_mb or 0 for v in vms) / 1024),
                      "storage_gb": round(sum(v.storage_committed_gb or 0 for v in vms))},
        "off_age": dict(off_age), "created": {"7d": created(7), "30d": created(30)},
        "owners_unknown": sum(1 for v in vms if not v.owner), "critical": sum(1 for v in vms if v.critical),
    }


def _assess(vm: VM, hours: list, agent_hours: list | None) -> dict | None:
    if len(hours) < MIN_HOURS:
        return None
    cpu = [h.cpu_pct_avg for h in hours]
    cpu_p95, cpu_avg = _p95(cpu), round(sum(c for c in cpu if c is not None) / max(1, sum(1 for c in cpu if c is not None)), 1)
    cpu_peak = max((h.cpu_pct_max or 0) for h in hours)
    mem_src = "agent" if agent_hours and len(agent_hours) >= MIN_HOURS else "vcenter"
    mem_p95 = _p95([h.mem_pct_avg for h in (agent_hours if mem_src == "agent" else hours)])
    vcpu, ram_gb = vm.num_cpu or 1, round((vm.memory_mb or 0) / 1024, 1)
    reasons, status = [], "ok"
    rec_cpu, rec_ram = vcpu, ram_gb
    if cpu_p95 is not None:
        if cpu_p95 >= CPU_HIGH:
            status = "over"
            rec_cpu = max(vcpu + 1, math.ceil(vcpu * cpu_p95 / CPU_TARGET))
            reasons.append(f"CPU is above {CPU_HIGH:.0f}% most of the time (95th percentile {cpu_p95}%)")
        elif cpu_p95 < CPU_LOW and vcpu > 1:
            rec_cpu = max(1, math.ceil(vcpu * max(cpu_p95, 1) / CPU_TARGET))
            if rec_cpu < vcpu:
                status = "under"
                reasons.append(f"CPU stays below {CPU_LOW:.0f}% (95th percentile {cpu_p95}%)")
    if mem_p95 is not None and ram_gb:
        if mem_p95 >= MEM_HIGH:
            status = "over"
            rec_ram = max(_ram_step(ram_gb + 1), _ram_step(ram_gb * mem_p95 / MEM_TARGET))
            reasons.append(f"Memory is above {MEM_HIGH:.0f}% most of the time (95th percentile {mem_p95}%)")
        elif mem_p95 < MEM_LOW and ram_gb > 2:
            # vCenter's active memory understates real use: be conservative without an agent.
            target = MEM_TARGET if mem_src == "agent" else 40.0
            rec = max(2, _ram_step(ram_gb * max(mem_p95, 5) / target))
            if rec < ram_gb:
                rec_ram = rec
                if status != "over":
                    status = "under"
                reasons.append(f"Memory stays below {MEM_LOW:.0f}% (95th percentile {mem_p95}%, {mem_src} figure)")
    if cpu_p95 is not None and cpu_p95 < IDLE_CPU and cpu_peak < 20 and status != "over":
        status = "idle"
        reasons.insert(0, f"Almost no CPU use for the whole period (95th percentile {cpu_p95}%, peak {cpu_peak:.0f}%): is it still needed?")
    if rec_cpu > vcpu and status != "over":
        rec_cpu = vcpu
    return {"vm_id": vm.id, "name": vm.name, "status": status, "vcpu": vcpu, "ram_gb": ram_gb,
            "rec_vcpu": rec_cpu, "rec_ram_gb": rec_ram, "cpu_avg": cpu_avg, "cpu_p95": cpu_p95, "cpu_peak": round(cpu_peak, 1),
            "mem_p95": mem_p95, "mem_source": mem_src, "hours": len(hours), "reasons": reasons, "owner": vm.owner}


def rightsizing(db: Session, days: int = 30, vm_id: int | None = None) -> dict:
    since = utcnow() - timedelta(days=days)
    q = select(VM).where(VM.is_deleted.is_(False), VM.power_state == "poweredOn")
    if vm_id:
        q = q.where(VM.id == vm_id)
    vms = list(db.scalars(q))
    hours: dict[int, list] = defaultdict(list)
    hq = select(VMMetricHourly).where(VMMetricHourly.ts >= since)
    if vm_id:
        hq = hq.where(VMMetricHourly.vm_id == vm_id)
    for h in db.scalars(hq):
        hours[h.vm_id].append(h)
    agents = representative_agents(db)
    agent_hours: dict[int, list] = defaultdict(list)
    ids = [a.id for a in agents.values() if not vm_id or a.vm_id == vm_id]
    if ids:
        by_agent = {a.id: vm for vm, a in agents.items()}
        for h in db.scalars(select(AgentMetricHourly).where(AgentMetricHourly.ts >= since, AgentMetricHourly.agent_id.in_(ids))):
            agent_hours[by_agent[h.agent_id]].append(h)
    items, pending = [], 0
    for v in vms:
        r = _assess(v, hours.get(v.id, []), agent_hours.get(v.id))
        if r is None:
            pending += 1
            continue
        items.append(r)
    order = {"over": 0, "idle": 1, "under": 2, "ok": 3}
    items.sort(key=lambda r: (order[r["status"]], -(r["cpu_p95"] or 0)))
    return {
        "days": days, "items": items, "not_enough_data": pending, "min_days": MIN_HOURS // 24,
        "summary": {s: sum(1 for r in items if r["status"] == s) for s in order},
        "reclaimable": {"vcpu": sum(max(0, r["vcpu"] - r["rec_vcpu"]) for r in items if r["status"] in ("under", "idle")),
                        "ram_gb": round(sum(max(0, r["ram_gb"] - r["rec_ram_gb"]) for r in items if r["status"] in ("under", "idle")))},
        "needed": {"vcpu": sum(max(0, r["rec_vcpu"] - r["vcpu"]) for r in items if r["status"] == "over"),
                   "ram_gb": round(sum(max(0, r["rec_ram_gb"] - r["ram_gb"]) for r in items if r["status"] == "over"))},
        "thresholds": {"cpu_high": CPU_HIGH, "cpu_low": CPU_LOW, "mem_high": MEM_HIGH, "mem_low": MEM_LOW, "target_cpu": CPU_TARGET},
    }
