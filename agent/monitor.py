"""Logs, rcon, per-container metrics and a 24 h history of players and resource use."""
from __future__ import annotations

import asyncio
import collections
import json
import re
import time
from pathlib import Path

from q2lib import cfg
from q2lib import rcon as q2rcon
from q2lib import status as q2status

from . import docker_api, runtime

SERVER_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
HISTORY: collections.deque = collections.deque(maxlen=24 * 60)  # one sample per minute
MAX_CHUNK = 256 * 1024


def _service(name: str) -> dict:
    if not SERVER_NAME.fullmatch(name):
        raise ValueError("invalid server name")
    service = runtime.desired_services().get(f"quake2-{name}")
    if not service:
        raise FileNotFoundError(f"{name} is not deployed")
    return service


# ---------- logs ----------

def log_file(name: str) -> Path | None:
    port = runtime._udp_port(_service(name))
    logs = runtime.ROOT / "state" / name / "logs"
    preferred = logs / f"{port}.log"
    if preferred.is_file():
        return preferred
    candidates = sorted(logs.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True) if logs.is_dir() else []
    return candidates[0] if candidates else None


def read_log(name: str, offset: int | None, lines: int = 200) -> dict:
    """Without offset: the last `lines` lines. With offset: everything appended since (capped)."""
    path = log_file(name)
    if not path:
        return {"file": None, "offset": 0, "text": "", "reset": False}
    size = path.stat().st_size
    reset = offset is not None and offset > size  # rotated or truncated
    with path.open("rb") as handle:
        if offset is None or reset:
            start = max(0, size - MAX_CHUNK)
            handle.seek(start)
            data = handle.read()
            text = data.decode("latin-1")
            if start:
                text = text.split("\n", 1)[-1]
            text = "\n".join(text.splitlines()[-lines:]) + ("\n" if text else "")
        else:
            handle.seek(offset)
            data = handle.read(MAX_CHUNK)
            size = offset + len(data)
            text = data.decode("latin-1")
    # Quake 2 high-bit "green" characters -> plain ASCII.
    text = "".join(chr(ord(c) & 0x7F) if ord(c) > 127 else c for c in text)
    return {"file": path.name, "offset": size, "text": text, "reset": reset}


# ---------- rcon ----------

def rcon_password(name: str) -> str:
    path = runtime.ROOT / "servers" / name / "secrets.cfg"
    if not path.is_file():
        raise FileNotFoundError(f"{name} has no secrets.cfg")
    evaluation = cfg.evaluate("s", lambda n: path.read_text() if n == "s" else None, lambda _: False)
    value = evaluation.cvars.get("rcon_password")
    if not value or not value.value:
        raise ValueError(f"{name} has no rcon_password")
    return value.value


async def run_rcon(name: str, command: str) -> str:
    port = runtime._udp_port(_service(name))
    password = rcon_password(name)
    return await asyncio.to_thread(q2rcon.rcon, port, password, command, "127.0.0.1", 3.0)


# ---------- metrics ----------

def _cpu_percent(stats: dict) -> float | None:
    try:
        cpu = stats["cpu_stats"]["cpu_usage"]["total_usage"] - stats["precpu_stats"]["cpu_usage"]["total_usage"]
        system = stats["cpu_stats"]["system_cpu_usage"] - stats["precpu_stats"]["system_cpu_usage"]
        cpus = stats["cpu_stats"].get("online_cpus") or len(stats["cpu_stats"]["cpu_usage"].get("percpu_usage") or [1])
        return round(cpu / system * cpus * 100, 1) if system > 0 else 0.0
    except (KeyError, TypeError):
        return None


async def container_metrics() -> dict[str, dict]:
    """server name -> {cpu (% of one core), mem (bytes), mem_limit} for our running containers."""
    items = [i for i in await docker_api.containers(all_=False)
             if (i.get("Labels") or {}).get("com.docker.compose.project") == runtime.PROJECT]

    async def one(item):
        stats = await docker_api.stats(item["Id"])
        memory = stats.get("memory_stats", {})
        used = memory.get("usage", 0) - (memory.get("stats", {}) or {}).get("inactive_file", 0)
        name = (item.get("Labels") or {}).get("q2.server") or item["Names"][0].lstrip("/")
        return name, {"cpu": _cpu_percent(stats), "mem": max(used, 0), "mem_limit": memory.get("limit")}
    results = await asyncio.gather(*(one(i) for i in items), return_exceptions=True)
    return dict(r for r in results if not isinstance(r, BaseException))


async def sample() -> dict:
    metrics = await container_metrics()
    players = {}
    for service_name, service in runtime.desired_services().items():
        name = service_name.removeprefix("quake2-")
        try:
            result = await asyncio.to_thread(q2status.query, "127.0.0.1", runtime._udp_port(service), 1.0)
            players[name] = len([p for p in result.players if not p.name.startswith("[MVD")])
        except (OSError, ValueError):
            players[name] = None
    load = Path("/proc/loadavg").read_text().split()[0]
    point = {"t": int(time.time()), "load": float(load), "players": players,
             "cpu": {k: v["cpu"] for k, v in metrics.items()}, "mem": {k: v["mem"] for k, v in metrics.items()}}
    HISTORY.append(point)
    return point


def _history_file() -> Path:
    return runtime.STATE / "history.json"


def load_history() -> None:
    try:
        cutoff = time.time() - 24 * 3600
        HISTORY.extend(p for p in json.loads(_history_file().read_text()) if p["t"] > cutoff)
    except (OSError, ValueError, KeyError, TypeError):
        pass


def save_history() -> None:
    runtime.STATE.mkdir(parents=True, exist_ok=True)
    tmp = _history_file().with_suffix(".tmp")
    tmp.write_text(json.dumps(list(HISTORY)))
    tmp.replace(_history_file())


async def sampler() -> None:
    load_history()
    while True:
        try:
            point = await sample()
            save_history()
            from . import alerts

            await alerts.evaluate(point)
        except Exception:  # keep sampling even if Docker hiccups
            pass
        await asyncio.sleep(60)
