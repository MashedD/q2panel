"""API for servers, layers, templates, mod files, secrets, import and diff."""
from __future__ import annotations

import difflib
import hashlib
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from . import catalog, importer, render, secrets, state
from .config import LEGACY_REPO
from .models import Host, Layer, ModFile, Secret, Server, ServerBase, Template, TemplateBase, session

router = APIRouter(prefix="/api")
SERVER_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
MAP_NAME = re.compile(r"^[A-Za-z0-9_\-/]{1,64}$")
FILE_PATH = re.compile(r"^(?!.*\.\.)[A-Za-z0-9_\-.]+(/[A-Za-z0-9_\-.]+)*$")
LAYER_KINDS = {"global", "mod", "host", "template", "server"}


def _get(db: Session, model, item_id: int):
    item = db.get(model, item_id)
    if not item:
        raise HTTPException(404, f"{model.__name__.lower()} not found")
    return item


# ---------- catalog ----------

@router.get("/catalog/mods")
def catalog_mods():
    return {"components": catalog.components(), "secrets": catalog.secret_names()}


@router.get("/catalog/cvars")
def catalog_cvars(mod: str | None = None):
    return catalog.cvars_for(mod) if mod else list(catalog.cvars().values())


# ---------- layers ----------

def _check_layer(db: Session, kind: str, ref: str) -> None:
    if kind not in LAYER_KINDS:
        raise HTTPException(404, "unknown layer")
    if kind == "global" and ref != "":
        raise HTTPException(404, "global layer has no ref")
    if kind == "mod" and ref not in catalog.game_mods():
        raise HTTPException(404, "unknown mod")
    model = {"host": Host, "template": Template, "server": Server}.get(kind)
    if model and (not ref.isdigit() or not db.get(model, int(ref))):
        raise HTTPException(404, f"{kind} not found")


def _layer_mod(db: Session, kind: str, ref: str) -> str | None:
    if kind == "mod":
        return ref
    if kind == "template":
        return db.get(Template, int(ref)).mod
    if kind == "server":
        return db.get(Server, int(ref)).mod
    return None


@router.get("/layers/{kind}")
@router.get("/layers/{kind}/{ref}")
def get_layer(kind: str, ref: str = "", db: Session = Depends(session)):
    _check_layer(db, kind, ref)
    mod = _layer_mod(db, kind, ref)
    data = state.layer_data(db, kind, ref)
    # Layers below this one, so the editor can show what a reset would fall back to.
    below = {"global": [], "mod": [("global", "")], "host": [("global", "")],
             "template": [("global", ""), ("mod", mod)], "server": []}[kind]
    stack = {k: state.layer_data(db, k, r) for k, r in below}
    stack[kind] = data
    definitions = catalog.cvars_for(mod) if mod else list(catalog.cvars().values())
    rows = {d["name"]: {"name": d["name"], "def": d, "layers": {}} for d in definitions}
    for layer_kind, layer in stack.items():
        for name, entry in layer["cvars"].items():
            rows.setdefault(name, {"name": name, "def": None, "layers": {}})["layers"][layer_kind] = entry["value"]
    for row in rows.values():
        source = next((k for k in [kind] + [k for k, _ in reversed(below)] if k in row["layers"]), "default")
        row["source"] = source
        row["effective"] = row["layers"][source] if source != "default" else (row["def"] or {}).get("default")
    title = {"global": "Global", "mod": f"Mod: {mod}", "host": "Host", "template": "Template", "server": "Server"}[kind]
    if kind == "host":
        title = f"Host: {db.get(Host, int(ref)).name}"
    elif kind == "template":
        title = f"Template: {db.get(Template, int(ref)).name}"
    return {"kind": kind, "ref": ref, "mod": mod, "title": title, **data,
            "rows": sorted(rows.values(), key=catalog.row_sort_key)}


class CvarValue(BaseModel):
    value: str
    comment: str = ""
    flag: str = "set"


def _save_layer(db: Session, kind: str, ref: str, mutate) -> dict:
    layer = state.layer(db, kind, ref)
    data = {"cvars": dict((layer.data or {}).get("cvars") or {}), "commands": list((layer.data or {}).get("commands") or [])}
    mutate(data)
    layer.data = data  # reassign: JSON columns don't track in-place changes
    db.add(layer)
    db.commit()
    return data


