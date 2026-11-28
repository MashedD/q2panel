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
            candidates.append("maps.txt")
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


DEMO_PART = re.compile(r"^[A-Za-z0-9_\-.+]+$")


@router.get("/hosts/{host_id}/demos/{server}/{name}")
async def download_demo(host_id: int, server: str, name: str, db: Session = Depends(session)):
    host = _host(db, host_id)
    if not DEMO_PART.fullmatch(server) or not DEMO_PART.fullmatch(name):
        raise HTTPException(422, "invalid demo name")
    try:
        response = await tunnels.stream(host, "GET", f"/demos/{server}/{name}")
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
    headers = {"Content-Disposition": f'attachment; filename="{name}"'}
    if "content-length" in response.headers:
        headers["Content-Length"] = response.headers["content-length"]
    return StreamingResponse(body(), media_type="application/octet-stream", headers=headers)


@router.delete("/hosts/{host_id}/demos/{server}/{name}")
async def delete_demo(host_id: int, server: str, name: str, db: Session = Depends(session)):
    if not DEMO_PART.fullmatch(server) or not DEMO_PART.fullmatch(name):
        raise HTTPException(422, "invalid demo name")
    return await _agent(_host(db, host_id), "DELETE", f"/demos/{server}/{name}")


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
