import io
import tarfile

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def panel(tmp_path, monkeypatch):
    import panel.config, panel.models, panel.secrets, panel.main  # noqa: E401

    monkeypatch.setattr(panel.config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(panel.config, "KEY_FILE", tmp_path / "key")
    monkeypatch.setattr(panel.models, "_engine", None)
    panel.secrets._fernet.cache_clear()
    c = TestClient(panel.main.app, base_url="http://127.0.0.1:8770")
    yield c, panel
    panel.secrets._fernet.cache_clear()


def test_auth_and_host_header(panel):
    c, _ = panel
    assert c.get("/api/hosts").status_code == 401
    assert c.get("/login?token=nope", follow_redirects=False).status_code == 401
    assert c.get("/login?token=launch-token", follow_redirects=False).status_code == 303
    assert c.get("/api/hosts").json() == []
    evil = TestClient(c.app, base_url="http://evil.example:8770", cookies=c.cookies)
    assert evil.get("/api/hosts").status_code == 421


def test_host_crud(panel):
    c, _ = panel
    c.get("/login?token=launch-token")
    body = {"name": "main", "address": "203.0.113.5", "ssh_user": "debian", "ssh_port": 22,
            "ssh_key_path": "", "provider": "OVH", "notes": ""}
    created = c.post("/api/hosts", json=body).json()
    assert created["name"] == "main" and "agent_token_enc" not in created
    assert c.post("/api/hosts", json=body).status_code == 409
    assert c.post("/api/hosts", json={**body, "name": "Bad Name"}).status_code == 422
    assert c.put(f"/api/hosts/{created['id']}", json={**body, "notes": "x"}).json()["notes"] == "x"
    status = c.get("/api/status").json()["hosts"][0]
    assert status["ok"] is False and "Bootstrap" in status["error"]
    assert c.delete(f"/api/hosts/{created['id']}").json() == {"ok": True}


def test_secrets_roundtrip(panel):
    _, p = panel
    assert p.secrets.decrypt(p.secrets.encrypt("abc")) == "abc"
    assert len(p.secrets.generate()) == 48


def test_agent_bundle_contents():
    from panel.bootstrap import agent_bundle

    from panel.bootstrap import agent_version

    archive = tarfile.open(fileobj=io.BytesIO(agent_bundle()))
    names = archive.getnames()
    assert archive.extractfile("agent/VERSION").read().decode().strip() == agent_version()
    assert agent_version().startswith("0.2.0+")
    assert "agent/requirements.txt" in names and "agent/main.py" in names and "q2lib/status.py" in names
    assert not any("__pycache__" in n for n in names)


def test_servers_layers_templates_secrets(panel):
    c, _ = panel
    c.get("/login?token=launch-token")
    host = c.post("/api/hosts", json={"name": "main", "address": "203.0.113.5"}).json()
    templates = c.get("/api/templates").json()
    duel = next(t for t in templates if t["name"].endswith("Duel"))
    port = c.get(f"/api/hosts/{host['id']}/free-port").json()["port"]
    assert port == 27910
    body = {"host_id": host["id"], "name": "duel1", "mod": "opentdm", "template_id": duel["id"], "port": port}
    server = c.post("/api/servers", json=body).json()
    assert c.post("/api/servers", json={**body, "name": "duel2"}).status_code == 409  # same port
    assert c.post("/api/servers", json={**body, "name": "x", "port": 27911, "mod": "openffa"}).status_code == 422

    # global layer value, overridden per server, then reset
    assert c.put("/api/layers/global/cvars/hostname", json={"value": "Global"}).status_code == 200
    assert c.put(f"/api/layers/server/{server['id']}/cvars/hostname", json={"value": "Duel #1"}).status_code == 200
    assert c.put(f"/api/layers/server/{server['id']}/cvars/maxclients", json={"value": "abc"}).status_code == 422
    assert c.put(f"/api/layers/server/{server['id']}/cvars/rcon_password", json={"value": "x"}).status_code == 422
    detail = c.get(f"/api/servers/{server['id']}").json()
    row = next(r for r in detail["cvars"] if r["name"] == "hostname")
    assert row["effective"] == "Duel #1" and row["source"] == "server" and row["layers"]["global"] == "Global"
    gamemode = next(r for r in detail["cvars"] if r["name"] == "g_gamemode")
    assert gamemode["effective"] == "2" and gamemode["source"] == "template"
    c.delete(f"/api/layers/server/{server['id']}/cvars/hostname")
    rendered = c.get(f"/api/servers/{server['id']}/render").json()
    assert 'set hostname "Global"' in rendered["server.cfg"]
    assert "exec q2-secrets.cfg" in rendered["server.cfg"]

    # secrets are generated, masked in renders, revealable
    listed = {s["name"]: s for s in c.get(f"/api/servers/{server['id']}/secrets").json()}
    assert listed["rcon_password"]["set"] and not listed["sv_password"]["set"]
    assert '"********"' in rendered["secrets.cfg"]
    revealed = c.post(f"/api/servers/{server['id']}/secrets/rcon_password/reveal").json()["value"]
    assert len(revealed) == 48 and revealed not in rendered["secrets.cfg"]

    # diff without an agent: everything is "added"
    diff = c.get(f"/api/hosts/{host['id']}/diff").json()
    assert diff["agent_error"] and diff["changed"] == len(diff["files"])
    secret_diff = next(f for f in diff["files"] if f["path"].endswith("secrets.cfg"))
    assert revealed not in secret_diff["diff"]

    assert c.delete(f"/api/templates/{duel['id']}").status_code == 409
    assert c.delete(f"/api/servers/{server['id']}").json() == {"ok": True}


def test_mod_files(panel):
    c, _ = panel
    c.get("/login?token=launch-token")
    created = c.post("/api/files", json={"mod": "openffa", "path": "mapcfg/maps.txt", "content": "q2dm1\n"}).json()
    assert c.post("/api/files", json={"mod": "openffa", "path": "../x", "content": ""}).status_code == 422
    assert c.post("/api/files", json={"mod": "openffa", "path": "demos/x", "content": ""}).status_code == 422
    assert c.get("/api/files?mod=openffa").json()[0]["path"] == "mapcfg/maps.txt"
    assert c.put(f"/api/files/{created['id']}", json={"mod": "openffa", "path": "mapcfg/maps.txt", "content": "q2dm2\n"}).json()["content"] == "q2dm2\n"
    assert c.get(f"/api/files/{created['id']}").json()["content"] == "q2dm2\n"


def test_legacy_import_api(panel, monkeypatch):
    from pathlib import Path

    legacy = Path(__file__).resolve().parents[2] / "quake2-server"
    if not (legacy / "hosts" / "main" / "servers.json").exists():
        pytest.skip("legacy repo not available")
    c, p = panel
    monkeypatch.setattr(p.api, "LEGACY_REPO", legacy)
    c.get("/login?token=launch-token")
    host = c.post("/api/hosts", json={"name": "main", "address": "203.0.113.5"}).json()
    assert c.get("/api/import/legacy").json()["hosts"] == ["main"]
    preview = c.get("/api/import/legacy/main").json()
    assert len(preview["servers"]) == 6
    report = c.post("/api/import/legacy/main", json={"host_id": host["id"]}).json()
    assert report["mod_files"] > 30
    assert c.post("/api/import/legacy/main", json={"host_id": host["id"]}).status_code == 409
    assert c.post("/api/import/legacy/main", json={"host_id": host["id"], "replace": True}).status_code == 200
    servers = c.get("/api/servers").json()
    assert [s["name"] for s in servers][:3] == ["opentdm1", "opentdm2", "opentdm3"]
    diff = c.get(f"/api/hosts/{host['id']}/diff").json()
    paths = {f["path"] for f in diff["files"]}
    assert "servers/opentdm1/server.cfg" in paths and "games/opentdm/configs/defaults.cfg" in paths


def test_deploy_flow_with_fake_agent(panel, monkeypatch):
    c, p = panel
    import panel.deploy as deploy_mod
    import panel.tunnels as tunnels_mod

    calls = []
    agent_files = {}

    async def fake_request(host, method, path, timeout=15, **kwargs):
        calls.append((method, path, kwargs.get("json")))
        if path == "/files":
            return {"files": agent_files}
        if path == "/apply":
            return {"id": "job1", "status": "running", "log": [], "kind": "apply"}
        if path == "/jobs/job1":
            return {"id": "job1", "status": "ok", "log": ["done"], "kind": "apply", "result": {}}
        if path == "/legacy/secrets":
            return {"servers": {"duel1": {"rcon_password": "fromvps", "sv_password": "", "g_stats_url": "http://s/", "evil": "x"}}}
        if path == "/deployment":
            return {"revision": None, "pending": {}, "services": {}, "legacy_ports": {}}
        if path.startswith("/images/"):
            return {"exists": False}
        if path == "/settings":
            return {}
        raise AssertionError(path)

    async def fake_resolve_all(db, force=False):
        return None

    monkeypatch.setattr(tunnels_mod.manager, "request", fake_request)
    monkeypatch.setattr(deploy_mod, "resolve_all", fake_resolve_all)
    c.get("/login?token=launch-token")
    host = c.post("/api/hosts", json={"name": "main", "address": "203.0.113.5"}).json()
    server = c.post("/api/servers", json={"host_id": host["id"], "name": "duel1", "mod": "opentdm", "port": 27910,
                                          "q2stats": True}).json()

    imported = c.post(f"/api/hosts/{host['id']}/legacy/secrets").json()
    assert imported["imported"]["duel1"] == ["g_stats_url", "rcon_password", "sv_password"]
    assert c.post(f"/api/servers/{server['id']}/secrets/rcon_password/reveal").json()["value"] == "fromvps"

    started = c.post(f"/api/hosts/{host['id']}/deploy", json={"policy": "when-empty"}).json()
    assert started["job"]["id"] == "job1" and started["revision"] == 1
    apply_body = next(body for method, path, body in calls if path == "/apply")
    assert apply_body["policy"] == "when-empty" and apply_body["image"]["tag"].startswith("q2-server:")
    assert 'set rcon_password "fromvps"' in apply_body["files"]["servers/duel1/secrets.cfg"]
    assert "Q2PRO_COMMIT" in apply_body["image"]["args"]
    assert c.post(f"/api/hosts/{host['id']}/deploy", json={"policy": "bogus"}).status_code == 422

    assert c.get(f"/api/hosts/{host['id']}/jobs/job1").json()["status"] == "ok"
    revisions = c.get(f"/api/hosts/{host['id']}/revisions").json()
    assert revisions[0]["status"] == "ok"
    again = c.post(f"/api/hosts/{host['id']}/revisions/1/redeploy", json={}).json()
    assert again["revision"] == 2
    assert c.get(f"/api/hosts/{host['id']}/deployment").json()["image_built"] is False


def test_migration_adds_columns(tmp_path, monkeypatch):
    import sqlite3

    import panel.config
    import panel.models

    db = tmp_path / "panel.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE componentversion (name VARCHAR PRIMARY KEY, ref VARCHAR NOT NULL)")
    conn.execute("INSERT INTO componentversion VALUES ('q2pro', 'v1.7.0')")
    conn.commit()
    conn.close()
    monkeypatch.setattr(panel.config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(panel.models, "_engine", None)
    from sqlmodel import Session

    with Session(panel.models.engine()) as s:
        row = s.get(panel.models.ComponentVersion, "q2pro")
        assert row.ref == "v1.7.0" and row.commit == ""


def test_exec_file_values_shown(panel):
    c, _ = panel
    c.get("/login?token=launch-token")
    host = c.post("/api/hosts", json={"name": "main", "address": "203.0.113.5"}).json()
    server = c.post("/api/servers", json={"host_id": host["id"], "name": "tdm1", "mod": "opentdm", "port": 27910}).json()
    c.post("/api/files", json={"mod": "opentdm", "path": "configs/defaults.cfg", "content": 'set g_bugs "1"\nset g_match_time "900"\n'})
    c.put("/api/layers/mod/opentdm/commands", json={"commands": [{"text": "exec configs/defaults.cfg", "when": "pre"}]})
    c.put(f"/api/layers/server/{server['id']}/cvars/g_match_time", json={"value": "600"})
    rows = {r["name"]: r for r in c.get(f"/api/servers/{server['id']}").json()["cvars"]}
    assert rows["g_bugs"]["effective"] == "1" and rows["g_bugs"]["file"] == "configs/defaults.cfg"
    assert rows["g_match_time"]["effective"] == "600" and rows["g_match_time"]["source"] == "server"


def test_maplists_and_alerts(panel, monkeypatch):
    c, _ = panel
    import panel.tunnels as tunnels_mod

    pushed = []

    async def fake_request(host, method, path, timeout=15, **kwargs):
        if path == "/maps":
            return {"game": {"q2dm1": "pak1.pak", "newmap": "q2dl-maps-x.pkz"}, "http": ["newmap"], "downloads": {}}
        if path == "/settings":
            pushed.append(kwargs["json"])
            return {}
        raise AssertionError(path)

    monkeypatch.setattr(tunnels_mod.manager, "request", fake_request)
    c.get("/login?token=launch-token")
    host = c.post("/api/hosts", json={"name": "main", "address": "203.0.113.5"}).json()
    c.post("/api/servers", json={"host_id": host["id"], "name": "ffa1", "mod": "openffa", "port": 27913})
    c.put("/api/layers/mod/openffa/cvars/g_maps_file", json={"value": "maps"})
    f = c.post("/api/files", json={"mod": "openffa", "path": "mapcfg/maps.txt", "content": "# rotation\nq2dm1\n"}).json()

    data = c.get(f"/api/hosts/{host['id']}/maplists").json()
    lst = data["lists"][0]
    assert lst["servers"] == ["ffa1"] and lst["entries"] == {"q2dm1": "rotation"}
    assert data["maps"][0] == {"name": "newmap", "source": "q2dl-maps-x.pkz", "http": True}

    c.put(f"/api/maplists/{f['id']}", json={"map": "newmap", "mode": "vote"})
    c.put(f"/api/maplists/{f['id']}", json={"map": "q2dm1", "mode": "none"})
    assert c.get(f"/api/files/{f['id']}").json()["content"] == "# rotation\nnewmap 0 256 1\n"
    assert c.put(f"/api/maplists/{f['id']}", json={"map": "../x", "mode": "vote"}).status_code == 422

    assert c.put(f"/api/hosts/{host['id']}/alerts", json={"webhook": "http://x"}).status_code == 422
    assert c.put(f"/api/hosts/{host['id']}/alerts", json={"webhook": "https://discord.com/api/webhooks/1/a"}).json() == {"alerts_enabled": True}
    assert pushed[-1] == {"alert_webhook": "https://discord.com/api/webhooks/1/a"}
    assert c.get("/api/hosts").json()[0]["alerts_enabled"] is True


def test_database_backup(panel):
    c, p = panel
    c.get("/login?token=launch-token")
    c.post("/api/hosts", json={"name": "main", "address": "203.0.113.5"})
    target = p.main.backup_database()
    import sqlite3

    assert sqlite3.connect(target).execute("select name from host").fetchall() == [("main",)]


def test_opentdm_maplist_kind():
    from panel.files_api import _entries, _list_kind

    assert _list_kind("opentdm", "maplist.txt") == "opentdm"
    assert _entries("opentdm", "# c\nq2dm1\nfoo 1\n") == {"q2dm1": "rotation", "foo": "vote"}


def test_create_server_with_display_name(panel):
    c, _ = panel
    c.get("/login?token=launch-token")
    host = c.post("/api/hosts", json={"name": "de", "address": "203.0.113.9"}).json()
    created = c.post("/api/servers", json={"host_id": host["id"], "mod": "opentdm", "port": 27910,
                                           "hostname": "dropslugs.com | OpenTDM #1 | DE"}).json()
    assert created["name"] == "dropslugs-com-opentdm-1-de"
    rows = {r["name"]: r for r in c.get(f"/api/servers/{created['id']}").json()["cvars"]}
    assert rows["hostname"]["effective"] == "dropslugs.com | OpenTDM #1 | DE" and rows["hostname"]["source"] == "server"
    bad = c.post("/api/servers", json={"host_id": host["id"], "name": "Bad Name", "mod": "opentdm", "port": 27911})
    assert bad.status_code == 422 and "hostname" in bad.json()["detail"]


def test_demo_upload_sync(panel, monkeypatch):
    c, _ = panel
    import panel.tunnels as tunnels_mod

    pushed = []

    async def fake_request(host, method, path, timeout=15, **kwargs):
        if path == "/settings":
            pushed.append(kwargs["json"]["demo_upload"])
            return {}
        if path == "/uploads":
            return {"configured": True, "servers": {}}
        raise AssertionError(path)

    monkeypatch.setattr(tunnels_mod.manager, "request", fake_request)
    c.get("/login?token=launch-token")
    host = c.post("/api/hosts", json={"name": "main", "address": "203.0.113.5"}).json()
    s1 = c.post("/api/servers", json={"host_id": host["id"], "name": "tdm1", "mod": "opentdm", "port": 27910}).json()
    s2 = c.post("/api/servers", json={"host_id": host["id"], "name": "tdm2", "mod": "opentdm", "port": 27911}).json()

    # no g_demo_hostname yet -> refused and not saved
    assert c.put(f"/api/servers/{s1['id']}/demo-upload", json={"enabled": True}).status_code == 422
    c.put(f"/api/layers/server/{s1['id']}/cvars/g_demo_hostname", json={"value": "MDP"})
    c.put(f"/api/layers/server/{s2['id']}/cvars/g_demo_hostname", json={"value": "MDP"})
    assert c.put(f"/api/servers/{s1['id']}/demo-upload", json={"enabled": True}).json() == {"upload_demos": True}
    assert c.put(f"/api/servers/{s2['id']}/demo-upload", json={"enabled": True}).status_code == 422  # duplicate prefix
    c.put(f"/api/layers/server/{s2['id']}/cvars/g_demo_hostname", json={"value": "MDP2"})
    c.put(f"/api/servers/{s2['id']}/demo-upload", json={"enabled": True})
    assert pushed[-1] == {"servers": {"tdm1": "MDP", "tdm2": "MDP2"}}

    assert c.put(f"/api/hosts/{host['id']}/demo-upload", json={"endpoint": "https://x.r2.cloudflarestorage.com"}).status_code == 422
    status = c.put(f"/api/hosts/{host['id']}/demo-upload", json={"endpoint": "https://x.r2.cloudflarestorage.com",
                                                                 "access_key_id": "id", "secret_access_key": "sec"}).json()
    assert status["configured"] is True and "sec" not in str(status)
    assert pushed[-1]["secret_access_key"] == "sec" and pushed[-1]["servers"]["tdm2"] == "MDP2"
