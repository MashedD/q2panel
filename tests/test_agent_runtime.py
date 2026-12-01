import json
import stat

import pytest

from agent import runtime


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "ROOT", tmp_path)
    monkeypatch.setattr(runtime, "STATE", tmp_path / ".q2")
    return tmp_path


def compose(*services):
    return json.dumps({"name": "q2", "services": {
        f"quake2-{name}": {"ports": [f"{port}:{port}/udp"], "labels": {"q2.config-hash": digest, "q2.mod": "openffa"},
                           "volumes": [f"./state/{name}/demos:/q2pro-server/openffa/demos"]}
        for name, port, digest in services}})


def test_write_files_validates_and_cleans(root):
    with pytest.raises(ValueError):
        runtime.write_files({"../etc/passwd": "x"}, "1")
    with pytest.raises(ValueError):
        runtime.write_files({"agent/token": "x"}, "1")
    files = {"compose.yml": "{}", ".env": "", "servers/a/server.cfg": "set x 1\n", "servers/a/secrets.cfg": "set rcon_password \"p\"\n",
             "games/openffa/motd/motd.txt": "hi"}
    result = runtime.write_files(files, "1")
    assert len(result["changed"]) == 5
    assert stat.S_IMODE((root / "servers/a/secrets.cfg").stat().st_mode) == 0o600
    assert stat.S_IMODE((root / "servers/a/server.cfg").stat().st_mode) == 0o644
    # unchanged files are not rewritten, removed files are deleted
    files.pop("games/openffa/motd/motd.txt")
    result = runtime.write_files(files, "2")
    assert result == {"changed": [], "removed": ["games/openffa/motd/motd.txt"]}
    assert not (root / "games/openffa/motd/motd.txt").exists()
    assert runtime._manifest()["revision"] == "2"


async def test_converge_defers_busy_and_skips_legacy(root, monkeypatch):
    (root / "compose.yml").write_text(compose(("a", 27910, "new"), ("b", 27911, "new"), ("c", 27912, "same"), ("d", 27913, "new")))
    calls = []

    async def states():
        return {"ours": {"quake2-a": {"state": "running", "hash": "old"}, "quake2-b": {"state": "running", "hash": "old"},
                         "quake2-c": {"state": "running", "hash": "same"}},
                "legacy_ports": {27913: "quake2-quake2-d-1"}}

    async def players(port):
        return {27910: 3, 27911: 0}.get(port)

    async def fake_run(job, *args, **kwargs):
        calls.append(args)
        return 0, ""

    monkeypatch.setattr(runtime, "service_states", states)
    monkeypatch.setattr(runtime, "players_on", players)
    monkeypatch.setattr(runtime, "run", fake_run)

    result = await runtime.converge(None, "when-empty")
    assert result["started"] == ["quake2-b"]
    assert result["deferred"] == ["quake2-a"]
    assert result["blocked"] == {"quake2-d": "quake2-quake2-d-1"}
    assert calls[-1][-1] == "quake2-b" and "up" in calls[-1]
    assert "quake2-a" in runtime._pending()

    result = await runtime.converge(None, "force")
    assert sorted(result["started"]) == ["quake2-a", "quake2-b"]
    assert runtime._pending() == {}


def test_prepare_dirs(root):
    runtime.prepare_dirs(json.loads(compose(("a", 27910, "x")))["services"])
    assert (root / "state/a/demos").is_dir() and (root / "data/baseq2").is_dir()


async def test_prune_images_keeps_current_and_recent(root, monkeypatch):
    (root / "compose.yml").write_text(json.dumps({"services": {"quake2-a": {"image": "q2-server:cur", "ports": ["1:1/udp"]}}}))
    calls = []

    async def fake_run(job, *args, **kwargs):
        calls.append(args)
        if args[:2] == ("docker", "images"):
            return 0, "\n".join([
                "q2-server:cur 2026-11-28 10:00:00 +0000 UTC",
                "q2-server:old1 2026-11-27 10:00:00 +0000 UTC",
                "q2-server:old2 2026-11-26 10:00:00 +0000 UTC",
                "q2-server:old3 2026-11-25 10:00:00 +0000 UTC",
                "q2-server:old4 2026-11-24 10:00:00 +0000 UTC"])
        return 0, ""

    monkeypatch.setattr(runtime, "run", fake_run)
    await runtime.prune_images(None, "q2-server:cur")
    removed = [a[2] for a in calls if a[:2] == ("docker", "rmi")]
    assert removed == ["q2-server:old3", "q2-server:old4"]


def test_published_ports():
    services = {"quake2-a": {"ports": ["27910:27910/udp", "27910:27910/tcp"]}, "quake2-b": {"ports": ["27911:27911/udp"]}}
    assert runtime.published_ports(services) == [("tcp", 27910), ("udp", 27910), ("udp", 27911)]
