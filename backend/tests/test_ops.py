"""Phase 2: patching with approval, maintenance windows, appliances, software library deploy and file download."""
import hashlib
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.agents import sha256_hex
from app.config import get_settings
from app.db import SessionLocal, utcnow
from app.main import app, bootstrap_admin
from app.models import VM, Agent, Task
from app.runtime import save_runtime
from app.sync import run_sync

from .test_api import H, ready_admin
from .test_sync import FakeClient, make_vm
from .test_tasks import verify

SECRETS = {"ubu": "vca_ubu", "win": "vca_win", "pf": "vca_pf", "old": "vca_old"}
VERSIONS = {"ubu": "0.8.0", "win": "0.8.0", "pf": "0.8.0", "old": "0.7.0"}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "software_dir", str(tmp_path / "software"))
    bootstrap_admin()
    fake = FakeClient()
    vms = [make_vm("a", "ubu"), make_vm("b", "win"), make_vm("c", "pf"), make_vm("d", "old")]
    vms[1].update(os_family="windows", guest_os="Microsoft Windows Server 2022", guest_id="windows2019srv_64Guest")
    vms[2].update(os_family="bsd", guest_os="FreeBSD 14 (64-bit)", guest_id="freebsd14_64Guest")
    fake.vms = vms
    inv = {
        "ubu": {"appliances": [{"product": "wazuh", "version": "4.9.0"}],
                "updates": {"manager": "apt", "items": [{"name": "openssl", "security": True}, {"name": "vim", "security": False}]}},
        "win": {"updates": {"manager": "windows-update", "items": [{"title": "KB1", "kb": "KB1", "security": True}]}},
        "pf": {"appliances": [{"product": "pfsense", "version": "2.7.2"}], "updates": {"manager": "pkg", "items": []}},
        "old": {},
    }
    with SessionLocal() as db:
        run_sync(db, fake, get_settings())
        for name in SECRETS:
            vm = db.query(VM).filter_by(name=name).one()
            family = {"win": "windows", "pf": "bsd"}.get(name, "linux")
            db.add(Agent(agent_uuid=f"uuid-{name}", secret_hash=sha256_hex(SECRETS[name]), vm_id=vm.id, status="active",
                         hostname=name, os_family=family, agent_version=VERSIONS[name], ips=["10.0.0.5"], macs=[],
                         metrics={}, top_processes={}, inventory=inv[name], last_seen_at=utcnow()))
        save_runtime(db, {"approval_required": True, "approval_self_allowed": False})
        db.commit()
    with TestClient(app) as c:
        ready_admin(c)
        c.post("/api/users", headers=H, json={"username": "admin2", "password": "SecondAdmin123", "role": "admin"})
        with TestClient(app) as c2:
            c2.post("/api/auth/login", headers=H, json={"username": "admin2", "password": "SecondAdmin123"})
            c2.post("/api/auth/change-password", headers=H, json={"current_password": "SecondAdmin123",
                                                                  "new_password": "SecondAdmin456"})
            yield c, c2


def report(c, name):
    return c.post("/api/agent/report", headers={"Authorization": f"Bearer {SECRETS[name]}"},
                  json={"metrics": {"cpu_pct": 1}, "agent_version": VERSIONS[name]}).json()


def ids(*names):
    with SessionLocal() as db:
        return [db.query(VM).filter_by(name=n).one().id for n in names]


