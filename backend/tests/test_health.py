from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from app.api.series import downsample
from app.config import get_settings
from app.db import SessionLocal, engine, init_db, utcnow
from app.health import evaluate_health
from app.main import app, bootstrap_admin
from app.models import VM, Agent, VMHistory
from app.sync import run_sync

from .test_api import H, ready_admin
from .test_sync import FakeClient, make_vm


@pytest.fixture
def setup():
    bootstrap_admin()
    fake = FakeClient()
    fake.vms = [make_vm("a", "web01", ip="10.0.0.5"), make_vm("b", "db01", ip="10.0.0.6"),
                make_vm("c", "app01", power="poweredOff")]
    with SessionLocal() as db:
        run_sync(db, fake, get_settings())
        evaluate_health(db)
    with TestClient(app) as c:
        ready_admin(c)
        yield c, fake


def vm(name):
    with SessionLocal() as db:
        return db.query(VM).filter_by(name=name).one()


def resync(fake):
    with SessionLocal() as db:
        run_sync(db, fake, get_settings())
        evaluate_health(db)


def kinds(name):
    with SessionLocal() as db:
        v = db.query(VM).filter_by(name=name).one()
        return [h.kind for h in db.query(VMHistory).filter_by(vm_id=v.id).order_by(VMHistory.id)]


def test_no_ip_warning_then_critical_then_resolved(setup):
    c, fake = setup
    assert vm("web01").health == "ok" and vm("app01").health == "ok"  # powered-off normal VM is fine

    fake.vms[0] = make_vm("a", "web01", ip=None)  # Tools running, IP gone
    resync(fake)
    v = vm("web01")
    assert v.health == "warning" and v.problems[0]["code"] == "no_ip"

    r = c.patch(f"/api/vms/{v.id}", headers=H, json={"critical": True})
    assert r.json()["critical"] is True and r.json()["health"] == "critical"
    assert c.get("/api/vms", params={"health": "critical"}).json()["total"] == 1
    assert c.get("/api/vms", params={"critical": "true"}).json()["items"][0]["name"] == "web01"
    dash = c.get("/api/dashboard").json()
    assert dash["totals"]["health_critical"] == 1 and dash["totals"]["no_ip"] == 1
    assert dash["attention"][0]["problems"][0]["severity"] == "critical"

    fake.vms[0] = make_vm("a", "web01", ip="10.0.0.9")
    resync(fake)
    assert vm("web01").health == "ok"
    assert kinds("web01")[-4:] == ["problem", "critical_changed", "ip_changed", "resolved"]


def test_critical_powered_off_and_deleted(setup):
    c, fake = setup
    c.patch(f"/api/vms/{vm('app01').id}", headers=H, json={"critical": True})
    v = vm("app01")
    assert v.health == "critical" and v.problems[0]["message"] == "Critical VM is powered off"

    c.patch(f"/api/vms/{vm('db01').id}", headers=H, json={"critical": True})
    fake.vms = [fake.vms[0], fake.vms[2]]  # db01 deleted from vCenter
    resync(fake)
    assert vm("db01").problems[0]["code"] == "deleted"
    assert any(a["name"] == "db01" for a in c.get("/api/dashboard").json()["attention"])


def test_agent_offline_and_agent_reported_no_ip(setup):
    c, fake = setup
    fake.vms[0] = make_vm("a", "web01", ip="10.0.0.5")
    fake.vms[0]["tools_status"] = "guestToolsNotRunning"
    resync(fake)
    with SessionLocal() as db:
        v = db.query(VM).filter_by(name="web01").one()
        db.add(Agent(agent_uuid="x", secret_hash="h", vm_id=v.id, status="active", ips=[], macs=[],
                     metrics={}, top_processes={}, inventory={}, last_seen_at=utcnow()))
        db.commit()
        evaluate_health(db)
    assert [p["code"] for p in vm("web01").problems] == ["no_ip"]  # agent online, reports no IP

    with SessionLocal() as db:
        a = db.query(Agent).one()
        a.ips, a.last_seen_at = ["10.0.0.5"], utcnow() - timedelta(minutes=10)
        db.commit()
        evaluate_health(db)
    assert [p["code"] for p in vm("web01").problems] == ["agent_offline"]


