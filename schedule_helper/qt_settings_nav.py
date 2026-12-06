"""Settings category list (docs/ux/settings-nav/README.md section 4): real buttons with a one-line status each.

The bar replaces the former settings tab widget. Every category is a checkable button named
``settingsCat.<key>`` so that UI Automation exposes an AutomationId. Up/Down move between categories (the page
follows), Tab leaves the list and enters the page (roving focus: only the current category takes Tab focus).
"""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

# key, visible name. The order is the contract of README section 4 (백업·복구 joins in PHASE 4).
CATEGORIES = (("general", "일반"), ("categories", "업무 구분"), ("habits", "AI 업무 습관"),
              ("ai", "AI 연결"), ("troubleshoot", "문제 해결"))

SETTINGS_NAV_STYLE = """
QWidget#settingsCategoryBar {background:#ffffff;border:1px solid #d0dbe7;border-radius:6px;}
QPushButton[settingsCategory="true"] {background:transparent;color:#263f5b;border:1px solid transparent;border-radius:5px;
    padding:9px 10px;text-align:left;font-weight:600;}
QPushButton[settingsCategory="true"]:hover {background:#eff4fa;}
QPushButton[settingsCategory="true"]:checked {background:#e1edfa;color:#173e69;border-color:#b6cde6;}
QPushButton[settingsCategory="true"]:focus {border:2px solid #316ba7;padding:8px 9px;}
QLabel#settingsCategoryStatus {background:transparent;border:0;color:#54667b;font-size:8pt;}
QPushButton[settingsCategory="true"]:checked QLabel#settingsCategoryStatus {color:#2d4f77;}
QFrame#settingsCard,QGroupBox#settingsCard {background:#ffffff;border:1px solid #d0dbe7;border-radius:6px;}
QGroupBox#settingsDanger {background:#fff;border:2px solid #c8362e;border-radius:6px;}
QGroupBox#settingsDanger::title {color:#9b1f19;}
"""


class CategoryButton(QPushButton):
    """A category row: the name is the button text, the status sits at the right edge."""

    def __init__(self, key: str, name: str, move: Callable[[int], None]):
        super().__init__(name)
        self.key = key
        self.name = name
        self._move = move
        self.setProperty("settingsCategory", True)
        self.setCheckable(True)
        self.setAutoExclusive(False)
        self.status_label = QLabel()
        self.status_label.setObjectName("settingsCategoryStatus")
        self.status_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 10, 0)
        row.addStretch()
        row.addWidget(self.status_label)
        self.setAccessibleName(name)

    def set_status(self, text: str):
        self.status_label.setText(text)
        self.setAccessibleDescription(text)
        self.setToolTip(f"{self.name} · {text}" if text else self.name)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self._move(-1 if event.key() == Qt.Key.Key_Up else 1)
            event.accept()
            return
        super().keyPressEvent(event)


class SettingsArea(QWidget):
    """Container of the return buttons, the category list and the pages; narrows the list in narrow windows."""

    COMPACT_BELOW = 760  # logical pixels; 1024-wide windows at 150% scale are 683 logical pixels wide

    def __init__(self):
        super().__init__()
        self.bar = None

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.bar is not None:
            self.bar.set_compact(event.size().width() < self.COMPACT_BELOW)


class SettingsCategoryBar(QWidget):
    category_changed = Signal(str)
    WIDE, COMPACT = 250, 140

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("settingsCategoryBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setAccessibleName("설정 범주")
        self.setFixedWidth(self.WIDE)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(2)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self.buttons: dict[str, CategoryButton] = {}
        for key, name in CATEGORIES:
            button = CategoryButton(key, name, self._step)
            button.setObjectName(f"settingsCat.{key}")
            self._group.addButton(button)
            button.clicked.connect(lambda _=False, selected=key: self.select(selected))
            layout.addWidget(button)
            self.buttons[key] = button
        layout.addStretch()
        self.setStyleSheet(SETTINGS_NAV_STYLE)
        self.current = CATEGORIES[0][0]
        self._mark(self.current)

    @property
    def keys(self) -> tuple[str, ...]:
        return tuple(key for key, _ in CATEGORIES)

    def select(self, key: str, *, focus: bool = False):
        if key not in self.buttons:
            raise KeyError(key)
        self._mark(key)
        if focus:
            self.buttons[key].setFocus(Qt.FocusReason.TabFocusReason)
        self.category_changed.emit(key)

    def _mark(self, key: str):
        self.current = key
        for name, button in self.buttons.items():
            button.setChecked(name == key)

    def _step(self, direction: int):
        keys = self.keys
        target = keys[max(0, min(len(keys) - 1, keys.index(self.current) + direction))]
        if target != self.current:
            self.select(target, focus=True)

    def set_compact(self, compact: bool):
        """Narrow windows keep the names and hide the one-line statuses (still in tooltip and accessible description)."""
        self.setFixedWidth(self.COMPACT if compact else self.WIDE)
        for button in self.buttons.values():
            button.status_label.setVisible(not compact)

    def set_status(self, key: str, text: str):
        self.buttons[key].set_status(text)