@router.put("/layers/{kind}/{ref}/cvars/{name}")
@router.put("/layers/{kind}/cvars/{name}", include_in_schema=False)
def set_cvar(kind: str, name: str, body: CvarValue, ref: str = "", db: Session = Depends(session)):
    _check_layer(db, kind, ref)
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", name):
        raise HTTPException(422, "invalid cvar name")
    if name in catalog.secret_names():
        raise HTTPException(422, f"{name} is a secret; set it in the Passwords tab")
    if body.flag not in {"set", "sets", "setu", "seta"}:
        raise HTTPException(422, "invalid flag")
    error = catalog.validate(name, body.value)
    if error:
        raise HTTPException(422, f"{name}: {error}")

    def mutate(data):
        old = data["cvars"].get(name, {})
        data["cvars"][name] = {"value": body.value, "flag": body.flag, "raw": "$" in body.value and old.get("raw", True),
                               "comment": body.comment}
    return _save_layer(db, kind, ref, mutate)


@router.delete("/layers/{kind}/{ref}/cvars/{name}")
@router.delete("/layers/{kind}/cvars/{name}", include_in_schema=False)
def unset_cvar(kind: str, name: str, ref: str = "", db: Session = Depends(session)):
    _check_layer(db, kind, ref)
    return _save_layer(db, kind, ref, lambda data: data["cvars"].pop(name, None))


class Commands(BaseModel):
    commands: list[dict]


@router.put("/layers/{kind}/{ref}/commands")
@router.put("/layers/{kind}/commands", include_in_schema=False)
def set_commands(kind: str, body: Commands, ref: str = "", db: Session = Depends(session)):
    _check_layer(db, kind, ref)
    clean = []
    for command in body.commands:
        text = str(command.get("text", "")).strip()
        if not text:
            continue
        if "\n" in text or re.match(r"(?i)^\s*(rcon_password|set\s+(rcon_password|\w*_password))\b", text):
            raise HTTPException(422, f"not allowed as a command: {text!r} (passwords go in the Passwords tab)")
        clean.append({"text": text, "when": "pre" if command.get("when") == "pre" else "post"})
    return _save_layer(db, kind, ref, lambda data: data.__setitem__("commands", clean))


# ---------- servers ----------

def _server_row(db: Session, server: Server) -> dict:
    host = db.get(Host, server.host_id)
    template = db.get(Template, server.template_id) if server.template_id else None
    proxy = catalog.game_mods().get(server.mod, {}).get("proxy")
    return {**server.model_dump(), "host": host.name if host else "?", "template": template.name if template else None,
            "proxy": proxy}


@router.get("/servers")
def list_servers(db: Session = Depends(session)):
    return [_server_row(db, s) for s in db.exec(select(Server).order_by(Server.host_id, Server.port)).all()]


def _validate_server(db: Session, data: ServerBase, server_id: int | None = None) -> None:
    if not SERVER_NAME.fullmatch(data.name):
        raise HTTPException(422, "server id: lowercase letters, digits and '-', max 32 chars "
                                 "(it is internal; the name players see is the hostname)")
    if data.mod not in catalog.game_mods():
        raise HTTPException(422, "unknown mod")
    if not db.get(Host, data.host_id):
        raise HTTPException(422, "unknown host")
    if data.template_id is not None:
        template = db.get(Template, data.template_id)
        if not template or template.mod != data.mod:
            raise HTTPException(422, "template does not belong to this mod")
    if data.start_map != "random" and not MAP_NAME.fullmatch(data.start_map):
        raise HTTPException(422, "invalid start map")
    if not FILE_PATH.fullmatch(data.random_maps_file):
        raise HTTPException(422, "invalid maps file")
    for other in db.exec(select(Server).where(Server.id != server_id)).all():
        if other.name == data.name:
            raise HTTPException(409, "server name already exists")
        if other.host_id == data.host_id and other.port == data.port:
            raise HTTPException(409, f"port {data.port} is already used by {other.name}")


class ServerCreate(ServerBase):
    hostname: str = ""  # name shown in server browsers; stored as the server layer's `hostname`


def slugify(text: str) -> str:
    """Server id from a display name: 'dropslugs.com | OpenTDM #1 | DE' -> 'dropslugs-com-opentdm-1-de'."""
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:32].rstrip("-") or "server"


