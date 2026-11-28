import os
import tempfile

# Must be set before panel.main is imported (it reads them at import time).
os.environ.setdefault("Q2PANEL_TOKEN", "launch-token")
os.environ.setdefault("Q2PANEL_PORT", "8770")
os.environ.setdefault("Q2PANEL_DATA", tempfile.mkdtemp(prefix="q2panel-test-"))
