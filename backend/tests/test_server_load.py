"""Server under load: settings reads must not need a second database connection while others wait, and every API
request is written to the request log (without query strings)."""
import threading
import time

from fastapi.testclient import TestClient

import app.runtime as rt
from app.main import app, request_log, start_request_log, stop_request_log, settings


def test_settings_reads_never_queue_behind_a_reload(monkeypatch):
    first = rt.runtime()  # fills the cache
    rt._cache = (time.monotonic() - rt.CACHE_SECONDS - 1, rt._cache[1])  # now stale

    def no_db(*_a, **_k):
        raise AssertionError("opened a database session while another thread was already reloading")

    # Another request is reloading right now (holds the refresh lock): everyone else gets the stale values at once,
    # without a database session. Before the fix each of them opened its own and the pool ran dry.
    assert rt._refreshing.acquire(blocking=False)
    try:
        monkeypatch.setattr(rt, "SessionLocal", no_db)
        results = []
        threads = [threading.Thread(target=lambda: results.append(rt.runtime())) for _ in range(30)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(5)
        assert len(results) == 30 and all(r == first for r in results)
    finally:
        rt._refreshing.release()


def test_settings_survive_a_busy_database(monkeypatch):
    first = rt.runtime()
    rt._cache = (time.monotonic() - rt.CACHE_SECONDS - 1, rt._cache[1])

    def pool_exhausted(*_a, **_k):
        raise TimeoutError("QueuePool limit reached")

    monkeypatch.setattr(rt, "SessionLocal", pool_exhausted)
    assert rt.runtime() == first  # last known settings, not a 500


def test_request_log(tmp_path, monkeypatch):
    path = tmp_path / "logs" / "requests.log"
    monkeypatch.setattr(settings, "request_log_file", str(path))
    stop_request_log()
    request_log.handlers.clear()
    start_request_log()
    try:
        with TestClient(app) as c:
            c.get("/api/health?ticket=secret-value")
            c.get("/api/vms")  # not logged in: 401
            c.post("/api/agent/report", json={})  # no agent credentials: 401
    finally:
        stop_request_log()
        request_log.handlers.clear()
    lines = path.read_text().splitlines()
    assert any(" GET /api/health 200 " in line for line in lines), lines
    assert any(" GET /api/vms 401 " in line and line.endswith(" -") for line in lines), lines
    assert any(" POST /api/agent/report 401 " in line and line.endswith(" agent") for line in lines), lines
    assert "secret-value" not in path.read_text()
