"""Stand-in for q2proded in integration tests: answers OOB `status` like Q2PRO.

Reports the hostname from q2-server.cfg (proves the config mount works) and the
map from +map. Players can be simulated with the FAKE_PLAYERS env var.
"""
import os
import re
import socket
import sys

args = sys.argv[1:]
port = int(args[args.index("net_port") + 1]) if "net_port" in args else 27910
game = args[args.index("game") + 1] if "game" in args else "baseq2"
mapname = args[args.index("+map") + 1] if "+map" in args else "q2dm1"
hostname = "unknown"
try:
    text = open(f"{game}/q2-server.cfg").read()
    match = re.search(r'^set hostname "([^"]*)"', text, re.M)
    hostname = match.group(1) if match else hostname
except OSError:
    pass
players = int(os.environ.get("FAKE_PLAYERS", "0"))
print(f"fake q2proded on {port}: {hostname} / {mapname}", flush=True)
sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.bind(("0.0.0.0", port))
while True:
    data, addr = sock.recvfrom(2048)
    if data.startswith(b"\xff\xff\xff\xffstatus"):
        body = f"\\hostname\\{hostname}\\mapname\\{mapname}\\maxclients\\16\n"
        body += "".join(f'{i} 50 "player{i}"\n' for i in range(players))
        sock.sendto(b"\xff\xff\xff\xffprint\n" + body.encode(), addr)
