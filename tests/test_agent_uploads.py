import json
import os
import time

import pytest
from fastapi.testclient import TestClient

from agent import main, runtime, uploads

TOKEN = "t" * 40
H = {"Authorization": f"Bearer {TOKEN}"}
CFG = {"endpoint": "https://acc.r2.cloudflarestorage.com", "access_key_id": "KEYID", "secret_access_key": "SECRET",
       "servers": {"tdm1": "MDP"}}


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "ROOT", tmp_path)
    monkeypatch.setattr(runtime, "STATE", tmp_path / ".q2")
    demos = tmp_path / "state/tdm1/demos"
    demos.mkdir(parents=True)
    old = time.time() - 600
    for name in ("MDP_a_q2dm1.mvd2", "MDP_b_q2dm2.mvd2.gz", "notes.txt"):
        (demos / name).write_bytes(b"x" * 10)
        os.utime(demos / name, (old, old))
    (demos / "MDP_c_recording.mvd2").write_bytes(b"live")  # fresh: still recording
    uploads._status.update(last_error=None, failing_rounds=0, alerted=False)
    return tmp_path


def test_candidates(root):
    names = [p.name for _, _, p in uploads.candidates(CFG, {})]
    assert names == ["MDP_a_q2dm1.mvd2", "MDP_b_q2dm2.mvd2.gz"]
    state = {"tdm1/MDP_a_q2dm1.mvd2": {"size": 10}}
    assert [p.name for _, _, p in uploads.candidates(CFG, state)] == ["MDP_b_q2dm2.mvd2.gz"]
    state = {"tdm1/MDP_a_q2dm1.mvd2": {"size": 3}}  # changed since: upload again
    assert len(uploads.candidates(CFG, state)) == 2


async def test_round_uploads_with_rclone_and_env(root, monkeypatch):
    runtime.save_settings({"demo_upload": CFG})
    calls = []

    async def fake_run(job, *args, check=True, quiet=False, env=None):
        calls.append((args, env))
        return 0, ""

    monkeypatch.setattr(runtime, "run", fake_run)
    result = await uploads.run_round()
    assert result == {"uploaded": 2, "failed": 0}
    args, env = calls[0]
    assert args[:6] == ("nice", "-n", "19", "ionice", "-c", "3")
    assert args[6:10] == ("rclone", "copyto", str(root / "state/tdm1/demos/MDP_a_q2dm1.mvd2"), ":s3:q2demos/MDP/MDP_a_q2dm1.mvd2")
    assert "SECRET" not in " ".join(args) and env == {"RCLONE_S3_ACCESS_KEY_ID": "KEYID", "RCLONE_S3_SECRET_ACCESS_KEY": "SECRET"}
    assert "--s3-provider" in args and "Cloudflare" in args and "--s3-no-head" in args
    assert (await uploads.run_round()) == {"uploaded": 0, "failed": 0}  # nothing left
    assert uploads.summary()["servers"]["tdm1"] == {"prefix": "MDP", "uploaded": 2, "waiting": 0}


async def test_failure_keeps_state_and_alerts_once(root, monkeypatch):
    runtime.save_settings({"demo_upload": CFG})
    alerts_sent = []

    async def failing(job, *args, **kwargs):
        return 1, "AccessDenied"

    async def fake_send(text):
        alerts_sent.append(text)
        return True

    from agent import alerts
    monkeypatch.setattr(runtime, "run", failing)
    monkeypatch.setattr(alerts, "send", fake_send)
    for _ in range(uploads.ALERT_AFTER + 2):
        assert (await uploads.run_round())["failed"] == 1
    assert len(alerts_sent) == 1 and "AccessDenied" in alerts_sent[0]
    assert uploads.load_state() == {} and "AccessDenied" in uploads.summary()["last_error"]


def test_not_configured_is_idle(root):
    import asyncio

    runtime.save_settings({"demo_upload": {"servers": {"tdm1": "MDP"}}})
    assert asyncio.run(uploads.run_round())["skipped"] == "not configured"
    assert uploads.summary()["servers"]["tdm1"]["waiting"] == 2


def test_settings_validation_and_secret_hidden(root, monkeypatch):
    monkeypatch.setenv("Q2_AGENT_TOKEN", TOKEN)
    c = TestClient(main.app)
    bad = [{**CFG, "endpoint": "http://x"}, {**CFG, "servers": {"a": "bad prefix"}},
           {**CFG, "servers": {"a": "MDP", "b": "MDP"}}]
    for body in bad:
        assert c.put("/settings", json={"demo_upload": body}, headers=H).status_code == 422
    saved = c.put("/settings", json={"demo_upload": CFG}, headers=H).json()
    assert saved["demo_upload"] == {"configured": True, "servers": {"tdm1": "MDP"}} and "SECRET" not in json.dumps(saved)
    demos = c.get("/demos", headers=H).json()
    assert "SECRET" not in json.dumps(demos) and all(d["uploaded"] is False for d in demos["demos"])


async def test_custom_bucket(root, monkeypatch):
    runtime.save_settings({"demo_upload": {**CFG, "bucket": "q2demos-ds"}})
    calls = []

    async def fake_run(job, *args, check=True, quiet=False, env=None):
        calls.append(args)
        return 0, ""

    monkeypatch.setattr(runtime, "run", fake_run)
    await uploads.run_round()
    assert calls[0][9] == ":s3:q2demos-ds/MDP/MDP_a_q2dm1.mvd2"
    assert uploads.summary()["bucket"] == "q2demos-ds"
    assert uploads.validate({**CFG, "bucket": "Bad_Bucket"})
    assert uploads.validate({**CFG, "bucket": "q2demos-ds"}) is None