def test_patch_with_approval_and_appliances(setup):
    c, c2 = setup
    body = {"targets": {"vm_ids": ids("ubu", "win", "pf")}, "mode": "security", "reboot": "if-needed", "exclude": ["nginx*"]}
    prev = {p["name"]: p for p in c.post("/api/patch/preview", headers=H, json=body).json()["items"]}
    assert prev["pf"]["will_run"] is False and "pfSense" in prev["pf"]["reason"]
    assert prev["ubu"]["will_run"] and "wazuh-manager" in prev["ubu"]["exclude"] and "nginx*" in prev["ubu"]["exclude"]
    assert prev["ubu"]["pending_security"] == 1 and prev["win"]["pending"] == 1

    task = c.post("/api/patch", headers=H, json=body).json()
    assert task["state"] == "awaiting_approval" and task["approval"] == "pending"
    assert report(c, "ubu")["tasks"] == []  # held until approved
    assert c.post(f"/api/tasks/{task['id']}/approve", headers=H, json={}).status_code == 403  # not your own
    assert c2.post(f"/api/tasks/{task['id']}/approve", headers=H, json={"note": "ok for tonight"}).json()["approval"] == "approved"

    (p,) = verify(report(c, "ubu"))
    assert p["shell"] == "bash" and "MODE='security'" in p["script"]
    assert "wazuh-manager" in p["script"] and "nginx*" in p["script"]  # this VM's own exclusions
    (w,) = verify(report(c, "win"))
    assert w["shell"] == "powershell" and "Microsoft.Update.Session" in w["script"]
    runs = {r["vm_name"]: r for r in c.get(f"/api/tasks/{task['id']}").json()["runs"]}
    assert runs["pf"]["status"] == "skipped" and "pfSense" in runs["pf"]["error"]

    # Finishing a patch run asks the agent for a fresh inventory (so fixed vulnerabilities close quickly).
    c.post(f"/api/agent/tasks/{p['run_id']}/result", headers={"Authorization": f"Bearer {SECRETS['ubu']}"},
           json={"exit_code": 0, "output": "done"})
    with SessionLocal() as db:
        assert db.query(Agent).filter_by(agent_uuid="uuid-ubu").one().inventory_requested is True

    # Admin override: allow patching the pfSense VM.
    (pf_id,) = ids("pf")
    pol = c.put(f"/api/vms/{pf_id}/patch-policy", headers=H, json={"policy": "allow", "exclude": ["bad pattern!"]})
    assert pol.status_code == 400
    assert c.put(f"/api/vms/{pf_id}/patch-policy", headers=H, json={"policy": "allow", "exclude": []}).json()["allowed"]


def test_rejection_and_maintenance_window(setup):
    c, c2 = setup
    t1 = c.post("/api/patch", headers=H, json={"targets": {"vm_ids": ids("ubu")}}).json()
    c2.post(f"/api/tasks/{t1['id']}/reject", headers=H, json={"note": "not this week"})
    run = c.get(f"/api/tasks/{t1['id']}").json()["runs"][0]
    assert run["status"] == "cancelled" and "not this week" in run["error"]

    later = (utcnow() + timedelta(hours=2)).isoformat() + "Z"
    t2 = c.post("/api/patch", headers=H, json={"targets": {"vm_ids": ids("ubu")}, "not_before": later}).json()
    c2.post(f"/api/tasks/{t2['id']}/approve", headers=H, json={})
    assert report(c, "ubu")["tasks"] == [] and c.get(f"/api/tasks/{t2['id']}").json()["state"] == "scheduled"
    with SessionLocal() as db:
        db.get(Task, t2["id"]).not_before = utcnow() - timedelta(minutes=1)
        db.commit()
    assert len(verify(report(c, "ubu"))) == 1


def test_software_upload_deploy_and_download(setup):
    c, c2 = setup
    data = b"MSI-CONTENT" * 1000
    up = c.post("/api/software/upload", params={"filename": "../../Agent Setup 1.2.msi"}, headers=H, content=data)
    assert up.status_code == 201, up.text
    pkg = up.json()
    assert pkg["filename"] == "Agent_Setup_1.2.msi" and pkg["kind"] == "msi" and pkg["platform"] == "windows"
    assert pkg["sha256"] == hashlib.sha256(data).hexdigest() and pkg["size"] == len(data)
    script = c.get(f"/api/software/{pkg['id']}/script").json()["windows_script"]
    assert "msiexec.exe" in script and "/qn" in script

    task = c.post(f"/api/software/{pkg['id']}/deploy", headers=H, json={"targets": {"vm_ids": ids("win", "ubu", "old")}}).json()
    runs = {r["vm_name"]: r for r in c.get(f"/api/tasks/{task['id']}").json()["runs"]}
    assert runs["ubu"]["status"] == "skipped" and "for Windows" in runs["ubu"]["error"]
    assert runs["old"]["status"] == "skipped"
    c2.post(f"/api/tasks/{task['id']}/approve", headers=H, json={})
    (p,) = verify(report(c, "win"))
    f = p["files"][0]
    assert f["name"] == "Agent_Setup_1.2.msi" and f["sha256"] == pkg["sha256"] and f["size"] == len(data)

    auth = {"Authorization": f"Bearer {SECRETS['win']}"}
    got = c.get(f["path"], headers=auth)
    assert got.status_code == 200 and got.content == data
    other = c.get(f["path"], headers={"Authorization": f"Bearer {SECRETS['ubu']}"})
    assert other.status_code == 404  # not this agent's run
    assert c.delete(f"/api/software/{pkg['id']}", headers=H).status_code == 409  # still running
    c.post(f"/api/agent/tasks/{p['run_id']}/result", headers=auth, json={"exit_code": 0, "output": "Installed"})
    assert c.get(f["path"], headers=auth).status_code == 404  # only while the run is in progress

    rerun = c.post(f"/api/tasks/{task['id']}/rerun", headers=H, json={"only_failed": False}).json()
    with SessionLocal() as db:
        t = db.get(Task, rerun["id"])
        assert t.files and t.purpose == "software" and t.approval == "pending"
    assert c.delete(f"/api/software/{pkg['id']}", headers=H).status_code == 409  # re-run waiting for approval


