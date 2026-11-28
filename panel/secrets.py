"""Encryption at rest for secrets stored in the panel database."""
from __future__ import annotations

import os
import secrets as pysecrets
from functools import cache

from cryptography.fernet import Fernet

from . import config


@cache
def _fernet() -> Fernet:
    key_file = config.KEY_FILE
    if not key_file.exists():
        key_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(Fernet.generate_key())
    return Fernet(key_file.read_bytes().strip())


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(value: str) -> str:
    return _fernet().decrypt(value.encode()).decode()


def generate(nbytes: int = 24) -> str:
    """Hex secret: safe inside quoted Quake 2 cvars and rcon packets."""
    return pysecrets.token_hex(nbytes)
