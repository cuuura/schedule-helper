"""Settings category list (docs/ux/settings-nav/README.md section 4): real buttons with a one-line status each.

The bar replaces the former settings tab widget. Every category is a checkable button named
``settingsCat.<key>`` so that UI Automation exposes an AutomationId. Up/Down move between categories (the page
follows), Tab leaves the list and enters the page (roving focus: only the current category takes Tab focus).
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

from . import theme
from .qt_common import set_shown
from .settings_changes import SettingsChangeLog

# key, visible name. The order is the contract of README section 4.
CATEGORIES = (("general", "일반"), ("sync", "서버·휴대폰 연결"), ("categories", "업무 구분"), ("habits", "업무 습관"), ("academic", "학사 일정"),
              ("ai", "AI 연결"), ("backup", "백업·복원"), ("troubleshoot", "문제 해결"))

SETTINGS_NAV_STYLE = """
QWidget#settingsCategoryBar {background:@surface@;border:1px solid @line@;border-radius:6px;}
QPushButton[settingsCategory="true"] {background:transparent;color:@ink_soft@;border:1px solid transparent;border-radius:6px;
    padding:9px 10px;text-align:left;font-weight:600;}
QPushButton[settingsCategory="true"]:hover {background:@surface_hover@;}
QPushButton[settingsCategory="true"]:pressed {background:@surface_pressed@;}
QPushButton[settingsCategory="true"]:checked {background:@selection_bg@;color:@selection_ink@;border-color:@selection_line@;}
QPushButton[settingsCategory="true"]:focus {border:2px solid @focus@;padding:8px 9px;}
QLabel#settingsCategoryStatus {background:transparent;border:0;color:@ink_muted@;font-size:8pt;}
QPushButton[settingsCategory="true"]:checked QLabel#settingsCategoryStatus {color:@selection_ink@;}
QFrame#settingsCard,QGroupBox#settingsCard {background:@surface@;border:1px solid @line@;border-radius:6px;}
QGroupBox#settingsDanger {background:@surface@;border:2px solid @danger_line@;border-radius:6px;}
QGroupBox#settingsDanger::title {color:@danger_ink@;}
QWidget#settingsFooter {background:@surface_alt@;border-top:1px solid @line@;}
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
        theme.styled(self, SETTINGS_NAV_STYLE)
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


UNDO_SCOPE = "되돌리기는 이번 실행 중 마지막 변경에만 쓸 수 있습니다."
RESET_CONFIRM, RESET_CANCEL = "기본값으로 되돌리기", "취소"


def confirm_reset(parent, title: str, text: str) -> bool:
    """Korean-captioned confirmation of a defaults reset; 취소 is the default and the Escape button."""
    box = QMessageBox(QMessageBox.Icon.Question, title, text, QMessageBox.StandardButton.NoButton, parent)
    box.setObjectName("settings.resetConfirm")
    confirm = box.addButton(RESET_CONFIRM, QMessageBox.ButtonRole.AcceptRole)
    cancel = box.addButton(RESET_CANCEL, QMessageBox.ButtonRole.RejectRole)
    confirm.setObjectName("settings.resetConfirm.accept")
    cancel.setObjectName("settings.resetConfirm.cancel")
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    return box.clickedButton() is confirm


class SettingsFooter(QWidget):
    """Footer of a settings page: the last applied change of the category, its undo, and the optional reset."""

    def __init__(self, category: str, log: SettingsChangeLog, reset: Callable[[], object] | None = None, parent=None):
        super().__init__(parent)
        self.category, self.log = category, log
        self.setObjectName("settingsFooter")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        theme.styled(self, SETTINGS_NAV_STYLE)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(2)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.line = QLabel()
        self.line.setObjectName("settings.changeLine")
        self.line.setAccessibleName("설정 저장 결과")
        self.line.setTextFormat(Qt.TextFormat.PlainText)
        self.line.setWordWrap(True)
        theme.styled(self.line, "color:@ink_soft~ink_strong~30@;")
        self.undo_button = QPushButton("되돌리기")
        self.undo_button.setObjectName("settings.undo")
        self.undo_button.setAccessibleName("마지막 설정 변경 되돌리기")
        self.undo_button.setFlat(True)
        theme.styled(self.undo_button, "QPushButton {border:0;background:transparent;color:@link@;text-decoration:underline;padding:2px 4px;}"
                                       "QPushButton:hover {background:transparent;color:@link~ink_strong~35@;}"
                                       "QPushButton:pressed {background:transparent;color:@link~ink_strong~60@;}")
        self.undo_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.undo_button.clicked.connect(lambda *_: self.log.undo(self.category))
        row.addWidget(self.line, 1)
        row.addWidget(self.undo_button)
        self.reset_button = None
        if reset is not None:
            self.reset_button = QPushButton("이 화면 기본값으로")
            self.reset_button.setObjectName(f"settings.resetDefaults.{category}")
            self.reset_button.clicked.connect(lambda *_: reset())
            row.addWidget(self.reset_button)
        layout.addLayout(row)
        self.scope = QLabel(UNDO_SCOPE)
        self.scope.setObjectName("settings.undoScope")
        self.scope.setWordWrap(True)
        theme.styled(self.scope, "color:@ink_muted@;font-size:8pt;")
        layout.addWidget(self.scope)
        log.subscribe(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        change = self.log.latest(self.category)
        undone = self.log.last_undo if self.log.last_undo and self.log.last_undo[0] == self.category else None
        info = self.log.info[1] if self.log.info and self.log.info[0] == self.category else None
        if info is not None:
            self.line.setText(f"ℹ {info}")
            self.undo_button.setVisible(change is not None)
        elif undone is not None:
            result = undone[1]
            self.line.setText(f"↩ {datetime.now():%H:%M} {result.message}" if result.ok else result.message)
            self.undo_button.setVisible(not result.ok and change is not None)
        elif change is not None:
            self.line.setText(f"✓ {change.clock} ‘{change.label}’ 적용됨 ·")
            self.undo_button.setVisible(True)
        else:
            self.line.clear()
            self.undo_button.hide()
        # Nothing to report and no reset on this page (e.g. AI 연결): the footer would only take space from the page.
        set_shown(self, self.reset_button is not None or change is not None or undone is not None or info is not None)