def test_single_package_patch(setup):
    c, c2 = setup
    body = {"targets": {"vm_ids": ids("ubu", "win")}, "mode": "packages", "packages": ["openssl", "KB5034441"], "reboot": "never"}
    assert c.post("/api/patch", headers=H, json={**body, "packages": []}).status_code == 400
    assert c.post("/api/patch", headers=H, json={**body, "packages": ["bad name;rm"]}).status_code == 400
    task = c.post("/api/patch", headers=H, json=body).json()
    assert task["name"].startswith("Install updates for openssl")
    c2.post(f"/api/tasks/{task['id']}/approve", headers=H, json={})
    (p,) = verify(report(c, "ubu"))
    assert "MODE='packages'" in p["script"] and "PKGS='openssl KB5034441'" in p["script"]
    (w,) = verify(report(c, "win"))
    assert "$Packages = @('openssl', 'KB5034441')" in w["script"]


def test_remote_targets_ignore_addresses_a_vm_claims(setup):
    from app.api.remote_api import vm_addresses
    from app.networks import save as save_networks
    with SessionLocal() as db:
        save_networks(db, [{"cidr": "10.0.0.0/24", "gateway": "10.0.0.1"}])
        vm = db.query(VM).filter_by(name="ubu").one()
        vm.ip_addresses = ["10.0.0.5", "127.0.0.1", "10.0.0.1", "192.0.2.9", "169.254.1.1"]
        db.commit()
        assert vm_addresses(db, vm) == ["10.0.0.5"]  # loopback, gateway, link-local and outside networks refused


STUBS = {
    "uname": 'echo 6.8.0-134-generic',
    "apt-get": 'echo "apt-get $*" >> "$LOGF"',
    "apt": 'echo Listing...',
    "apt-mark": 'exit 0',
    "apt-cache": '''case "$1" in
 pkgnames) printf 'linux-image-6.8.0-134-generic\\nlinux-image-6.8.0-149-generic\\nlinux-image-6.8.0-151-lowlatency\\n' ;;
 policy) echo "6.8.0-149.149 500 http://security.ubuntu.com/ubuntu noble-security/main amd64 Packages" ;;
esac''',
    "dpkg-query": '''for a in "$@"; do last=$a; done
inst="linux-image-6.8.0-134-generic linux-modules-extra-6.8.0-134-generic $EXTRA"
case "$*" in
 *'${Package}'*) for p in $inst; do case $p in linux-image-*) echo "$p install ok installed";; esac; done ;;
 *'${Status}'*) case " $inst " in *" $last "*) echo "install ok installed";; esac ;;
esac''',
}


@pytest.mark.parametrize("mode,packages,extra,expect", [
    ("security", None, "", "install -y -q -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold "
                           "linux-image-6.8.0-149-generic linux-modules-extra-6.8.0-149-generic"),
    ("packages", ["linux"], "", "linux-image-6.8.0-149-generic"),  # the Update button on a kernel CVE
    ("security", None, "linux-image-6.8.0-149-generic", "VCENTRAL_REBOOT_REQUIRED=1"),  # installed, not running yet
    ("packages", ["openssl"], "", None),  # other packages never pull in a kernel
])
def test_apt_patch_installs_new_kernels_without_a_meta_package(tmp_path, mode, packages, extra, expect):
    """A new Ubuntu/Debian kernel is a new package name, so 'upgradable' never lists it without linux-image-generic."""
    import subprocess

    from app.patching import scripts
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in STUBS.items():
        (bin_dir / name).write_text("#!/bin/sh\n" + body + "\n")
        (bin_dir / name).chmod(0o755)
    script = scripts(mode, "never", [], packages=packages)[0]
    script = script.replace("PATH=/usr/local/sbin:", f"PATH={bin_dir}:", 1)
    log = tmp_path / "log"
    out = subprocess.run(["sh", "-c", script], capture_output=True, text=True, timeout=30,
                         env={"LOGF": str(log), "EXTRA": extra, "PATH": "/usr/bin:/bin"})
    assert out.returncode == 0, out.stdout + out.stderr
    calls = log.read_text() if log.exists() else ""
    if expect is None:
        assert "linux-image" not in calls and "Kernel:" not in out.stdout
    elif expect.startswith("VCENTRAL"):
        assert expect in out.stdout and "install" not in calls
    else:
        assert expect in calls, out.stdout
