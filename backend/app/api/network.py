"""IP & subnets: which addresses are taken, by what, and which are really free.

An address is taken when a VM uses it, when it belongs to the network (gateways, DNS servers, ESXi hosts, vCenter),
when a template holds it, when an admin reserved it, when a powered-off VM will take it back, or when a device
answered the vCentral server's network scan.
"""
import ipaddress
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import audit
from ..config import get_settings
from ..db import get_db, iso, utcnow
from ..models import VM, IPReservation, User
from ..runtime import runtime
from ..security import require_admin, require_operator, require_viewer
from ..networks import NetworkError, by_cidr, infra_addresses, network_list, save as save_networks, subnets as subnets_of
from ..state import get_state

router = APIRouter(prefix="/api/network", tags=["network"])

MAX_RANGE = 4096
# Display order: the first state that applies is the address's state.
STATES = ["conflict", "used", "infra", "template", "reserved", "stale", "device"]
# A device the scan has not heard from for this long no longer holds its address (shown as "probably free").
DEVICE_FRESH = timedelta(hours=24)


def _addr(ip: str):
    try:
        return ipaddress.ip_address(ip)
    except ValueError:
        return None


def _reserved_ips(reservations: list[IPReservation]) -> dict[str, IPReservation]:
    out = {}
    for r in reservations:
        start, end = _addr(r.start_ip), _addr(r.end_ip or r.start_ip)
        if start is None or end is None or start.version != end.version:
            continue
        for n in range(int(start), min(int(end), int(start) + MAX_RANGE - 1) + 1):
            out.setdefault(str(ipaddress.ip_address(n)), r)
    return out


def network_facts(db: Session) -> dict:
    """Everything that can claim an address, keyed by IP."""
    vms = list(db.scalars(select(VM).where(VM.is_deleted.is_(False))))
    templates = get_state(db, "templates").get("items", [])
    infra = get_state(db, "network_infra").get("items", []) + infra_addresses(db)
    scan = get_state(db, "ip_scan")
    reservations = list(db.scalars(select(IPReservation)))
    mac_to_vm = {m.lower(): vm for vm in vms for m in (vm.mac_addresses or [])}
    from .vms import _off_since
    return {"vms": vms, "off_since": _off_since(db, vms), "hold_days": runtime()["ip_hold_off_days"], "now": utcnow(), "templates": templates, "infra": infra, "scan": scan, "devices": scan.get("devices", {}),
            "reservations": reservations, "reserved": _reserved_ips(reservations), "mac_to_vm": mac_to_vm}


def _ref(vm: VM) -> dict:
    return {"id": vm.id, "name": vm.name, "power_state": vm.power_state, "owner": vm.owner}


def _seen(value) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None) if value else None
    except ValueError:
        return None


