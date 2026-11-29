"""File server (game data + HTTP downloads), map reports and demos."""
from __future__ import annotations

import asyncio
import re
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlmodel import Session, select

from . import render, state
from .deploy import _agent, _host
from .models import Host, Server, session
from .tunnels import AgentUnavailable
from .tunnels import manager as tunnels

router = APIRouter(prefix="/api")
ASSET_PATH = re.compile(r"^(?!.*\.\.)[A-Za-z0-9_\-./]{1,200}$")


# ---------- assets ----------

@router.get("/hosts/{host_id}/assets")
async def assets(host_id: int, db: Session = Depends(session)):
    return await _agent(_host(db, host_id), "GET", "/assets", timeout=60)


@router.put("/hosts/{host_id}/assets/{path:path}")
async def upload(host_id: int, path: str, request: Request, db: Session = Depends(session)):
    """Stream the browser's upload straight through the tunnel to the agent."""
    host = _host(db, host_id)
    if not ASSET_PATH.fullmatch(path):
        raise HTTPException(422, "invalid path")
    try:
        response = await tunnels.stream(host, "PUT", f"/assets/{quote(path)}", content=request.stream())
    except AgentUnavailable as error:
        raise HTTPException(502, str(error)) from error
    try:
        body = await response.aread()
    finally:
        await response.aclose()
        await response.extensions["q2_client"].aclose()
    if response.status_code != 200:
        detail = response.json().get("detail") if response.headers.get("content-type", "").startswith("application/json") else body.decode()
        raise HTTPException(response.status_code if response.status_code < 500 else 502, detail)
    return response.json()


@router.delete("/hosts/{host_id}/assets/{path:path}")
async def delete_asset(host_id: int, path: str, db: Session = Depends(session)):
    if not ASSET_PATH.fullmatch(path):
        raise HTTPException(422, "invalid path")
    return await _agent(_host(db, host_id), "DELETE", f"/assets/{quote(path)}")


@router.post("/hosts/{host_id}/downloads/publish")
async def publish(host_id: int, db: Session = Depends(session)):
    return await _agent(_host(db, host_id), "POST", "/downloads/publish")


@router.post("/hosts/{host_id}/downloads/setup")
async def setup_downloads(host_id: int, db: Session = Depends(session)):
    return await _agent(_host(db, host_id), "POST", "/downloads/setup")


# ---------- map report ----------

def _rotation(text: str) -> list[str]:
    """Map names from a rotation file: first token of every non-comment line."""
    names = []
    for line in text.splitlines():
        line = line.split("//", 1)[0].strip()
        if line and not line.startswith("#"):
            names.append(line.split()[0].lower())
    return names


def rotations(db: Session, host: Host) -> dict[str, dict[str, list[str]]]:
    """server -> {source label: [maps]} for every map a server may load."""
    files = state.mod_files(db, host.id)
    result = {}
    for server in db.exec(select(Server).where(Server.host_id == host.id, Server.enabled == True)).all():  # noqa: E712
        spec = state.server_spec(db, server)
        cvars, _ = render.resolve(spec)
        mod_files = files.get(server.mod, {})
        sources: dict[str, list[str]] = {}
        if server.start_map != "random":
            sources["start map"] = [server.start_map.lower()]
        else:
            sources[f"random start ({server.random_maps_file})"] = _rotation(mod_files.get(server.random_maps_file, ""))
        candidates = []
        if server.mod == "openffa":
            maps_file = cvars.get("g_maps_file", {}).get("value")
            if maps_file:
                candidates.append(f"mapcfg/{maps_file}.txt")
        if server.mod == "opentdm":
            # Votes are limited to g_maplistfile; without one every map may be voted, so maps.txt
            # (the usual rotation list) is the best guess of what gets played.
            maplist = cvars.get("g_maplistfile", {}).get("value")
            candidates.append(maplist or "maps.txt")
            smart = cvars.get("g_smartmapfile", {}).get("value")
            if smart:
                candidates.append(smart)
        for path in candidates:
            if path in mod_files:
                sources[path] = _rotation(mod_files[path])
        result[server.name] = sources
    return result


