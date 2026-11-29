import os
import struct
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from agent import files, main, runtime

TOKEN = "t" * 40
H = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "ROOT", tmp_path)
    monkeypatch.setattr(runtime, "STATE", tmp_path / ".q2")
    monkeypatch.setattr(files, "DOWNLOADS", tmp_path / "downloads")
    (tmp_path / "data/baseq2").mkdir(parents=True)
    return tmp_path


def make_zip(path, members):
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)


def make_pak(path, members):
    data, directory, offset = b"", b"", 12
    for name, content in members.items():
        directory += name.encode().ljust(56, b"\0") + struct.pack("<ii", offset + len(data), len(content))
        data += content
    path.write_bytes(b"PACK" + struct.pack("<ii", 12 + len(data), len(directory)) + data + directory)


def test_maps_and_publish(root):
    base = root / "data/baseq2"
    make_pak(base / "pak0.pak", {"maps/q2dm1.bsp": b"x", "pics/a.pcx": b"y"})
    make_zip(base / "q2dl-maps-foo.pkz", {"maps/Foo.bsp": b"bsp", "textures/foo/wall.wal": b"w", "readme.txt": b"no"})
    make_zip(base / "q2dl-maps-bar.pkz", {"maps/bar.bsp": b"bsp"})
    (base / "maps").mkdir()
    (base / "maps/loose.bsp").write_bytes(b"l")
    assert files.game_maps() == {"q2dm1": "pak0.pak", "bar": "q2dl-maps-bar.pkz", "foo": "q2dl-maps-foo.pkz", "loose": "maps/"}

    result = files.publish()
    public = root / "downloads/current/public"
    assert sorted(result["maps"]) == ["bar", "foo", "loose"]
    assert (public / "maps/foo.bsp").read_bytes() == b"bsp"
    assert (public / "maps/foo.filelist").read_text() == "textures/foo/wall.wal\n"
    assert not (public / "maps/bar.filelist").exists()  # never an empty filelist (R1Q2 crashes on it)
    assert not (public / "maps/q2dm1.bsp").exists() and not (public / "readme.txt").exists()
    assert files.http_maps() == ["bar", "foo", "loose"]
    first = (root / "downloads/current").resolve()
    files.publish()
    assert (root / "downloads/current").resolve() != first and first.exists()  # previous release kept


def test_unsafe_pack_rejected(root, tmp_path):
    bad = tmp_path / "bad.pkz"
    make_zip(bad, {"../evil.bsp": b"x"})
    with pytest.raises(ValueError):
        files.check_pack(bad)


def test_asset_paths():
    for good in ("q2dl-maps-x.pkz", "maps/foo.bsp", "textures/a/b.wal"):
        files.validate_asset_path(good)
    for bad in ("../x.pkz", "foo.txt", "maps/../../etc", "server.cfg", "maps/x.cfg", "maps/x.exe"):
        with pytest.raises(ValueError):
            files.validate_asset_path(bad)


def test_upload_delete_api(root, monkeypatch):
    monkeypatch.setenv("Q2_AGENT_TOKEN", TOKEN)
    c = TestClient(main.app)
    archive = root / "upload.pkz"
    make_zip(archive, {"maps/new.bsp": b"bsp"})
    response = c.put("/assets/q2dl-maps-new.pkz", content=archive.read_bytes(), headers=H)
    assert response.status_code == 200, response.text
    assert c.get("/maps", headers=H).json()["game"]["new"] == "q2dl-maps-new.pkz"
    pak = root / "upload.pak"
    make_pak(pak, {"maps/q2dm1.bsp": b"x"})
    assert c.put("/assets/pak0.pak", content=pak.read_bytes(), headers=H).status_code == 200
    assert c.put("/assets/pak9.pak", content=b"PACKgarbage", headers=H).status_code == 422
    assert c.put("/assets/evil.sh", content=b"x", headers=H).status_code == 422
    assert c.put("/assets/broken.pkz", content=b"not a zip", headers=H).status_code == 422
    assert not list((root / "data/baseq2").glob(".upload-*"))
    assert c.delete("/assets/q2dl-maps-new.pkz", headers=H).json() == {"ok": True}


def test_demos(root, monkeypatch):
    monkeypatch.setenv("Q2_AGENT_TOKEN", TOKEN)
    demos = root / "state/duel1/demos"
    demos.mkdir(parents=True)
    (demos / "new.mvd2").write_bytes(b"new")
    (demos / "old.mvd2").write_bytes(b"old")
    old = time.time() - 40 * 86400
    os.utime(demos / "old.mvd2", (old, old))
    c = TestClient(main.app)
    listed = c.get("/demos", headers=H).json()
    assert [d["name"] for d in listed["demos"]] == ["new.mvd2", "old.mvd2"]
    assert listed["settings"]["demo_retention_days"] == 30
    assert c.get("/demos/duel1/new.mvd2", headers=H).content == b"new"
    assert c.get("/demos/duel1/..%2Fx", headers=H).status_code in (404, 422)
    assert files.prune_demos(30) == 1 and not (demos / "old.mvd2").exists()
    assert c.put("/settings", json={"demo_retention_days": 7}, headers=H).json()["demo_retention_days"] == 7
    assert c.delete("/demos/duel1/new.mvd2", headers=H).json() == {"ok": True}


def test_demo_with_hash_in_name_can_be_downloaded_and_deleted(root, monkeypatch):
    monkeypatch.setenv("Q2_AGENT_TOKEN", TOKEN)
    demos = root / "state/tdm3/demos"
    demos.mkdir(parents=True)
    name = "dropslugs.com___OpenTDM_#3___DE_20261129-033342_medusa.mvd2"
    (demos / name).write_bytes(b"demo")
    with pytest.raises(ValueError):
        files.demo_path("tdm3", "../x.mvd2")
    c = TestClient(main.app)
    url = "/demos/tdm3/" + name.replace("#", "%23")
    assert c.get(url, headers=H).content == b"demo"
    assert c.delete(url, headers=H).status_code == 200 and not (demos / name).exists()
