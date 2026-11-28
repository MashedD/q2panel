"""Install or upgrade the agent on a host over SSH (one-off; everything else goes through the agent)."""
from __future__ import annotations

import hashlib
import io
import tarfile
from datetime import datetime, timezone

from . import secrets
from .config import PROJECT_ROOT
from .models import Host
from .tunnels import AgentUnavailable, connect

REMOTE_DIR = "/tmp/q2-agent-bootstrap"


def _agent_files() -> list:
    return [path for package in ("agent", "q2lib") for path in sorted((PROJECT_ROOT / package).rglob("*"))
            if path.is_file() and "__pycache__" not in path.parts and path.name != "VERSION"]


def agent_version() -> str:
    """Version of the agent code in this checkout: base version + hash of its files."""
    from agent import BASE_VERSION

    digest = hashlib.sha256()
    for path in _agent_files():
        digest.update(str(path.relative_to(PROJECT_ROOT)).encode() + b"\0" + path.read_bytes())
    return f"{BASE_VERSION}+{digest.hexdigest()[:8]}"


def agent_bundle() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for path in _agent_files():
            tar.add(path, arcname=str(path.relative_to(PROJECT_ROOT)))
        stamp = agent_version().encode() + b"\n"
        info = tarfile.TarInfo("agent/VERSION")
        info.size = len(stamp)
        tar.addfile(info, io.BytesIO(stamp))
    return buffer.getvalue()


async def bootstrap(host: Host) -> tuple[str, str]:
    """Returns (log output, encrypted token). Reuses the existing token on upgrade."""
    token = secrets.decrypt(host.agent_token_enc) if host.agent_token_enc else secrets.generate(32)
    conn = await connect(host)
    async with conn:
        await conn.run(f"rm -rf {REMOTE_DIR} && mkdir -m 700 {REMOTE_DIR}", check=True)
        async with conn.start_sftp_client() as sftp:
            async with sftp.open(f"{REMOTE_DIR}/bundle.tar.gz", "wb") as handle:
                await handle.write(agent_bundle())
            async with sftp.open(f"{REMOTE_DIR}/bootstrap.sh", "wb") as handle:
                await handle.write((PROJECT_ROOT / "agent" / "bootstrap.sh").read_bytes())
        result = await conn.run(
            f"sudo -n bash {REMOTE_DIR}/bootstrap.sh {REMOTE_DIR}/bundle.tar.gz; rc=$?; rm -rf {REMOTE_DIR}; exit $rc",
            input=token + "\n",
            timeout=900,
        )
    output = (result.stdout or "") + (result.stderr or "")
    if result.exit_status != 0:
        if "a password is required" in output:
            output += "\nThe SSH user needs passwordless sudo for bootstrap."
        raise AgentUnavailable(f"bootstrap failed (exit {result.exit_status}):\n{output}")
    host.bootstrapped_at = datetime.now(timezone.utc)
    return output, secrets.encrypt(token)