@router.get("/hosts/{host_id}/maps-report")
async def maps_report(host_id: int, db: Session = Depends(session)):
    host = _host(db, host_id)
    agent = await _agent(host, "GET", "/maps", timeout=60)
    game, http = agent["game"], set(agent["http"])
    stock = {name for name, source in game.items() if re.match(r"(?i)pak\d", source)}
    servers = []
    for name, sources in rotations(db, host).items():
        problems = []
        for source, maps in sources.items():
            for mapname in dict.fromkeys(maps):
                if mapname not in game:
                    problems.append({"map": mapname, "source": source, "issue": "missing"})
                elif mapname not in stock and mapname not in http:
                    problems.append({"map": mapname, "source": source, "issue": "no-download"})
        servers.append({"server": name, "maps": len({m for maps in sources.values() for m in maps}), "problems": problems})
    return {"servers": servers, "game_maps": len(game), "http_maps": len(http), "stock_maps": len(stock),
            "downloads": agent["downloads"]}


# ---------- demos ----------

@router.get("/demos")
async def demos(db: Session = Depends(session)):
    hosts = db.exec(select(Host).order_by(Host.name)).all()

    async def one(host: Host):
        try:
            data = await tunnels.request(host, "GET", "/demos", timeout=30)
            return {"host_id": host.id, "host": host.name, "demos": data["demos"], "retention_days": host.demo_retention_days}
        except (AgentUnavailable, httpx.HTTPError) as error:
            return {"host_id": host.id, "host": host.name, "demos": [], "error": str(error),
                    "retention_days": host.demo_retention_days}
    return {"hosts": await asyncio.gather(*(one(h) for h in hosts))}


DEMO_PART = re.compile(r"^[A-Za-z0-9_\-.+#]+$")  # "#" from hostnames like "OpenTDM #3"


@router.get("/hosts/{host_id}/demos/{server}/{name}")
async def download_demo(host_id: int, server: str, name: str, db: Session = Depends(session)):
    host = _host(db, host_id)
    if not DEMO_PART.fullmatch(server) or not DEMO_PART.fullmatch(name):
        raise HTTPException(422, "invalid demo name")
    try:
        response = await tunnels.stream(host, "GET", f"/demos/{server}/{quote(name)}")
    except AgentUnavailable as error:
        raise HTTPException(502, str(error)) from error
    if response.status_code != 200:
        await response.aclose()
        await response.extensions["q2_client"].aclose()
        raise HTTPException(response.status_code, "demo not found")

    async def body():
        try:
            async for chunk in response.aiter_bytes():
                yield chunk
        finally:
            await response.aclose()
            await response.extensions["q2_client"].aclose()
    headers = {"Content-Disposition": f"attachment; filename=\"{name}\"; filename*=UTF-8''{quote(name)}"}
    if "content-length" in response.headers:
        headers["Content-Length"] = response.headers["content-length"]
    return StreamingResponse(body(), media_type="application/octet-stream", headers=headers)


@router.delete("/hosts/{host_id}/demos/{server}/{name}")
async def delete_demo(host_id: int, server: str, name: str, db: Session = Depends(session)):
    if not DEMO_PART.fullmatch(server) or not DEMO_PART.fullmatch(name):
        raise HTTPException(422, "invalid demo name")
    return await _agent(_host(db, host_id), "DELETE", f"/demos/{server}/{quote(name)}")


class Retention(BaseModel):
    demo_retention_days: int


@router.put("/hosts/{host_id}/retention")
async def set_retention(host_id: int, body: Retention, db: Session = Depends(session)):
    host = _host(db, host_id)
    if not 0 <= body.demo_retention_days <= 3650:
        raise HTTPException(422, "retention must be 0..3650 days (0 keeps demos forever)")
    await _agent(host, "PUT", "/settings", json=body.model_dump())
    host.demo_retention_days = body.demo_retention_days
    db.add(host)
    db.commit()
    return {"demo_retention_days": host.demo_retention_days}


# ---------- map lists (rotation / vote-only) ----------

