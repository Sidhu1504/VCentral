"""Deep dive figures and right-sizing recommendations (from vCenter hourly metrics)."""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import SessionLocal, utcnow
from app.main import app, bootstrap_admin
from app.models import VM, Agent, VMMetricHourly
from app.sync import run_sync

from .test_api import H, ready_admin
from .test_sync import FakeClient, make_vm


@pytest.fixture
def client():
    bootstrap_admin()
    fake = FakeClient()
    vms = [make_vm("a", "busy01"), make_vm("b", "big01"), make_vm("c", "idle01"), make_vm("d", "ok01"), make_vm("e", "off01", power="poweredOff"),
           make_vm("f", "win01")]
    vms[5].update(os_family="windows", guest_os="Microsoft Windows Server 2022", guest_id="windows2019srv_64Guest")
    fake.vms = vms
    with SessionLocal() as db:
        run_sync(db, fake, get_settings())
        sizes = {"busy01": (2, 4096), "big01": (8, 32768), "idle01": (4, 8192), "ok01": (4, 8192)}
        load = {"busy01": (88, 50), "big01": (8, 10), "idle01": (1, 12), "ok01": (45, 55)}
        now = utcnow()
        for name, (cpu, mem) in sizes.items():
            vm = db.query(VM).filter_by(name=name).one()
            vm.num_cpu, vm.memory_mb = cpu, mem
            c, m = load[name]
            for h in range(24 * 10):
                db.add(VMMetricHourly(vm_id=vm.id, ts=now - timedelta(hours=h + 1), cpu_pct_avg=c, cpu_pct_max=c + 5,
                                      mem_pct_avg=m, mem_pct_max=m + 5, samples=180))
        ok = db.query(VM).filter_by(name="ok01").one()
        db.add(Agent(agent_uuid="x", secret_hash="h", vm_id=ok.id, status="active", os_family="linux", ips=[], macs=[],
                     metrics={}, top_processes={}, inventory={"os_release": {"pretty_name": "Ubuntu 24.04.1 LTS"}},
                     agent_version="0.8.0", last_seen_at=now - timedelta(hours=2)))
        db.commit()
    with TestClient(app) as c:
        ready_admin(c)
        yield c


def test_rightsizing(client):
    r = client.get("/api/insights/rightsizing", params={"days": 30}).json()
    by = {i["name"]: i for i in r["items"]}
    assert by["busy01"]["status"] == "over" and by["busy01"]["rec_vcpu"] == 3  # 2 vCPU at 88% -> ceil(2*88/60)
    assert by["big01"]["status"] == "under" and by["big01"]["rec_vcpu"] < 8 and by["big01"]["rec_ram_gb"] < 32
    assert by["idle01"]["status"] == "idle"
    assert by["ok01"]["status"] == "ok"
    assert "off01" not in by and r["not_enough_data"] == 1  # win01 has no metrics yet
    assert r["reclaimable"]["vcpu"] > 0 and r["needed"]["vcpu"] == 1
    one = client.get(f"/api/vms/{by['busy01']['vm_id']}/rightsizing").json()
    assert one["item"]["status"] == "over"
    rep = client.get("/api/reports/rightsizing", params={"days": 30}).json()
    assert {row["name"] for row in rep["rows"]} == {"busy01", "big01", "idle01"}


def test_fleet(client):
    f = client.get("/api/insights/fleet").json()
    assert f["total"] == 6 and f["power"]["off"] == 1 and f["family"]["windows"] == 1
    assert any(d["os"] == "Ubuntu 24.04.1 LTS" for d in f["distros"])
    assert f["agents"]["installed"] == 1 and f["agents"]["stopped"] == 1  # VM on, agent silent
    assert f["agents"]["missing_on"] == 4 and f["agents"]["missing_off"] == 1
