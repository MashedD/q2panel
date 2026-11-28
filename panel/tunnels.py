"""SSH connections to hosts and local port-forwards to each host's agent."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

import asyncssh
import httpx

from . import secrets
from .config import AGENT_REMOTE_PORT
from .models import Host


class AgentUnavailable(Exception):
    pass


@dataclass
class _Tunnel:
    conn: asyncssh.SSHClientConnection
    listener: asyncssh.SSHListener
    local_port: int


def ssh_options(host: Host) -> dict:
    options: dict = {"host": host.address, "port": host.ssh_port, "username": host.ssh_user, "keepalive_interval": 30}
    if host.ssh_key_path:
        options["client_keys"] = [str(Path(host.ssh_key_path).expanduser())]
    return options


async def connect(host: Host) -> asyncssh.SSHClientConnection:
    try:
        return await asyncio.wait_for(asyncssh.connect(**ssh_options(host)), timeout=15)
    except asyncssh.HostKeyNotVerifiable as error:
        raise AgentUnavailable(
            f"unknown SSH host key for {host.address}: connect once with `ssh {host.ssh_user}@{host.address}` to trust it"
        ) from error
    except (OSError, asyncssh.Error, asyncio.TimeoutError) as error:
        raise AgentUnavailable(f"SSH to {host.address} failed: {error}") from error


class TunnelManager:
    def __init__(self) -> None:
        self._tunnels: dict[int, _Tunnel] = {}
        self._locks: dict[int, asyncio.Lock] = {}

    async def _tunnel(self, host: Host) -> _Tunnel:
        async with self._locks.setdefault(host.id, asyncio.Lock()):
            tunnel = self._tunnels.get(host.id)
            if tunnel and not tunnel.conn.is_closed():
                return tunnel
            conn = await connect(host)
            listener = await conn.forward_local_port("127.0.0.1", 0, "127.0.0.1", AGENT_REMOTE_PORT)
            tunnel = _Tunnel(conn, listener, listener.get_port())
            self._tunnels[host.id] = tunnel
            return tunnel

    def drop(self, host_id: int) -> None:
        tunnel = self._tunnels.pop(host_id, None)
        if tunnel:
            tunnel.listener.close()
            tunnel.conn.close()

    async def close(self) -> None:
        for host_id in list(self._tunnels):
            self.drop(host_id)

    def connected(self, host_id: int) -> bool:
        tunnel = self._tunnels.get(host_id)
        return bool(tunnel and not tunnel.conn.is_closed())

    async def stream(self, host: Host, method: str, path: str, timeout: float = 600, **kwargs) -> httpx.Response:
        """Open a streaming request to the agent (large uploads/downloads). Caller must aclose() the response."""
        if not host.agent_token_enc:
            raise AgentUnavailable("agent not installed on this host yet (run Bootstrap)")
        tunnel = await self._tunnel(host)
        client = httpx.AsyncClient(base_url=f"http://127.0.0.1:{tunnel.local_port}", timeout=timeout)
        request = client.build_request(method, path, headers={"Authorization": f"Bearer {secrets.decrypt(host.agent_token_enc)}"}, **kwargs)
        try:
            response = await client.send(request, stream=True)
        except httpx.TransportError as error:
            await client.aclose()
            self.drop(host.id)
            raise AgentUnavailable(f"agent on {host.name} not reachable: {error}") from error
        response.extensions["q2_client"] = client
        return response

    async def request(self, host: Host, method: str, path: str, timeout: float = 15, **kwargs) -> dict:
        if not host.agent_token_enc:
            raise AgentUnavailable("agent not installed on this host yet (run Bootstrap)")
        token = secrets.decrypt(host.agent_token_enc)
        for attempt in (1, 2):
            tunnel = await self._tunnel(host)
            try:
                async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{tunnel.local_port}", timeout=timeout) as client:
                    response = await client.request(method, path, headers={"Authorization": f"Bearer {token}"}, **kwargs)
            except httpx.TransportError as error:
                # Stale SSH connection: rebuild the tunnel once before giving up.
                self.drop(host.id)
                if attempt == 2:
                    raise AgentUnavailable(f"agent on {host.name} not reachable: {error}") from error
                continue
            if response.status_code == 401:
                raise AgentUnavailable("agent rejected the token (rerun Bootstrap)")
            response.raise_for_status()
            return response.json()
        raise AssertionError("unreachable")


manager = TunnelManager()
