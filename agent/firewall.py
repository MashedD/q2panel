"""Open the UDP ports of panel-managed servers in Docker's DOCKER-USER hook.

Docker-published ports bypass UFW; the old quake2-server setup adds a Q2PRO-DOCKER
chain to DOCKER-USER that accepts only its own ports and drops everything else.
We keep our own Q2PANEL chain as the first rule of DOCKER-USER, accepting our ports
and returning everything else to the following rules, so new servers are reachable
without touching the old chain. The old helper re-inserts itself at the top when
Docker restarts, so `ensure` is also run periodically.
"""
from __future__ import annotations

import asyncio
import os
import shutil

CHAIN = "Q2PANEL"


async def _cmd(*args: str) -> tuple[int, str]:
    process = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    out, _ = await process.communicate()
    return process.returncode, out.decode(errors="replace")


async def _ensure_one(binary: str, ports: list[int]) -> str:
    code, _ = await _cmd(binary, "-w", "-n", "-L", "DOCKER-USER")
    if code != 0:
        return f"{binary}: no DOCKER-USER chain, skipped"
    await _cmd(binary, "-w", "-N", CHAIN)
    desired = [f"-A {CHAIN} -p udp -m conntrack --ctstate NEW,ESTABLISHED --ctorigdstport {p} -j ACCEPT" for p in sorted(set(ports))]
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
        return f"{binary}: hook (re)installed for ports {sorted(set(ports))}"
    return f"{binary}: ok"


async def ensure(ports: list[int]) -> list[str]:
    if os.geteuid() != 0 or not shutil.which("iptables"):
        return ["firewall: not root or no iptables, skipped"]
    results = [await _ensure_one("iptables", ports)]
    if shutil.which("ip6tables"):
        results.append(await _ensure_one("ip6tables", ports))
    return results
