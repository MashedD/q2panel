"""Long-running agent operations: jobs, apply, image builds, legacy takeover."""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from q2lib import cfg
from q2lib import status as q2status

from . import docker_api, firewall

ROOT = Path(os.environ.get("Q2_ROOT", "/opt/q2"))
STATE = ROOT / ".q2"
PROJECT = "q2"
GAME_UID = 10001
MANAGED_PATH = re.compile(
    r"^(compose\.yml|\.env|games/[a-z0-9_-]+/(?!\.)[A-Za-z0-9_\-./]+|servers/[a-z0-9-]+/(server|secrets|reset)\.cfg)$"
)
SECRET_FILE = re.compile(r"^servers/[a-z0-9-]+/secrets\.cfg$")


# ---------- jobs ----------

@dataclass
class Job:
    id: str
    kind: str
    status: str = "running"  # running | ok | failed
    log: list[str] = field(default_factory=list)
    result: dict = field(default_factory=dict)
    started: float = field(default_factory=time.time)

    def say(self, line: str) -> None:
        self.log.append(line.rstrip())
        del self.log[:-2000]

    def view(self) -> dict:
        return {"id": self.id, "kind": self.kind, "status": self.status, "log": self.log, "result": self.result,
                "started": self.started}


JOBS: dict[str, Job] = {}
_LOCK = asyncio.Lock()  # one mutating job at a time per host


def start_job(kind: str, work) -> Job:
    job = Job(secrets.token_hex(8), kind)
    JOBS[job.id] = job
    for old in sorted(JOBS.values(), key=lambda j: j.started)[:-50]:
        JOBS.pop(old.id, None)

    async def runner():
        async with _LOCK:
            try:
                job.result = await work(job) or {}
                job.status = "ok"
            except Exception as error:  # surfaced to the panel in the job log
                job.say(f"ERROR: {error}")
                job.status = "failed"
    asyncio.get_running_loop().create_task(runner())
    return job


async def run(job: Job | None, *args: str, check: bool = True, quiet: bool = False,
              env: dict[str, str] | None = None) -> tuple[int, str]:
    """Run a command; `env` adds variables (used for credentials, which must never be in argv)."""
    if job and not quiet:
        job.say("$ " + " ".join(args))
    process = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                                   env={**os.environ, **env} if env else None)
    output = []
    assert process.stdout
    async for raw in process.stdout:
        line = raw.decode(errors="replace").rstrip()
        output.append(line)
        if job and not quiet:
            job.say(line)
    code = await process.wait()
    if check and code != 0:
        raise RuntimeError(f"{args[0]} {args[1] if len(args) > 1 else ''} exited with {code}")
    return code, "\n".join(output)


def compose_args(*args: str) -> list[str]:
    return ["docker", "compose", "-p", PROJECT, "-f", str(ROOT / "compose.yml"), "--env-file", str(ROOT / ".env"), *args]


# ---------- apply ----------

def _write_atomic(path: Path, content: str, mode: int, uid: int | None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w") as handle:
        handle.write(content)
    os.chmod(tmp, mode)
    if uid is not None and os.geteuid() == 0:
        os.chown(tmp, uid, uid)
    os.replace(tmp, path)


def _manifest() -> dict:
    path = STATE / "manifest.json"
    return json.loads(path.read_text()) if path.exists() else {"files": [], "revision": None}


def write_files(files: dict[str, str], revision: str | None, job: Job | None = None) -> dict:
    """Write the bundle, delete managed files that are no longer in it."""
    for path in files:
        if not MANAGED_PATH.fullmatch(path) or ".." in path.split("/"):
            raise ValueError(f"refusing to write unmanaged path {path!r}")
    previous = set(_manifest()["files"])
    changed = []
    for path, content in files.items():
        target = ROOT / path
        if target.exists() and target.read_text(errors="replace") == content:
            continue
        secret = bool(SECRET_FILE.fullmatch(path))
        _write_atomic(target, content, 0o600 if secret else 0o644, GAME_UID if secret else None)
        changed.append(path)
    removed = sorted(previous - set(files))
    for path in removed:
        (ROOT / path).unlink(missing_ok=True)
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / "manifest.json").write_text(json.dumps({"files": sorted(files), "revision": revision}, indent=1))
    if job:
        job.say(f"files: {len(changed)} written, {len(removed)} removed, {len(files) - len(changed)} unchanged")
    return {"changed": changed, "removed": removed}


