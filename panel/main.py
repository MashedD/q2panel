"""Panel backend: local-only FastAPI app serving the SvelteKit SPA and /api."""
from __future__ import annotations

import asyncio
import hmac
import json
import os
import pathlib
import re
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlmodel import Session, select

from . import api, deploy, files_api, monitor_api, render, state
from . import bootstrap as bootstrap_mod
from . import config
from .config import LEGACY_REPO, WEB_BUILD
from .models import Host, HostBase, HostPublic, session
from .models import engine as models_engine
from .tunnels import AgentUnavailable
from .tunnels import manager as tunnels

HOST_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
COOKIE = "q2panel"
LAUNCH_TOKEN = config.launch_token()
PORT = int(os.environ.get("Q2PANEL_PORT", "8770"))




def backup_database() -> pathlib.Path | None:
    """Daily copy of the panel database (sqlite online backup); keeps the newest BACKUPS_KEEP."""
    import sqlite3
    from datetime import date

    source = config.DATA_DIR / "panel.db"
    if not source.exists():
        return None
    folder = config.DATA_DIR / "backups"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = folder / f"panel-{date.today().isoformat()}.db"
    if not target.exists():
        with sqlite3.connect(source) as src, sqlite3.connect(target) as dst:
            src.backup(dst)
        target.chmod(0o600)
    for old in sorted(folder.glob("panel-*.db"))[:-config.BACKUPS_KEEP]:
        old.unlink()
    return target


async def _backup_loop():
    while True:
        try:
            await asyncio.to_thread(backup_database)
        except Exception:  # a failed backup must not take the panel down
            pass
        await asyncio.sleep(6 * 3600)


@asynccontextmanager
async def lifespan(_: FastAPI):
    from . import content

    with Session(models_engine()) as db:
        for line in content.seed_if_empty(db):
            print(f"q2panel: {line}")
    task = asyncio.get_running_loop().create_task(_backup_loop())
    yield
    task.cancel()
    await tunnels.close()


app = FastAPI(title="q2panel", lifespan=lifespan)
app.include_router(api.router)
app.include_router(deploy.router)
app.include_router(files_api.router)
app.include_router(monitor_api.router)


@app.middleware("http")
async def local_only(request: Request, call_next):
    # Host check defeats DNS rebinding; the cookie defeats other local web pages.
    if request.headers.get("host") not in {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}:
        return JSONResponse({"detail": "bad host header"}, status_code=421)
    if request.url.path == "/login":
        return await call_next(request)
    cookie = request.cookies.get(COOKIE, "")
    if not hmac.compare_digest(cookie.encode(), LAUNCH_TOKEN.encode()):
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": "not logged in; open the URL printed by ./q2panel"}, status_code=401)
        return JSONResponse({"detail": "open the URL printed by ./q2panel"}, status_code=401)
    return await call_next(request)


@app.get("/login")
def login(token: str, next: str = "/status"):
    if not hmac.compare_digest(token.encode(), LAUNCH_TOKEN.encode()):
        raise HTTPException(401, "invalid token")
    if not re.fullmatch(r"/[A-Za-z0-9/_-]*", next) or next.startswith("//"):
        next = "/status"  # local paths only: no open redirect
    response = RedirectResponse(next, status_code=303)
    response.set_cookie(COOKIE, LAUNCH_TOKEN, httponly=True, samesite="strict")
    return response


# ---------- Hostingi ----------

def _validate(data: HostBase) -> None:
    if not HOST_NAME.fullmatch(data.name):
        raise HTTPException(422, "name: lowercase letters, digits and '-', max 32 chars")
    if not data.address or any(c.isspace() for c in data.address):
        raise HTTPException(422, "address is required")


def _host(db: Session, host_id: int) -> Host:
    host = db.get(Host, host_id)
    if not host:
        raise HTTPException(404, "host not found")
    return host


def _public(host: Host) -> HostPublic:
    outdated = bool(host.agent_version) and host.agent_version != bootstrap_mod.agent_version()
    return HostPublic.model_validate(host.model_dump() | {"alerts_enabled": bool(host.alert_webhook_enc),
                                                         "agent_outdated": outdated})


@app.get("/api/hosts", response_model=list[HostPublic])
def list_hosts(db: Session = Depends(session)):
    return [_public(h) for h in db.exec(select(Host).order_by(Host.name)).all()]


