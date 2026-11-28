"""Out-of-band UDP `status` query (ported from quake2-server scripts/q2_remote.py)."""
from __future__ import annotations

import re
import socket
from dataclasses import asdict, dataclass, field

OOB = b"\xff\xff\xff\xff"
PRINT = OOB + b"print\n"
_PLAYER = re.compile(r'^(-?\d+)\s+(\d+)\s+"(.*)"')


@dataclass
class Player:
    name: str
    frags: int
    ping: int


@dataclass
class ServerStatus:
    info: dict[str, str]
    players: list[Player] = field(default_factory=list)

    @property
    def mapname(self) -> str:
        return self.info.get("mapname", "")

    def to_dict(self) -> dict:
        data = asdict(self)
        data["mapname"] = self.mapname
        data["hostname"] = self.info.get("hostname", "")
        data["maxclients"] = int(self.info.get("maxclients", "0") or 0)
        return data


def _printable(text: str) -> str:
    # Quake 2 "high bit" coloured characters: strip the bit, drop control chars.
    return "".join(c for c in (chr(ord(ch) & 0x7F) for ch in text) if c.isprintable())


def parse_status(data: bytes) -> ServerStatus:
    if not data.startswith(PRINT):
        raise ValueError("invalid game status response")
    lines = data[len(PRINT):].decode("latin-1").rstrip("\x00").splitlines()
    if not lines or not lines[0].startswith("\\"):
        raise ValueError("missing game server info")
    parts = lines[0][1:].split("\\")
    if len(parts) % 2:
        raise ValueError("malformed game server info")
    info = {k: _printable(v) for k, v in zip(parts[::2], parts[1::2])}
    if not info.get("mapname"):
        raise ValueError("game status does not include a map")
    players = []
    for line in lines[1:]:
        match = _PLAYER.match(line)
        if match:
            players.append(Player(_printable(match.group(3)), int(match.group(1)), int(match.group(2))))
    return ServerStatus(info, players)


def query(host: str, port: int, timeout: float = 1.5) -> ServerStatus:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as conn:
        conn.settimeout(timeout)
        conn.connect((host, port))
        conn.send(OOB + b"status\n")
        return parse_status(conn.recv(65535))
