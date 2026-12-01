"""Settings admins can change on the Settings page (stored in the database, applied without a restart).

Environment variables provide the defaults. Values are cached for a few seconds because they are read on
every agent report and every online/offline check.
"""
import threading
import time

from sqlalchemy.orm import Session

from .config import get_settings
from .db import SessionLocal
from .state import get_state, set_state

CHOICES = {
    "sync_interval_seconds": [20, 30, 60, 120, 300],
    "agent_report_interval_seconds": [10, 20, 30, 60],
    "agent_inventory_interval_seconds": [900, 1800, 3600, 21600],
    "ip_scan_interval_minutes": [0, 5, 15, 30, 60],
    # Patching and software installs wait for an admin's approval before any agent runs them.
    "approval_required": [True, False],
    # Whether the admin who requested a patch / install may approve it (off = a second admin must approve).
    "approval_self_allowed": [False, True],
    # Days a powered-off VM keeps its last IP on the IP & subnets page (0 = as long as it exists).
    "ip_hold_off_days": [0, 30, 60, 90, 180],
    # Outdated agents update themselves to the version this server carries, without anyone clicking Update.
    "agent_auto_update": [True, False],
}

_lock = threading.Lock()
_refreshing = threading.Lock()
_cache: tuple[float, dict] | None = None
CACHE_SECONDS = 30


def defaults() -> dict:
    s = get_settings()
    return {k: getattr(s, k) for k in CHOICES}


def _load(db: Session) -> dict:
    values = defaults()
    stored = get_state(db, "settings")
    for key, allowed in CHOICES.items():
        if stored.get(key) in allowed:
            values[key] = stored[key]
    return values


def runtime() -> dict:
    """Current settings, cached. Called from inside requests that already hold a database connection, so reloading
    needs a second one: only ONE caller reloads at a time and everyone else keeps using the previous values.
    (Every request reloading at once used to take the whole connection pool and wait on itself until timeout.)"""
    global _cache
    with _lock:
        cached = _cache
    if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
        return dict(cached[1])
    if not _refreshing.acquire(blocking=cached is None):
        return dict(cached[1])  # another thread is reloading: stale by a few seconds is fine
    try:
        with _lock:
            if _cache and time.monotonic() - _cache[0] < CACHE_SECONDS:
                return dict(_cache[1])  # reloaded while we waited
        try:
            with SessionLocal() as db:
                values = _load(db)
        except Exception:
            if cached:  # database busy or down: keep serving the last known settings
                return dict(cached[1])
            raise
        with _lock:
            _cache = (time.monotonic(), values)
        return dict(values)
    finally:
        _refreshing.release()


def save_runtime(db: Session, changes: dict) -> dict:
    global _cache
    for key, value in changes.items():
        if key not in CHOICES or value not in CHOICES[key]:
            raise ValueError(f"{key} must be one of {CHOICES.get(key)}")
    values = {**_load(db), **changes}
    set_state(db, "settings", values)
    with _lock:
        _cache = None
    return values


def offline_after_seconds() -> int:
    """An agent counts as offline after missing three reports."""
    return max(3 * runtime()["agent_report_interval_seconds"] + 10, 30)
