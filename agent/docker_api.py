"""Minimal Docker Engine API client over the unix socket (no docker CLI needed)."""
from __future__ import annotations

import os

import httpx

SOCKET = os.environ.get("DOCKER_SOCKET", "/var/run/docker.sock")


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=SOCKET), base_url="http://docker", timeout=10)


async def containers(all_: bool = True) -> list[dict]:
    async with _client() as client:
        response = await client.get("/containers/json", params={"all": str(all_).lower()})
        response.raise_for_status()
        return response.json()


async def stats(container_id: str) -> dict:
    """One-shot stats (includes precpu_stats, so CPU % can be computed)."""
    async with _client() as client:
        response = await client.get(f"/containers/{container_id}/stats", params={"stream": "false"}, timeout=15)
        response.raise_for_status()
        return response.json()


def game_servers(items: list[dict]) -> list[dict]:
    """Containers that publish a UDP port: these are the game servers.

    The instance name is the compose service with the `quake2-` prefix removed,
    which matches both the old quake2-server deployment and the new one.
    """
    result = []
    for item in items:
        udp = sorted({p["PublicPort"] for p in item.get("Ports", []) if p.get("Type") == "udp" and p.get("PublicPort")})
        labels = item.get("Labels") or {}
        service = labels.get("com.docker.compose.service") or item["Names"][0].lstrip("/")
        if not udp and not service.startswith("quake2-"):
            continue
        result.append({
            "name": service.removeprefix("quake2-"),
            "container": item["Names"][0].lstrip("/"),
            "project": labels.get("com.docker.compose.project", ""),
            "image": item.get("Image", ""),
            "state": item.get("State", ""),
            "status": item.get("Status", ""),
            "port": udp[0] if udp else None,
            "managed": labels.get("q2.managed") == "true",
        })
    return sorted(result, key=lambda s: (s["port"] or 0, s["name"]))
