"""IP & subnets: an address is free only when nothing claims it."""
import ipaddress
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import netscan
from app.config import get_settings
from app.db import SessionLocal, iso, utcnow
from app.main import app, bootstrap_admin
from app.models import VMHistory
from app.state import get_state, set_state
from app.sync import run_sync
from app.vcenter import Inventory

from .test_api import H, ready_admin
from .test_sync import make_vm


class NetFake:
    def __init__(self):
        self.vms, self.templates, self.infra = [], [], []

    def collect(self):
        return Inventory(vms=[dict(v) for v in self.vms], templates=[dict(t) for t in self.templates],
                         infrastructure=list(self.infra), vcenter_version="fake")

    def creation_events(self):
        return {}


def vm(uuid, name, ip=None, power="poweredOn", macs=()):
    v = make_vm(uuid, name, ip=ip, power=power)
    v["mac_addresses"] = list(macs)
    return v


@pytest.fixture
def client():
    bootstrap_admin()
    fake = NetFake()
    fake.vms = [vm("a", "web", "10.0.0.5"), vm("b", "dup1", "10.0.0.6"), vm("c", "dup2", "10.0.0.6"),
                vm("d", "off", "10.0.0.9"), vm("e", "golden", "10.0.0.41"), vm("f", "no-tools", macs=["00:50:56:aa:bb:cc"])]
    with SessionLocal() as db:
        run_sync(db, fake, get_settings())
        # "off" is powered off now (keeps 10.0.0.9); "golden" is converted to a template.
        fake.vms[3] = vm("d", "off", power="poweredOff")
        golden = fake.vms.pop(4)
        fake.templates = [{"uuid": "e", "moid": "vm-e", "name": "golden", "folder": "Templates", "guest_os": "Ubuntu",
                           "ip_addresses": []},
                          {"uuid": "t2", "moid": "vm-t2", "name": "win-tpl", "folder": None, "guest_os": "Windows",
                           "ip_addresses": ["10.0.0.40"]}]
        fake.infra = [{"ip": "10.0.0.1", "kind": "gateway", "label": "Default gateway (used by 5 VMs)"},
                      {"ip": "10.0.0.254", "kind": "esxi", "label": "ESXi host esx01 (vmk0)"}]
        run_sync(db, fake, get_settings())
        assert golden["name"] == "golden"
        now, old = iso(utcnow()), iso(utcnow() - timedelta(days=2))
        set_state(db, "ip_scan", {"finished_at": now, "scanned": 254, "answered": 4, "method": "ping",
                                  "devices": {"10.0.0.1": {"mac": "aa:aa:aa:aa:aa:01", "last_seen": now},
                                              "10.0.0.9": {"mac": "aa:aa:aa:aa:aa:09", "last_seen": now},
                                              "10.0.0.50": {"mac": "aa:aa:aa:aa:aa:50", "last_seen": now},
                                              "10.0.0.30": {"mac": "00:50:56:AA:BB:CC", "last_seen": now},
                                              # Answered two days ago, not since: no longer holds the address.
                                              "10.0.0.2": {"mac": "aa:aa:aa:aa:aa:02", "last_seen": old}}})
        db.commit()
    with TestClient(app) as c:
        ready_admin(c)
        yield c


def test_every_claim_counts(client):
    r = client.post("/api/network/reservations", headers=H, json={"start_ip": "10.0.0.100", "end_ip": "10.0.0.102", "label": "DHCP pool"})
    assert r.status_code == 201
    data = client.get("/api/network/subnets").json()
    (net,) = data["subnets"]
    by_ip = {r["ip"]: r for r in net["ips"]}
    assert by_ip["10.0.0.1"]["state"] == "infra" and "gateway" in by_ip["10.0.0.1"]["infra"][0]
    assert by_ip["10.0.0.254"]["state"] == "infra"
    assert by_ip["10.0.0.5"]["state"] == "used"
    assert by_ip["10.0.0.6"]["state"] == "conflict"
    assert by_ip["10.0.0.40"]["state"] == "template" and by_ip["10.0.0.40"]["templates"][0]["name"] == "win-tpl"
    # A VM converted to a template keeps its IP held, by the template.
    assert by_ip["10.0.0.41"]["state"] == "template" and by_ip["10.0.0.41"]["templates"][0]["name"] == "golden"
    assert [by_ip[f"10.0.0.{n}"]["state"] for n in (100, 101, 102)] == ["reserved"] * 3
    assert by_ip["10.0.0.50"]["state"] == "device" and by_ip["10.0.0.50"]["device"]["mac"] == "aa:aa:aa:aa:aa:50"
    # A VM without VMware Tools, found by its MAC in the scan.
    assert by_ip["10.0.0.30"]["state"] == "used" and by_ip["10.0.0.30"]["vms"][0]["by_mac"] is True
    # A powered-off VM's address that something answers on is flagged.
    assert by_ip["10.0.0.9"]["state"] == "stale" and "another device" in by_ip["10.0.0.9"]["warnings"][0]
    taken = {"10.0.0.1", "10.0.0.254", "10.0.0.5", "10.0.0.6", "10.0.0.9", "10.0.0.30", "10.0.0.40", "10.0.0.41",
             "10.0.0.50", "10.0.0.100", "10.0.0.101", "10.0.0.102"}
    assert net["taken"] == len(taken) and net["free"] == 254 - len(taken)
    assert by_ip["10.0.0.2"]["state"] == "free" and "24 hours" in by_ip["10.0.0.2"]["notes"][0]
    assert net["probably_free"] == 1
    assert net["next_free"][:3] == ["10.0.0.3", "10.0.0.4", "10.0.0.7"]  # never-claimed addresses first
    assert not taken & set(net["next_free"])
    with SessionLocal() as db:
        assert any("converted to a template" in h.message for h in db.query(VMHistory))


