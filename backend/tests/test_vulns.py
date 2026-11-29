"""Vulnerability management: feed import (real OSV records), matching, KEV, Windows Update findings, fixes."""
import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import vulndb
from app.config import get_settings
from app.db import SessionLocal, utcnow
from app.main import app, bootstrap_admin
from app.models import VM, Agent, VulnFinding
from app.sync import run_sync

from .test_api import H, ready_admin
from .test_sync import FakeClient, make_vm

DATA = Path(__file__).parent / "data" / "osv"


def osv_zip(tmp_path, family_prefix):
    path = tmp_path / f"{family_prefix}.zip"
    with zipfile.ZipFile(path, "w") as z:
        for f in DATA.glob(f"{family_prefix}*.json"):
            z.writestr(f.name, f.read_text())
    return str(path)


def agent_for(db, vm_name, uuid, os_family, inventory):
    vm = db.query(VM).filter_by(name=vm_name).one()
    a = Agent(agent_uuid=uuid, secret_hash=f"h-{uuid}", vm_id=vm.id, status="active", os_family=os_family, ips=[], macs=[],
              metrics={}, top_processes={}, inventory=inventory, inventory_at=utcnow(), last_seen_at=utcnow())
    db.add(a)
    return a


UBUNTU_INV = {"os_release": {"id": "ubuntu", "version_id": "22.04"}, "software": [
    {"name": "openssh-server", "version": "1:8.9p1-3ubuntu0.7", "source": "openssh", "source_version": "1:8.9p1-3ubuntu0.7"},
    {"name": "bash", "version": "5.1-6ubuntu1"}]}
ALMA_INV = {"os_release": {"id": "almalinux", "version_id": "9.4"},
            "software": [{"name": "openssh", "version": "8.7p1-38.el9", "source": "openssh"}],
            "updates": {"manager": "dnf", "items": [{"name": "openssh", "current_version": "8.7p1-38.el9",
                                                     "available_version": "8.7p1-38.el9_4.1", "security": True,
                                                     "severity": "Important", "advisory": "ALSA-2024:4312"}]}}
WIN_INV = {"os_release": {"id": "windows"}, "software": [], "updates": {"manager": "windows-update", "items": [
    {"title": "2024-07 Cumulative Update for Windows Server 2022 (KB5040437)", "kb": "KB5040437", "security": True,
     "severity": "Critical", "cves": ["CVE-2024-38080", "CVE-2024-38112"]},
    {"title": "Defender definition update", "kb": "KB2267602", "security": False}]}}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    bootstrap_admin()
    fake = FakeClient()
    fake.vms = [make_vm("a", "ubu01", ip="10.0.0.5"), make_vm("b", "alma01", ip="10.0.0.6"), make_vm("c", "win01", ip="10.0.0.7")]
    with SessionLocal() as db:
        run_sync(db, fake, get_settings())
        agent_for(db, "ubu01", "u", "linux", UBUNTU_INV)
        agent_for(db, "alma01", "l", "linux", ALMA_INV)
        agent_for(db, "win01", "w", "windows", WIN_INV)
        db.commit()
    zips = {"Ubuntu": osv_zip(tmp_path, "UBUNTU"), "AlmaLinux": osv_zip(tmp_path, "ALSA")}

    def download(url, etag):
        family = url.split("/")[-2].replace("%20", " ")
        if family not in zips:
            raise OSError("404 Not Found")
        copy = tmp_path / f"dl-{family}.zip"
        copy.write_bytes(Path(zips[family]).read_bytes())
        return str(copy), "etag-1"
    monkeypatch.setattr(vulndb, "_download", download)

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    kev = {"vulnerabilities": [{"cveID": "CVE-2024-38112", "dateAdded": "2024-07-09", "dueDate": "2024-07-30"}]}
    monkeypatch.setattr(vulndb, "_request", lambda url, headers=None: Resp(json.dumps(kev).encode()))
    with TestClient(app) as c:
        ready_admin(c)
        yield c


def findings(name):
    with SessionLocal() as db:
        vm = db.query(VM).filter_by(name=name).one()
        return {f.vuln_id: f for f in db.query(VulnFinding).filter_by(vm_id=vm.id)}