@router.post("/servers")
def create_server(data: ServerCreate, db: Session = Depends(session)):
    hostname = data.hostname.strip()
    if hostname:
        error = catalog.validate("hostname", hostname)
        if error:
            raise HTTPException(422, f"hostname: {error}")
    if not data.name and hostname:
        data.name = slugify(hostname)
    _validate_server(db, data)
    server = Server.model_validate(data.model_dump(exclude={"hostname"}))
    db.add(server)
    db.flush()
    if hostname:
        db.add(Layer(kind="server", ref=str(server.id), data={"cvars": {"hostname": {"value": hostname, "flag": "set"}},
                                                               "commands": []}))
    for name, meta in catalog.secret_names().items():
        if meta.get("generate") and name in catalog.game_mods()[server.mod].get("secrets", []):
            db.add(Secret(server_id=server.id, name=name, value_enc=secrets.encrypt(secrets.generate())))
    db.commit()
    db.refresh(server)
    return _server_row(db, server)


@router.put("/servers/{server_id}")
def update_server(server_id: int, data: ServerBase, db: Session = Depends(session)):
    server = _get(db, Server, server_id)
    if data.mod != server.mod:
        raise HTTPException(422, "the mod of an existing server can't be changed; create a new server")
    _validate_server(db, data, server_id)
    for key, value in data.model_dump().items():
        setattr(server, key, value)
    db.add(server)
    db.commit()
    return _server_row(db, server)


@router.delete("/servers/{server_id}")
def delete_server(server_id: int, db: Session = Depends(session)):
    server = _get(db, Server, server_id)
    for row in db.exec(select(Secret).where(Secret.server_id == server_id)).all():
        db.delete(row)
    layer = db.exec(select(Layer).where(Layer.kind == "server", Layer.ref == str(server_id))).first()
    if layer:
        db.delete(layer)
    db.delete(server)
    db.commit()
    return {"ok": True}


@router.get("/servers/{server_id}")
def server_detail(server_id: int, db: Session = Depends(session)):
    """The server plus every cvar: catalog definition, value on each layer, effective value and its source."""
    server = _get(db, Server, server_id)
    layers = state.server_layers(db, server)
    effective, commands = render.resolve(render.ServerSpec(server.name, server.mod, server.port, layers=layers))
    rows = {}
    for definition in catalog.cvars_for(server.mod):
        rows[definition["name"]] = {"name": definition["name"], "def": definition}
    for kind, data in layers.items():
        for name, entry in data["cvars"].items():
            rows.setdefault(name, {"name": name, "def": None})
            rows[name].setdefault("layers", {})[kind] = entry["value"]
    # Cvars set by mod files that run before the flattened cvars (e.g. `exec configs/defaults.cfg`).
    from_files = _exec_file_values(db, server, commands)
    for name in from_files:
        rows.setdefault(name, {"name": name, "def": None})
    for name, row in rows.items():
        row.setdefault("layers", {})
        entry = effective.get(name)
        if entry:
            row["effective"], row["source"] = entry["value"], entry["source"]
        elif name in from_files:
            row["effective"], row["source"] = from_files[name]
            row["file"] = row["source"].removeprefix("file:")
        else:
            row["effective"], row["source"] = (row["def"] or {}).get("default"), "default"
    return {
        "server": _server_row(db, server),
        "cvars": sorted(rows.values(), key=catalog.row_sort_key),
        "commands": commands,
        "layer_refs": {"global": "", "mod": server.mod, "host": str(server.host_id),
                       "template": str(server.template_id) if server.template_id else None, "server": str(server.id)},
    }


def _exec_file_values(db: Session, server: Server, commands: list[dict]) -> dict[str, tuple[str, str]]:
    """name -> (value, "file:<path>") for cvars set by `exec` commands that run before the cvars."""
    from q2lib import cfg

    files = state.mod_files(db, server.host_id).get(server.mod, {})
    result: dict[str, tuple[str, str]] = {}
    for command in commands:
        parts = command["text"].split("//", 1)[0].split()
        if command.get("when") != "pre" or len(parts) < 2 or parts[0].lower() != "exec" or parts[1] not in files:
            continue
        evaluation = cfg.evaluate(parts[1], files.get)
        for name, item in evaluation.cvars.items():
            result[name] = (item.value, f"file:{item.origin}")
    return result


