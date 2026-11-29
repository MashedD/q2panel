"""VPS agent: a small, dumb executor. All config logic lives in the panel.

Listens on 127.0.0.1 only; the panel reaches it through an SSH port-forward
and authenticates with a bearer token.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import shutil
import socket
import time
from pathlib import Path

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from q2lib import status as q2status

from . import AGENT_VERSION, docker_api, files as gamefiles, monitor, runtime, uploads

ROOT = Path(os.environ.get("Q2_ROOT", "/opt/q2"))
TOKEN_FILE = Path(os.environ.get("Q2_AGENT_TOKEN_FILE", ROOT / "agent" / "token"))


def _token() -> str:
    token = os.environ.get("Q2_AGENT_TOKEN") or TOKEN_FILE.read_text().strip()
    if len(token) < 32:
        raise RuntimeError("agent token missing or too short")
    return token


def require_token(authorization: str = Header(default="")) -> None:
    expected = "Bearer " + _token()
    if not hmac.compare_digest(authorization.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="invalid agent token")


@asynccontextmanager
async def lifespan(_: FastAPI):
    loop = asyncio.get_running_loop()
    tasks = [loop.create_task(runtime.pending_watcher()), loop.create_task(monitor.sampler()),
             loop.create_task(uploads.loop())]
    yield
    for task in tasks:
        task.cancel()


app = FastAPI(title="q2 agent", version=AGENT_VERSION, dependencies=[Depends(require_token)], lifespan=lifespan)


def _metrics() -> dict:
    load = Path("/proc/loadavg").read_text().split()[:3]
    meminfo = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        key, value = line.split(":", 1)
        meminfo[key] = int(value.split()[0]) * 1024
    disk = shutil.disk_usage(ROOT if ROOT.exists() else "/")
    return {
        "load": [float(x) for x in load],
        "cpus": os.cpu_count(),
        "mem_total": meminfo.get("MemTotal", 0),
        "mem_available": meminfo.get("MemAvailable", 0),
        "disk_total": disk.total,
        "disk_free": disk.free,
    }


@app.get("/health")
async def health() -> dict:
    return {"ok": True, "version": AGENT_VERSION, "hostname": socket.gethostname(), "root": str(ROOT)}


@app.get("/metrics")
async def metrics() -> dict:
    return _metrics()


async def _query(server: dict) -> dict:
    if server["state"] != "running" or not server["port"]:
        return {**server, "online": False, "error": None if server["state"] != "running" else "no UDP port"}
    try:
        result = await asyncio.to_thread(q2status.query, "127.0.0.1", server["port"])
        return {**server, "online": True, "error": None, "game": result.to_dict()}
    except (OSError, ValueError) as error:
        return {**server, "online": False, "error": str(error)}


MANAGED_DIRS = ("games", "servers")
MANAGED_FILES = ("compose.yml", ".env")
MAX_FILE = 2 * 1024 * 1024


def _managed_files() -> dict[str, dict]:
    paths = [ROOT / name for name in MANAGED_FILES]
    for directory in MANAGED_DIRS:
        if (ROOT / directory).is_dir():
            paths += sorted(p for p in (ROOT / directory).rglob("*") if p.is_file() and not p.is_symlink())
    result = {}
    for path in paths:
        if not path.is_file() or path.stat().st_size > MAX_FILE:
            continue
        data = path.read_bytes()
        result[path.relative_to(ROOT).as_posix()] = {
            "sha256": hashlib.sha256(data).hexdigest(),
            "content": data.decode("utf-8", errors="replace"),
        }
    return result


@app.get("/files")
async def files() -> dict:
    """Current managed files under the root, for the panel's diff."""
    return {"root": str(ROOT), "files": await asyncio.to_thread(_managed_files)}


@app.get("/status")
async def status() -> dict:
    servers = docker_api.game_servers(await docker_api.containers())
    results = await asyncio.gather(*(_query(s) for s in servers))
    last = monitor.HISTORY[-1] if monitor.HISTORY else {}
    for server in results:
        server["cpu"] = (last.get("cpu") or {}).get(server["name"]) if server["project"] == runtime.PROJECT else None
        server["mem"] = (last.get("mem") or {}).get(server["name"]) if server["project"] == runtime.PROJECT else None
    return {"servers": list(results), "metrics": _metrics()}


class ApplyBody(BaseModel):
    files: dict[str, str]
    revision: str | None = None
    policy: str = "when-empty"
    image: dict  # {tag, dockerfile, args}