def _list_kind(mod: str, path: str) -> str | None:
    if mod == "openffa" and path.startswith("mapcfg/") and path.endswith(".txt"):
        return "openffa"  # name [min max flags weight]; flag 1 = vote only
    if mod == "opentdm" and path == "maps.txt":
        return "plain"  # random start map list
    if mod == "opentdm" and path == "maplist.txt":
        return "opentdm"  # g_maplistfile: name [flags]; flag 1 = vote only (OpenTDM >= 1.1.1)
    return None


def _entries(kind: str, content: str) -> dict[str, str]:
    result = {}
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped or stripped[0] in "#/":
            continue
        parts = stripped.split()
        column = {"openffa": 3, "opentdm": 1}.get(kind)
        flags = int(parts[column]) if column and len(parts) > column and parts[column].lstrip("-").isdigit() else 0
        result[parts[0].lower()] = "vote" if flags & 1 else "rotation"
    return result


@router.get("/hosts/{host_id}/maplists")
async def maplists(host_id: int, db: Session = Depends(session)):
    from .models import ModFile

    host = _host(db, host_id)
    agent = await _agent(host, "GET", "/maps", timeout=60)
    http = set(agent["http"])
    lists = []
    rows = db.exec(select(ModFile).where((ModFile.host_id == None) | (ModFile.host_id == host_id))).all()  # noqa: E711
    used = {(s.mod, s.random_maps_file) for s in db.exec(select(Server).where(Server.host_id == host_id)).all()}
    for row in sorted(rows, key=lambda r: (r.mod, r.path)):
        kind = _list_kind(row.mod, row.path)
        if not kind:
            continue
        servers = []
        for server in db.exec(select(Server).where(Server.host_id == host_id, Server.mod == row.mod)).all():
            cvars, _ = render.resolve(state.server_spec(db, server))
            maps_file = cvars.get("g_maps_file", {}).get("value")
            maplist_file = cvars.get("g_maplistfile", {}).get("value")
            if ((kind == "openffa" and row.path == f"mapcfg/{maps_file}.txt") or (kind == "plain" and (row.mod, row.path) in used)
                    or (kind == "opentdm" and row.path == maplist_file)):
                servers.append(server.name)
        lists.append({"file_id": row.id, "mod": row.mod, "path": row.path, "kind": kind, "servers": sorted(servers),
                      "entries": _entries(kind, row.content)})
    maps = [{"name": name, "source": source, "http": name in http} for name, source in sorted(agent["game"].items())]
    return {"maps": maps, "lists": lists}


class MapListChange(BaseModel):
    map: str
    mode: str  # rotation | vote | none


@router.put("/maplists/{file_id}")
def change_maplist(file_id: int, body: MapListChange, db: Session = Depends(session)):
    from .models import ModFile

    row = db.get(ModFile, file_id)
    kind = _list_kind(row.mod, row.path) if row else None
    if not kind:
        raise HTTPException(404, "not a map list")
    name = body.map.strip().lower()
    if not re.fullmatch(r"[a-z0-9_\-+!.]{1,60}", name) or (kind == "opentdm" and not re.fullmatch(r"[a-z0-9_\-]+", name)):
        raise HTTPException(422, "invalid map name for this list")
    if body.mode not in ("rotation", "vote", "none") or (kind == "plain" and body.mode == "vote"):
        raise HTTPException(422, "invalid mode for this list")
    lines = [l for l in row.content.splitlines() if not (l.strip() and l.strip()[0] not in "#/" and l.split()[0].lower() == name)]
    if body.mode == "rotation":
        lines.append(name)
    elif body.mode == "vote":
        lines.append(f"{name} 1" if kind == "opentdm" else f"{name} 0 256 1")
    row.content = "\n".join(lines) + "\n"
    db.add(row)
    db.commit()
    return {"map": name, "mode": body.mode, "entries": len(_entries(kind, row.content))}


# ---------- demo upload to q2stats (Cloudflare R2) ----------

def _upload_creds(host: Host) -> dict:
    import json

    from . import secrets

    return json.loads(secrets.decrypt(host.demo_upload_enc)) if host.demo_upload_enc else {}


