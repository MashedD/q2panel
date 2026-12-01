"""Shareable panel content kept in the repo (content/): templates, global/mod cvar layers and shared mod files.

Hosts, servers and secrets are never exported (the repo is public).

    python -m panel.content export [dir]            DB -> files (mirrors the DB, deletes stale files)
    python -m panel.content import [dir] [--replace] files -> DB (upsert; --replace also deletes extras)
"""
from __future__ import annotations

import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import yaml
from sqlmodel import Session, select

from . import catalog, config
from .models import Host, Layer, ModFile, Server, Template

FILE_PATH = re.compile(r"^(?!.*\.\.)[A-Za-z0-9_\-.]+(/[A-Za-z0-9_\-.]+)*$")
CVAR_KEYS = ("value", "flag", "raw", "comment")


class ContentError(Exception):
    pass


# ---------- layer data <-> yaml ----------

def _dump_layer(data: dict | None) -> dict:
    data = data or {}
    out: dict = {}
    cvars = {}
    for name, entry in (data.get("cvars") or {}).items():
        simple = (set(entry) <= set(CVAR_KEYS) and entry.get("flag", "set") == "set"
                  and not entry.get("raw") and not entry.get("comment"))
        cvars[name] = str(entry.get("value", "")) if simple else {
            k: v for k, v in entry.items() if k == "value" or v not in (None, "", False)}
    if cvars:
        out["cvars"] = cvars
    if data.get("commands"):
        out["commands"] = data["commands"]
    return out


def _load_layer(item: dict | None) -> dict:
    item = item or {}
    cvars = {}
    for name, entry in (item.get("cvars") or {}).items():
        entry = entry if isinstance(entry, dict) else {"value": entry}
        cvars[str(name)] = {"value": str(entry.get("value", "")), "flag": entry.get("flag", "set"),
                            "raw": bool(entry.get("raw", False)), "comment": entry.get("comment", ""),
                            **{k: v for k, v in entry.items() if k not in CVAR_KEYS}}
    return {"cvars": cvars, "commands": list(item.get("commands") or [])}


def _yaml(data) -> str:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=1000, default_flow_style=False)


# ---------- secret guard ----------

def _secret_names() -> set[str]:
    return set(catalog.secret_names())


def _secret_set_lines(text: str, names: set[str]) -> list[str]:
    found = []
    for line in text.splitlines():
        match = re.match(r'\s*(?:set[a-z]?\s+)?([A-Za-z0-9_]+)\s+"?([^"\s]*)', line)
        if match and match.group(1).lower() in names and match.group(2):
            found.append(match.group(1))
    return found


def _check_secrets(layers: dict[str, dict], files: dict[str, str]) -> None:
    names = _secret_names()
    problems = []
    for where, data in layers.items():
        for name, entry in (data.get("cvars") or {}).items():
            if name.lower() in names and str(entry.get("value", "")):
                problems.append(f"{where}: cvar {name}")
        for command in data.get("commands") or []:
            problems += [f"{where}: command sets {n}" for n in _secret_set_lines(command.get("text", ""), names)]
    for path, text in files.items():
        problems += [f"files/{path}: sets {n}" for n in _secret_set_lines(text, names)]
    if problems:
        raise ContentError("refusing to export secrets (the repo is public):\n  " + "\n  ".join(problems))


# ---------- export ----------