@app.post("/apply")
async def apply(body: ApplyBody) -> dict:
    if body.policy not in ("when-empty", "force"):
        raise HTTPException(422, "policy must be when-empty or force")
    data = body.model_dump()
    return runtime.start_job("apply", lambda job: runtime.apply(job, data)).view()


class ConvergeBody(BaseModel):
    policy: str = "when-empty"


@app.post("/converge")
async def converge(body: ConvergeBody) -> dict:
    return runtime.start_job("converge", lambda job: runtime.converge(job, body.policy)).view()


@app.get("/jobs/{job_id}")
async def job(job_id: str) -> dict:
    found = runtime.JOBS.get(job_id)
    if not found:
        raise HTTPException(404, "unknown job")
    return found.view()


@app.get("/deployment")
async def deployment() -> dict:
    """What is deployed: manifest revision, pending restarts, our services and legacy port holders."""
    states = await runtime.service_states()
    return {"revision": runtime._manifest().get("revision"), "pending": runtime._pending(),
            "services": states["ours"], "legacy_ports": states["legacy_ports"],
            "running_job": next((j.view() for j in runtime.JOBS.values() if j.status == "running"), None)}


@app.get("/images/{tag}")
async def image(tag: str) -> dict:
    return {"tag": tag, "exists": await runtime.image_exists(tag)}


@app.get("/legacy")
async def legacy() -> dict:
    items = await runtime.legacy_containers()
    return {"servers": [{k: v for k, v in item.items() if k != "mounts"} for item in items]}


@app.get("/legacy/secrets")
async def legacy_secrets() -> dict:
    return {"servers": await runtime.legacy_secrets()}


class NamesBody(BaseModel):
    names: list[str]


@app.post("/legacy/takeover")
async def takeover(body: NamesBody) -> dict:
    return runtime.start_job("takeover", lambda job: runtime.takeover(job, body.names)).view()


@app.post("/legacy/giveback")
async def giveback(body: NamesBody) -> dict:
    return runtime.start_job("giveback", lambda job: runtime.give_back(job, body.names)).view()


# ---------- game data, downloads, demos ----------

def _bad(error: Exception):
    raise HTTPException(422, str(error)) from error


@app.get("/assets")
async def assets() -> dict:
    return {"assets": await asyncio.to_thread(gamefiles.list_assets)}


@app.put("/assets/{path:path}")
async def upload_asset(path: str, request: Request) -> dict:
    try:
        gamefiles.validate_asset_path(path)
    except ValueError as error:
        _bad(error)
    root = gamefiles.data_root()
    root.mkdir(parents=True, exist_ok=True)
    tmp = root / f".upload-{os.getpid()}-{id(request)}"
    size = 0
    try:
        with tmp.open("wb") as handle:
            async for chunk in request.stream():
                size += len(chunk)
                if size > gamefiles.MAX_UPLOAD:
                    raise HTTPException(413, "file too large")
                handle.write(chunk)
        return await asyncio.to_thread(gamefiles.finish_upload, tmp, path)
    except ValueError as error:
        _bad(error)
    finally:
        tmp.unlink(missing_ok=True)


@app.delete("/assets/{path:path}")
async def delete_asset(path: str) -> dict:
    try:
        gamefiles.delete_asset(path)
    except ValueError as error:
        _bad(error)
    except FileNotFoundError:
        raise HTTPException(404, "no such file")
    return {"ok": True}


@app.get("/maps")
async def maps() -> dict:
    game = await asyncio.to_thread(gamefiles.game_maps)
    return {"game": game, "http": gamefiles.http_maps(), "downloads": gamefiles.downloads_status()}


@app.post("/downloads/publish")
async def publish() -> dict:
    async def work(job):
        result = await asyncio.to_thread(gamefiles.publish)
        job.say(f"published {result['files']} files ({len(result['maps'])} maps) as {result['release']}")
        return result
    return runtime.start_job("publish", work).view()


@app.post("/downloads/setup")
async def setup_downloads() -> dict:
    async def work(job):
        return await asyncio.to_thread(gamefiles.setup_nginx, job)
    return runtime.start_job("downloads-setup", work).view()


@app.get("/demos")
async def demos() -> dict:
    done = uploads.uploaded_names()
    demos = await asyncio.to_thread(gamefiles.list_demos)
    for demo in demos:
        demo["uploaded"] = f"{demo['server']}/{demo['name']}" in done
    return {"demos": demos, "settings": _public_settings(runtime.settings())}


@app.get("/demos/{server}/{name}")
async def demo(server: str, name: str):
    try:
        path = gamefiles.demo_path(server, name)
    except ValueError as error:
        _bad(error)
    except FileNotFoundError:
        raise HTTPException(404, "no such demo")
    return FileResponse(path, filename=name, media_type="application/octet-stream")


