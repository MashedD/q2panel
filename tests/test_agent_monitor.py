import json

import pytest
from fastapi.testclient import TestClient

from agent import main, monitor, runtime

TOKEN = "t" * 40
H = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "ROOT", tmp_path)
    monkeypatch.setattr(runtime, "STATE", tmp_path / ".q2")
    monkeypatch.setenv("Q2_AGENT_TOKEN", TOKEN)
    (tmp_path / "compose.yml").write_text(json.dumps({"services": {"quake2-ffa1": {"ports": ["27913:27913/udp"], "labels": {}}}}))
    (tmp_path / "servers/ffa1").mkdir(parents=True)
    (tmp_path / "servers/ffa1/secrets.cfg").write_text('set rcon_password "abc123"\nset sv_password ""\n')
    (tmp_path / "state/ffa1/logs").mkdir(parents=True)
    return TestClient(main.app), tmp_path


def test_logs_tail_and_follow(client):
    c, root = client
    log = root / "state/ffa1/logs/27913.log"
    log.write_bytes(b"".join(f"line {i}\n".encode() for i in range(500)) + b"\xc8\xe5llo\n")
    first = c.get("/servers/ffa1/logs?lines=3", headers=H).json()
    assert first["text"] == "line 498\nline 499\nHello\n" and first["file"] == "27913.log"
    with log.open("ab") as handle:
        handle.write(b"new line\n")
    follow = c.get(f"/servers/ffa1/logs?offset={first['offset']}", headers=H).json()
    assert follow["text"] == "new line\n" and not follow["reset"]
    log.write_bytes(b"rotated\n")
    assert c.get(f"/servers/ffa1/logs?offset={follow['offset']}", headers=H).json()["reset"] is True
    assert c.get("/servers/nope/logs", headers=H).status_code == 404
    assert c.get("/servers/..%2Fx/logs", headers=H).status_code in (404, 422)


def test_rcon_uses_secret_file(client, monkeypatch):
    c, _ = client
    sent = {}

    def fake_rcon(port, password, command, host, timeout):
        sent.update(port=port, password=password, command=command)
        return "ok\n"

    monkeypatch.setattr(monitor.q2rcon, "rcon", fake_rcon)
    assert c.post("/servers/ffa1/rcon", json={"command": "status"}, headers=H).json() == {"output": "ok\n"}
    assert sent == {"port": 27913, "password": "abc123", "command": "status"}


def test_cpu_percent():
    stats = {"cpu_stats": {"cpu_usage": {"total_usage": 300}, "system_cpu_usage": 2000, "online_cpus": 2},
             "precpu_stats": {"cpu_usage": {"total_usage": 100}, "system_cpu_usage": 1000}}
    assert monitor._cpu_percent(stats) == 40.0


def test_history_persists(client):
    _, root = client
    monitor.HISTORY.clear()
    monitor.HISTORY.append({"t": int(__import__("time").time()), "players": {"ffa1": 2}})
    monitor.HISTORY.append({"t": 1, "players": {}})  # older than 24 h
    monitor.save_history()
    monitor.HISTORY.clear()
    monitor.load_history()
    assert [p["players"] for p in monitor.HISTORY] == [{"ffa1": 2}]
    monitor.HISTORY.clear()


async def test_alerts(client, monkeypatch):
    from agent import alerts

    sent = []

    async def fake_send(text):
        sent.append(text)
        return True

    monkeypatch.setattr(alerts, "send", fake_send)
    alerts._failures.clear()
    alerts._down.clear()
    down = {"players": {"ffa1": None, "ffa2": 0}}
    for _ in range(alerts.DOWN_AFTER + 2):
        await alerts.evaluate(down)
    assert len([m for m in sent if "ffa1" in m]) == 1 and "not answered" in sent[0]
    await alerts.evaluate({"players": {"ffa1": 3}})
    assert "back online" in sent[-1]


def test_settings_webhook_validation(client):
    c, _ = client
    assert c.put("/settings", json={"alert_webhook": "http://insecure"}, headers=H).status_code == 422
    saved = c.put("/settings", json={"alert_webhook": "https://discord.com/api/webhooks/1/x"}, headers=H).json()
    assert saved["alert_webhook"] is True and saved["demo_retention_days"] == 30