def classify(facts: dict, nets) -> tuple[list[dict], list[dict]]:
    """Per-subnet usage, plus VMs whose IPs are outside every configured subnet."""
    claims: dict[str, dict] = {}
    now = facts.get("now") or utcnow()
    hold = facts.get("hold_days") or 0  # 0 = powered-off VMs keep their address for good
    off_since = facts.get("off_since") or {}

    def entry(ip):
        return claims.setdefault(ip, {"ip": ip, "vms": [], "stale_vms": [], "released_vms": [], "templates": [], "infra": [],
                                      "reservation": None, "device": None, "warnings": [], "notes": []})

    for vm in facts["vms"]:
        if vm.power_state == "poweredOn":
            for ip in vm.ip_addresses or []:
                entry(ip)["vms"].append(_ref(vm))
        else:
            since = off_since.get(vm.id)
            ref = {**_ref(vm), "off_since": iso(since), "off_days": (now - since).days if since else None}
            released = bool(hold and since and now - since >= timedelta(days=hold))
            for ip in vm.last_known_ips or []:
                entry(ip)["released_vms" if released else "stale_vms"].append(ref)
    for t in facts["templates"]:
        for ip in t.get("ips") or []:
            entry(ip)["templates"].append({"name": t["name"], "folder": t.get("folder"), "was_vm_id": t.get("was_vm_id")})
    for item in facts["infra"]:
        labels = entry(item["ip"])["infra"]
        if item["label"] not in labels:
            labels.append(item["label"])
    for ip, r in facts["reserved"].items():
        entry(ip)["reservation"] = {"id": r.id, "label": r.label, "note": r.note}
    for ip, d in facts["devices"].items():
        e = entry(ip)
        seen = _seen(d.get("last_seen"))
        fresh = bool(seen and now - seen < DEVICE_FRESH)
        e["device"] = {"mac": d.get("mac"), "last_seen": d.get("last_seen"), "fresh": fresh}
        vm = facts["mac_to_vm"].get((d.get("mac") or "").lower())
        if fresh and vm is not None and vm.power_state == "poweredOn" and not any(v["id"] == vm.id for v in e["vms"]):
            if not vm.ip_addresses:
                e["vms"].append({**_ref(vm), "by_mac": True})  # no IP from VMware Tools: the MAC tells where it is
            else:
                # VMware Tools says where this VM is; an answer elsewhere with its MAC is an old ARP entry or an extra
                # address. Do not put the VM here, but say so.
                e["warnings"].append(f"Answered with the MAC address of {vm.name}, which VMware Tools reports on "
                                     f"{', '.join(vm.ip_addresses[:3])}: an old network entry (the VM moved), or a second "
                                     "address on that VM")

    for e in claims.values():
        live = bool(e["device"] and e["device"]["fresh"])
        if len(e["vms"]) > 1:
            e["state"] = "conflict"
        elif e["vms"]:
            e["state"] = "used"
        elif e["infra"]:
            e["state"] = "infra"
        elif e["templates"]:
            e["state"] = "template"
        elif e["reservation"]:
            e["state"] = "reserved"
        elif e["stale_vms"]:
            e["state"] = "stale"
        elif live:
            e["state"] = "device"
        else:
            # Only old evidence: a device not heard from for a day, or a VM powered off longer than the hold period.
            e["state"] = "free"
            for v in e["released_vms"]:
                e["notes"].append(f"Last IP of {v['name']}, powered off for {v['off_days']} days (longer than the {hold} days "
                                  "powered-off VMs keep their address). Check it is not configured statically before reusing it")
            if e["device"]:
                seen = _seen(e["device"]["last_seen"])
                ago = f"{(now - seen).days} days ago" if seen and (now - seen).days >= 2 else "yesterday"
                e["notes"].append(f"A device (MAC {e['device']['mac'] or 'unknown'}) last answered here {ago}, "
                                  "not in the last 24 hours")
        if e["state"] == "stale" and live:
            e["warnings"].append("Something answers on this address while its VM is powered off: another device may "
                                 "have taken it, and the VM will clash when it starts")
        if e["vms"] and e["templates"]:
            e["warnings"].append(f"Also the IP of template {e['templates'][0]['name']}: VMs deployed from it may clash")
        if e["vms"] and e["reservation"]:
            e["warnings"].append(f"Reserved for {e['reservation']['label']}, but a VM uses it")
        if e["vms"] and e["infra"]:
            e["warnings"].append(f"A VM uses an infrastructure address ({e['infra'][0]})")

    subnets = []
    for net in nets:
        rows = sorted((e for ip, e in claims.items() if (a := _addr(ip)) is not None and a in net),
                      key=lambda e: ipaddress.ip_address(e["ip"]))
        usable = net.num_addresses - 2 if net.version == 4 and net.prefixlen < 31 else net.num_addresses
        counts = {s: sum(1 for r in rows if r["state"] == s) for s in STATES}
        special = {net.network_address, net.broadcast_address} if net.version == 4 and net.prefixlen < 31 else set()
        # Taken = usable addresses something still claims (network / broadcast address and "probably free" do not count).
        taken = sum(1 for r in rows if r["state"] != "free" and ipaddress.ip_address(r["ip"]) not in special)
        probably_free = sum(1 for r in rows if r["state"] == "free")
        next_free = []
        if net.version == 4 and net.num_addresses <= 65536:
            claimed = {r["ip"] for r in rows}
            for a in net.hosts():  # never-claimed addresses first; "probably free" ones only if there are none
                if str(a) not in claimed:
                    next_free.append(str(a))
                    if len(next_free) >= 10:
                        break
            if not next_free:
                next_free = [r["ip"] for r in rows if r["state"] == "free"][:10]
        subnets.append({
            "cidr": str(net), "first": str(net.network_address), "prefixlen": net.prefixlen, "version": net.version,
            "usable": usable, "taken": taken, "free": max(0, usable - taken), "probably_free": probably_free,
            "used": counts["used"] + counts["conflict"], "conflicts": counts["conflict"], "counts": counts,
            "warnings": sum(1 for r in rows if r["warnings"]),
            "used_pct": round(taken / usable * 100, 1) if usable else 0, "hold_days": hold,
            "next_free": next_free, "ips": rows,
        })

    outside = []
    for vm in facts["vms"]:
        if vm.power_state != "poweredOn":
            continue
        for ip in vm.ip_addresses or []:
            a = _addr(ip)
            if a is not None and a.version == 4 and not any(a in n for n in nets):
                outside.append({"ip": ip, "vm": {"id": vm.id, "name": vm.name}})
    return subnets, outside


