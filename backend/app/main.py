"""vCentral API. Run with:  uvicorn app.main:app"""
import logging
import logging.handlers
import queue
import time
import secrets
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
from sqlalchemy import func, select

from .api import (activity, agent_api, agents_admin, auth, dashboard, infra_api, vulns_api, ops_api, insights_api, network, onboarding, owners_api, remote_api, reports_api, system,
                  tasks_api, users, vms)
from .config import get_settings
from .db import SessionLocal, init_db
from .models import User
from .security import client_ip, hash_password, refresh_session

log = logging.getLogger("vcentral")
settings = get_settings()

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
MAX_AGENT_BODY = 8 << 20


def bootstrap_admin() -> None:
    with SessionLocal() as db:
        if db.scalar(select(func.count()).select_from(User)):
            return
        password = settings.admin_password
        if not password:
            password = secrets.token_urlsafe(12)
            # Not in the log (journal readers would see it): a file only the service account / root can read.
            path = Path(settings.software_dir).parent / "initial-admin-password"
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w") as f:
                    f.write(f"{settings.admin_username} {password}\n")
                log.warning("Created initial admin '%s'; its generated password is in %s (change it at first login)",
                            settings.admin_username, path)
            except OSError:
                log.warning("Created initial admin '%s' with generated password: %s  (change it at first login)",
                            settings.admin_username, password)
        db.add(User(username=settings.admin_username, full_name="Administrator", role="admin",
                    password_hash=hash_password(password), must_change_password=True))
        db.commit()


@asynccontextmanager
async def lifespan(_: FastAPI):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if len(settings.secret_key) < 32:
        raise RuntimeError("VCENTRAL_SECRET_KEY must be set to a random value of at least 32 characters")
    init_db()
    bootstrap_admin()
    start_request_log()
    try:
        yield
    finally:
        stop_request_log()


CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "font-src 'self' data:; connect-src 'self'; worker-src 'self' blob:; object-src 'none'; base-uri 'self'; "
       "form-action 'self'; frame-ancestors 'none'")

app = FastAPI(title="vCentral", version="0.10.0", lifespan=lifespan,
              docs_url="/api/docs" if settings.api_docs else None,
              openapi_url="/api/openapi.json" if settings.api_docs else None, redoc_url=None)


@app.middleware("http")
async def csrf_and_headers(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/agent/"):
        # Agent protocol: bearer-token auth (no cookies, so no CSRF exposure); cap the body size.
        length = request.headers.get("content-length", "")
        if length.isdigit() and int(length) > MAX_AGENT_BODY:
            return JSONResponse({"detail": "Request too large"}, status_code=413)
    elif (request.method in UNSAFE_METHODS and path.startswith("/api/")
            and request.headers.get("x-requested-with") != "vcentral"):
        # Cookies are SameSite=Strict; additionally require a custom header on state-changing API calls,
        # which a cross-site HTML form cannot send.
        return JSONResponse({"detail": "Missing X-Requested-With header"}, status_code=403)
    response = await call_next(request)
    if path.startswith("/api/") and response.status_code < 400 and getattr(request.state, "session", None):
        # Slide the idle timeout. It may query the database: never on the event loop, where a wait for a free
        # connection would freeze every request (and health checks, and shutdown) at once.
        await run_in_threadpool(refresh_session, request, response)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    if not path.startswith("/api/"):
        # The UI loads only its own scripts; antd injects style tags, hence 'unsafe-inline' for styles only.
        response.headers.setdefault("Content-Security-Policy", CSP)
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


# -- request log --------------------------------------------------------------------------------------------
# Replaces uvicorn's access log (one journal line per request, half a million a day with 300 agents). Written by a
# background thread through a queue, so a slow disk can never hold up the event loop.
request_log = logging.getLogger("vcentral.requests")
request_log.propagate = False
_request_log_listener: logging.handlers.QueueListener | None = None


def start_request_log() -> None:
    global _request_log_listener
    if not settings.request_log_file or _request_log_listener is not None:
        return
    try:
        Path(settings.request_log_file).parent.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(settings.request_log_file, encoding="utf-8",
                                                       maxBytes=settings.request_log_max_mb << 20, backupCount=5)
    except OSError as exc:
        log.warning("Request log %s not available: %s", settings.request_log_file, exc)
        return
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    q: queue.SimpleQueue = queue.SimpleQueue()
    request_log.addHandler(logging.handlers.QueueHandler(q))
    request_log.setLevel(logging.INFO)
    _request_log_listener = logging.handlers.QueueListener(q, handler)
    _request_log_listener.start()


def stop_request_log() -> None:
    global _request_log_listener
    if _request_log_listener is not None:
        _request_log_listener.stop()
        _request_log_listener = None


@app.middleware("http")
async def log_requests(request: Request, call_next):
    """time client method path status duration user. No query strings (a remote-console ticket travels in one),
    no bodies, no headers."""
    started = time.monotonic()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        took = time.monotonic() - started
        session = getattr(request.state, "session", None) or {}
        who = f"user:{session['sub']}" if session.get("sub") else ("agent" if request.url.path.startswith("/api/agent/") else "-")
        line = f"{client_ip(request)} {request.method} {request.url.path} {status} {took * 1000:.0f}ms {who}"
        if request_log.handlers:
            request_log.info(line)
        if took >= settings.slow_request_seconds:
            log.warning("Slow request (%.1f s): %s", took, line)


for r in (auth.router, dashboard.router, vms.router, network.router, activity.router, users.router,
          system.router, agent_api.router, tasks_api.router, agents_admin.router, onboarding.router,
          owners_api.router, remote_api.router, reports_api.router, infra_api.router, vulns_api.router, ops_api.router, insights_api.router):
    app.include_router(r)


@app.get("/api/health", include_in_schema=False)
def health():
    return {"status": "ok"}


# -- frontend (single-page app) ----------------------------------------------------------------
_static = Path(settings.static_dir).resolve() if settings.static_dir else None
if _static and (_static / "index.html").is_file():

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        candidate = (_static / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(_static):
            return FileResponse(candidate)
        return FileResponse(_static / "index.html", headers={"Cache-Control": "no-cache"})