def test_feeds_match_and_fix(setup):
    c = setup
    with SessionLocal() as db:
        assert vulndb.feeds_due(db)
        status = vulndb.refresh_feeds(db)
        assert status["families"]["Ubuntu"]["advisories"] == 1 and status["families"]["AlmaLinux"]["advisories"] == 1
        assert status["kev"]["count"] == 1
        assert vulndb.match_due(db) == 3

    ubu = findings("ubu01")
    f = ubu["CVE-2024-6387"]
    assert (f.package, f.installed_version, f.fixed_version, f.severity, f.source) == \
        ("openssh", "1:8.9p1-3ubuntu0.7", "1:8.9p1-3ubuntu0.10", "high", "osv")  # matched on the source package

    alma = findings("alma01")
    a = alma["CVE-2024-6387"]
    assert a.fixed_version == "8.7p1-38.el9_4.1" and a.severity == "high"  # severity from dnf's "Important"
    assert "ALSA-2024:4312" not in alma  # OSV covers Alma, so no duplicate from the package manager

    win = findings("win01")
    assert set(win) == {"KB5040437"} and win["KB5040437"].severity == "critical" and win["KB5040437"].kev

    ov = c.get("/api/vulns/overview").json()
    assert ov["open"] == 3 and ov["by_severity"]["critical"] == 1 and ov["kev"] == 1 and ov["hosts_affected"] == 3
    assert ov["fix_available"] == 3 and ov["top_hosts"][0]["name"] == "win01"
    lst = c.get("/api/vulns/list", params={"search": "6387"}).json()
    assert lst["total"] == 1 and lst["items"][0]["hosts"] == 2
    detail = c.get("/api/vulns/item/CVE-2024-6387").json()
    assert {h["vm_name"] for h in detail["hosts"]} == {"ubu01", "alma01"}
    vm_id = c.get("/api/vms", params={"search": "ubu01"}).json()["items"][0]["id"]
    assert c.get(f"/api/vms/{vm_id}/vulns").json()["findings"][0]["vuln_id"] == "CVE-2024-6387"

    # The Ubuntu VM is patched: the finding is marked fixed, not deleted.
    with SessionLocal() as db:
        agent = db.query(Agent).filter_by(agent_uuid="u").one()
        inv = json.loads(json.dumps(agent.inventory))
        inv["software"][0].update(version="1:8.9p1-3ubuntu0.10", source_version="1:8.9p1-3ubuntu0.10")
        agent.inventory, agent.inventory_at = inv, utcnow()
        db.commit()
        assert vulndb.match_due(db) == 1
    f = findings("ubu01")["CVE-2024-6387"]
    assert f.status == "fixed" and f.fixed_at is not None
    ov = c.get("/api/vulns/overview").json()
    assert ov["open"] == 2 and ov["fixed_30d"] == 1


def test_unsupported_os_uses_package_manager(setup):
    with SessionLocal() as db:
        a = db.query(Agent).filter_by(agent_uuid="l").one()
        inv = dict(a.inventory)
        inv["os_release"] = {"id": "centos", "version_id": "7"}
        a.inventory = inv
        db.commit()
        vulndb.refresh_feeds(db)
        vulndb.match_due(db)
        assert "CentOS" in " ".join(vulndb.unsupported_systems(db)) or vulndb.unsupported_systems(db)
    f = findings("alma01")
    assert set(f) == {"ALSA-2024:4312"} and f["ALSA-2024:4312"].source == "package-manager"
    assert f["ALSA-2024:4312"].severity == "high"


def test_parse_real_records():
    wanted = {"Ubuntu:22.04": {"openssh"}, "Debian:12": {"openssh"}, "Red Hat:enterprise_linux:9": {"openssh"}}
    deb = vulndb.parse_record(json.loads((DATA / "DEBIAN-CVE-2024-6387.json").read_text()), wanted)
    assert deb[0]["cves"] == ["CVE-2024-6387"] and deb[0]["severity"] == "high"  # from CVSS 8.1 (no Debian urgency yet)
    assert [a["ecosystem"] for a in deb[1]] == ["Debian:12"] and deb[1][0]["ranges"] == [["0", "1:9.2p1-2+deb12u3", None]]
    rh = vulndb.parse_record(json.loads((DATA / "RHSA-2024_4312.json").read_text()), wanted)
    assert rh and all(a["package"] == "openssh" for a in rh[1])
    assert vulndb.parse_record(json.loads((DATA / "UBUNTU-CVE-2024-6387.json").read_text()), {"Ubuntu:20.04": {"openssh"}}) is None


def test_only_running_kernel_counts():
    from app.vulndb import _is_kernel, _running_kernel_match
    assert _is_kernel("dpkg", "linux-image-7.0.0-43-generic", "linux-hwe-7.0") and _is_kernel("dpkg", "linux-headers-6.8.0-1", "linux")
    assert not _is_kernel("dpkg", "linux-firmware", "linux-firmware") and not _is_kernel("dpkg", "openssl", "openssl")
    running = _running_kernel_match("dpkg", "7.0.0-43-generic")
    assert running("7.0.0-43.43~24.04.1") and not running("7.0.0-38.38~24.04.4") and not running("6.17.0-14.14~24.04.1")
    assert _is_kernel("rpm", "kernel-core", "kernel") and not _is_kernel("rpm", "kernelshark", "")
    rpm = _running_kernel_match("rpm", "5.14.0-362.8.1.el9_3.x86_64")
    assert rpm("5.14.0-362.8.1.el9_3") and not rpm("5.14.0-284.11.1.el9_2")
    assert _running_kernel_match("dpkg", None)("anything")  # unknown running kernel: keep everything