@router.get("/subnets")
def subnets(db: Session = Depends(get_db), _: User = Depends(require_viewer)):
    facts = network_facts(db)
    nets = subnets_of(db)
    result, outside = classify(facts, nets)
    meta = by_cidr(db)
    for s in result:
        n = meta.get(s["cidr"]) or {}
        s.update(name=n.get("name") or "", gateway=n.get("gateway") or "", vlan=n.get("vlan") or "",
                 dns=n.get("dns") or [], notes=n.get("notes") or "")
    scan = facts["scan"]
    return {
        "subnets": result, "outside": outside,
        "scan": {"interval_minutes": runtime()["ip_scan_interval_minutes"], "finished_at": scan.get("finished_at"),
                 "scanned": scan.get("scanned"), "answered": scan.get("answered"), "method": scan.get("method")},
        "templates": len(facts["templates"]),
        "reservations": [reservation_out(r) for r in facts["reservations"]],
    }


# -- reservations --------------------------------------------------------------------------------------

class ReservationIn(BaseModel):
    start_ip: str = Field(max_length=45)
    end_ip: str | None = Field(None, max_length=45)
    label: str = Field(min_length=1, max_length=128)
    note: str | None = Field(None, max_length=1000)


def reservation_out(r: IPReservation) -> dict:
    return {"id": r.id, "start_ip": r.start_ip, "end_ip": r.end_ip, "label": r.label, "note": r.note,
            "created_by": r.created_by, "created_at": iso(r.created_at)}


@router.post("/reservations", status_code=201)
def add_reservation(body: ReservationIn, request: Request, db: Session = Depends(get_db),
                    user: User = Depends(require_operator)):
    start, end = _addr(body.start_ip.strip()), _addr((body.end_ip or body.start_ip).strip())
    if start is None or end is None:
        raise HTTPException(400, "Enter valid IP addresses")
    if start.version != end.version or int(end) < int(start):
        raise HTTPException(400, "The range must end at or after its first address")
    if int(end) - int(start) + 1 > MAX_RANGE:
        raise HTTPException(400, f"A range can have at most {MAX_RANGE} addresses")
    r = IPReservation(start_ip=str(start), end_ip=str(end) if end != start else None, label=body.label.strip(),
                      note=body.note, created_by=user.username)
    db.add(r)
    audit(db, request, user.username, "ip_reserve", target=f"{r.start_ip}{'-' + r.end_ip if r.end_ip else ''}", label=r.label)
    db.commit()
    return reservation_out(r)


@router.delete("/reservations/{reservation_id}", status_code=204)
def delete_reservation(reservation_id: int, request: Request, db: Session = Depends(get_db),
                       user: User = Depends(require_operator)):
    r = db.get(IPReservation, reservation_id)
    if r is None:
        raise HTTPException(404, "Reservation not found")
    audit(db, request, user.username, "ip_unreserve", target=f"{r.start_ip}{'-' + r.end_ip if r.end_ip else ''}", label=r.label)
    db.delete(r)
    db.commit()


# -- networks (subnets with gateway / DNS / VLAN) --------------------------------------------------------

class NetworkIn(BaseModel):
    cidr: str = Field(max_length=49)
    name: str = Field("", max_length=64)
    gateway: str = Field("", max_length=45)
    dns: list[str] = Field(default_factory=list, max_length=4)
    vlan: str = Field("", max_length=16)
    notes: str = Field("", max_length=255)


class NetworksIn(BaseModel):
    items: list[NetworkIn] = Field(max_length=64)


@router.get("/networks")
def get_networks(db: Session = Depends(get_db), _: User = Depends(require_viewer)):
    return {"items": network_list(db)}


@router.put("/networks")
def put_networks(body: NetworksIn, request: Request, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    before = {n["cidr"] for n in network_list(db)}
    try:
        items = save_networks(db, [i.model_dump() for i in body.items])
    except NetworkError as exc:
        raise HTTPException(400, str(exc))
    after = {n["cidr"] for n in items}
    audit(db, request, user.username, "networks_update", added=sorted(after - before), removed=sorted(before - after),
          networks=len(items))
    db.commit()
    return {"items": items}