def export(db: Session, root: Path) -> list[str]:
    templates = db.exec(select(Template).order_by(Template.mod, Template.name)).all()
    layers = {(l.kind, l.ref): l.data for l in db.exec(select(Layer)).all()}
    mods = sorted(ref for kind, ref in layers if kind == "mod")
    files = {f"{f.mod}/{f.path}": f.content
             for f in db.exec(select(ModFile).where(ModFile.host_id == None)).all()}  # noqa: E711

    checked = {"global": layers.get(("global", ""), {}), **{f"mod {m}": layers[("mod", m)] for m in mods},
               **{f"template {t.name}": layers.get(("template", str(t.id)), {}) for t in templates}}
    _check_secrets(checked, files)

    layers_doc = {"global": _dump_layer(layers.get(("global", ""))),
                  "mods": {m: _dump_layer(layers[("mod", m)]) for m in mods}}
    templates_doc = {"templates": [
        {"name": t.name, "mod": t.mod, "description": t.description,
         **_dump_layer(layers.get(("template", str(t.id))))} for t in templates]}

    root.mkdir(parents=True, exist_ok=True)
    (root / "layers.yaml").write_text("# Global and per-mod cvar layers (exported by ./q2panel export).\n" + _yaml(layers_doc))
    (root / "templates.yaml").write_text("# Server templates (exported by ./q2panel export).\n" + _yaml(templates_doc))

    files_dir = root / "files"
    written = removed = 0
    for rel, text in files.items():
        target = files_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        data = text.encode()
        if not target.is_file() or target.read_bytes() != data:
            target.write_bytes(data)
            written += 1
    if files_dir.is_dir():
        for path in sorted(files_dir.rglob("*"), reverse=True):
            rel = path.relative_to(files_dir).as_posix()
            if path.is_file() and rel not in files:
                path.unlink()
                removed += 1
            elif path.is_dir() and not any(path.iterdir()):
                path.rmdir()

    report = [f"{len(templates)} templates, global + {len(mods)} mod layers, {len(files)} files "
              f"({written} written, {removed} removed) -> {root}"]
    overrides = db.exec(select(ModFile).where(ModFile.host_id != None)).all()  # noqa: E711
    if overrides:
        report.append(f"note: {len(overrides)} host-specific file overrides are not exported")
    return report


# ---------- import ----------

def load(root: Path) -> dict:
    """Read and validate content/; returns {"layers", "templates", "files"}."""
    if not root.is_dir():
        raise ContentError(f"no content directory at {root}")
    mods = catalog.game_mods()
    layers_doc = yaml.safe_load((root / "layers.yaml").read_text()) if (root / "layers.yaml").is_file() else {}
    layers_doc = layers_doc or {}
    templates = load_templates(root)
    for mod in (layers_doc.get("mods") or {}):
        if mod not in mods:
            raise ContentError(f"layers.yaml: unknown mod {mod}")
    files: dict[tuple[str, str], str] = {}
    files_dir = root / "files"
    if files_dir.is_dir():
        for path in sorted(p for p in files_dir.rglob("*") if p.is_file()):
            mod, _, rel = path.relative_to(files_dir).as_posix().partition("/")
            if mod not in mods:
                raise ContentError(f"files/{mod}: unknown mod")
            if not FILE_PATH.fullmatch(rel) or rel.startswith("q2-") or rel.split("/", 1)[0] in mods[mod].get("state_dirs", []):
                raise ContentError(f"files/{mod}/{rel}: invalid path")
            files[(mod, rel)] = path.read_bytes().decode()
    return {
        "global": _load_layer(layers_doc.get("global")) if "global" in layers_doc else None,
        "mods": {m: _load_layer(d) for m, d in (layers_doc.get("mods") or {}).items()},
        "templates": templates,
        "files": files,
    }


def load_templates(root: Path | None = None) -> list[dict]:
    path = (root or config.CONTENT_DIR) / "templates.yaml"
    if not path.is_file():
        return []
    mods = catalog.game_mods()
    result = []
    for item in (yaml.safe_load(path.read_text()) or {}).get("templates") or []:
        if item.get("mod") not in mods or not item.get("name"):
            raise ContentError(f"templates.yaml: bad template {item.get('name')!r} (mod {item.get('mod')!r})")
        result.append({"name": item["name"], "mod": item["mod"], "description": item.get("description", ""),
                       "layer": _load_layer(item)})
    return result


def _set_layer(db: Session, kind: str, ref: str, data: dict) -> None:
    row = db.exec(select(Layer).where(Layer.kind == kind, Layer.ref == ref)).first() or Layer(kind=kind, ref=ref)
    row.data = data
    db.add(row)


