"""vCentral API. Run with:  uvicorn app.main:app"""
import logging
import secrets
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import func, select

from .api import (activity, agent_api, agents_admin, auth, dashboard, infra_api, vulns_api, ops_api, insights_api, network, onboarding, owners_api, remote_api, reports_api, system,
                  tasks_api, users, vms)
from .config import get_settings
from .db import SessionLocal, init_db
from .models import User
from .security import hash_password, refresh_session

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
    yield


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
    if path.startswith("/api/") and response.status_code < 400:
        refresh_session(request, response)  # slide the idle timeout
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    if not path.startswith("/api/"):
        # The UI loads only its own scripts; antd injects style tags, hence 'unsafe-inline' for styles only.
        response.headers.setdefault("Content-Security-Policy", CSP)
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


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