def test_unmonitored_critical_vm(setup):
    c, fake = setup
    fake.vms[1]["tools_status"] = "guestToolsNotRunning"
    resync(fake)
    c.patch(f"/api/vms/{vm('db01').id}", headers=H, json={"critical": True})
    assert [p["code"] for p in vm("db01").problems] == ["not_monitored"]


def test_runtime_settings(setup):
    c, _ = setup
    s = c.get("/api/system/settings").json()
    assert s["values"]["agent_report_interval_seconds"] == 20 and s["values"]["agent_inventory_interval_seconds"] == 3600
    assert c.put("/api/system/settings", headers=H, json={"agent_report_interval_seconds": 7}).status_code == 400
    r = c.put("/api/system/settings", headers=H, json={"agent_report_interval_seconds": 10, "sync_interval_seconds": 20})
    assert r.json()["values"]["agent_report_interval_seconds"] == 10 and r.json()["agent_offline_after_seconds"] == 40

    token = c.post("/api/agent-tokens", headers=H, json={"name": "t"}).json()["token"]
    secret = c.post("/api/agent/enroll", json={"token": token, "facts": {"hostname": "h"}}).json()["secret"]
    rep = c.post("/api/agent/report", headers={"Authorization": f"Bearer {secret}"},
                 json={"metrics": {"cpu_pct": 1}, "ips": ["10.0.0.5"]}).json()
    assert rep["report_interval"] == 10 and rep["inventory_interval"] == 3600
    with SessionLocal() as db:
        assert db.query(Agent).one().ips == ["10.0.0.5"]


def test_settings_require_admin(setup):
    c, _ = setup
    c.post("/api/users", headers=H, json={"username": "op1", "password": "OperatorPass1", "role": "operator"})
    with TestClient(app) as o:
        o.post("/api/auth/login", headers=H, json={"username": "op1", "password": "OperatorPass1"})
        o.post("/api/auth/change-password", headers=H, json={"current_password": "OperatorPass1", "new_password": "OperatorPass2"})
        assert o.get("/api/system/settings").status_code == 200
        assert o.put("/api/system/settings", headers=H, json={"sync_interval_seconds": 60}).status_code == 403
        assert o.patch(f"/api/vms/{vm('web01').id}", headers=H, json={"critical": True}).status_code == 200


def test_downsample():
    start = utcnow() - timedelta(hours=24)
    pts = [{"_ts": start + timedelta(seconds=10 * i), "cpu_pct": float(i % 2) * 100} for i in range(8640)]
    out = downsample(pts, start, start + timedelta(hours=24))
    assert len(out) <= 720 and out[0]["cpu_pct"] == 50.0 and "_ts" not in out[0]
    small = downsample(pts[:5], start, start + timedelta(minutes=1))
    assert len(small) == 5 and small[0]["ts"].endswith("Z")


def test_schema_upgrade_adds_missing_columns():
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE vms DROP COLUMN critical"))
    assert "critical" not in {c["name"] for c in inspect(engine).get_columns("vms")}
    init_db()
    assert "critical" in {c["name"] for c in inspect(engine).get_columns("vms")}


def test_tools_state_and_wake(setup, monkeypatch):
    client, _ = setup
    from app.health import tools_state
    from app.vcenter import VCenterClient

    def make(**kw):
        base = dict(power_state="poweredOn", tools_status="guestToolsNotRunning", tools_version_status="guestToolsCurrent",
                    os_family="windows", last_known_ips=["10.0.0.7"])
        return VM(**{**base, **kw})
    assert tools_state(make()) == "asleep"  # installed, stopped, Windows, had an IP: idle sleep
    assert tools_state(make(tools_status="guestToolsRunning")) == "running"
    assert tools_state(make(tools_version_status="guestToolsNotInstalled")) == "not_installed"
    assert tools_state(make(os_family="linux")) == "not_running"
    assert tools_state(make(power_state="poweredOff")) == "off"

    pressed = []
    monkeypatch.setattr(VCenterClient, "wake", lambda self, uuid: pressed.append(uuid))
    monkeypatch.setattr(VCenterClient, "disconnect", lambda self: None)
    with SessionLocal() as db:
        target = db.query(VM).filter(VM.power_state == "poweredOn").first()
        target_id, target_uuid = target.id, target.uuid
    r = client.post(f"/api/vms/{target_id}/wake", headers=H)
    assert r.status_code == 200 and pressed == [target_uuid]
    assert client.get(f"/api/vms/{target_id}/history").json()[0]["kind"] == "wake"


