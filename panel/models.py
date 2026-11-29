from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Column, UniqueConstraint
from sqlmodel import Field, Session, SQLModel, create_engine

from . import config


class HostBase(SQLModel):
    name: str = Field(index=True, unique=True)  # validated by HOST_NAME in the API
    address: str
    ssh_user: str = "debian"
    ssh_port: int = Field(default=22, ge=1, le=65535)
    ssh_key_path: str = ""
    provider: str = ""
    notes: str = ""
    demo_retention_days: int = Field(default=30, ge=0, le=3650)  # 0 keeps demos forever


class Host(HostBase, table=True):
    id: int | None = Field(default=None, primary_key=True)
    agent_token_enc: str = ""
    alert_webhook_enc: str = ""
    demo_upload_enc: str = ""  # encrypted JSON: q2stats R2 endpoint + keys
    agent_version: str = ""
    bootstrapped_at: datetime | None = None


class HostPublic(HostBase):
    id: int
    agent_version: str
    bootstrapped_at: datetime | None
    alerts_enabled: bool = False
    agent_outdated: bool = False


class TemplateBase(SQLModel):
    name: str
    mod: str
    description: str = ""


class Template(TemplateBase, table=True):
    id: int | None = Field(default=None, primary_key=True)


class ServerBase(SQLModel):
    host_id: int = Field(foreign_key="host.id", index=True)
    name: str = Field(default="", index=True, unique=True)  # internal id; compose service quake2-<name>
    mod: str
    template_id: int | None = Field(default=None, foreign_key="template.id")
    port: int = Field(ge=1024, le=65535)
    start_map: str = "q2dm1"  # "random" picks a line from random_maps_file
    random_maps_file: str = "maps.txt"
    q2stats: bool = False
    q2admin: bool = True  # load the mod's proxy (q2admin) in front of it, when the mod has one
    upload_demos: bool = False  # to the q2stats R2 bucket under the server's g_demo_hostname
    enabled: bool = True
    notes: str = ""


class Server(ServerBase, table=True):
    id: int | None = Field(default=None, primary_key=True)


class Layer(SQLModel, table=True):
    """One layer of cvar values and extra commands.

    kind: global | mod | host | template | server; ref: "" | mod name | id.
    data: {"cvars": {name: {"value", "flag", "raw", "comment"}},
           "commands": [{"text", "when": "pre" | "post", "comment"}]}
    """
    __table_args__ = (UniqueConstraint("kind", "ref"),)
    id: int | None = Field(default=None, primary_key=True)
    kind: str
    ref: str = ""
    data: dict = Field(default_factory=dict, sa_column=Column(JSON))


class ModFile(SQLModel, table=True):
    """A text file shipped in a mod's game directory (vote configs, q2admin files, motd, map lists...).

    host_id None = shared by every host; otherwise a host-specific override of the same path.
    """
    __table_args__ = (UniqueConstraint("mod", "path", "host_id"),)
    id: int | None = Field(default=None, primary_key=True)
    mod: str
    path: str
    content: str
    host_id: int | None = Field(default=None, foreign_key="host.id")


class ComponentVersion(SQLModel, table=True):
    name: str = Field(primary_key=True)
    ref: str
    commit: str = ""  # resolved from ref; empty until resolved
    resolved_at: datetime | None = None


class Revision(SQLModel, table=True):
    """A deployed bundle. Files are stored encrypted because they include secrets.cfg."""
    id: int | None = Field(default=None, primary_key=True)
    host_id: int = Field(foreign_key="host.id", index=True)
    created_at: datetime
    image_tag: str
    summary: str = ""
    files_enc: str
    job_id: str = ""
    status: str = "started"


class Secret(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("server_id", "name"),)
    id: int | None = Field(default=None, primary_key=True)
    server_id: int = Field(foreign_key="server.id", index=True)
    name: str
    value_enc: str


_engine = None


def engine():
    global _engine
    if _engine is None:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        _engine = create_engine(f"sqlite:///{config.DATA_DIR / 'panel.db'}", connect_args={"check_same_thread": False})
        SQLModel.metadata.create_all(_engine)
        _add_missing_columns(_engine)
    return _engine


def _add_missing_columns(engine) -> None:
    """Minimal forward migration: add columns that newer versions introduced (nullable or with a default)."""
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    with engine.begin() as conn:
        for table in SQLModel.metadata.sorted_tables:
            existing = {c["name"] for c in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name in existing:
                    continue
                kind = column.type.compile(engine.dialect)
                default = column.default.arg if column.default is not None and not callable(column.default.arg) else None
                clause = f" DEFAULT {default!r}" if isinstance(default, (str, int, float)) else ""
                if isinstance(default, bool):
                    clause = f" DEFAULT {int(default)}"
                conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {kind}{clause}'))


def session():
    with Session(engine()) as s:
        yield s
