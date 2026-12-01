import pytest
from sqlmodel import Session, select


@pytest.fixture
def db(tmp_path, monkeypatch):
    import panel.config, panel.models  # noqa: E401

    monkeypatch.setattr(panel.config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(panel.models, "_engine", None)
    with Session(panel.models.engine()) as session:
        yield session
    monkeypatch.setattr(panel.models, "_engine", None)


def _fresh(tmp_path, monkeypatch, name):
    import panel.config, panel.models  # noqa: E401

    monkeypatch.setattr(panel.config, "DATA_DIR", tmp_path / name)
    monkeypatch.setattr(panel.models, "_engine", None)
    return Session(panel.models.engine())


def _populate(db):
    from panel import state
    from panel.models import Layer, ModFile

    state.seed_templates(db)
    db.add(Layer(kind="global", ref="", data={"cvars": {
        "maxclients": {"value": "16", "flag": "set", "raw": False, "comment": ""},
        "sv_fps": {"value": "20", "flag": "seta", "raw": False, "comment": "tick"}},
        "commands": [{"text": "exec extra.cfg", "when": "post", "comment": ""}]}))
    db.add(Layer(kind="mod", ref="opentdm", data={"cvars": {
        "g_bugs": {"value": "0", "flag": "set", "raw": False, "comment": ""}}, "commands": []}))
    db.add(ModFile(mod="opentdm", path="configs/edlcc.cfg", content='set g_gamemode "2"\r\nno newline'))
    db.add(ModFile(mod="openffa", path="motd/motd.txt", content=""))
    db.commit()


def _tree(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_round_trip_is_exact(db, tmp_path, monkeypatch):
    from panel import content, state
    from panel.models import Server, Template

    _populate(db)
    first = tmp_path / "a"
    content.export(db, first)
    assert (first / "files/opentdm/configs/edlcc.cfg").read_bytes() == b'set g_gamemode "2"\r\nno newline'

    other = _fresh(tmp_path, monkeypatch, "b-data")
    content.import_(other, first)
    second = tmp_path / "b"
    content.export(other, second)
    assert _tree(first) == _tree(second)
    assert state.layer_data(other, "global")["cvars"]["sv_fps"]["flag"] == "seta"

    # idempotent
    content.import_(other, first)
    assert len(other.exec(select(Template)).all()) == len(content.load_templates(first))

    # --replace removes extras but keeps templates used by a server
    from panel.models import Host, ModFile

    extra = Template(name="Extra", mod="opentdm")
    used = Template(name="Used", mod="opentdm")
    other.add(extra), other.add(used), other.add(ModFile(mod="opentdm", path="stale.txt", content="x"))
    host = Host(name="h", address="203.0.113.1")
    other.add(host)
    other.flush()
    other.add(Server(host_id=host.id, name="s", mod="opentdm", port=27910, template_id=used.id))
    other.commit()
    report = content.import_(other, first)
    assert any("Extra" in line and "kept" in line for line in report)
    content.import_(other, first, replace=True)
    names = {t.name for t in other.exec(select(Template)).all()}
    assert "Extra" not in names and "Used" in names
    assert not other.exec(select(ModFile).where(ModFile.path == "stale.txt")).first()


def test_export_deletes_stale_files(db, tmp_path):
    from panel import content

    _populate(db)
    root = tmp_path / "c"
    (root / "files/opentdm/old").mkdir(parents=True)
    (root / "files/opentdm/old/gone.cfg").write_text("x")
    content.export(db, root)
    assert not (root / "files/opentdm/old").exists()


def test_export_refuses_secrets(db, tmp_path):
    from panel import content
    from panel.models import Layer, ModFile

    _populate(db)
    layer = db.exec(select(Layer).where(Layer.kind == "global")).first()
    layer.data = {**layer.data, "cvars": {**layer.data["cvars"], "rcon_password": {"value": "hunter2", "flag": "set"}}}
    db.add(layer)
    db.commit()
    with pytest.raises(content.ContentError, match="rcon_password"):
        content.export(db, tmp_path / "d")
    layer.data = {**layer.data, "cvars": {k: v for k, v in layer.data["cvars"].items() if k != "rcon_password"}}
    db.add(layer)
    db.add(ModFile(mod="opentdm", path="leak.cfg", content='set lrcon_password "abc"\n'))
    db.commit()
    with pytest.raises(content.ContentError, match="leak.cfg"):
        content.export(db, tmp_path / "d")
    assert not (tmp_path / "d").exists()


def test_seed_if_empty_loads_repo_content(db):
    from panel import config, content
    from panel.models import Template

    assert content.seed_if_empty(db)
    assert len(db.exec(select(Template)).all()) == len(content.load_templates(config.CONTENT_DIR))
    assert content.seed_if_empty(db) == []