@router.get("/servers/{server_id}/render")
def server_render(server_id: int, db: Session = Depends(session)):
    server = _get(db, Server, server_id)
    spec = state.server_spec(db, server)
    return {"server.cfg": render.server_cfg(spec), "secrets.cfg": render.secrets_cfg(spec, masked=True),
            "reset.cfg": render.reset_cfg(spec)}


@router.get("/hosts/{host_id}/free-port")
def free_port(host_id: int, db: Session = Depends(session)):
    used = {s.port for s in db.exec(select(Server).where(Server.host_id == host_id)).all()}
    port = 27910
    while port in used:
        port += 1
    return {"port": port}


# ---------- secrets ----------

@router.get("/servers/{server_id}/secrets")
def list_secrets(server_id: int, db: Session = Depends(session)):
    server = _get(db, Server, server_id)
    current = state.server_secrets(db, server)
    spec = state.server_spec(db, server)
    meta = catalog.secret_names()
    return [{"name": n, "desc": meta.get(n, {}).get("desc", ""), "set": bool(current.get(n)),
             "generate": meta.get(n, {}).get("generate", False)} for n in render.secret_names_for(spec)]


@router.post("/servers/{server_id}/secrets/{name}/reveal")
def reveal_secret(server_id: int, name: str, db: Session = Depends(session)):
    server = _get(db, Server, server_id)
    return {"value": state.server_secrets(db, server).get(name, "")}


class SecretValue(BaseModel):
    value: str | None = None  # None = generate


@router.put("/servers/{server_id}/secrets/{name}")
def set_secret(server_id: int, name: str, body: SecretValue, db: Session = Depends(session)):
    server = _get(db, Server, server_id)
    if name not in render.secret_names_for(state.server_spec(db, server)):
        raise HTTPException(422, "not a secret of this server")
    value = secrets.generate() if body.value is None else body.value
    if '"' in value or "\n" in value or (value and not value.isascii()):
        raise HTTPException(422, "secrets must be ASCII without quotes or newlines")
    row = db.exec(select(Secret).where(Secret.server_id == server_id, Secret.name == name)).first()
    row = row or Secret(server_id=server_id, name=name, value_enc="")
    row.value_enc = secrets.encrypt(value)
    db.add(row)
    db.commit()
    return {"ok": True}


# ---------- templates ----------

@router.get("/templates")
def list_templates(db: Session = Depends(session)):
    state.seed_templates(db)
    result = []
    for t in db.exec(select(Template).order_by(Template.mod, Template.name)).all():
        used = len(db.exec(select(Server).where(Server.template_id == t.id)).all())
        result.append({**t.model_dump(), "cvars": state.layer_data(db, "template", t.id)["cvars"], "used_by": used})
    return result


@router.post("/templates")
def create_template(data: TemplateBase, db: Session = Depends(session)):
    if data.mod not in catalog.game_mods() or not data.name.strip():
        raise HTTPException(422, "name and a known mod are required")
    template = Template.model_validate(data)
    db.add(template)
    db.commit()
    db.refresh(template)
    return template


@router.put("/templates/{template_id}")
def update_template(template_id: int, data: TemplateBase, db: Session = Depends(session)):
    template = _get(db, Template, template_id)
    if data.mod != template.mod:
        raise HTTPException(422, "a template's mod can't be changed")
    template.name, template.description = data.name, data.description
    db.add(template)
    db.commit()
    db.refresh(template)
    return template


@router.delete("/templates/{template_id}")
def delete_template(template_id: int, db: Session = Depends(session)):
    template = _get(db, Template, template_id)
    if db.exec(select(Server).where(Server.template_id == template_id)).first():
        raise HTTPException(409, "template is used by a server")
    layer = db.exec(select(Layer).where(Layer.kind == "template", Layer.ref == str(template_id))).first()
    if layer:
        db.delete(layer)
    db.delete(template)
    db.commit()
    return {"ok": True}


# ---------- mod files ----------

class FileBody(BaseModel):
    mod: str
    path: str
    content: str
    host_id: int | None = None


@router.get("/files")
def list_files(mod: str | None = None, db: Session = Depends(session)):
    query = select(ModFile).order_by(ModFile.mod, ModFile.path)
    if mod:
        query = query.where(ModFile.mod == mod)
    return [{"id": f.id, "mod": f.mod, "path": f.path, "host_id": f.host_id, "size": len(f.content.encode())}
            for f in db.exec(query).all()]


