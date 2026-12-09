"""Keep a dialog inside the screen's available area (small laptops, 150 percent scaling)."""
from __future__ import annotations

from PySide6.QtCore import QSize
from PySide6.QtWidgets import QApplication, QWidget

AVAILABLE_OVERRIDE: QSize | None = None  # snapshots and tests: pretend the screen's available area is this big (logical px)
WINDOW_FRAME = (14, 40)  # side borders and title bar the available area does not leave for the window itself


def available_size(widget: QWidget) -> QSize:
    if AVAILABLE_OVERRIDE is not None:
        return AVAILABLE_OVERRIDE
    screen = widget.screen() or QApplication.primaryScreen()
    return screen.availableGeometry().size() if screen is not None else QSize(1280, 720)


def fit_to_available(widget: QWidget, want_width: int | None = None, want_height: int | None = None,
                     min_width: int = 520) -> None:
    """Size ``widget`` to ``want`` but never beyond the available area (the body scrolls, the button rows stay visible)."""
    area = available_size(widget)
    max_w, max_h = max(320, area.width() - WINDOW_FRAME[0]), max(240, area.height() - WINDOW_FRAME[1])
    widget.setMinimumWidth(min(min_width, max_w))
    widget.resize(min(want_width or widget.width(), max_w), min(want_height or widget.height(), max_h))
