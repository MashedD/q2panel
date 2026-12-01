from agent import firewall


class FakeIptables:
    """Tiny in-memory model of the iptables commands firewall.py uses."""

    def __init__(self):
        self.chains = {"DOCKER-USER": ["-A DOCKER-USER -j Q2PRO-DOCKER", "-A DOCKER-USER -j RETURN"]}

    async def __call__(self, binary, w, *args):
        if binary == "ip":
            return 0, "default via 203.0.113.1 dev ens3 proto dhcp"
        op, chain, *rest = args
        if op in ("-L", "-S"):
            if chain not in self.chains:
                return 1, ""
            return 0, "\n".join([f"-N {chain}"] + self.chains[chain])
        if op == "-N":
            if chain in self.chains:
                return 1, "exists"
            self.chains[chain] = []
            return 0, ""
        if op == "-F":
            self.chains[chain] = []
            return 0, ""
        rule = " ".join(["-A", chain, *rest])
        if op == "-A":
            self.chains[chain].append(rule)
        elif op == "-I":
            self.chains[chain].insert(int(rest[0]) - 1, " ".join(["-A", chain, *rest[1:]]))
        elif op == "-D":
            if rule not in self.chains[chain]:
                return 1, ""
            self.chains[chain].remove(rule)
        return 0, ""


async def test_firewall_hook_stays_first(monkeypatch):
    fake = FakeIptables()
    monkeypatch.setattr(firewall, "_cmd", fake)
    assert "installed" in await firewall._ensure_one("iptables", [("udp", 27916), ("udp", 27910), ("tcp", 27910)])
    assert fake.chains["DOCKER-USER"][0] == "-A DOCKER-USER -j Q2PANEL"
    assert fake.chains["Q2PANEL"][0] == "-A Q2PANEL -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT"
    assert fake.chains["Q2PANEL"][1] == "-A Q2PANEL -p tcp -m conntrack --ctstate NEW,ESTABLISHED --ctorigdstport 27910 -j ACCEPT"
    assert fake.chains["Q2PANEL"][2].startswith("-A Q2PANEL -p udp ") and "27910" in fake.chains["Q2PANEL"][2]
    assert fake.chains["Q2PANEL"][-2:] == ["-A Q2PANEL -i ens3 -j DROP", "-A Q2PANEL -j RETURN"]
    assert await firewall._ensure_one("iptables", [("tcp", 27910), ("udp", 27910), ("udp", 27916)]) == "iptables: ok"
    # the old helper re-inserts itself on top after a Docker restart
    fake.chains["DOCKER-USER"].insert(0, "-A DOCKER-USER -j Q2PRO-DOCKER")
    await firewall._ensure_one("iptables", [("tcp", 27910), ("udp", 27910), ("udp", 27916)])
    assert fake.chains["DOCKER-USER"][0] == "-A DOCKER-USER -j Q2PANEL"
    assert fake.chains["DOCKER-USER"].count("-A DOCKER-USER -j Q2PANEL") == 1
