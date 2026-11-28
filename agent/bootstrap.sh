#!/usr/bin/env bash
# Installs (or upgrades) the q2 agent on a Debian VPS as a systemd service.
# Run by the panel as:  sudo bash bootstrap.sh <bundle.tar.gz>   (agent token on stdin)
# Idempotent: rerun to upgrade the agent. Does not touch existing game servers.
set -euo pipefail

bundle="$1"
root=/opt/q2
agent="$root/agent"

log() { printf '[bootstrap] %s\n' "$*"; }
apt_install() { DEBIAN_FRONTEND=noninteractive apt-get install -y -q "$@"; }

[[ $EUID -eq 0 ]] || { echo "must run as root" >&2; exit 1; }
IFS= read -r token
[[ ${#token} -ge 32 ]] || { echo "agent token missing" >&2; exit 1; }

need_update=1
ensure_pkg() {
    if ! dpkg -s "$1" >/dev/null 2>&1; then
        if [[ $need_update == 1 ]]; then apt-get update -q; need_update=0; fi
        log "installing $1"
        apt_install "$1"
    fi
}

ensure_pkg python3
ensure_pkg python3-venv
ensure_pkg rclone  # demo uploads to the q2stats R2 bucket
if ! command -v docker >/dev/null 2>&1; then ensure_pkg docker.io; fi
# Debian 13 moved the docker command into docker-cli, which docker.io only recommends
# (and images like Hetzner's don't install recommended packages).
if ! command -v docker >/dev/null 2>&1; then ensure_pkg docker-cli; fi
command -v docker >/dev/null 2>&1 || { echo "docker command not found after installing docker.io" >&2; exit 1; }
systemctl enable --now docker >/dev/null
if ! docker compose version >/dev/null 2>&1; then
    for candidate in docker-compose-plugin docker-compose-v2 docker-compose; do
        if apt-cache show "$candidate" >/dev/null 2>&1; then ensure_pkg "$candidate"; break; fi
    done
fi
docker compose version >/dev/null || { echo "docker compose v2 is not available" >&2; exit 1; }

install -d -m 0755 "$root" "$agent"
install -d -m 0700 "$root/.q2"

# Token file: root only.
umask 077
printf '%s\n' "$token" > "$agent/token.new"
mv "$agent/token.new" "$agent/token"
umask 022

# Code: unpack into a fresh directory, then swap.
rm -rf "$agent/app.new"
mkdir "$agent/app.new"
tar -xzf "$bundle" -C "$agent/app.new"
if [[ ! -x $agent/venv/bin/python ]] || ! cmp -s "$agent/app.new/agent/requirements.txt" "$agent/app/agent/requirements.txt" 2>/dev/null; then
    log "installing Python dependencies"
    python3 -m venv "$agent/venv"
    "$agent/venv/bin/pip" install -q --upgrade pip
    "$agent/venv/bin/pip" install -q -r "$agent/app.new/agent/requirements.txt"
fi
rm -rf "$agent/app.old"
if [[ -d $agent/app ]]; then mv "$agent/app" "$agent/app.old"; fi
mv "$agent/app.new" "$agent/app"

cat > /etc/systemd/system/q2-agent.service <<UNIT
[Unit]
Description=q2 panel agent
After=docker.service network-online.target
Requires=docker.service

[Service]
WorkingDirectory=$agent/app
Environment=Q2_ROOT=$root PYTHONUNBUFFERED=1
ExecStart=$agent/venv/bin/python -m agent.main
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
UNIT

# Game logs grow forever (logfile 2 appends): rotate them hourly when over 50 MB, keep 14.
cat > /etc/logrotate.d/q2-panel <<'ROTATE'
/opt/q2/state/*/logs/*.log {
    maxsize 50M
    rotate 14
    compress
    delaycompress
    missingok
    notifempty
    copytruncate
}
ROTATE
cat > /etc/systemd/system/q2-logrotate.service <<'UNIT'
[Unit]
Description=Rotate q2 game logs

[Service]
Type=oneshot
ExecStart=/usr/sbin/logrotate /etc/logrotate.d/q2-panel
UNIT
cat > /etc/systemd/system/q2-logrotate.timer <<'UNIT'
[Unit]
Description=Rotate q2 game logs hourly

[Timer]
OnCalendar=hourly
Persistent=true

[Install]
WantedBy=timers.target
UNIT

# Remove the container-based agent from earlier versions, if present.
docker rm -f q2-agent >/dev/null 2>&1 || true

systemctl daemon-reload
systemctl enable q2-agent >/dev/null
systemctl enable --now q2-logrotate.timer >/dev/null 2>&1 || true
systemctl restart q2-agent

for _ in $(seq 1 20); do
    # Token goes through the environment, not argv, so it never shows up in ps.
    if Q2T="$token" python3 -c "import os,urllib.request as u; u.urlopen(u.Request('http://127.0.0.1:7070/health',headers={'Authorization':'Bearer '+os.environ['Q2T']}),timeout=2)" 2>/dev/null; then
        log "agent is up"
        exit 0
    fi
    sleep 1
done
echo "agent did not become healthy; see: journalctl -u q2-agent" >&2
exit 1
