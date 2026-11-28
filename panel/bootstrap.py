"""Install or upgrade the agent on a host over SSH (one-off; everything else goes through the agent)."""
from __future__ import annotations

import io
import tarfile
from datetime import datetime, timezone

from . import secrets
from .config import PROJECT_ROOT
from .models import Host
from .tunnels import AgentUnavailable, connect

REMOTE_DIR = "/tmp/q2-agent-bootstrap"


def agent_bundle() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for package in ("agent", "q2lib"):
            for path in sorted((PROJECT_ROOT / package).rglob("*")):
                if path.is_file() and "__pycache__" not in path.parts:
                    tar.add(path, arcname=str(path.relative_to(PROJECT_ROOT)))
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
