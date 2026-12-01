"""Firewall for Docker-published ports (they bypass UFW), in Docker's DOCKER-USER hook.

Our Q2PANEL chain is kept as the first rule of DOCKER-USER:
  - replies to container traffic are accepted,
  - the ports panel-managed servers publish are accepted (UDP game ports, TCP
    for MVD/GTV relays when sv_mvd_enable is 2),
  - any other new connection arriving on the public interface is dropped, so a
    container port published by mistake is not reachable from the internet,
  - everything else (container egress, local traffic) returns to Docker's rules.
It replaces the Q2PRO-DOCKER chain of the old quake2-server setup. `ensure` also
runs periodically, because Docker may rebuild DOCKER-USER when it restarts.
"""
from __future__ import annotations

import asyncio
import os
import re
import shutil

CHAIN = "Q2PANEL"


async def _cmd(*args: str) -> tuple[int, str]:
    process = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    out, _ = await process.communicate()
    return process.returncode, out.decode(errors="replace")


async def _ensure_one(binary: str, ports: list[tuple[str, int]]) -> str:
    code, _ = await _cmd(binary, "-w", "-n", "-L", "DOCKER-USER")
    if code != 0:
        return f"{binary}: no DOCKER-USER chain, skipped"
    await _cmd(binary, "-w", "-N", CHAIN)
    desired = [f"-A {CHAIN} -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT"]
    desired += [f"-A {CHAIN} -p {proto} -m conntrack --ctstate NEW,ESTABLISHED --ctorigdstport {p} -j ACCEPT"
                for proto, p in sorted(set(ports))]
    wan = await wan_interface(binary)
    if wan:
        desired.append(f"-A {CHAIN} -i {wan} -j DROP")
    desired.append(f"-A {CHAIN} -j RETURN")
    _, current = await _cmd(binary, "-w", "-S", CHAIN)
    if [line for line in current.splitlines() if line.startswith("-A ")] != desired:
        await _cmd(binary, "-w", "-F", CHAIN)
        for rule in desired:
            await _cmd(binary, "-w", *rule.split())
    _, hook = await _cmd(binary, "-w", "-S", "DOCKER-USER")
    rules = [line for line in hook.splitlines() if line.startswith("-A ")]
    if not rules or rules[0] != f"-A DOCKER-USER -j {CHAIN}":
        while (await _cmd(binary, "-w", "-D", "DOCKER-USER", "-j", CHAIN))[0] == 0:
            pass
        await _cmd(binary, "-w", "-I", "DOCKER-USER", "1", "-j", CHAIN)
        return f"{binary}: hook (re)installed for ports {', '.join(f'{p}/{proto}' for proto, p in sorted(set(ports)))}"
    return f"{binary}: ok"


async def wan_interface(binary: str = "iptables") -> str | None:
    """The interface of the default route (the public one), or None if unknown."""
    family = "-6" if binary == "ip6tables" else "-4"
    code, out = await _cmd("ip", family, "route", "show", "default")
    parts = out.split()
    if code == 0 and "dev" in parts:
        name = parts[parts.index("dev") + 1]
        if re.fullmatch(r"[A-Za-z0-9_.:-]+", name):
            return name
    return None


async def ensure(ports: list[tuple[str, int]]) -> list[str]:
    if os.geteuid() != 0 or not shutil.which("iptables"):
        return ["firewall: not root or no iptables, skipped"]
    results = [await _ensure_one("iptables", ports)]
    if shutil.which("ip6tables"):
        results.append(await _ensure_one("ip6tables", ports))
    return results
