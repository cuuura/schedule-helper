"""Version of the sync server, separate from the desktop app's version.

The number lives in server/VERSION. A release is made by pushing the tag
``server-v<that number>``; the deploy workflow refuses a tag that does not match.
"""
from pathlib import Path

_FILE = Path(__file__).with_name("VERSION")


def _read() -> str:
    try:
        return _FILE.read_text(encoding="utf-8").strip() or "0.0.0"
    except OSError:
        return "0.0.0"


SERVER_VERSION = _read()
