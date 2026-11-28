"""Alerts sent by the agent itself (so they work while the panel is closed).

Evaluated after every minute sample: a server that stops answering for 3 samples,
its recovery, and low disk space. Sent to a Discord-compatible webhook
(`{"content": ...}`), configured per host in the panel.
"""
from __future__ import annotations

import re
import shutil
import socket

import httpx

from . import runtime

DOWN_AFTER = 3  # consecutive failed samples (minutes)
DISK_MIN_FREE = 0.10
WEBHOOK = re.compile(r"^https://[A-Za-z0-9.-]+(:\d+)?/[^\s]*$")

_failures: dict[str, int] = {}
_down: set[str] = set()
_disk_low = False


async def send(text: str) -> bool:
    url = runtime.settings().get("alert_webhook") or ""
    if not WEBHOOK.fullmatch(url):
        return False
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(url, json={"content": f"**{socket.gethostname()}**: {text}"})
        return response.status_code < 300
    except httpx.HTTPError:
        return False


async def evaluate(point: dict) -> list[str]:
    """Compare the newest sample with the previous state; returns the messages sent."""
    global _disk_low
    messages = []
    pending = runtime._pending()
    for name, players in point.get("players", {}).items():
        if players is None and f"quake2-{name}" not in pending:
            _failures[name] = _failures.get(name, 0) + 1
            if _failures[name] == DOWN_AFTER and name not in _down:
                _down.add(name)
                messages.append(f"🔴 {name} has not answered for {DOWN_AFTER} minutes")
        else:
            _failures[name] = 0
            if name in _down:
                _down.discard(name)
                messages.append(f"🟢 {name} is back online")
    disk = shutil.disk_usage(runtime.ROOT if runtime.ROOT.exists() else "/")
    low = disk.free / disk.total < DISK_MIN_FREE
    if low and not _disk_low:
        messages.append(f"⚠️ disk almost full: {disk.free / 2**30:.1f} GB free of {disk.total / 2**30:.0f} GB")
    _disk_low = low
    for message in messages:
        await send(message)
    return messages
