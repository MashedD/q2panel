"""UDP rcon client (ported from quake2-server scripts/q2_live.py)."""
from __future__ import annotations

import re
import socket

from .status import OOB, PRINT

_SAFE_PASSWORD = re.compile(r"^[!#-~]+$")  # printable ASCII without space or double quote


class RconError(Exception):
    pass


def rcon(port: int, password: str, command: str, host: str = "127.0.0.1", timeout: float = 2.0) -> str:
    if not _SAFE_PASSWORD.fullmatch(password):
        raise RconError("rcon password contains unsupported characters")
    if any(c in command for c in "\r\n\x00") or not command.isascii():
        raise RconError("rcon command must be a single ASCII line")
    packet = OOB + b'rcon "' + password.encode() + b'" ' + command.encode() + b"\n"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as conn:
        conn.settimeout(timeout)
        conn.connect((host, port))
        conn.send(packet)
        response = conn.recv(65535)
    if not response.startswith(PRINT):
        raise RconError("invalid rcon response")
    output = response[len(PRINT):].decode("latin-1").rstrip("\x00")
    lowered = output.lower()
    if "bad rcon_password" in lowered:
        raise RconError("rcon authentication failed")
    if "this command is not permitted" in lowered:
        raise RconError("rcon credential does not permit this command")
    return output
