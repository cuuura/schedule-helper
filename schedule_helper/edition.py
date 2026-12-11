"""Build edition (Standard / Chorong).

Both editions run the same code and keep the same data. Only the look of the startup loading window (and the
edition label shown on it) differs. The edition is fixed at build time: the Windows build writes
``assets/edition.txt`` holding ``chorong`` for the Chorong build. A source checkout, or a build without the
file, is the Standard edition. ``SCHEDULEHELPER_EDITION`` overrides it for development and tests.
"""

import os
from pathlib import Path

STANDARD = "standard"
CHORONG = "chorong"
EDITIONS = (STANDARD, CHORONG)
_LABELS = {STANDARD: "Standard Edition", CHORONG: "Chorong Edition"}
_MARKER = Path(__file__).parent / "assets" / "edition.txt"


def _normalise(value):
    value = (value or "").strip().lower()
    return value if value in EDITIONS else None


def current() -> str:
    override = _normalise(os.environ.get("SCHEDULEHELPER_EDITION"))
    if override:
        return override
    try:
        marked = _normalise(_MARKER.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        marked = None
    return marked or STANDARD


def label(edition=None) -> str:
    return _LABELS[edition or current()]
