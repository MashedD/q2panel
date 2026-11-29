"""Load desired state from the database into render specs."""
from __future__ import annotations

from sqlmodel import Session, select

from . import catalog, render, secrets
from .models import ComponentVersion, Host, Layer, ModFile, Secret, Server, Template

EMPTY = {"cvars": {}, "commands": []}


def layer(db: Session, kind: str, ref: str | int = "") -> Layer:
    ref = str(ref)
    found = db.exec(select(Layer).where(Layer.kind == kind, Layer.ref == ref)).first()
    return found or Layer(kind=kind, ref=ref, data={"cvars": {}, "commands": []})


def layer_data(db: Session, kind: str, ref: str | int = "") -> dict:
    data = layer(db, kind, ref).data or {}
    return {"cvars": data.get("cvars") or {}, "commands": data.get("commands") or []}


def server_layers(db: Session, server: Server) -> dict[str, dict]:
    return {
        "global": layer_data(db, "global"),
        "mod": layer_data(db, "mod", server.mod),
        "host": layer_data(db, "host", server.host_id),
        "template": layer_data(db, "template", server.template_id) if server.template_id else EMPTY,
        "server": layer_data(db, "server", server.id),
    }


def server_secrets(db: Session, server: Server) -> dict[str, str]:
    rows = db.exec(select(Secret).where(Secret.server_id == server.id)).all()
    return {row.name: secrets.decrypt(row.value_enc) for row in rows}


def server_spec(db: Session, server: Server) -> render.ServerSpec:
    return render.ServerSpec(
        name=server.name, mod=server.mod, port=server.port, start_map=server.start_map,
        random_maps_file=server.random_maps_file, q2stats=server.q2stats, q2admin=server.q2admin, enabled=server.enabled,
        layers=server_layers(db, server), secrets=server_secrets(db, server),
    )


def mod_files(db: Session, host_id: int | None) -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = {}
    rows = db.exec(select(ModFile).where((ModFile.host_id == None) | (ModFile.host_id == host_id))).all()  # noqa: E711
    for row in sorted(rows, key=lambda r: r.host_id is not None):  # host overrides win
        result.setdefault(row.mod, {})[row.path] = row.content
    return result


def version_rows(db: Session) -> dict[str, ComponentVersion]:
    rows = {row.name: row for row in db.exec(select(ComponentVersion)).all()}
    for name, component in catalog.components().items():
        rows.setdefault(name, ComponentVersion(name=name, ref=component["ref"]))
    return rows


def versions(db: Session) -> dict[str, str]:
    """component -> commit (or the unresolved ref, which makes the image tag provisional)."""
    return {name: row.commit or row.ref for name, row in sorted(version_rows(db).items())}


def host_spec(db: Session, host: Host) -> render.HostSpec:
    servers = db.exec(select(Server).where(Server.host_id == host.id).order_by(Server.port)).all()
    return render.HostSpec(host.name, [server_spec(db, s) for s in servers], mod_files(db, host.id), versions(db))


def seed_templates(db: Session) -> None:
    """Create the built-in templates once (they can be edited or deleted afterwards)."""
    if db.exec(select(Template)).first():
        return
    for item in catalog.templates():
        template = Template(name=item["name"], mod=item["mod"], description=item.get("description", ""))
        db.add(template)
        db.flush()
        cvars = {k: {"value": str(v), "flag": "set"} for k, v in item.get("cvars", {}).items()}
        db.add(Layer(kind="template", ref=str(template.id), data={"cvars": cvars, "commands": []}))
    db.commit()
