#!/usr/bin/env bash
# One-off: remove what the old quake2-server tool left on a VPS after every server
# was taken over by the panel. Run it on the VPS as root, e.g. from your PC:
#
#   ssh debian@VPS 'sudo bash -s' < scripts/remove-legacy-deployment.sh
#
# It refuses to run while any old container is still running, and keeps a backup
# of the old directory (without baseq2, which lives in /opt/q2/data now).
set -euo pipefail

legacy=/home/debian/q2pro-server
backup=/opt/q2/backup/legacy-q2pro-server.tar.gz

[[ $EUID -eq 0 ]] || { echo "run as root" >&2; exit 1; }
if [[ -n $(docker ps -q --filter label=com.docker.compose.project=quake2) ]]; then
    echo "old containers are still running; take them over in the panel first" >&2
    exit 1
fi

if [[ -d $legacy && ! -s $backup ]]; then
    echo "== backing up $legacy to $backup"
    install -d -m 0700 /opt/q2/backup
    tar -C "$(dirname "$legacy")" -czf "$backup" --exclude="$(basename "$legacy")/baseq2" "$(basename "$legacy")"
    chmod 600 "$backup"
fi

echo "== old Docker firewall (the agent's Q2PANEL chain replaces it)"
iptables -w -S Q2PANEL >/dev/null 2>&1 || { echo "Q2PANEL chain missing: deploy once from the panel first" >&2; exit 1; }
systemctl disable --now q2pro-docker-firewall.service 2>/dev/null || true
rm -f /etc/systemd/system/q2pro-docker-firewall.service \
      /etc/systemd/system/docker.service.d/20-q2pro-firewall.conf \
      /usr/local/sbin/q2pro-docker-firewall
rmdir /etc/systemd/system/docker.service.d 2>/dev/null || true
for t in iptables ip6tables; do
    command -v "$t" >/dev/null || continue
    while "$t" -w -D DOCKER-USER -j Q2PRO-DOCKER 2>/dev/null; do :; done
    "$t" -w -F Q2PRO-DOCKER 2>/dev/null || true
    "$t" -w -X Q2PRO-DOCKER 2>/dev/null || true
done

echo "== old timers and log rotation (the agent installs q2-logrotate.timer)"
systemctl disable --now q2pro-demo-cleanup.timer q2pro-logrotate.timer 2>/dev/null || true
rm -f /etc/systemd/system/q2pro-demo-cleanup.timer /etc/systemd/system/q2pro-demo-cleanup.service \
      /etc/systemd/system/q2pro-logrotate.timer /etc/systemd/system/q2pro-logrotate.service \
      /etc/logrotate.d/q2pro
systemctl daemon-reload

echo "== old containers, network and images"
old=$(docker ps -aq --filter label=com.docker.compose.project=quake2)
if [[ -n $old ]]; then docker rm $old >/dev/null; fi
docker network rm quake2_default >/dev/null 2>&1 || true
docker images q2pro-server --format '{{.Repository}}:{{.Tag}}' | xargs -r docker rmi >/dev/null
docker image prune -f >/dev/null
docker builder prune -af --keep-storage 1gb >/dev/null

echo "== old directory"
rm -rf "$legacy"

echo "== done"
iptables -S DOCKER-USER
docker system df
df -h / | tail -1