def desired_services() -> dict[str, dict]:
    path = ROOT / "compose.yml"
    return json.loads(path.read_text())["services"] if path.exists() else {}


def _udp_port(service: dict) -> int:
    return int(service["ports"][0].split(":", 1)[0])


def published_ports(services: dict[str, dict]) -> list[tuple[str, int]]:
    """(protocol, host port) of every port our services publish, for the firewall."""
    out = set()
    for service in services.values():
        for spec in service.get("ports", []):
            port, _, proto = spec.partition("/")
            out.add((proto or "tcp", int(port.split(":", 1)[0])))
    return sorted(out)


def prepare_dirs(services: dict[str, dict]) -> None:
    """Create bind-mount sources (state dirs owned by the game user, data/baseq2)."""
    (ROOT / "data" / "baseq2").mkdir(parents=True, exist_ok=True)
    for service in services.values():
        for volume in service.get("volumes", []):
            source = volume.split(":", 1)[0]
            if source.startswith("./state/"):
                path = ROOT / source[2:]
                path.mkdir(parents=True, exist_ok=True)
                if os.geteuid() == 0:
                    os.chown(path, GAME_UID, GAME_UID)
                    os.chown(path.parent, GAME_UID, GAME_UID)
                else:  # development runs without root: let the game user write anyway
                    path.chmod(0o777)


async def players_on(port: int) -> int | None:
    try:
        result = await asyncio.to_thread(q2status.query, "127.0.0.1", port, 1.0)
        # Q2PRO's MVD dummy observer shows up as a client; it is not a player.
        return len([p for p in result.players if not p.name.startswith("[MVD")])
    except (OSError, ValueError):
        return None


async def service_states() -> dict[str, dict]:
    """Running state of our services and which ports legacy containers hold."""
    items = await docker_api.containers()
    ours, legacy_ports = {}, {}
    for item in items:
        labels = item.get("Labels") or {}
        service = labels.get("com.docker.compose.service", "")
        if labels.get("com.docker.compose.project") == PROJECT:
            ours[service] = {"state": item["State"], "hash": labels.get("q2.config-hash"), "id": item["Id"]}
        elif item["State"] == "running":
            for port in item.get("Ports", []):
                if port.get("Type") == "udp" and port.get("PublicPort"):
                    legacy_ports[port["PublicPort"]] = item["Names"][0].lstrip("/")
    return {"ours": ours, "legacy_ports": legacy_ports}


def _pending() -> dict:
    path = STATE / "pending.json"
    return json.loads(path.read_text()) if path.exists() else {}


def _save_pending(pending: dict) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / "pending.json").write_text(json.dumps(pending, indent=1))


async def converge(job: Job | None, policy: str) -> dict:
    """Start or recreate services whose config changed.

    policy: "when-empty" defers busy servers until they are empty, "force" restarts them now.
    Services whose UDP port is held by a legacy container are skipped until takeover.
    """
    services = desired_services()
    states = await service_states()
    now, deferred, blocked = [], {}, {}
    for name, service in services.items():
        port = _udp_port(service)
        current = states["ours"].get(name)
        wanted = service.get("labels", {}).get("q2.config-hash")
        if current and current["state"] == "running" and current["hash"] == wanted:
            continue
        if port in states["legacy_ports"]:
            blocked[name] = states["legacy_ports"][port]
            continue
        if current and current["state"] == "running" and policy != "force":
            players = await players_on(port)
            if players:
                deferred[name] = {"players": players, "since": time.time()}
                continue
        now.append(name)
    orphans = [s for s in states["ours"] if s not in services]
    if now or orphans:
        await run(job, *compose_args("up", "-d", "--remove-orphans", *now))
    elif job:
        job.say("no service needs a (re)start")
    pending = {k: v for k, v in _pending().items() if k in services and k not in now}
    pending.update(deferred)
    _save_pending(pending)
    for name, info in deferred.items():
        job and job.say(f"{name}: {info['players']} player(s) online, restart deferred until it is empty")
    for name, holder in blocked.items():
        job and job.say(f"{name}: port held by legacy container {holder}; use Take over")
    return {"started": now, "deferred": sorted(pending), "blocked": blocked, "removed": orphans}


