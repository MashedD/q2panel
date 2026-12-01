from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("Q2PANEL_DATA", Path.home() / ".local/share/q2panel"))
KEY_FILE = Path(os.environ.get("Q2PANEL_KEY", Path.home() / ".config/q2panel/key"))
WEB_BUILD = PROJECT_ROOT / "web" / "build"
CONTENT_DIR = Path(os.environ.get("Q2PANEL_CONTENT", PROJECT_ROOT / "content"))
LEGACY_REPO = Path(os.environ.get("Q2PANEL_LEGACY", PROJECT_ROOT.parent / "quake2-server"))
AGENT_REMOTE_PORT = 7070
TOKEN_FILE = Path(os.environ.get("Q2PANEL_TOKEN_FILE", KEY_FILE.parent / "token"))
BACKUPS_KEEP = 14


def launch_token() -> str:
    """Stable login token (so the login link can be bookmarked); created on first start."""
    if os.environ.get("Q2PANEL_TOKEN"):
        return os.environ["Q2PANEL_TOKEN"]
    if not TOKEN_FILE.exists():
        import secrets

        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(secrets.token_urlsafe(32))
    return TOKEN_FILE.read_text().strip()