NVD_38112 = {"vulnerabilities": [{"cve": {
    "id": "CVE-2024-38112", "published": "2024-07-09T17:15:28.207", "lastModified": "2024-07-16T17:43:33.990",
    "vulnStatus": "Analyzed", "descriptions": [{"lang": "en", "value": "Windows MSHTML Platform Spoofing Vulnerability"}],
    "metrics": {"cvssMetricV31": [
        {"source": "secure@microsoft.com", "type": "Secondary", "cvssData": {"version": "3.1", "baseScore": 7.5, "baseSeverity": "HIGH",
                                                                             "vectorString": "CVSS:3.1/AV:N/AC:H/PR:N/UI:R/S:U/C:H/I:H/A:H"}},
        {"source": "nvd@nist.gov", "type": "Primary", "cvssData": {"version": "3.1", "baseScore": 7.5, "baseSeverity": "HIGH",
                                                                   "vectorString": "CVSS:3.1/AV:N/AC:H/PR:N/UI:R/S:U/C:H/I:H/A:H"},
         "exploitabilityScore": 1.6, "impactScore": 5.9}]},
    "weaknesses": [{"description": [{"lang": "en", "value": "CWE-668"}]}],
    "references": [{"url": "https://msrc.microsoft.com/update-guide/vulnerability/CVE-2024-38112", "tags": ["Patch", "Vendor Advisory"]},
                   {"url": "javascript:alert(1)", "tags": []}]}}]}


def test_cve_detail(setup, monkeypatch):
    from app import cveinfo
    c = setup
    with SessionLocal() as db:
        vulndb.refresh_feeds(db)
        vulndb.match_due(db)
    calls = []

    def fake_get(url, timeout=15):
        calls.append(url)
        if "nvd" in url:
            return NVD_38112
        if "first.org" in url:
            return {"data": [{"cve": "CVE-2024-38112", "epss": "0.91234", "percentile": "0.99", "date": "2026-11-28"}]}
        raise AssertionError(url)
    monkeypatch.setattr(cveinfo, "_get_json", fake_get)

    # A CVE that only appears inside a Windows update's CVE list is found by search and in the CVE view.
    assert c.get("/api/vulns/list", params={"search": "CVE-2024-38112"}).json()["items"][0]["vuln_id"] == "KB5040437"
    d = c.get("/api/vulns/cve/cve-2024-38112").json()
    assert d["cve"] == "CVE-2024-38112" and d["lookup_error"] is None and d["kev"]["due"] == "2024-07-30"
    assert [h["vm_name"] for h in d["hosts"]] == ["win01"] and d["hosts"][0]["vuln_id"] == "KB5040437"
    p = d["public"]
    assert p["description"].startswith("Windows MSHTML") and p["cwes"] == ["CWE-668"] and p["epss"]["probability"] == 91.23
    assert p["scores"][0]["primary"] and p["scores"][0]["score"] == 7.5 and p["scores"][0]["severity"] == "high"
    assert {"key": "AV", "metric": "Attack vector", "value": "Network"} in p["scores"][0]["parts"]
    assert [r["url"] for r in p["references"]] == ["https://msrc.microsoft.com/update-guide/vulnerability/CVE-2024-38112"]

    n = len(calls)
    c.get("/api/vulns/cve/CVE-2024-38112", params={"refresh": True})
    assert len(calls) == n  # cached; even "refresh" waits 10 minutes
    assert c.get("/api/vulns/cve/CVE-2024-1;rm").status_code in (400, 404)

    # NVD down: OSV.dev answers instead. Both down: a clear message, and the local findings still show.
    def osv_only(url, timeout=15):
        if "nvd" in url:
            raise OSError("rate limited")
        if "osv.dev" in url:
            return {"id": "CVE-2024-6387", "details": "regreSSHion: race condition in sshd", "severity": [
                {"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:H/PR:N/UI:N/S:U/C:H/I:H/A:H"}], "references": [{"type": "FIX", "url": "https://example.org/fix"}]}
        return {"data": []}
    monkeypatch.setattr(cveinfo, "_get_json", osv_only)
    d = c.get("/api/vulns/cve/CVE-2024-6387").json()
    assert d["public"]["source"] == "osv" and "regreSSHion" in d["public"]["description"] and len(d["hosts"]) == 2
    assert d["advisories"]

    def down(url, timeout=15):
        raise OSError("no route to host")
    monkeypatch.setattr(cveinfo, "_get_json", down)
    d = c.get("/api/vulns/cve/CVE-2023-0001").json()
    assert d["public"] is None and "Could not reach" in d["lookup_error"] and d["hosts"] == []