def settings() -> dict:
    path = STATE / "settings.json"
    stored = json.loads(path.read_text()) if path.exists() else {}
    return {"demo_retention_days": 30, **stored}


def save_settings(values: dict) -> dict:
    STATE.mkdir(parents=True, exist_ok=True)
    merged = {**settings(), **values}
    (STATE / "settings.json").write_text(json.dumps(merged, indent=1))
    return merged


async def pending_watcher() -> None:
    """Restart deferred services as soon as they are empty."""
    tick = 0
    while True:
        await asyncio.sleep(20)
        tick += 1
        try:
            if tick % 3 == 1:  # keep our firewall hook first in DOCKER-USER
                await firewall.ensure(published_ports(desired_services()))
            if tick % 180 == 1:  # about hourly: demo retention
                from . import files

                await asyncio.to_thread(files.prune_demos, int(settings()["demo_retention_days"]))
            pending = _pending()
            if not pending or _LOCK.locked():
                continue
            services = desired_services()
            for name in list(pending):
                service = services.get(name)
                if not service:
                    pending.pop(name)
                    continue
                if not await players_on(_udp_port(service)):
                    action = "restart" if pending[name].get("restart") else "up"
                    args = compose_args("restart", name) if action == "restart" else compose_args("up", "-d", name)
                    async with _LOCK:
                        await run(None, *args, check=False)
                    pending.pop(name)
            _save_pending(pending)
        except Exception:  # never let the watcher die
            continue


async def image_exists(tag: str) -> bool:
    code, _ = await run(None, "docker", "image", "inspect", tag, check=False, quiet=True)
    return code == 0


async def build_image(job: Job, tag: str, dockerfile: str, args: dict[str, str]) -> None:
    build = ROOT / "build"
    build.mkdir(parents=True, exist_ok=True)
    (build / "Dockerfile").write_text(dockerfile)
    command = ["docker", "build", "--pull", "-t", tag]
    for key, value in sorted(args.items()):
        if not re.fullmatch(r"[A-Z0-9_]+", key) or not re.fullmatch(r"[A-Za-z0-9._:/@+-]*", value):
            raise ValueError(f"bad build arg {key}")
        command += ["--build-arg", f"{key}={value}"]
    job.say(f"building {tag} (this takes a few minutes)")
    await run(job, *command, str(build))


async def apply(job: Job, body: dict) -> dict:
    image = body["image"]
    if not await image_exists(image["tag"]):
        await build_image(job, image["tag"], image["dockerfile"], image["args"])
    else:
        job.say(f"image {image['tag']} already present")
    write_files(body["files"], body.get("revision"), job)
    services = desired_services()
    prepare_dirs(services)
    for line in await firewall.ensure(published_ports(services)):
        job.say(line)
    result = await converge(job, body.get("policy", "when-empty"))
    await prune_images(job, image["tag"])
    return result


KEEP_OLD_IMAGES = 2


async def prune_images(job: Job | None, current: str) -> None:
    """Keep the current image and the newest KEEP_OLD_IMAGES others (for Redeploy); cap the build cache."""
    _, output = await run(None, "docker", "images", "q2-server", "--format", "{{.Repository}}:{{.Tag}} {{.CreatedAt}}",
                          check=False, quiet=True)
    images = sorted((line.split(" ", 1) for line in output.splitlines() if " " in line), key=lambda x: x[1], reverse=True)
    in_use = {s.get("image") for s in desired_services().values()} | {current}
    old = [tag for tag, _ in images if tag not in in_use][KEEP_OLD_IMAGES:]
    for tag in old:
        code, _ = await run(None, "docker", "rmi", tag, check=False, quiet=True)
        if job and code == 0:
            job.say(f"removed old image {tag}")
    await run(None, "docker", "builder", "prune", "-f", "--keep-storage", "2gb", check=False, quiet=True)


# ---------- legacy takeover ----------

async def _inspect(container: str) -> dict:
    _, output = await run(None, "docker", "inspect", container, quiet=True)
    return json.loads(output)[0]


