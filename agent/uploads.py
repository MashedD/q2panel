"""Upload finished demos to the q2stats Cloudflare R2 bucket.

Same result as q2stats-utils' upload-demos.sh: every closed `*.mvd2` / `*.mvd2.gz`
goes to `q2demos/<prefix>/<file>` with rclone, where <prefix> is the server's
g_demo_hostname. OpenTDM reports the demo file name and g_demo_hostname with the
match stats, which is how q2stats links a match to its demo.

Instead of inotify, the demo directories are polled every minute; a file that
changed in the last few minutes is still being recorded and is left for later.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path

from . import runtime

BUCKET = "q2demos"  # q2stats' default bucket; the bucket owner can give another one
BUCKET_NAME = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
PREFIX = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
ENDPOINT = re.compile(r"^https://[A-Za-z0-9.-]+(:\d+)?(/\S*)?$")
DEMO = re.compile(r"\.mvd2(\.gz)?$")
QUIET_SECONDS = 180  # a demo untouched this long is finished
ALERT_AFTER = 3  # consecutive failing rounds before one alert

_status: dict = {"last_error": None, "last_round": None, "failing_rounds": 0, "alerted": False}


def config() -> dict:
    return runtime.settings().get("demo_upload") or {}


def bucket(cfg: dict) -> str:
    return cfg.get("bucket") or BUCKET


def credentials_set(cfg: dict) -> bool:
    return bool(cfg.get("endpoint") and cfg.get("access_key_id") and cfg.get("secret_access_key"))


def validate(cfg: dict) -> str | None:
    """Error message for an invalid demo_upload config, else None."""
    if cfg.get("endpoint") and not ENDPOINT.fullmatch(cfg["endpoint"]):
        return "endpoint must be an https URL"
    if cfg.get("bucket") and not BUCKET_NAME.fullmatch(cfg["bucket"]):
        return "bucket must be 3-63 lowercase letters, digits, '.' or '-'"
    prefixes = list((cfg.get("servers") or {}).values())
    for prefix in prefixes:
        if not PREFIX.fullmatch(prefix or ""):
            return f"prefix {prefix!r} must be 1-40 letters, digits, '-' or '_' (set g_demo_hostname)"
    if len(set(prefixes)) != len(prefixes):
        return "every server needs its own prefix (g_demo_hostname)"
    return None


def _state_file() -> Path:
    return runtime.STATE / "uploads.json"


def load_state() -> dict:
    try:
        return json.loads(_state_file().read_text())
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    runtime.STATE.mkdir(parents=True, exist_ok=True)
    tmp = _state_file().with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1))
    tmp.replace(_state_file())


def candidates(cfg: dict, state: dict, now: float | None = None) -> list[tuple[str, str, Path]]:
    """(server, prefix, path) for finished demos that are not uploaded yet (or changed since)."""
    now = now or time.time()
    result = []
    for server, prefix in sorted((cfg.get("servers") or {}).items()):
        folder = runtime.ROOT / "state" / server / "demos"
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            if not path.is_file() or not DEMO.search(path.name):
                continue
            info = path.stat()
            if now - info.st_mtime < QUIET_SECONDS:
                continue  # still recording
            done = state.get(f"{server}/{path.name}")
            if done and done.get("size") == info.st_size:
                continue
            result.append((server, prefix, path))
    return result


# Uploads share the VPS with the game servers: lowest CPU and disk priority, and a bandwidth cap so
# a backlog never fills the uplink the players' packets use.
LOW_PRIORITY = ("nice", "-n", "19", "ionice", "-c", "3")
BANDWIDTH_LIMIT = "2M"  # bytes/s; a demo is ~1 MB


async def upload(cfg: dict, prefix: str, path: Path) -> tuple[bool, str]:
    target = f":s3:{bucket(cfg)}/{prefix}/{path.name}"
    code, output = await runtime.run(
        None, *LOW_PRIORITY, "rclone", "copyto", str(path), target, "--bwlimit", BANDWIDTH_LIMIT,
        "--s3-provider", "Cloudflare", "--s3-endpoint", cfg["endpoint"], "--s3-region", "auto",
        "--s3-no-check-bucket",
        # q2stats' buckets accept PUT but answer rclone's verifying HEAD with 501; R2 still checks the
        # upload against the Content-MD5 rclone sends.
        "--s3-no-head",
        "--contimeout", "10s", "--retries", "4", "--quiet",
        check=False, quiet=True,
        env={"RCLONE_S3_ACCESS_KEY_ID": cfg["access_key_id"], "RCLONE_S3_SECRET_ACCESS_KEY": cfg["secret_access_key"]},
    )
    return code == 0, output.strip()[-500:]


async def run_round() -> dict:
    """Upload everything that is ready; returns a summary of this round."""
    cfg = config()
    _status["last_round"] = time.time()
    if not credentials_set(cfg) or not cfg.get("servers"):
        return {"uploaded": 0, "failed": 0, "skipped": "not configured"}
    state = load_state()
    uploaded = failed = 0
    for server, prefix, path in candidates(cfg, state):
        ok, output = await upload(cfg, prefix, path)
        if ok:
            info = path.stat()
            state[f"{server}/{path.name}"] = {"size": info.st_size, "mtime": info.st_mtime,
                                              "object": f"{bucket(cfg)}/{prefix}/{path.name}", "time": time.time()}
            save_state(state)
            uploaded += 1
        else:
            failed += 1
            _status["last_error"] = f"{path.name}: {output or 'rclone failed'}"
            break  # credentials or network: no point hammering, retry next round
    if failed:
        _status["failing_rounds"] += 1
        if _status["failing_rounds"] >= ALERT_AFTER and not _status["alerted"]:
            from . import alerts

            await alerts.send(f"⚠️ demo upload to q2stats is failing: {_status['last_error']}")
            _status["alerted"] = True
    elif uploaded or not candidates(cfg, state):
        _status.update(failing_rounds=0, alerted=False, last_error=None)
    return {"uploaded": uploaded, "failed": failed}


def summary() -> dict:
    cfg = config()
    state = load_state()
    waiting = {}
    for server, _prefix, _path in candidates(cfg, state):
        waiting[server] = waiting.get(server, 0) + 1
    done: dict[str, int] = {}
    for key in state:
        server = key.split("/", 1)[0]
        done[server] = done.get(server, 0) + 1
    recent = sorted(({"key": k, **v} for k, v in state.items()), key=lambda r: r.get("time", 0), reverse=True)[:20]
    return {
        "configured": credentials_set(cfg),
        "endpoint": cfg.get("endpoint", ""),
        "bucket": bucket(cfg),
        "servers": {name: {"prefix": prefix, "uploaded": done.get(name, 0), "waiting": waiting.get(name, 0)}
                    for name, prefix in sorted((cfg.get("servers") or {}).items())},
        "recent": recent,
        **{k: _status[k] for k in ("last_error", "last_round", "failing_rounds")},
    }


def uploaded_names() -> set[str]:
    return set(load_state())


async def loop() -> None:
    while True:
        try:
            await run_round()
        except Exception as error:  # keep the loop alive
            _status["last_error"] = f"{type(error).__name__}: {error}"
        await asyncio.sleep(60)