@app.delete("/demos/{server}/{name}")
async def delete_demo(server: str, name: str) -> dict:
    try:
        gamefiles.demo_path(server, name).unlink()
    except ValueError as error:
        _bad(error)
    except FileNotFoundError:
        raise HTTPException(404, "no such demo")
    return {"ok": True}


class SettingsBody(BaseModel):
    demo_retention_days: int | None = None
    alert_webhook: str | None = None  # "" disables alerts
    demo_upload: dict | None = None  # {endpoint, bucket, access_key_id, secret_access_key, servers: {name: prefix}}


def _public_settings(saved: dict) -> dict:
    """Settings without secrets."""
    upload = saved.get("demo_upload") or {}
    return {**saved, "alert_webhook": bool(saved.get("alert_webhook")),
            "demo_upload": {"configured": uploads.credentials_set(upload), "servers": upload.get("servers") or {}}}


@app.put("/settings")
async def put_settings(body: SettingsBody) -> dict:
    from . import alerts

    values = body.model_dump(exclude_none=True)
    if "demo_retention_days" in values and not 0 <= values["demo_retention_days"] <= 3650:
        raise HTTPException(422, "demo_retention_days must be 0..3650 (0 keeps demos forever)")
    if values.get("alert_webhook") and not alerts.WEBHOOK.fullmatch(values["alert_webhook"]):
        raise HTTPException(422, "alert_webhook must be an https URL")
    if "demo_upload" in values:
        upload = {k: str(v).strip() if k != "servers" else v for k, v in values["demo_upload"].items()
                  if k in ("endpoint", "bucket", "access_key_id", "secret_access_key", "servers")}
        upload["servers"] = {str(k): str(v) for k, v in (upload.get("servers") or {}).items()}
        error = uploads.validate(upload)
        if error:
            raise HTTPException(422, f"demo_upload: {error}")
        values["demo_upload"] = upload
    return _public_settings(runtime.save_settings(values))


@app.get("/uploads")
async def upload_status() -> dict:
    return await asyncio.to_thread(uploads.summary)


@app.post("/alerts/test")
async def test_alert() -> dict:
    from . import alerts

    return {"sent": await alerts.send("✅ test alert from the q2 panel")}


# ---------- logs, rcon, control, metrics ----------

def _server_errors(error: Exception):
    if isinstance(error, FileNotFoundError):
        raise HTTPException(404, str(error)) from error
    raise HTTPException(422, str(error)) from error


@app.get("/servers/{name}/logs")
async def logs(name: str, offset: int | None = None, lines: int = 200) -> dict:
    try:
        return await asyncio.to_thread(monitor.read_log, name, offset, min(max(lines, 1), 2000))
    except (ValueError, FileNotFoundError) as error:
        _server_errors(error)


class RconBody(BaseModel):
    command: str


@app.post("/servers/{name}/rcon")
async def rcon(name: str, body: RconBody) -> dict:
    try:
        return {"output": await monitor.run_rcon(name, body.command.strip())}
    except (ValueError, FileNotFoundError) as error:
        _server_errors(error)
    except OSError as error:
        raise HTTPException(502, f"server did not answer: {error}") from error


class RestartBody(BaseModel):
    when: str = "now"  # now | empty


@app.post("/servers/{name}/restart")
async def restart(name: str, body: RestartBody) -> dict:
    try:
        service = monitor._service(name)
    except (ValueError, FileNotFoundError) as error:
        _server_errors(error)
    service_name = f"quake2-{name}"
    if body.when == "empty":
        players = await runtime.players_on(runtime._udp_port(service))
        if players:
            pending = runtime._pending()
            pending[service_name] = {"players": players, "since": time.time(), "restart": True}
            runtime._save_pending(pending)
            return {"deferred": True, "players": players}
    return runtime.start_job("restart", lambda job: _restart(job, service_name)).view()


async def _restart(job, service_name):
    await runtime.run(job, *runtime.compose_args("restart", service_name))
    return {"restarted": service_name}


@app.get("/metrics/containers")
async def containers_metrics() -> dict:
    return {"containers": await monitor.container_metrics()}


@app.get("/history")
async def history(since: int = 0) -> dict:
    return {"points": [p for p in monitor.HISTORY if p["t"] > since]}


def run() -> None:
    import uvicorn

    _token()  # fail fast before binding
    uvicorn.run(app, host=os.environ.get("Q2_AGENT_BIND", "127.0.0.1"), port=int(os.environ.get("Q2_AGENT_PORT", "7070")))


if __name__ == "__main__":
    run()