def test_powered_off_vms_release_their_ip_after_the_hold_period(client):
    from app.models import VM
    from app.runtime import save_runtime
    with SessionLocal() as db:
        off = db.query(VM).filter_by(name="off").one()
        for h in db.query(VMHistory).filter_by(vm_id=off.id, kind="powered_off"):
            h.ts = utcnow() - timedelta(days=45)
        save_runtime(db, {"ip_hold_off_days": 30})
        st = get_state(db, "ip_scan")
        del st["devices"]["10.0.0.9"]  # nothing answers there any more
        set_state(db, "ip_scan", st)
        db.commit()
    (net,) = client.get("/api/network/subnets").json()["subnets"]
    row = {r["ip"]: r for r in net["ips"]}["10.0.0.9"]
    assert row["state"] == "free" and "powered off for 45 days" in row["notes"][0] and row["released_vms"][0]["name"] == "off"
    with SessionLocal() as db:
        save_runtime(db, {"ip_hold_off_days": 0})  # default: kept as long as the VM exists
        db.commit()
    (net,) = client.get("/api/network/subnets").json()["subnets"]
    assert {r["ip"]: r for r in net["ips"]}["10.0.0.9"]["state"] == "stale"


def test_only_confirmed_neighbours_count(monkeypatch):
    """Stale ARP entries (a device that left) must not make an address look used."""
    import json
    import subprocess

    rows = [{"dst": "10.9.0.2", "lladdr": "aa:00:00:00:00:02", "state": ["REACHABLE"]},
            {"dst": "10.9.0.3", "lladdr": "aa:00:00:00:00:03", "state": ["STALE"]},
            {"dst": "10.9.0.4", "lladdr": "aa:00:00:00:00:04", "state": ["DELAY"]},
            {"dst": "10.9.0.5", "state": ["FAILED"]}]
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=json.dumps(rows)))
    assert netscan.read_neighbours() == {"10.9.0.2": "aa:00:00:00:00:02"}

    async def never(ip, timeout):
        return False
    monkeypatch.setattr(netscan, "_ping", never)
    monkeypatch.setattr(netscan, "_tcp", never)
    import asyncio
    found = asyncio.run(netscan.sweep(["10.9.0.2", "10.9.0.3", "10.9.0.4", "10.9.0.5"], settle=0))
    assert set(found) == {"10.9.0.2"} and found["10.9.0.2"]["via"] == "arp"


def test_mac_does_not_move_a_vm_that_vmware_tools_places(client):
    """A VM whose IP VMware Tools reports is not also shown on another address because its MAC answered there."""
    from app.models import VM
    with SessionLocal() as db:
        web = db.query(VM).filter_by(name="web").one()  # Tools reports 10.0.0.5
        web.mac_addresses = ["00:50:56:11:22:33"]
        st = get_state(db, "ip_scan")
        st["devices"]["10.0.0.60"] = {"mac": "00:50:56:11:22:33", "last_seen": iso(utcnow()), "v": 2}
        set_state(db, "ip_scan", st)
        db.commit()
    (net,) = client.get("/api/network/subnets").json()["subnets"]
    by_ip = {r["ip"]: r for r in net["ips"]}
    assert by_ip["10.0.0.60"]["vms"] == [] and by_ip["10.0.0.60"]["state"] == "device"
    assert "MAC address of web" in by_ip["10.0.0.60"]["warnings"][0] and "10.0.0.5" in by_ip["10.0.0.60"]["warnings"][0]
    assert [v["name"] for v in by_ip["10.0.0.5"]["vms"]] == ["web"]
    assert by_ip["10.0.0.30"]["vms"][0]["by_mac"] is True  # no-tools VM: the MAC is the only clue, still used


def test_devices_from_the_old_scan_method_are_dropped(monkeypatch):
    async def fake_sweep(addresses, timeout=1.0):
        return {"10.9.0.2": {"via": "ping"}}
    monkeypatch.setattr(netscan, "sweep", fake_sweep)
    with SessionLocal() as db:
        set_state(db, "ip_scan", {"devices": {"10.9.0.3": {"mac": "aa", "last_seen": iso(utcnow()), "via": "arp"}}})
        db.commit()
        state = netscan.run_scan(db, [ipaddress.ip_network("10.9.0.0/29")])
        assert set(state["devices"]) == {"10.9.0.2"} and state["devices"]["10.9.0.2"]["v"] == 2


