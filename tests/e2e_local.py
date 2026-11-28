"""End-to-end check of the agent against the local Docker daemon (not collected by pytest).

    uv run python tests/e2e_local.py

Runs a real agent on 127.0.0.1:7171 with a temporary root, a fake q2proded image,
and a "legacy" container, then exercises: apply (with a port blocked by legacy),
takeover (incl. demo copy), give back, and cleanup.
"""
from __future__ import annotations

import base64
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))

from panel import render  # noqa: E402
from q2lib import status  # noqa: E402

TOKEN = secrets.token_hex(32)
AGENT = "http://127.0.0.1:7171"
H = {"Authorization": f"Bearer {TOKEN}"}
PORTS = {"e2effa1": 28913, "e2effa2": 28914}
LEGACY = "e2e-legacy-ffa2"


def fake_dockerfile() -> str:
    script = base64.b64encode((ROOT_DIR / "tests/fake/q2proded.py").read_bytes()).decode()
    return f"""FROM python:3.12-slim-bookworm
RUN groupadd -g 10001 quake2 && useradd -u 10001 -g quake2 -d /q2pro-server -m quake2
WORKDIR /q2pro-server
RUN echo {script} | base64 -d > q2proded.py \\
 && printf '#!/bin/sh\\nexec python3 /q2pro-server/q2proded.py "$@"\\n' > q2proded && chmod +x q2proded \\
 && mkdir -p baseq2 openffa/logs openffa/demos openffa/highscores && chown -R quake2:quake2 /q2pro-server
USER quake2
"""


def sh(*args, check=True):
    return subprocess.run(args, check=check, capture_output=True, text=True)


def wait_job(client, job):
    while job["status"] == "running":
        time.sleep(1)
        job = client.get(f"/jobs/{job['id']}").json()
    print("\n".join("    " + line for line in job["log"]))
    assert job["status"] == "ok", job
    return job["result"]


def hostname(port):
    for _ in range(20):
        try:
            return status.query("127.0.0.1", port).info["hostname"]
        except OSError:
            time.sleep(0.5)
    raise AssertionError(f"nothing answers on {port}")


def server(name, host_name):
    return render.ServerSpec(name, "openffa", PORTS[name], layers={"server": {"cvars": {
        "hostname": {"value": host_name, "flag": "set"}}, "commands": []}}, secrets={"rcon_password": "e2e"})


def main():
    tmp = Path(tempfile.mkdtemp(prefix="q2e2e-"))
    versions = {"q2pro": "e2e-" + secrets.token_hex(4)}
    image = render.image_spec(versions) | {"dockerfile": fake_dockerfile()}
    (tmp / "build").mkdir()
    (tmp / "build/Dockerfile").write_text(image["dockerfile"])
    print(f"building fake image {image['tag']}")
    sh("docker", "build", "-q", "-t", image["tag"], str(tmp / "build"))

    legacy_demos = tmp / "legacy-demos"
    legacy_demos.mkdir()
    (legacy_demos / "old.mvd2").write_text("demo")
    legacy_demos.chmod(0o777)
    sh("docker", "rm", "-f", LEGACY, check=False)
    sh("docker", "run", "-d", "--name", LEGACY, "-l", "com.docker.compose.project=quake2-e2e",
       "-l", "com.docker.compose.service=quake2-e2effa2", "-p", "28914:28914/udp",
       "-v", f"{legacy_demos}:/q2pro-server/openffa/demos", image["tag"], "./q2proded", "+set", "game", "openffa",
       "+set", "net_port", "28914")
    assert hostname(28914) == "unknown"

    root = tmp / "root"
    agent = subprocess.Popen([sys.executable, "-m", "agent.main"], cwd=ROOT_DIR, env={
        **os.environ, "Q2_ROOT": str(root), "Q2_AGENT_TOKEN": TOKEN, "Q2_AGENT_PORT": "7171"})
    client = httpx.Client(base_url=AGENT, headers=H, timeout=30)
    try:
        for _ in range(50):
            try:
                client.get("/health").raise_for_status()
                break
            except httpx.HTTPError:
                time.sleep(0.2)

        host = render.HostSpec("local", [server("e2effa1", "E2E one"), server("e2effa2", "E2E two")],
                               {"openffa": {"motd/motd.txt": "hello\n"}}, versions)
        files = render.bundle(host)

        print("apply #1 (e2effa2's port is held by the legacy container)")
        result = wait_job(client, client.post("/apply", json={"files": files, "revision": "1", "image": image}).json())
        assert result["started"] == ["quake2-e2effa1"] and "quake2-e2effa2" in result["blocked"], result
        assert hostname(28913) == "E2E one"
        assert client.get("/files").json()["files"]["servers/e2effa1/server.cfg"]["content"] == files["servers/e2effa1/server.cfg"]

        print("apply #2 with a changed hostname recreates only e2effa1")
        host.servers[0] = server("e2effa1", "E2E one v2")
        files = render.bundle(host)
        result = wait_job(client, client.post("/apply", json={"files": files, "revision": "2", "image": image}).json())
        assert result["started"] == ["quake2-e2effa1"], result
        assert hostname(28913) == "E2E one v2"

        legacy = client.get("/legacy").json()["servers"]
        assert [s["name"] for s in legacy] == ["e2effa2"], legacy

        print("takeover e2effa2")
        result = wait_job(client, client.post("/legacy/takeover", json={"names": ["e2effa2"]}).json())
        assert result["done"] == ["e2effa2"], result
        assert hostname(28914) == "E2E two"
        assert (root / "state/e2effa2/demos/old.mvd2").read_text() == "demo"
        assert sh("docker", "inspect", "-f", "{{.State.Running}}", LEGACY).stdout.strip() == "false"

        print("give back e2effa2")
        wait_job(client, client.post("/legacy/giveback", json={"names": ["e2effa2"]}).json())
        assert hostname(28914) == "unknown"

        deployment = client.get("/deployment").json()
        assert deployment["revision"] == "2" and "quake2-e2effa1" in deployment["services"]
        print("E2E OK")
    finally:
        client.close()
        agent.terminate()
        subprocess.run(["docker", "compose", "-p", "q2", "-f", str(root / "compose.yml"), "--env-file", str(root / ".env"),
                        "down"], capture_output=True)
        sh("docker", "rm", "-f", LEGACY, check=False)


if __name__ == "__main__":
    main()
