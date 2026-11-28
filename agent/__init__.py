from pathlib import Path

BASE_VERSION = "0.2.0"


def _version() -> str:
    """BASE_VERSION plus a hash of the agent code, written into the bundle by the panel's bootstrap."""
    stamp = Path(__file__).with_name("VERSION")
    return stamp.read_text().strip() if stamp.exists() else BASE_VERSION + "+dev"


AGENT_VERSION = _version()