def test_reservation_rules(client):
    assert client.post("/api/network/reservations", headers=H, json={"start_ip": "10.0.0.9", "end_ip": "10.0.0.2", "label": "x"}).status_code == 400
    assert client.post("/api/network/reservations", headers=H, json={"start_ip": "nope", "label": "x"}).status_code == 400
    assert client.post("/api/network/reservations", headers=H, json={"start_ip": "10.0.0.0", "end_ip": "10.0.255.255", "label": "x"}).status_code == 400
    rid = client.post("/api/network/reservations", headers=H, json={"start_ip": "10.0.0.77", "label": "Printer"}).json()["id"]
    assert client.delete(f"/api/network/reservations/{rid}", headers=H).status_code == 204


def test_scan_merges_and_forgets(monkeypatch):
    calls = iter([{"10.9.0.5": {"via": "ping", "mac": "aa:bb:cc:dd:ee:ff"}, "10.9.0.6": {"via": "arp", "mac": "11:22:33:44:55:66"}},
                  {"10.9.0.6": {"via": "ping"}}])

    async def fake_sweep(addresses, timeout=1.0):
        return next(calls)
    monkeypatch.setattr(netscan, "sweep", fake_sweep)
    net = [ipaddress.ip_network("10.9.0.0/29")]
    with SessionLocal() as db:
        first = netscan.run_scan(db, net)
        assert first["scanned"] == 6 and set(first["devices"]) == {"10.9.0.5", "10.9.0.6"}
        second = netscan.run_scan(db, net)
        # 10.9.0.5 did not answer this time but is still remembered (with when it was last seen);
        # 10.9.0.6 keeps the MAC learned earlier.
        assert set(second["devices"]) == {"10.9.0.5", "10.9.0.6"} and second["devices"]["10.9.0.6"]["mac"] == "11:22:33:44:55:66"
        assert get_state(db, "ip_scan")["answered"] == 1


def test_read_arp(tmp_path):
    f = tmp_path / "arp"
    f.write_text("IP address       HW type     Flags       HW address            Mask     Device\n"
                 "192.168.14.1     0x1         0x2         AA:BB:CC:00:11:22     *        ens160\n"
                 "192.168.14.77    0x1         0x0         00:00:00:00:00:00     *        ens160\n")
    assert netscan.read_arp(str(f)) == {"192.168.14.1": "aa:bb:cc:00:11:22"}


def test_gateways_from_guest_routes():
    from types import SimpleNamespace as NS

    from app.vcenter import _guest_dns, _guest_gateways
    route = lambda net, plen, gw: NS(network=net, prefixLength=plen, gateway=NS(ipAddress=gw))  # noqa: E731
    stack = NS(ipRouteConfig=NS(ipRoute=[route("0.0.0.0", 0, "192.168.14.1"), route("192.168.14.0", 24, None),
                                         route("10.0.0.0", 8, "192.168.14.9"), route("::", 0, "fe80::1")]),
               dnsConfig=NS(ipAddress=["192.168.14.10", "127.0.0.53"]))
    raw = {"guest.ipStack": [stack]}
    assert _guest_gateways(raw) == ["192.168.14.1"]  # only the default route; link-local skipped
    assert _guest_dns(raw) == ["192.168.14.10"]  # the local resolver stub is not a network device
    assert _guest_gateways({}) == [] and _guest_dns({"guest.ipStack": None}) == []


def test_two_networks_with_gateways(client):
    body = {"items": [
        {"cidr": "192.168.14.0/24", "name": "Main", "gateway": "192.168.14.1", "vlan": "14"},
        {"cidr": "192.168.15.0/24", "name": "Second", "gateway": "192.168.15.1", "dns": ["192.168.15.2"]},
    ]}
    r = client.put("/api/network/networks", headers=H, json=body)
    assert r.status_code == 200, r.text
    nets = {s["cidr"]: s for s in client.get("/api/network/subnets").json()["subnets"]}
    assert set(nets) == {"192.168.14.0/24", "192.168.15.0/24"}
    second = nets["192.168.15.0/24"]
    assert second["name"] == "Second" and second["gateway"] == "192.168.15.1"
    gw = {e["ip"]: e for e in second["ips"]}
    assert gw["192.168.15.1"]["state"] == "infra" and "Gateway of Second" in gw["192.168.15.1"]["infra"]
    assert gw["192.168.15.2"]["state"] == "infra"
    assert "192.168.15.1" not in second["next_free"]
    assert client.get("/api/system/status").json()["subnets"] == ["192.168.14.0/24", "192.168.15.0/24"]

    bad = [
        ({"cidr": "192.168.15.0/24", "gateway": "192.168.14.1"}, "not a usable address"),
        ({"cidr": "192.168.14.128/25"}, "overlaps"),
        ({"cidr": "10.0.0.0/8"}, "too large"),
        ({"cidr": "nonsense"}, "not a network"),
    ]
    for item, msg in bad:
        r = client.put("/api/network/networks", headers=H, json={"items": [body["items"][0], item]})
        assert r.status_code == 400 and msg in r.json()["detail"], (item, r.text)
