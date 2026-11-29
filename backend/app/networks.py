"""The networks (subnets) vCentral manages addresses for, with their gateway, DNS and VLAN.

Kept in the database and edited on the IP & subnets page, so adding a network (e.g. 192.168.16.0/24 for a new ESXi
host or VLAN) needs no restart. VCENTRAL_SUBNETS only seeds the list the first time.
"""
from __future__ import annotations

import ipaddress

from sqlalchemy.orm import Session

from .config import get_settings
from .state import get_state, set_state

STATE_KEY = "networks"
MAX_NETWORKS = 64


class NetworkError(ValueError):
    pass


def _seed() -> list[dict]:
    return [{"cidr": str(n), "name": "", "gateway": "", "dns": [], "vlan": "", "notes": ""}
            for n in get_settings().subnet_list]


def network_list(db: Session) -> list[dict]:
    state = get_state(db, STATE_KEY)
    if "items" not in state:
        return _seed()
    return state["items"]


def subnets(db: Session) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    out = []
    for n in network_list(db):
        try:
            out.append(ipaddress.ip_network(n["cidr"], strict=False))
        except ValueError:
            continue
    return out


def by_cidr(db: Session) -> dict[str, dict]:
    return {str(ipaddress.ip_network(n["cidr"], strict=False)): n for n in network_list(db)}


def infra_addresses(db: Session) -> list[dict]:
    """Gateways and DNS servers declared for each network: never free, even if they do not answer pings."""
    out = []
    for n in network_list(db):
        label = n.get("name") or n["cidr"]
        if n.get("gateway"):
            out.append({"ip": n["gateway"], "kind": "gateway", "label": f"Gateway of {label}"})
        for d in n.get("dns") or []:
            out.append({"ip": d, "kind": "dns", "label": f"DNS server of {label}"})
    return out


def validate(items: list[dict]) -> list[dict]:
    if len(items) > MAX_NETWORKS:
        raise NetworkError(f"At most {MAX_NETWORKS} networks")
    clean, nets = [], []
    for raw in items:
        cidr = str(raw.get("cidr") or "").strip()
        try:
            net = ipaddress.ip_network(cidr, strict=False)
        except ValueError:
            raise NetworkError(f"'{cidr}' is not a network like 192.168.15.0/24")
        if net.version == 4 and net.prefixlen < 16:
            raise NetworkError(f"{net} is too large (use /16 or smaller)")
        for other in nets:
            if net.overlaps(other):
                raise NetworkError(f"{net} overlaps {other}")
        gateway = str(raw.get("gateway") or "").strip()
        if gateway:
            try:
                gw = ipaddress.ip_address(gateway)
            except ValueError:
                raise NetworkError(f"Gateway '{gateway}' is not an IP address")
            if gw not in net or gw in (net.network_address, net.broadcast_address):
                raise NetworkError(f"Gateway {gw} is not a usable address in {net}")
        dns = []
        for d in raw.get("dns") or []:
            d = str(d).strip()
            if not d:
                continue
            try:
                ipaddress.ip_address(d)
            except ValueError:
                raise NetworkError(f"DNS server '{d}' is not an IP address")
            dns.append(d)
        nets.append(net)
        clean.append({"cidr": str(net), "name": str(raw.get("name") or "").strip()[:64], "gateway": gateway,
                      "dns": dns[:4], "vlan": str(raw.get("vlan") or "").strip()[:16],
                      "notes": str(raw.get("notes") or "").strip()[:255]})
    return clean


def save(db: Session, items: list[dict]) -> list[dict]:
    clean = validate(items)
    set_state(db, STATE_KEY, {"items": clean})
    return clean
