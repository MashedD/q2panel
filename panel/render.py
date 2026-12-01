"""Desired state -> the exact files the agent writes under /opt/q2 on a host.

Pure functions over plain data so the output is deterministic and testable.
Layout on the host:
    compose.yml, .env
    games/<mod>/<path>              mod files (shared by every server of the mod)
    servers/<name>/server.cfg       flattened cvars + commands
    servers/<name>/secrets.cfg      passwords (0600, never shown unmasked in diffs)
    state/<name>/{logs,demos,...}   written by the game (not managed)
    data/baseq2/                    paks and maps (File server tab, not managed here)
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from q2lib.cfg import quote

from . import catalog

LAYER_ORDER = ("global", "mod", "host", "template", "server")
GAME_ROOT = "/q2pro-server"
GAME_UID = 10001
SECRET_MASK = "********"


@dataclass
class ServerSpec:
    name: str
    mod: str
    port: int
    start_map: str = "q2dm1"
    random_maps_file: str = "maps.txt"
    q2stats: bool = False
    q2admin: bool = True
    enabled: bool = True
    layers: dict[str, dict] = field(default_factory=dict)  # kind -> layer data (already picked for this server)
    secrets: dict[str, str] = field(default_factory=dict)


@dataclass
class HostSpec:
    name: str
    servers: list[ServerSpec]
    mod_files: dict[str, dict[str, str]]  # mod -> path -> content
    versions: dict[str, str]  # component -> resolved commit (or ref while unresolved)


def resolve(server: ServerSpec) -> tuple[dict[str, dict], list[dict]]:
    """Effective cvars (with `source` layer) and commands in execution order."""
    cvars: dict[str, dict] = {}
    commands: list[dict] = []
    for kind in LAYER_ORDER:
        data = server.layers.get(kind) or {}
        for name, entry in (data.get("cvars") or {}).items():
            cvars.pop(name, None)  # re-insert so the winning layer decides the position
            cvars[name] = {**entry, "source": kind}
        for command in data.get("commands") or []:
            commands.append({**command, "source": kind})
    return cvars, commands


def _cvar_line(name: str, entry: dict) -> str:
    value = entry["value"]
    rendered = value if entry.get("raw") else quote(value)
    line = f"{entry.get('flag') or 'set'} {name} {rendered}"
    return f"{line} // {entry['comment']}" if entry.get("comment") else line


def proxy_enabled(server: ServerSpec) -> bool:
    return bool(catalog.game_mods()[server.mod].get("proxy")) and server.q2admin


def proxy_command_skipped(server: ServerSpec, text: str) -> bool:
    """Commands that only the proxy understands (q2admin's addlrconcmd...) are dropped when it is off."""
    proxy = catalog.game_mods()[server.mod].get("proxy")
    if not proxy or server.q2admin:
        return False
    words = text.split()
    return bool(words) and words[0].lower() in catalog.components()[proxy].get("commands", [])


def server_cfg(server: ServerSpec) -> str:
    cvars, commands = resolve(server)
    out = [f"// Managed by q2panel. Do not edit on the server; changes are overwritten.",
           f"// server {server.name} ({server.mod}), port {server.port}", ""]
    pre = [c for c in commands if c.get("when") == "pre"]
    for command in pre:
        out.append(command["text"])
    if pre:
        out.append("")
    for kind in LAYER_ORDER:
        names = [n for n, e in cvars.items() if e["source"] == kind]
        if names:
            out.append(f"// --- {kind} ---")
            out.extend(_cvar_line(n, cvars[n]) for n in names)
            out.append("")
    post = [c for c in commands if c.get("when") != "pre" and not proxy_command_skipped(server, c["text"])]
    if post:
        out.append("// --- commands ---")
        out.extend(c["text"] for c in post)
        out.append("")
    if server.q2stats:
        out.append('set g_send_stats "1"')
    out.append("exec q2-secrets.cfg")
    return "\n".join(out) + "\n"


def reset_cfg(server: ServerSpec) -> str:
    """Server and template settings, re-applied after a mod resets to its shared defaults.

    OpenTDM runs `exec defaults.cfg` (shared by every server) when the last player
    leaves; the panel's defaults.cfg ends with `exec q2-reset.cfg`, so per-server
    settings such as tournament rules survive that reset.
    """
    cvars, _ = resolve(server)
    out = ["// Managed by q2panel: this server's own settings, re-applied after defaults.cfg."]
    out += [_cvar_line(n, e) for n, e in cvars.items() if e["source"] in ("template", "server")]
    return "\n".join(out) + "\n"


def secret_names_for(server: ServerSpec) -> list[str]:
    names = list(catalog.game_mods()[server.mod].get("secrets", []))
    if server.q2stats:
        names += ["g_stats_url", "g_stats_token"]
    return names


def secrets_cfg(server: ServerSpec, masked: bool = False) -> str:
    out = ["// Managed by q2panel."]
    for name in secret_names_for(server):
        value = server.secrets.get(name, "")
        out.append(f"set {name} {quote(SECRET_MASK if masked and value else value)}")
    return "\n".join(out) + "\n"


DOCKERFILE = Path(__file__).resolve().parent.parent / "images" / "Dockerfile"


def dockerfile() -> str:
    return DOCKERFILE.read_text()


def image_tag(versions: dict[str, str]) -> str:
    payload = json.dumps(versions, sort_keys=True) + dockerfile()
    return hashlib.sha256(payload.encode()).hexdigest()[:12]


def image_spec(versions: dict[str, str]) -> dict:
    """What the agent needs to build the image if it is missing."""
    return {"tag": f"q2-server:{image_tag(versions)}", "dockerfile": dockerfile(),
            "args": {f"{name.upper()}_COMMIT": commit for name, commit in sorted(versions.items())}}


def config_hash(*parts: str) -> str:
    digest = hashlib.sha256()
    for part in parts:
        digest.update(part.encode())
        digest.update(b"\0")
    return digest.hexdigest()[:16]


def mvd_streaming(server: ServerSpec) -> bool:
    """sv_mvd_enable 2 makes Q2PRO listen on TCP (same port) for MVD/GTV relays (`mvdconnect`)."""
    cvars, _ = resolve(server)
    try:
        return int(str(cvars.get("sv_mvd_enable", {}).get("value", "0")).strip('"')) > 1
    except ValueError:
        return False


def _service(server: ServerSpec, mod_files: dict[str, str], tag: str = "") -> dict:
    mod = catalog.game_mods()[server.mod]
    gamedir = f"{GAME_ROOT}/{mod['gamedir']}"
    base = ["./q2proded", "+set", "game", mod["gamedir"], "+set", "net_port", str(server.port)]
    if mod.get("proxy") and not server.q2admin:
        # The image installs the proxy as the mod's gamex86_64.so and the mod itself next to it;
        # sys_forcegamelib makes Q2PRO load the mod directly.
        base += ["+set", "sys_forcegamelib", f"{gamedir}/gamex86_64-{mod['gamedir']}.so"]
    base += ["+exec", "q2-server.cfg"]
    if server.start_map == "random":
        args = " ".join(base)
        command = ["bash", "-c", f'MAP=$$(shuf -n1 {mod["gamedir"]}/{server.random_maps_file}); exec {args} +map "$$MAP"']
    else:
        command = base + ["+map", server.start_map]
    volumes = [
        "./data/baseq2:/q2pro-server/baseq2:ro",
        f"./servers/{server.name}/server.cfg:{gamedir}/q2-server.cfg:ro",
        f"./servers/{server.name}/secrets.cfg:{gamedir}/q2-secrets.cfg:ro",
        f"./servers/{server.name}/reset.cfg:{gamedir}/q2-reset.cfg:ro",
    ]
    for top in sorted({path.split("/", 1)[0] for path in mod_files}):
        volumes.append(f"./games/{server.mod}/{top}:{gamedir}/{top}:ro")
    for directory in mod.get("state_dirs", []):
        volumes.append(f"./state/{server.name}/{directory}:{gamedir}/{directory}")
    return {
        "image": f"q2-server:{tag}" if tag else "q2-server:${Q2_IMAGE_TAG}",
        "command": command,
        # The game's UDP port comes first (the agent reads it from ports[0]).
        "ports": [f"{server.port}:{server.port}/udp"] + ([f"{server.port}:{server.port}/tcp"] if mvd_streaming(server) else []),
        "volumes": volumes,
        # q2.config-hash changes whenever anything the server reads changes, so
        # `docker compose up` recreates exactly the affected containers.
        "labels": {"q2.managed": "true", "q2.server": server.name, "q2.mod": server.mod, "q2.config-hash": ""},
        "restart": "unless-stopped",
        "init": True,
        "user": f"{GAME_UID}:{GAME_UID}",
        "read_only": True,
        "security_opt": ["no-new-privileges:true"],
        "cap_drop": ["ALL"],
        "mem_limit": "512m",
        "cpus": 1.0,
        "pids_limit": 256,
        "ulimits": {"nofile": {"soft": 4096, "hard": 4096}, "nproc": 256},
        "logging": {"driver": "json-file", "options": {"max-size": "10m", "max-file": "3"}},
        "tmpfs": ["/tmp:rw,noexec,nosuid,nodev,size=64m"],
    }


def compose(host: HostSpec) -> str:
    tag = image_tag(host.versions)
    services = {}
    for s in sorted(host.servers, key=lambda s: s.port):
        if not s.enabled:
            continue
        files = host.mod_files.get(s.mod, {})
        service = _service(s, files, tag)
        # ports are hashed too: the agent recreates a container only when this label changes
        digest = config_hash(tag, server_cfg(s), secrets_cfg(s), reset_cfg(s), *service["ports"],
                             *(f"{p}\n{c}" for p, c in sorted(files.items())))
        service["labels"]["q2.config-hash"] = digest
        services[f"quake2-{s.name}"] = service
    return json.dumps({"name": "q2", "services": services}, indent=2) + "\n"


def bundle(host: HostSpec, masked: bool = False) -> dict[str, str]:
    """Every managed file for the host: relative path -> content."""
    files = {
        "compose.yml": compose(host),
        ".env": f"Q2_IMAGE_TAG={image_tag(host.versions)}\n",
    }
    used_mods = {s.mod for s in host.servers if s.enabled}
    for mod in sorted(used_mods):
        for path, content in sorted(host.mod_files.get(mod, {}).items()):
            files[f"games/{mod}/{path}"] = content
    for server in host.servers:
        if not server.enabled:
            continue
        files[f"servers/{server.name}/server.cfg"] = server_cfg(server)
        files[f"servers/{server.name}/secrets.cfg"] = secrets_cfg(server, masked)
        files[f"servers/{server.name}/reset.cfg"] = reset_cfg(server)
    return dict(sorted(files.items()))


def is_secret_path(path: str) -> bool:
    return path.endswith("/secrets.cfg")
