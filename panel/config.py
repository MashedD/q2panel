from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("Q2PANEL_DATA", Path.home() / ".local/share/q2panel"))
KEY_FILE = Path(os.environ.get("Q2PANEL_KEY", Path.home() / ".config/q2panel/key"))
WEB_BUILD = PROJECT_ROOT / "web" / "build"
LEGACY_REPO = Path(os.environ.get("Q2PANEL_LEGACY", PROJECT_ROOT.parent / "quake2-server"))
AGENT_REMOTE_PORT = 7070
