from fastapi.testclient import TestClient

from agent import docker_api, main

TOKEN = "t" * 40


def client(monkeypatch):
    monkeypatch.setenv("Q2_AGENT_TOKEN", TOKEN)
    return TestClient(main.app)


def test_requires_token(monkeypatch):
    c = client(monkeypatch)
    assert c.get("/health").status_code == 401
    assert c.get("/health", headers={"Authorization": "Bearer wrong"}).status_code == 401
    response = c.get("/health", headers={"Authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 200 and response.json()["ok"]


def test_game_server_discovery():
    items = [
        {"Names": ["/q2pro-server-quake2-opentdm1-1"], "Image": "q2pro-server:abc", "State": "running", "Status": "Up",
         "Ports": [{"PrivatePort": 27910, "PublicPort": 27910, "Type": "udp"}],
         "Labels": {"com.docker.compose.service": "quake2-opentdm1", "com.docker.compose.project": "q2pro-server"}},
        {"Names": ["/q2-agent"], "Image": "q2-agent", "State": "running", "Ports": [], "Labels": {}},
        {"Names": ["/q2pro-server-quake2-openffa1-1"], "Image": "x", "State": "exited", "Status": "Exited", "Ports": [],
         "Labels": {"com.docker.compose.service": "quake2-openffa1"}},
    ]
    servers = docker_api.game_servers(items)
    assert [(s["name"], s["port"], s["state"]) for s in servers] == [("openffa1", None, "exited"), ("opentdm1", 27910, "running")]


def test_status_endpoint(monkeypatch):
    async def fake_containers(all_=True):
        return [{"Names": ["/x"], "Image": "i", "State": "exited", "Status": "Exited", "Ports": [],
                 "Labels": {"com.docker.compose.service": "quake2-a"}}]

    monkeypatch.setattr(docker_api, "containers", fake_containers)
    data = client(monkeypatch).get("/status", headers={"Authorization": f"Bearer {TOKEN}"}).json()
    assert data["servers"][0]["name"] == "a" and data["servers"][0]["online"] is False
    assert "mem_total" in data["metrics"]
