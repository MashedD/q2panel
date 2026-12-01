"""Golden test: importing the legacy repo and rendering gives the same startup cvars."""
import json
from pathlib import Path

import pytest

from panel import importer, render
from q2lib import cfg

LEGACY = Path(__file__).resolve().parents[2] / "quake2-server" / "hosts" / "main"
pytestmark = pytest.mark.skipif(not LEGACY.exists(), reason="legacy quake2-server repo not checked out next to this one")


def rendered_effective(server_cfg: str, files: dict[str, str]) -> dict[str, str]:
    def read(name):
        if name == "q2-server.cfg":
            return server_cfg
        if name == "q2-secrets.cfg":
            return ""
        return files.get(name)

    evaluation = cfg.evaluate("q2-server.cfg", read)
    assert not evaluation.missing, evaluation.missing
    return {name: c.value for name, c in evaluation.cvars.items()}


def test_import_is_exact():
    _, servers, shared, server_layers, files, report = importer.plan(LEGACY)
    assert sorted(report.servers) == ["openffa1", "openffa2", "openffa3", "opentdm1", "opentdm2", "opentdm3"]
    for legacy in servers:
        spec = render.ServerSpec(legacy.name, legacy.group, legacy.port, q2stats=False, layers={
            "global": shared["global"], "mod": shared[f"mod:{legacy.group}"], "server": server_layers[legacy.name]})
        got = rendered_effective(render.server_cfg(spec), files[legacy.group])
        expected = importer.legacy_effective(LEGACY, legacy)
        assert got == expected, legacy.name


def test_layers_are_sensible():
    _, _, shared, server_layers, files, report = importer.plan(LEGACY)
    assert shared["global"]["cvars"]["sv_downloadserver"]["value"].startswith("http://")
    assert "flood_waves" in shared["mod:opentdm"]["cvars"]
    assert server_layers["opentdm3"]["cvars"]["g_gamemode"]["value"] == "2"
    assert shared["mod:opentdm"]["cvars"]["logfile_name"] == {"value": "${net_port}.log", "flag": "set", "raw": True, "comment": ""}
    # vote configs stay files and are exec'd before the flattened cvars
    assert "configs/defaults.cfg" in files["opentdm"]
    assert {"text": "exec configs/defaults.cfg", "when": "pre"} in shared["mod:opentdm"]["commands"]
    # inlined chain files are not duplicated as files
    assert "opentdm-common.cfg" not in files["opentdm"]
    assert not any("secret" in p for f in files.values() for p in f)


def test_compose_render():
    _, servers, shared, server_layers, files, _ = importer.plan(LEGACY)
    specs = [render.ServerSpec(s.name, s.group, s.port, start_map=s.start_map, q2stats=s.q2stats, layers={
        "global": shared["global"], "mod": shared[f"mod:{s.group}"], "server": server_layers[s.name]}) for s in servers]
    host = render.HostSpec("main", specs, files, {"q2pro": "v1.7.0"})
    bundle = render.bundle(host, masked=True)
    compose = json.loads(bundle["compose.yml"])
    tdm1 = compose["services"]["quake2-opentdm1"]
    # the legacy setup streams MVD (sv_mvd_enable 2): relays connect over TCP on the game port
    assert tdm1["ports"] == ["27910:27910/udp", "27910:27910/tcp"]
    assert "shuf -n1 opentdm/maps.txt" in tdm1["command"][2]
    assert "./games/opentdm/configs:/q2pro-server/opentdm/configs:ro" in tdm1["volumes"]
    assert 'set g_send_stats "1"' in bundle["servers/opentdm1/server.cfg"]
    assert "g_stats_token" in bundle["servers/opentdm1/secrets.cfg"]
    assert "g_stats_token" not in bundle["servers/openffa1/secrets.cfg"]


def test_reset_cfg_reapplies_server_and_template_settings():
    spec = render.ServerSpec("duel", "opentdm", 27912, layers={
        "global": {"cvars": {"hostname": {"value": "g", "flag": "set"}}},
        "template": {"cvars": {"g_powerupflags": {"value": "14", "flag": "set"}}},
        "server": {"cvars": {"g_match_time": {"value": "600", "flag": "set"}}}})
    text = render.reset_cfg(spec)
    assert 'set g_powerupflags "14"' in text and 'set g_match_time "600"' in text and "hostname" not in text
    bundle = render.bundle(render.HostSpec("h", [spec], {"opentdm": {"defaults.cfg": "x"}}, {"q2pro": "x"}))
    assert "servers/duel/reset.cfg" in bundle
    assert "./servers/duel/reset.cfg:/q2pro-server/opentdm/q2-reset.cfg:ro" in json.loads(bundle["compose.yml"])["services"]["quake2-duel"]["volumes"]


def test_q2admin_can_be_switched_off():
    layers = {"mod": {"commands": [{"text": 'addlrconcmd "status"', "when": "post"}, {"text": "setmaster x", "when": "post"}]}}
    on = render.ServerSpec("duel", "opentdm", 27912, layers=layers)
    off = render.ServerSpec("duel", "opentdm", 27912, q2admin=False, layers=layers)
    bundle = render.bundle(render.HostSpec("h", [on], {}, {"q2pro": "x"}))
    assert "sys_forcegamelib" not in json.loads(bundle["compose.yml"])["services"]["quake2-duel"]["command"]
    assert "addlrconcmd" in render.server_cfg(on)
    bundle = render.bundle(render.HostSpec("h", [off], {}, {"q2pro": "x"}))
    command = json.loads(bundle["compose.yml"])["services"]["quake2-duel"]["command"]
    assert command[command.index("sys_forcegamelib") + 1] == "/q2pro-server/opentdm/gamex86_64-opentdm.so"
    assert command.index("sys_forcegamelib") < command.index("+exec")
    assert "addlrconcmd" not in render.server_cfg(off) and "setmaster x" in render.server_cfg(off)
    # mods without a proxy ignore the flag
    ffa = render.ServerSpec("ffa", "openffa", 27913, q2admin=False)
    assert "sys_forcegamelib" not in json.loads(render.bundle(render.HostSpec("h", [ffa], {}, {"q2pro": "x"}))["compose.yml"])["services"]["quake2-ffa"]["command"]
