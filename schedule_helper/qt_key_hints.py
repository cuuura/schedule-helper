"""Shortcut hints: while Ctrl, Alt or Ctrl+Alt is held, every control on screen that such a key runs gets a label.

The label sits on the control's top-right corner like a tag and names the whole key (``Ctrl+1``, ``Alt+←``); a thin
outline marks the control the key will run. Only keys whose modifiers are exactly the ones held are shown, so holding
Ctrl shows ``Ctrl+1`` but not ``Ctrl+Alt+H``. A control that is hidden, scrolled away or covered shows nothing.

The hints appear after a short pause (``DELAY_MS``), so a quick Ctrl+C or Ctrl+1 never flashes them, and vanish on the
release, on any other key and when the window loses focus. They only paint; they never take a click or a key.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QEvent, QObject, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

from . import shortcuts, theme

DELAY_MS = 350
CTRL, ALT = "Ctrl", "Alt"
_HELD = {
    Qt.KeyboardModifier.ControlModifier: CTRL,
    Qt.KeyboardModifier.AltModifier: ALT,
}
_OTHER = Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.MetaModifier
_MODIFIER_KEYS = {Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_AltGr, Qt.Key.Key_Meta, Qt.Key.Key_Shift}


@dataclass
class Target:
    widget: QWidget | Callable[[], QWidget | None]  # the control, or a getter for one that comes and goes
    key: Callable[[], str]  # the key now in force ("" = none)

    def control(self) -> QWidget | None:
        widget = self.widget if isinstance(self.widget, QWidget) else self.widget()
        return widget if widget is not None and isValid(widget) else None


def modifiers_of(key: str) -> frozenset[str]:
    """The modifiers of a normalized key (``Ctrl+Alt+H`` -> {Ctrl, Alt})."""
    parts = shortcuts.normalize(key).split("+")
    return frozenset(parts[:-1]) if len(parts) > 1 else frozenset()


def held(modifiers) -> frozenset[str]:
    """Ctrl, Alt or both from Qt modifier flags; empty when Shift or Win is part of the chord (no hint set for those)."""
    if modifiers & _OTHER:
        return frozenset()
    return frozenset(name for flag, name in _HELD.items() if modifiers & flag)


def on_screen(widget: QWidget, window: QWidget) -> QRect | None:
    """The part of ``widget`` that the user can see, in ``window`` coordinates (None when nothing of it shows)."""
    if widget is None or not widget.isVisible() or widget.window() is not window:
        return None
    region = widget.visibleRegion()
    if region.isEmpty():
        return None
    rect = region.boundingRect()
    return QRect(widget.mapTo(window, rect.topLeft()), rect.size())


class KeyHintLayer(QWidget):
    """A see-through sheet over the whole window that paints the labels."""

    def __init__(self, window: QWidget):
        super().__init__(window)
        self.setObjectName("keyHints")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAccessibleName("")
        self.targets: list[Target] = []
        self.shown: list[tuple[QRect, str]] = []
        self.chord: frozenset[str] = frozenset()
        self.hide()

    def add(self, widget, key: Callable[[], str]):
        self.targets.append(Target(widget, key))

    def visible_hints(self, chord: frozenset[str]) -> list[tuple[QRect, str]]:
        """(control rectangle, key text) of every target on screen whose key uses exactly ``chord``."""
        window = self.parentWidget()
        found = []
        for target in self.targets:
            key = shortcuts.normalize(target.key() or "")
            if not key or modifiers_of(key) != chord:
                continue
            widget = target.control()
            rect = on_screen(widget, window) if widget is not None else None
            if rect is not None and widget.isEnabled():
                found.append((rect, shortcuts.display(key)))
        return found

    def show_for(self, chord: frozenset[str]) -> bool:
        self.chord = chord
        self.shown = self.visible_hints(chord) if chord else []
        if not self.shown:
            self.hide()
            return False
        self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.show()
        self.update()
        return True

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        accent = QColor(theme.hex_("accent"))
        font = QFont(self.font())
        font.setPointSizeF(max(7.0, font.pointSizeF() * 0.75))
        font.setBold(True)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        frame = QPen(accent, 2)
        for rect, _ in self.shown:  # outlines first, so no outline crosses a label
            painter.setPen(frame)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(rect).adjusted(1, 1, -1, -1), 5, 5)
        for rect, text in self.shown:
            width = metrics.horizontalAdvance(text) + 10
            height = metrics.height() + 2
            # Above the control's top-right corner, touching it like a tag, so the control's own text stays readable
            # (low tab buttons). With no room above (the top of the window), inside the control at its right end.
            x = min(rect.right() - width + 6, self.width() - width - 2)
            y = rect.top() - height + 3
            if y < 1:
                x = min(rect.right() - width - 3, self.width() - width - 2)
                y = rect.top() + (rect.height() - height) // 2
            pill = QRectF(max(2, x), y, width, height)
            path = QPainterPath()
            path.addRoundedRect(pill, height / 2, height / 2)
            painter.setPen(QPen(QColor(theme.hex_("surface")), 1.5))
            painter.setBrush(accent)
            painter.drawPath(path)
            painter.setPen(QColor(theme.hex_("primary_ink")))
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)
        painter.end()


class _ActivationWatch(QObject):
    """Turns the app-wide key watch of :class:`KeyHints` on while its window is active."""

    def __init__(self, hints: "KeyHints"):
        super().__init__(hints)
        self._hints = hints

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.WindowActivate:
            self._hints.watch(True)
        elif kind in (QEvent.Type.WindowDeactivate, QEvent.Type.Hide, QEvent.Type.Close):
            self._hints.watch(False)
        return False


class KeyHints(QObject):
    """Watches the modifier keys for one window and shows its :class:`KeyHintLayer`."""

    def __init__(self, window: QWidget, delay_ms: int = DELAY_MS):
        super().__init__(window)
        self.window = window
        self.layer = KeyHintLayer(window)
        self._extra: list[KeyHintLayer] = []  # other windows of the app that are on screen (the panel's header)
        self._pending: frozenset[str] = frozenset()
        self.modifiers = QGuiApplication.queryKeyboardModifiers  # the real key state (an event's own flags differ by OS)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(delay_ms)
        self._timer.timeout.connect(self._show_pending)
        # The app-wide filter (key events go to the focused child, shortcuts never reach the window) runs only while this
        # window is the active one: every app event passes through it, so idle or closed windows must not keep one.
        self._watching = False
        self._activation = _ActivationWatch(self)
        window.installEventFilter(self._activation)
        if window.isActiveWindow():
            self.watch(True)

    def watch(self, on: bool):
        if on == self._watching:
            return
        self._watching = on
        app = QApplication.instance()
        if on:
            app.installEventFilter(self)
        else:
            app.removeEventFilter(self)
            self.hide()

    def add(self, widget, key: Callable[[], str]):
        self.layer.add(widget, key)

    def add_window(self, window: QWidget) -> KeyHintLayer:
        """A second sheet for another window that shows with this one (it never takes focus itself)."""
        layer = KeyHintLayer(window)
        self._extra.append(layer)
        return layer

    def layers(self) -> list[KeyHintLayer]:
        self._extra = [layer for layer in self._extra if isValid(layer)]
        return [self.layer, *self._extra]

    @property
    def showing(self) -> bool:
        return any(layer.isVisible() for layer in self.layers())

    def _show(self, chord: frozenset[str]):
        for layer in self.layers():
            layer.show_for(chord)

    def hide(self):
        self._timer.stop()
        self._pending = frozenset()
        self._show(frozenset())

    def _ours(self) -> bool:
        active = QApplication.activeWindow()
        return active is self.window and QApplication.activeModalWidget() is None

    def _show_pending(self):
        if self._pending and self._ours():
            self._show(self._pending)

    def _track(self, modifiers):
        chord = held(modifiers)
        if chord == self._pending:
            return
        self._pending = chord
        if not chord:
            self.hide()
        elif self.showing:
            self._show(chord)  # Ctrl -> Ctrl+Alt while the hints are up: switch at once
        else:
            self._timer.start()

    def eventFilter(self, watched, event):
        kind = event.type()
        # A key that runs a shortcut is taken before the KeyPress is sent; its ShortcutOverride still comes by.
        if kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease, QEvent.Type.ShortcutOverride) and self._ours():
            if event.key() in _MODIFIER_KEYS:
                if kind != QEvent.Type.ShortcutOverride and not event.isAutoRepeat():
                    self._track(self.modifiers())
            elif kind != QEvent.Type.KeyRelease:
                self.hide()  # the chord became a real shortcut (or typing): get out of the way
                self._pending = held(event.modifiers())  # keep the chord so a second hold does not re-arm
        elif kind in (QEvent.Type.WindowDeactivate, QEvent.Type.ApplicationDeactivate) and (
                watched is self.window or kind == QEvent.Type.ApplicationDeactivate):
            self.hide()
        elif kind == QEvent.Type.MouseButtonPress and self.showing:
            self.hide()
        return False
