"""One-off import of the old quake2-server repo (hosts/<name>/) into the panel model.

Each legacy server's exec chain is evaluated exactly as the engine would.
Every effective cvar is placed on a layer by the file it came from:
    baseq2/*                 -> global layer
    the server's own cfg     -> server layer
    any other inlined file   -> mod layer
Files that a mod executes at runtime (vote configs such as configs/defaults.cfg)
stay as mod files and are kept as `exec` commands instead of being inlined.
Afterwards every server is re-resolved and any difference is pinned on the
server layer, so the import is exact by construction (see `verify`).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from sqlmodel import Session, select

from q2lib import cfg

from . import catalog, render
from .models import ComponentVersion, Host, Layer, ModFile, Server

SKIP_FILES = {"secrets.cfg"}


def _inline(name: str) -> bool:
    return name.endswith("-common.cfg") or name in SKIP_FILES or name.startswith("server") or name.endswith(".private.cfg")


@dataclass
class LegacyServer:
    name: str
    group: str
    config: str
    port: int
    start_map: str
    q2stats: bool
    enabled: bool
    evaluation: cfg.Evaluation


@dataclass
class Report:
    host: str
    servers: list[str] = field(default_factory=list)
    mod_files: int = 0
    unknown_cvars: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _reader(root: Path, group: str):
    def read(name: str) -> str | None:
        if name in SKIP_FILES:
            return ""
        for candidate in (root / group / name, root / "baseq2" / name):
            if candidate.is_file():
                return candidate.read_text()
        return None
    return read


def load_legacy(root: Path) -> tuple[dict, list[LegacyServer]]:
    inventory = json.loads((root / "servers.json").read_text())
    servers = []
    for name, entry in inventory["servers"].items():
        evaluation = cfg.evaluate(entry["config"], _reader(root, entry["group"]), _inline)
        servers.append(LegacyServer(
            name, entry["group"], entry["config"], entry["port"], entry.get("map", "q2dm1"),
            bool(entry.get("q2stats")), entry.get("enabled", True), evaluation,
        ))
    return inventory, servers


def legacy_effective(root: Path, server: LegacyServer, follow_all: bool = True) -> dict[str, str]:
    """Effective startup cvars of a legacy server, following every exec (ground truth)."""
    evaluation = cfg.evaluate(server.config, _reader(root, server.group), lambda _: follow_all)
    return {name: c.value for name, c in evaluation.cvars.items()}


def _origin_kind(server: LegacyServer, origin: str, root: Path) -> str:
    if origin == server.config:
        return "server"
    if not (root / server.group / origin).is_file() and (root / "baseq2" / origin).is_file():
        return "global"
    return "mod"


def _layers_for(root: Path, server: LegacyServer) -> dict[str, dict]:
    layers: dict[str, dict] = {k: {"cvars": {}, "commands": []} for k in ("global", "mod", "server")}
    seen_cvar = False
    for kind, item in server.evaluation.events:
        if kind == "cvar":
            seen_cvar = True
            winner = server.evaluation.cvars[item.name]
            if winner is not item:
                continue  # shadowed by a later set: not effective
            layer = layers[_origin_kind(server, item.origin, root)]
            layer["cvars"][item.name] = {"value": item.value, "flag": item.flag, "raw": item.raw, "comment": item.comment}
        else:
            origin, command = item
            when = "pre" if command.name == "exec" and not seen_cvar else "post"
            text = command.raw + (f" // {command.comment}" if command.comment else "")
            layers[_origin_kind(server, origin, root)]["commands"].append({"text": text, "when": when})
    return layers


def _merge_shared(per_server: dict[str, dict], kind: str) -> dict:
    """Values identical on every server go to the shared layer; the rest stay per server."""
    names = list(per_server)
    first = per_server[names[0]][kind]
    shared_cvars = {}
    candidates: dict[str, dict] = {}
    for n in names:
        for cvar, entry in per_server[n][kind]["cvars"].items():
            candidates.setdefault(cvar, entry)
    for cvar, entry in candidates.items():
        # Shareable when every server either has the same value here or overrides it itself.
        if all(per_server[n][kind]["cvars"].get(cvar) == entry or cvar in per_server[n]["server"]["cvars"] for n in names):
            shared_cvars[cvar] = entry
    for n in names:
        layer = per_server[n][kind]
        extras = {k: v for k, v in layer["cvars"].items() if shared_cvars.get(k) != v}
        per_server[n]["server"]["cvars"] = {**extras, **per_server[n]["server"]["cvars"]}
    same_commands = all(per_server[n][kind]["commands"] == first["commands"] for n in names)
    shared_commands = first["commands"] if same_commands else []
    if not same_commands:
        for n in names:
            per_server[n]["server"]["commands"] = per_server[n][kind]["commands"] + per_server[n]["server"]["commands"]
    return {"cvars": shared_cvars, "commands": shared_commands}


def _promote(members: dict[str, dict], shared: dict) -> None:
    """Move server-layer settings that every server of the mod repeats up to the mod layer,
    so the server layer only shows what really differs between servers."""
    if len(members) < 2:
        return
    layers = [m["server"] for m in members.values()]
    first = layers[0]
    for cvar, entry in list(first["cvars"].items()):
        if all(layer["cvars"].get(cvar) == entry for layer in layers):
            shared["cvars"].pop(cvar, None)
            shared["cvars"][cvar] = entry
            for layer in layers:
                del layer["cvars"][cvar]
    common = [c for c in first["commands"] if all(c in layer["commands"] for layer in layers)]
    if common:
        shared["commands"] = [c for c in common if c["when"] == "pre"] + shared["commands"] + [c for c in common if c["when"] != "pre"]
        for layer in layers:
            layer["commands"] = [c for c in layer["commands"] if c not in common]


def _mod_files(root: Path, inventory: dict, servers: list[LegacyServer], report: Report) -> dict[str, dict[str, str]]:
    configs = {s.config for s in servers}
    result: dict[str, dict[str, str]] = {}
    for group, spec in inventory["groups"].items():
        files: dict[str, str] = {}
        paths = [root / group / f.split("/", 1)[1] for f in spec.get("files", [])]
        for directory in spec.get("directories", []):
            paths += sorted(p for p in (root / directory).rglob("*") if p.is_file())
        for path in paths:
            relative = path.relative_to(root / group).as_posix()
            if relative in configs or relative.endswith("-common.cfg"):
                continue  # inlined into server.cfg
            if not path.is_file():
                report.warnings.append(f"{group}/{relative}: listed but missing, skipped")
                continue
            try:
                files[relative] = path.read_text()
            except UnicodeDecodeError:
                report.warnings.append(f"{group}/{relative}: not UTF-8 text, skipped")
        result[group] = files
    return result


def plan(root: Path) -> tuple[dict, list[LegacyServer], dict[str, dict], dict[str, dict], dict[str, dict[str, str]], Report]:
    """Compute the import without touching the database."""
    report = Report(host=root.name)
    inventory, servers = load_legacy(root)
    for s in servers:
        if s.group not in catalog.game_mods():
            raise ValueError(f"{s.name}: unknown mod {s.group}")
        for missing in s.evaluation.missing:
            report.warnings.append(f"{s.name}: exec {missing} not found")
    per_server = {s.name: _layers_for(root, s) for s in servers}
    global_layer = _merge_shared(per_server, "global")
    mod_layers = {}
    for mod in sorted({s.group for s in servers}):
        members = {s.name: per_server[s.name] for s in servers if s.group == mod}
        mod_layers[mod] = _merge_shared(members, "mod")
        _promote(members, mod_layers[mod])
    server_layers = {name: layers["server"] for name, layers in per_server.items()}

    # Exactness pass: pin any remaining difference on the server layer.
    for s in servers:
        spec = render.ServerSpec(s.name, s.group, s.port, layers={
            "global": global_layer, "mod": mod_layers[s.group], "server": server_layers[s.name]})
        resolved, _ = render.resolve(spec)
        for name, entry in s.evaluation.cvars.items():
            if resolved.get(name, {}).get("value") != entry.value:
                server_layers[s.name]["cvars"][name] = {"value": entry.value, "flag": entry.flag, "raw": entry.raw, "comment": entry.comment}
        for name in set(resolved) - set(s.evaluation.cvars):
            report.warnings.append(f"{s.name}: {name} is set by a shared layer but not on the legacy server")

    known = catalog.cvars()
    secret = catalog.secret_names()
    names = set(global_layer["cvars"]) | {n for l in mod_layers.values() for n in l["cvars"]} | {n for l in server_layers.values() for n in l["cvars"]}
    report.unknown_cvars = sorted(n for n in names if n not in known and n not in secret)
    report.servers = [s.name for s in servers]
    files = _mod_files(root, inventory, servers, report)
    report.mod_files = sum(len(f) for f in files.values())
    return inventory, servers, {"global": global_layer, **{f"mod:{k}": v for k, v in mod_layers.items()}}, server_layers, files, report


def _versions(root: Path) -> dict[str, str]:
    path = root / "versions.env"
    result = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                if key.endswith("_REF"):
                    result[key[:-4].lower()] = value.strip()
    return result


def _upsert_layer(db: Session, kind: str, ref: str, data: dict) -> None:
    layer = db.exec(select(Layer).where(Layer.kind == kind, Layer.ref == ref)).first() or Layer(kind=kind, ref=ref)
    layer.data = data
    db.add(layer)


def apply(db: Session, root: Path, host: Host, replace: bool = False) -> Report:
    """Write the import into the database for `host`."""
    _, servers, shared, server_layers, files, report = plan(root)
    existing = {s.name: s for s in db.exec(select(Server)).all()}
    clash = [s.name for s in servers if s.name in existing and existing[s.name].host_id != host.id]
    if clash:
        raise ValueError(f"server names already used on another host: {', '.join(clash)}")
    if not replace and any(s.name in existing for s in servers):
        raise ValueError("servers already imported; re-import with replace to overwrite them")

    _upsert_layer(db, "global", "", shared["global"])
    for key, data in shared.items():
        if key.startswith("mod:"):
            _upsert_layer(db, "mod", key[4:], data)
    for mod, mod_files in files.items():
        for old in db.exec(select(ModFile).where(ModFile.mod == mod, ModFile.host_id == None)).all():  # noqa: E711
            db.delete(old)
        for path, content in mod_files.items():
            db.add(ModFile(mod=mod, path=path, content=content))
    for name, ref in _versions(root).items():
        db.merge(ComponentVersion(name=name, ref=ref))
    for legacy in servers:
        server = existing.get(legacy.name) or Server(host_id=host.id, name=legacy.name, mod=legacy.group, port=legacy.port)
        server.mod, server.port = legacy.group, legacy.port
        server.start_map, server.q2stats, server.enabled = legacy.start_map, legacy.q2stats, legacy.enabled
        if legacy.start_map == "random":
            server.random_maps_file = "maps.txt"
        db.add(server)
        db.flush()
        _upsert_layer(db, "server", str(server.id), server_layers[legacy.name])
    db.commit()
    return report
