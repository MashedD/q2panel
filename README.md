# quake2-server-2

Web panel for managing Quake 2 servers. The panel runs locally on your PC and a small agent runs on each VPS.

```
browser ─► panel (127.0.0.1:8770, SQLite) ─ SSH tunnel ─► agent (127.0.0.1:7070 on the VPS) ─► docker
```

The panel holds the desired state and the agent only carries it out. The panel renders every file itself,
compares the result with what the agent reports, and deploys it on request.

## Start

```sh
./q2panel            # builds the UI on first run and opens the browser
./q2panel --rebuild  # rebuild the UI
./q2panel install    # start the panel on login (systemd user service) + "Q2 Panel" in the app menu
./q2panel open       # open it in the browser when it already runs
./q2panel uninstall
```

The panel listens on 127.0.0.1 only and lets you in only through the login link, whose token is kept in
`~/.config/q2panel/token` (so the link can be bookmarked).

Data:
- database: `~/.local/share/q2panel/panel.db`, with daily copies in `~/.local/share/q2panel/backups/` (14 kept)
- key that encrypts the passwords stored in the panel: `~/.config/q2panel/key` (back it up together with the database)

## Configuration model

- **Cvars** live in layers: catalog default → global → mod → host → template → server. A higher layer wins, and
  every value in the UI shows the layer it comes from. The cvar descriptions, types and defaults are in `catalog/cvars/*.yaml`.
- **Mod files** (vote configs, q2admin configs, MOTD, map lists, hashes) are text files edited in the panel.
- **Passwords** are generated per server, stored encrypted, and rendered into a separate 0600 `secrets.cfg`.
- Each server gets one flattened `server.cfg`. The *Preview cfg* tab shows exactly what goes to the VPS.

## Content in the repo

`content/` holds the shareable part of the panel: templates (`templates.yaml`), the global and per-mod cvar
layers (`layers.yaml`) and the shared mod files (`files/<mod>/<path>`). Hosts, servers and passwords stay in the
database only.

```sh
./q2panel export                # database -> content/ (mirrors it: files deleted in the panel are removed)
git diff content/               # review, then commit
./q2panel import                # content/ -> database (adds/updates; backs up the database first)
./q2panel import --replace      # ...and also deletes templates/files that are not in content/
```

A new, empty panel loads `content/` on its first start. Changes from an import reach the servers with the next
**Deploy**. The repo is public: the export refuses secret cvars (the `secrets` list in `catalog/mods.yaml`), but
anything else you put in a mod file becomes public.

## First VPS

1. **Hosts**: add the VPS, or import it from `../quake2-server/.q2/hosts.json`.
2. Click **Bootstrap**. Over SSH, the panel installs Docker and compose if they are missing, and runs the agent as
   the `q2-agent` systemd service (Python venv in `/opt/q2/agent`, API on 127.0.0.1:7070 only). The SSH user needs
   passwordless sudo. Running Bootstrap again upgrades the agent.
3. **Servers → Import** brings in the old `hosts/main` setup. A golden test checks that every server starts with
   the same cvars.
4. **Deploy → Import passwords** copies rcon/admin/reserved passwords and q2stats settings from the running old containers.
5. **Deploy**: the first deploy builds the image (a few minutes) and writes `/opt/q2`. Servers whose port is still
   held by an old container are skipped.
6. **Take over** one server at a time. The panel stops the old container, copies its demos and highscores, and starts
   the new one on the same port. If the new one does not answer within 40 s, the old container is started again.
   **Give back** undoes a takeover.

After that, don't use the old `./q2` tool on this host: it would restart the old containers. Once every server runs
fine, `scripts/remove-legacy-deployment.sh` removes the old containers, images, timers, firewall chain and directory
(keeping a backup in `/opt/q2/backup`).

## Deploying

- **Deploy** writes the files and restarts only servers whose config changed (each compose service carries a
  `q2.config-hash` label). A server with players keeps running and restarts within about 20 s after it empties.
  **Deploy & restart now** skips the wait.
- Every deploy is stored as a revision (encrypted, because it includes passwords). **Redeploy** rolls back to the
  exact files and image of an earlier revision.
- **Updates** checks the repos for new tags. Picking a version changes the image tag, and the next Deploy builds it
  on the host.
- The agent keeps its own `Q2PANEL` iptables chain first in `DOCKER-USER`, so ports of new servers are reachable even
  with the old setup's `Q2PRO-DOCKER` chain in place.

## Day to day

- **Status**: map, players, CPU and RAM of every server, players over the last 24 h.
- **Server page**: Settings, live **Logs**, rcon **Console** (the password stays on the VPS), Restart now / when empty.
- **File server**: upload packs (`.pkz`, `.pk3`, `.pak`) and single `.bsp` maps, delete them, **Publish** them for
  HTTP downloads (the nginx layout of the old setup is kept, gzip off for R1Q2, never an empty `.filelist`), and a
  report of rotation maps that are missing on the server or not downloadable. Servers load new packs on restart.
- **Demos**: every server's demos, download through the panel, delete, automatic retention per host.
- **File server → Edit map lists**: search every map on the host and put it in a rotation, make it vote-only
  (OpenFFA flag 1) or remove it, per list. Deploy applies the lists.
- **Hosts → Alerts**: a Discord webhook per host. The agent itself posts when a server stops answering for 3 minutes,
  comes back, or the disk drops under 10% free, so alerts work while the panel is closed.
- Game logs on the VPS are rotated hourly once over 50 MB (14 kept).
- **Demos → Upload to q2stats**: finished demos of the servers you tick go to the q2stats Cloudflare R2 bucket as
  `q2demos/<g_demo_hostname>/<file>` (like q2stats-utils' `upload-demos.sh`), so q2stats links each match to its demo.
  Enter the R2 endpoint and keys from the bucket owner once per host; the agent checks every minute, skips demos that
  are still recording, retries failures and sends one alert if uploads keep failing. Each server needs its own
  `g_demo_hostname` and should have q2stats on.

## Development

```sh
uv sync && uv run pytest
cd web && npm install && npm run dev   # UI on :5173, API proxied to :8770
```

The plan and milestones (M1–M5) are in `docs/plan.md`.