@router.get("/files/{file_id}")
def get_file(file_id: int, db: Session = Depends(session)):
    return _get(db, ModFile, file_id)


def _validate_file(db: Session, body: FileBody) -> None:
    if body.mod not in catalog.game_mods():
        raise HTTPException(422, "unknown mod")
    if not FILE_PATH.fullmatch(body.path) or body.path.startswith("q2-"):
        raise HTTPException(422, "invalid path (relative, no '..', q2- prefix is reserved)")
    if body.path.split("/", 1)[0] in catalog.game_mods()[body.mod].get("state_dirs", []):
        raise HTTPException(422, "that directory holds server state (logs, demos...)")
    if body.host_id is not None and not db.get(Host, body.host_id):
        raise HTTPException(422, "unknown host")


@router.post("/files")
def create_file(body: FileBody, db: Session = Depends(session)):
    _validate_file(db, body)
    clash = db.exec(select(ModFile).where(ModFile.mod == body.mod, ModFile.path == body.path,
                                          ModFile.host_id == body.host_id)).first()
    if clash:
        raise HTTPException(409, "file already exists")
    row = ModFile(**body.model_dump())
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.put("/files/{file_id}")
def update_file(file_id: int, body: FileBody, db: Session = Depends(session)):
    row = _get(db, ModFile, file_id)
    _validate_file(db, body)
    row.content = body.content
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.delete("/files/{file_id}")
def delete_file(file_id: int, db: Session = Depends(session)):
    db.delete(_get(db, ModFile, file_id))
    db.commit()
    return {"ok": True}


# ---------- import ----------

def _legacy_root(name: str):
    root = LEGACY_REPO / "hosts" / name
    if not SERVER_NAME.fullmatch(name) or not (root / "servers.json").is_file():
        raise HTTPException(404, f"no legacy host {name} in {LEGACY_REPO}")
    return root


@router.get("/import/legacy")
def legacy_import_list():
    hosts_dir = LEGACY_REPO / "hosts"
    names = sorted(p.parent.name for p in hosts_dir.glob("*/servers.json")) if hosts_dir.is_dir() else []
    return {"repo": str(LEGACY_REPO), "hosts": names}


@router.get("/import/legacy/{name}")
def legacy_import_preview(name: str):
    _, servers, shared, server_layers, files, report = importer.plan(_legacy_root(name))
    return {
        "report": report.__dict__,
        "layers": {"global": len(shared["global"]["cvars"]),
                   **{k: len(v["cvars"]) for k, v in shared.items() if k != "global"}},
        "servers": [{"name": s.name, "mod": s.group, "port": s.port, "overrides": sorted(server_layers[s.name]["cvars"])}
                    for s in servers],
    }


class ImportBody(BaseModel):
    host_id: int
    replace: bool = False


@router.post("/import/legacy/{name}")
def legacy_import(name: str, body: ImportBody, db: Session = Depends(session)):
    host = _get(db, Host, body.host_id)
    try:
        report = importer.apply(db, _legacy_root(name), host, body.replace)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    return report.__dict__


# ---------- diff ----------

_SECRET_VALUE = re.compile(r'^(set \w+ )"(.+)"$', re.M)


def _mask(path: str, content: str) -> str:
    return _SECRET_VALUE.sub(lambda m: f'{m.group(1)}"{render.SECRET_MASK}"', content) if render.is_secret_path(path) else content


def diff_files(desired: dict[str, str], actual: dict[str, dict]) -> list[dict]:
    result = []
    for path in sorted(set(desired) | set(actual)):
        want = desired.get(path)
        have = actual.get(path)
        if want is not None and have is not None and hashlib.sha256(want.encode()).hexdigest() == have["sha256"]:
            result.append({"path": path, "status": "same"})
            continue
        status = "added" if have is None else "removed" if want is None else "changed"
        old = _mask(path, have["content"]) if have else ""
        new = _mask(path, want) if want is not None else ""
        lines = list(difflib.unified_diff(old.splitlines(), new.splitlines(), f"vps/{path}", f"panel/{path}", lineterm=""))
        if status == "changed" and render.is_secret_path(path) and old == new:
            lines = ["(secret values differ)"]
        result.append({"path": path, "status": status, "diff": "\n".join(lines)})
    return result