@app.post("/api/hosts", response_model=HostPublic)
def create_host(data: HostBase, db: Session = Depends(session)):
    _validate(data)
    if db.exec(select(Host).where(Host.name == data.name)).first():
        raise HTTPException(409, "host name already exists")
    host = Host.model_validate(data)
    db.add(host)
    db.commit()
    db.refresh(host)
    return host


@app.put("/api/hosts/{host_id}", response_model=HostPublic)
def update_host(host_id: int, data: HostBase, db: Session = Depends(session)):
    _validate(data)
    host = _host(db, host_id)
    clash = db.exec(select(Host).where(Host.name == data.name, Host.id != host_id)).first()
    if clash:
        raise HTTPException(409, "host name already exists")
    for key, value in data.model_dump().items():
        setattr(host, key, value)
    db.add(host)
    db.commit()
    db.refresh(host)
    tunnels.drop(host_id)
    return host


@app.delete("/api/hosts/{host_id}")
def delete_host(host_id: int, db: Session = Depends(session)):
    host = _host(db, host_id)
    tunnels.drop(host_id)
    db.delete(host)
    db.commit()
    return {"ok": True}


@app.get("/api/hosts/legacy")
def legacy_hosts():
    """Hosts from the old quake2-server repo's .q2/hosts.json, offered for one-click import."""
    path = LEGACY_REPO / ".q2" / "hosts.json"
    if not path.exists():
        return []
    data = json.loads(path.read_text())
    return [
        {"name": name, "address": h.get("VPS_HOST", ""), "ssh_user": h.get("VPS_USER", "debian"),
         "ssh_key_path": h.get("VPS_SSH_KEY", ""), "ssh_port": 22, "provider": "", "notes": f"imported from {path}"}
        for name, h in sorted(data.items())
    ]


@app.post("/api/hosts/{host_id}/bootstrap")
async def bootstrap_host(host_id: int, db: Session = Depends(session)):
    host = _host(db, host_id)
    tunnels.drop(host_id)
    try:
        output, token_enc = await bootstrap_mod.bootstrap(host)
    except AgentUnavailable as error:
        raise HTTPException(502, str(error)) from error
    host.agent_token_enc = token_enc
    try:
        health = await tunnels.request(host, "GET", "/health")
        host.agent_version = health.get("version", "")
    except AgentUnavailable as error:
        raise HTTPException(502, f"agent installed but not reachable: {error}") from error
    db.add(host)
    db.commit()
    return {"ok": True, "log": output, "health": health}


@app.get("/api/hosts/{host_id}/health")
async def host_health(host_id: int, db: Session = Depends(session)):
    host = _host(db, host_id)
    try:
        return {"ok": True, **await tunnels.request(host, "GET", "/health")}
    except AgentUnavailable as error:
        return {"ok": False, "error": str(error)}


# ---------- Status ----------

async def _host_status(host: Host) -> dict:
    base = {"host": host.name, "host_id": host.id, "address": host.address}
    try:
        return {**base, "ok": True, **await tunnels.request(host, "GET", "/status")}
    except AgentUnavailable as error:
        return {**base, "ok": False, "error": str(error), "servers": []}
    except Exception as error:  # agent bug or HTTP error: show it, keep other hosts working
        return {**base, "ok": False, "error": f"{type(error).__name__}: {error}", "servers": []}


@app.get("/api/status")
async def status(db: Session = Depends(session)):
    hosts = db.exec(select(Host).order_by(Host.name)).all()
    return {"hosts": await asyncio.gather(*(_host_status(h) for h in hosts))}


@app.get("/api/hosts/{host_id}/diff")
async def host_diff(host_id: int, db: Session = Depends(session)):
    """What a deploy would change on the host: rendered bundle vs the agent's managed files."""
    host = _host(db, host_id)
    desired = render.bundle(state.host_spec(db, host))
    try:
        actual = (await tunnels.request(host, "GET", "/files", timeout=60))["files"]
        error = None
    except AgentUnavailable as exc:
        actual, error = {}, str(exc)
    files = api.diff_files(desired, actual)
    return {"host": host.name, "agent_error": error, "files": files,
            "changed": sum(f["status"] != "same" for f in files)}


# ---------- SPA ----------

if WEB_BUILD.exists():
    app.mount("/_app", StaticFiles(directory=WEB_BUILD / "_app"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        candidate = (WEB_BUILD / path).resolve()
        if path and candidate.is_file() and WEB_BUILD in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(WEB_BUILD / "index.html")


def run() -> None:
    import uvicorn

    print(f"q2panel: http://127.0.0.1:{PORT}/login?token={LAUNCH_TOKEN}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    run()