async def legacy_containers() -> list[dict]:
    """Game containers not managed by us (e.g. the old quake2-server compose project)."""
    result = []
    for item in docker_api.game_servers(await docker_api.containers()):
        if item["project"] == PROJECT:
            continue
        details = await _inspect(item["container"])
        mounts = {m["Destination"]: m["Source"] for m in details.get("Mounts", [])}
        result.append({**item, "mounts": mounts})
    return result


def _mount(mounts: dict[str, str], suffix: str) -> str | None:
    return next((src for dst, src in mounts.items() if dst.endswith(suffix)), None)


async def legacy_secrets() -> dict[str, dict[str, str]]:
    """Passwords and q2stats settings of every legacy server, read from its mounted files."""
    result = {}
    for item in await legacy_containers():
        values: dict[str, str] = {}
        for suffix in ("/secrets.cfg", "/q2stats-private.cfg"):
            source = _mount(item["mounts"], suffix)
            if source and Path(source).is_file():
                evaluation = cfg.evaluate("f", lambda name, s=source: Path(s).read_text() if name == "f" else None, lambda _: False)
                values.update({k: v.value for k, v in evaluation.cvars.items()})
        result[item["name"]] = values
    return result


async def _copy_tree(job: Job, source: str, target: Path) -> None:
    if not Path(source).is_dir():
        return
    target.mkdir(parents=True, exist_ok=True)
    await run(job, "cp", "-a", "-n", f"{source}/.", str(target))
    if os.geteuid() == 0:
        await run(job, "chown", "-R", f"{GAME_UID}:{GAME_UID}", str(target))


async def _wait_online(port: int, seconds: int = 40) -> bool:
    for _ in range(seconds):
        await asyncio.sleep(1)
        try:
            await asyncio.to_thread(q2status.query, "127.0.0.1", port, 1.0)
            return True
        except (OSError, ValueError):
            continue
    return False


async def takeover(job: Job, names: list[str]) -> dict:
    """Stop each legacy server and start ours on the same port. Rolls back that server on failure."""
    services = desired_services()
    legacy = {item["name"]: item for item in await legacy_containers()}
    done, failed = [], {}
    for name in names:
        service_name = f"quake2-{name}"
        service = services.get(service_name)
        old = legacy.get(name)
        if not service:
            failed[name] = "not deployed yet (run Deploy first)"
            continue
        if not old:
            failed[name] = "no legacy container with that name"
            continue
        job.say(f"--- {name}: taking over from {old['container']}")
        prepare_dirs({service_name: service})
        baseq2 = _mount(old["mounts"], "/baseq2")
        data = ROOT / "data" / "baseq2"
        if baseq2 and not any(data.iterdir()):
            job.say("copying baseq2 data (paks, maps) from the legacy deployment")
            await run(job, "cp", "-a", "-n", f"{baseq2}/.", str(data))
            for leftover in data.glob("*.cfg"):
                leftover.unlink()
        mod = service["labels"]["q2.mod"]
        for directory in ("demos", "highscores"):
            source = _mount(old["mounts"], f"/{mod}/{directory}")
            if source:
                await _copy_tree(job, source, ROOT / "state" / name / directory)
        port = _udp_port(service)
        players = await players_on(port)
        if players:
            job.say(f"{name}: note, {players} player(s) will be reconnected")
        await run(job, "docker", "stop", "-t", "10", old["container"])
        await run(job, *compose_args("up", "-d", service_name), check=False)
        if await _wait_online(port):
            job.say(f"{name}: new server is answering on {port}")
            done.append(name)
        else:
            job.say(f"{name}: new server did not answer, restoring the legacy container")
            await run(job, *compose_args("rm", "-sf", service_name), check=False)
            await run(job, "docker", "start", old["container"], check=False)
            failed[name] = "new server did not come up; legacy restored"
    return {"done": done, "failed": failed}


async def give_back(job: Job, names: list[str]) -> dict:
    """Undo a takeover: stop our service and start the legacy container again."""
    items = docker_api.game_servers(await docker_api.containers())
    restored = []
    for name in names:
        old = next((i for i in items if i["name"] == name and i["project"] != PROJECT), None)
        if not old:
            job.say(f"{name}: no legacy container to restore")
            continue
        await run(job, *compose_args("rm", "-sf", f"quake2-{name}"), check=False)
        await run(job, "docker", "start", old["container"])
        restored.append(name)
    return {"restored": restored}