def test_install_tools(setup, monkeypatch):
    client, _ = setup
    from app.models import Task, TaskRun
    from app.vcenter import VCenterClient
    calls = []
    monkeypatch.setattr(VCenterClient, "mount_tools_installer", lambda self, uuid: calls.append(("mount", uuid)) or True)
    monkeypatch.setattr(VCenterClient, "upgrade_tools", lambda self, uuid: calls.append(("upgrade", uuid)))
    monkeypatch.setattr(VCenterClient, "disconnect", lambda self: None)
    with SessionLocal() as db:
        web, dbv, app_ = (db.query(VM).filter_by(name=n).one() for n in ("web01", "db01", "app01"))
        web.os_family, web.tools_status, web.tools_version_status = "windows", "guestToolsNotRunning", "guestToolsNotInstalled"
        dbv.os_family, dbv.tools_status, dbv.tools_version_status = "linux", "guestToolsRunning", "guestToolsNeedUpgrade"
        db.add(Agent(agent_uuid="w", secret_hash="h", vm_id=web.id, status="active", os_family="windows", ips=[], macs=[],
                     metrics={}, top_processes={}, inventory={}, last_seen_at=utcnow()))
        db.commit()
        ids = {v.name: (v.id, v.uuid) for v in (web, dbv, app_)}
    r = client.post("/api/vms/tools/install", headers=H, json={"vm_ids": [i for i, _ in ids.values()]})
    assert r.status_code == 200, r.text
    out = {x["name"]: x for x in r.json()["results"]}
    assert out["web01"]["outcome"] == "started" and "mounted" in out["web01"]["message"]  # Windows + agent: mount, then script
    assert out["db01"]["outcome"] == "started" and "upgrading" in out["db01"]["message"]  # vCenter Tools upgrade
    assert out["app01"]["outcome"] == "skipped"  # powered off
    assert sorted(calls) == sorted([("upgrade", ids["db01"][1]), ("mount", ids["web01"][1])])
    with SessionLocal() as db:
        task = db.get(Task, r.json()["task_id"])
        runs = db.query(TaskRun).filter_by(task_id=task.id).all()
        assert [x.vm_name for x in runs] == ["web01"] and runs[0].status == "pending"
        assert "setup64.exe" in task.windows_script

    # Without an agent: Windows gets the installer mounted and manual instructions; Linux gets the package command.
    with SessionLocal() as db:
        db.query(TaskRun).delete(); db.query(Agent).delete()
        dbv = db.query(VM).filter_by(name="db01").one()
        dbv.tools_status, dbv.tools_version_status = "guestToolsNotRunning", "guestToolsNotInstalled"
        db.commit()
    r = client.post("/api/vms/tools/install", headers=H, json={"vm_ids": [ids["web01"][0], ids["db01"][0]]}).json()
    out = {x["name"]: x for x in r["results"]}
    assert r["task_id"] is None
    assert out["web01"]["outcome"] == "manual" and "setup64.exe" in out["web01"]["message"]
    assert out["db01"]["outcome"] == "manual" and "open-vm-tools" in out["db01"]["message"]


def test_vm_queries_off_since_and_creator(setup):
    client, fake = setup
    with SessionLocal() as db:
        app01 = db.query(VM).filter_by(name="app01").one()  # powered off
        app01.first_seen_at = utcnow() - timedelta(days=40)
        db.add(VMHistory(vm_id=app01.id, ts=utcnow() - timedelta(days=12), kind="powered_off", message="off"))
        web = db.query(VM).filter_by(name="web01").one()
        web.created_by = "VSPHERE.LOCAL\\alice"
        db.commit()
    names = lambda **p: [v["name"] for v in client.get("/api/vms", params=p).json()["items"]]  # noqa: E731
    assert names(off_days=10) == ["app01"] and names(off_days=15) == []
    assert names(created_by="alice") == ["web01"]
    item = client.get("/api/vms", params={"off_days": 10}).json()["items"][0]
    assert item["off_since"] and item["created_by"] is None
    assert "created_by" in client.get("/api/vms/export.csv", params={"created_by": "alice"}).text.splitlines()[0]