def demo_upload_servers(db: Session, host: Host) -> dict[str, str]:
    """server name -> prefix (its effective g_demo_hostname) for servers with upload_demos."""
    result = {}
    for server in db.exec(select(Server).where(Server.host_id == host.id, Server.upload_demos == True)).all():  # noqa: E712
        cvars, _ = render.resolve(state.server_spec(db, server))
        result[server.name] = cvars.get("g_demo_hostname", {}).get("value", "")
    return result


async def sync_demo_upload(db: Session, host: Host) -> dict:
    servers = demo_upload_servers(db, host)
    bad = [name for name, prefix in servers.items() if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", prefix)]
    if bad:
        raise HTTPException(422, f"set g_demo_hostname (letters, digits, '-', '_') on: {', '.join(bad)}")
    prefixes = list(servers.values())
    if len(set(prefixes)) != len(prefixes):
        raise HTTPException(422, "two servers share the same g_demo_hostname; q2stats needs a unique prefix per server")
    return await _agent(host, "PUT", "/settings", json={"demo_upload": {**_upload_creds(host), "servers": servers}})


class UploadCreds(BaseModel):
    endpoint: str = ""
    bucket: str = ""  # empty: q2stats' default bucket (q2demos)
    access_key_id: str = ""
    secret_access_key: str = ""


@router.put("/hosts/{host_id}/demo-upload")
async def set_demo_upload(host_id: int, body: UploadCreds, db: Session = Depends(session)):
    import json

    from . import secrets

    host = _host(db, host_id)
    creds = {k: v.strip() for k, v in body.model_dump().items()}
    bucket = creds.pop("bucket")
    if any(creds.values()) and not all(creds.values()):
        raise HTTPException(422, "fill in all three: endpoint, access key id and secret access key (or none to disable)")
    if creds["endpoint"] and not re.fullmatch(r"https://[A-Za-z0-9.-]+(:\d+)?(/\S*)?", creds["endpoint"]):
        raise HTTPException(422, "endpoint must be the https URL of the R2 account (from the bucket owner)")
    if bucket and not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket):
        raise HTTPException(422, "bucket must be 3-63 lowercase letters, digits, '.' or '-'")
    if bucket:
        creds["bucket"] = bucket
    host.demo_upload_enc = secrets.encrypt(json.dumps(creds)) if creds["endpoint"] else ""
    db.add(host)
    db.commit()
    await sync_demo_upload(db, host)
    return await demo_upload_status(host_id, db)


class UploadToggle(BaseModel):
    enabled: bool


@router.put("/servers/{server_id}/demo-upload")
async def set_server_demo_upload(server_id: int, body: UploadToggle, db: Session = Depends(session)):
    server = db.get(Server, server_id)
    if not server:
        raise HTTPException(404, "server not found")
    previous = server.upload_demos
    server.upload_demos = body.enabled
    db.add(server)
    db.commit()
    try:
        await sync_demo_upload(db, _host(db, server.host_id))
    except HTTPException:
        server.upload_demos = previous
        db.add(server)
        db.commit()
        raise
    return {"upload_demos": server.upload_demos}


@router.get("/hosts/{host_id}/demo-upload")
async def demo_upload_status(host_id: int, db: Session = Depends(session)):
    host = _host(db, host_id)
    creds = _upload_creds(host)
    servers = []
    for server in db.exec(select(Server).where(Server.host_id == host_id).order_by(Server.port)).all():
        cvars, _ = render.resolve(state.server_spec(db, server))
        servers.append({"id": server.id, "name": server.name, "upload_demos": server.upload_demos, "q2stats": server.q2stats,
                        "prefix": cvars.get("g_demo_hostname", {}).get("value", "")})
    try:
        agent = await tunnels.request(host, "GET", "/uploads", timeout=30)
    except (AgentUnavailable, httpx.HTTPError) as error:
        agent = {"error": str(error)}
    return {"configured": bool(creds), "endpoint": creds.get("endpoint", ""),
            "bucket": creds.get("bucket", "q2demos") if creds else "", "servers": servers, "agent": agent}
