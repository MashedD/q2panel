import socket
import threading

import pytest

from q2lib import rcon, status

RESPONSE = (
    b"\xff\xff\xff\xffprint\n"
    b"\\hostname\\MDP \xc4uel\\mapname\\q2dm1\\maxclients\\16\n"
    b'12 48 "Player\x81One"\n'
    b'-1 999 "bot"\n'
)


def fake_server(reply: bytes):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    received = []

    def serve():
        data, addr = sock.recvfrom(65535)
        received.append(data)
        sock.sendto(reply, addr)
        sock.close()

    threading.Thread(target=serve, daemon=True).start()
    return sock.getsockname()[1], received


def test_parse_status_players_and_colours():
    result = status.parse_status(RESPONSE)
    assert result.mapname == "q2dm1"
    assert result.info["hostname"] == "MDP Duel"
    assert [(p.name, p.frags, p.ping) for p in result.players] == [("PlayerOne", 12, 48), ("bot", -1, 999)]
    assert result.to_dict()["maxclients"] == 16


@pytest.mark.parametrize("data", [b"garbage", b"\xff\xff\xff\xffprint\nno info", b"\xff\xff\xff\xffprint\n\\a\\b\n"])
def test_parse_status_rejects(data):
    with pytest.raises(ValueError):
        status.parse_status(data)


def test_query_roundtrip():
    port, received = fake_server(RESPONSE)
    assert status.query("127.0.0.1", port).mapname == "q2dm1"
    assert received == [b"\xff\xff\xff\xffstatus\n"]


def test_rcon_roundtrip_and_errors():
    port, received = fake_server(b"\xff\xff\xff\xffprint\nok\n")
    assert rcon.rcon(port, "abc123", "status") == "ok\n"
    assert received == [b'\xff\xff\xff\xffrcon "abc123" status\n']

    port, _ = fake_server(b"\xff\xff\xff\xffprint\nBad rcon_password.\n")
    with pytest.raises(rcon.RconError):
        rcon.rcon(port, "abc123", "status")

    for password, command in (('has"quote', "status"), ("ok", "map q2dm1\nquit")):
        with pytest.raises(rcon.RconError):
            rcon.rcon(1, password, command)