def add_templates(db: Session, templates: list[dict]) -> list[Template]:
    """Upsert templates by (name, mod) together with their template layer."""
    rows = []
    for item in templates:
        row = db.exec(select(Template).where(Template.name == item["name"], Template.mod == item["mod"])).first()
        row = row or Template(name=item["name"], mod=item["mod"])
        row.description = item["description"]
        db.add(row)
        db.flush()
        _set_layer(db, "template", str(row.id), item["layer"])
        rows.append(row)
    return rows


def backup(label: str) -> Path | None:
    source = config.DATA_DIR / "panel.db"
    if not source.exists():
        return None
    folder = config.DATA_DIR / "backups"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = folder / f"panel-before-{label}-{datetime.now():%Y%m%d-%H%M%S}.db"
    with sqlite3.connect(source) as src, sqlite3.connect(target) as dst:
        src.backup(dst)
    target.chmod(0o600)
    return target


def import_(db: Session, root: Path, replace: bool = False) -> list[str]:
    content = load(root)
    report = []

    kept = {(t["name"], t["mod"]) for t in content["templates"]}
    add_templates(db, content["templates"])
    if content["global"] is not None:
        _set_layer(db, "global", "", content["global"])
    for mod, data in content["mods"].items():
        _set_layer(db, "mod", mod, data)
    for (mod, path), text in content["files"].items():
        row = db.exec(select(ModFile).where(ModFile.mod == mod, ModFile.path == path,
                                            ModFile.host_id == None)).first()  # noqa: E711
        row = row or ModFile(mod=mod, path=path, content=text)
        row.content = text
        db.add(row)
    report.append(f"imported {len(content['templates'])} templates, "
                  f"{'global + ' if content['global'] is not None else ''}{len(content['mods'])} mod layers, "
                  f"{len(content['files'])} files from {root}")

    verb = "deleted" if replace else "not in the repo (kept; --replace deletes)"
    for t in db.exec(select(Template)).all():
        if (t.name, t.mod) in kept:
            continue
        if replace and not db.exec(select(Server).where(Server.template_id == t.id)).first():
            layer = db.exec(select(Layer).where(Layer.kind == "template", Layer.ref == str(t.id))).first()
            if layer:
                db.delete(layer)
            db.delete(t)
            report.append(f"template {t.name}: deleted")
        else:
            report.append(f"template {t.name}: " + ("used by a server, kept" if replace else verb))
    for layer in db.exec(select(Layer).where(Layer.kind == "mod")).all():
        if layer.ref not in content["mods"] and (layer.data or {}).get("cvars"):
            if replace:
                db.delete(layer)
            report.append(f"mod layer {layer.ref}: {verb}")
    for f in db.exec(select(ModFile).where(ModFile.host_id == None)).all():  # noqa: E711
        if (f.mod, f.path) not in content["files"]:
            if replace:
                db.delete(f)
            report.append(f"file {f.mod}/{f.path}: {verb}")
    db.commit()
    return report


def seed_if_empty(db: Session) -> list[str]:
    """A brand-new panel (no hosts, templates, layers or files) starts from content/."""
    if any(db.exec(select(model)).first() for model in (Host, Template, Layer, ModFile)):
        return []
    if not config.CONTENT_DIR.is_dir():
        return []
    return import_(db, config.CONTENT_DIR)


def main(argv: list[str]) -> int:
    from .models import engine

    usage = "usage: q2panel export [dir] | q2panel import [dir] [--replace]"
    args = [a for a in argv if not a.startswith("--")]
    flags = {a for a in argv if a.startswith("--")}
    if not args or args[0] not in ("export", "import") or len(args) > 2 or flags - {"--replace"}:
        print(usage, file=sys.stderr)
        return 2
    root = Path(args[1]).resolve() if len(args) > 1 else config.CONTENT_DIR
    try:
        with Session(engine()) as db:
            if args[0] == "export":
                lines = export(db, root)
            else:
                saved = backup("import")
                lines = import_(db, root, replace="--replace" in flags)
                if saved:
                    lines.append(f"backup of the previous database: {saved}")
                lines.append("deploy from the panel to put the changes on the servers")
    except ContentError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
