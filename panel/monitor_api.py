"""Live logs, rcon console, restarts and history."""
from __future__ import annotations

import asyncio
import re

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from .deploy import _agent, _host
from .models import Host, session
from .tunnels import AgentUnavailable
from .tunnels import manager as tunnels

router = APIRouter(prefix="/api")
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")


def _name(name: str) -> str:
    if not NAME.fullmatch(name):
        raise HTTPException(422, "invalid server name")
    return name


@router.get("/hosts/{host_id}/servers/{name}/logs")
async def logs(host_id: int, name: str, offset: int | None = None, lines: int = 300, db: Session = Depends(session)):
    params = {"lines": lines} | ({"offset": offset} if offset is not None else {})
    return await _agent(_host(db, host_id), "GET", f"/servers/{_name(name)}/logs", params=params)


class RconBody(BaseModel):
    command: str


@router.post("/hosts/{host_id}/servers/{name}/rcon")
async def rcon(host_id: int, name: str, body: RconBody, db: Session = Depends(session)):
    command = body.command.strip()
    if not command or len(command) > 500 or "\n" in command:
        raise HTTPException(422, "one command per line, up to 500 characters")
    return await _agent(_host(db, host_id), "POST", f"/servers/{_name(name)}/rcon", json={"command": command})


class RestartBody(BaseModel):
    when: str = "now"


@router.post("/hosts/{host_id}/servers/{name}/restart")
async def restart(host_id: int, name: str, body: RestartBody, db: Session = Depends(session)):
    if body.when not in ("now", "empty"):
        raise HTTPException(422, "when must be now or empty")
    return await _agent(_host(db, host_id), "POST", f"/servers/{_name(name)}/restart", json=body.model_dump())


@router.get("/history")
async def history(db: Session = Depends(session)):
    hosts = db.exec(select(Host).order_by(Host.name)).all()

    async def one(host: Host):
        try:
            return {"host_id": host.id, "host": host.name, **await tunnels.request(host, "GET", "/history")}
        except (AgentUnavailable, httpx.HTTPError) as error:
            return {"host_id": host.id, "host": host.name, "points": [], "error": str(error)}
    return {"hosts": await asyncio.gather(*(one(h) for h in hosts))}
