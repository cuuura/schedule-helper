"""Embeddable workday, notification and Windows startup settings panel.

Every control applies when its value is committed (README sections 4 and 9): choices on change, time, spin, text and
hotkey edits when the editor is left or Enter is pressed. A value is validated before anything is written; an invalid
value shows its error directly under the field, writes nothing and keeps the typed text. Each applied change is
recorded in the shared ``SettingsChangeLog`` so that the page footer can undo it.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from sqlite3 import Error as DatabaseError
from typing import Any

from PySide6.QtCore import QDate, QRectF, QSize, QTime, QTimer, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDateEdit, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QKeySequenceEdit, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QRadioButton, QScrollArea, QSizePolicy, QSpinBox, QTimeEdit, QToolButton, QVBoxLayout,
    QWidget,
)

from .workspace_settings import settings_table, write_setting
from .desktop_timing import (
    DEFAULT_AGGRESSIVE_MINUTES, DEFAULT_DATE_ONLY_ALERT_TIME, KST, MODE_LABELS, NotificationPreferences, quiet_overlap_hint,
    reminder_stages, stored_setting_problems,
)
from .korean_holidays import KOREAN_HOLIDAYS
from .overlay_placement import (ANCHOR_LABELS, EDGE_REST_EFFECTS, EDGE_REST_LABELS, EDGE_RESTS, PLACEMENT_EFFECTS, DEFAULT_HOTKEY, DEFAULT_QUICK_HOTKEY, FILTERS, FILTER_EFFECTS,
                                HEIGHT_LABELS, hotkey_rule_problem, HEIGHT_STEPS, PLACEMENTS,
                                POSITION_KEYS, SCREEN_RULE_LABELS, SCREEN_RULES, SIZE_KEYS, WIDTH_LABELS, WIDTH_STEPS,
                                MonitorRef, OverlaySettings, ScreenInfo, anchor_values, find_monitor, hotkey_text,
                                panel_size, parse_hotkey, place_panel, position_text, resolve_screen, screen_label,
                                screen_values, size_text, custom_size_values)
from .qt_common import select_theme, set_shown
from .qt_monitor_map import MonitorMap
from .qt_settings_nav import confirm_reset
from . import shortcuts, theme
from .settings_changes import SettingsChangeLog


_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_NAME = "ScheduleHelper"
_LEGACY_RUN_NAME = "ScheduleHelperSample"
_ALERT_EFFECTS = ("패널에서만 표시합니다.", "패널과 Windows 알림에 표시합니다.",
                  "마감 전에 단계별로 알립니다.", "확인할 때까지 알림 창을 표시합니다.")
# Stored as hover_transparency (how see-through); shown as 100 - stored (how visible).
_VISIBLE_TITLE = "마우스를 올렸을 때 보이는 정도"
_LIMIT_TITLE = "마감 임박이 아닌 업무 최대 건수"
_WORK_END_PATTERN = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
_WORK_END_HINT = ("비워 두면 ‘설정 안 함’입니다. 날짜만 있는 마감은 그 날짜가 지난 뒤에 초과로 표시하고, "
                  "오늘 마감 알림은 ‘시각 미명시 마감 알림’ 시각에 나갑니다. 적극적·확실하게 알림의 마감 전 단계도 "
                  "근무 종료가 없으면 ‘시각 미명시 마감 알림’ 시각을 기준으로 알립니다.")
# Pseudo setting names for values that are not plain rows of the settings table.
_LOGIN = "startup.login"
_OVERLAY_FIELDS = {"placement": "overlay_placement", "content": "overlay_content",
                   "hotkey": "overlay_hotkey", "quick_hotkey": "overlay_quick_hotkey", "hover_transparency": "overlay_hover_transparency",
                   "preparation_limit": "overlay_preparation_limit",
                   "edge_rest": "overlay_edge_rest"}
_SIZE_STORAGE = {"heightStep": "overlay_height", "widthStep": "overlay_width"}
_STYLE = """
QLabel#presetTitle {color:@ink_soft@;font-weight:700;}
QLabel#presetHint {color:@ink_muted@;font-size:9pt;}
QLabel[fieldError="true"] {color:@danger_ink@;font-size:9pt;}
QGroupBox#preferencesOverview {padding:9px 10px 4px;}
QRadioButton#preferenceOption {
    background:@surface@;color:@ink_soft~ink_strong~30@;border:1px solid @line@;border-radius:6px;padding:4px 8px;spacing:0;
}
QRadioButton#preferenceOption::indicator {width:0;height:0;border:none;background:transparent;image:none;}
/* Hover and focus are outline-only: a fill belongs to the checked option alone. */
QRadioButton#preferenceOption:hover {background:@surface@;border-color:@line_strong@;}
QRadioButton#preferenceOption:checked, QRadioButton#preferenceOption:checked:hover {background:@accent@;color:@primary_ink@;border-color:@accent@;}
QRadioButton#preferenceOption:focus {background:@surface@;border:2px solid @focus@;padding:3px 7px;}
QRadioButton#preferenceOption:checked:focus {background:@accent@;border-color:@primary_pressed@;}
QRadioButton#preferenceOption:disabled {background:@disabled_bg@;color:@ink_disabled@;border-color:@line@;}
QToolButton[sectionToggle="true"] {background:transparent;border:1px solid transparent;border-radius:6px;color:@ink_soft@;
    font-weight:700;padding:3px 6px;}
QToolButton[sectionToggle="true"]:hover {background:@surface_hover@;}
QToolButton[sectionToggle="true"]:pressed {background:@surface_pressed@;}
QToolButton[sectionToggle="true"]:focus {border:2px solid @focus@;padding:2px 5px;}
QPushButton[themeMode="true"] {min-height:18px;padding:5px 14px;background:@surface@;color:@ink_soft@;font-weight:600;border:1px solid @line@;border-radius:0;}
QPushButton[themeMode="true"][seg="first"] {border-top-left-radius:7px;border-bottom-left-radius:7px;}
QPushButton[themeMode="true"][seg="last"] {border-top-right-radius:7px;border-bottom-right-radius:7px;}
QPushButton[themeMode="true"]:hover {border-color:@line_strong@;}
QPushButton[themeMode="true"]:checked {background:@accent@;color:@primary_ink@;border-color:@accent@;}
QPushButton[themeMode="true"]:focus {border:2px solid @focus@;padding:4px 13px;}
QPushButton[themeMode="true"]:checked:focus {border-color:@primary_pressed@;}


"""


def _launch_command() -> str:
    executable = Path(sys.executable).resolve()
    command = [str(executable)]
    if not getattr(sys, "frozen", False):
        pythonw = executable.with_name("pythonw.exe")
        if pythonw.is_file():
            command[0] = str(pythonw)
        package = str(Path(__file__).resolve().parent.parent)
        command.extend(("-c", f"import sys;sys.path.insert(0,{package!r});from schedule_helper.desktop import main;main()"))
    result = subprocess.list2cmdline(command)
    if len(result) >= 260:
        raise ValueError("Windows 로그인에 등록하기에는 실행 경로가 너무 깁니다.")
    return result


def _registered_executable_missing(command: str) -> str:
    """The program path of a registered startup command when that file no longer exists, else an empty string."""
    text = command.strip()
    program = text[1:text.find('"', 1)] if text.startswith('"') and text.find('"', 1) > 0 else text.split(" ", 1)[0]
    try:
        return "" if not program or Path(program).exists() else program
    except OSError:
        return ""


def _read_login() -> str | None:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, _RUN_NAME)
            return value if isinstance(value, str) else None
    except FileNotFoundError:
        return None


def _migrate_login() -> None:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
            previous, _ = winreg.QueryValueEx(key, _LEGACY_RUN_NAME)
            command = _launch_command()
            if not isinstance(previous, str) or previous.casefold() != command.casefold():
                return
            current = _read_login()
            if current is None:
                winreg.SetValueEx(key, _RUN_NAME, 0, winreg.REG_SZ, command)
                current = _read_login()
            if current and current.casefold() == command.casefold():
                winreg.DeleteValue(key, _LEGACY_RUN_NAME)
    except FileNotFoundError:
        return


def _set_login(enabled: bool) -> None:
    import winreg

    command = _launch_command()
    if enabled:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            winreg.SetValueEx(key, _RUN_NAME, 0, winreg.REG_SZ, command)
    elif (_read_login() or "").casefold() == command.casefold():
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, _RUN_NAME)


def _button(title: str, callback: Callable[[], Any], name: str = "") -> QPushButton:
    button = QPushButton(title)
    if name:
        button.setObjectName(name)
        button.setAccessibleName(title)
    button.clicked.connect(callback)
    return button


def _hint(text: str) -> QLabel:
    """Grey one-line explanation under a 문제 해결 row (styled inline: these cards leave the panel's stylesheet)."""
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    theme.styled(label, "color:@ink_muted@;font-size:9pt;")
    return label


def _line(*widgets: QWidget) -> QWidget:
    holder = QWidget()
    layout = QHBoxLayout(holder)
    layout.setContentsMargins(0, 0, 0, 0)
    for widget in widgets:
        layout.addWidget(widget)
    layout.addStretch()
    return holder


def _clock(value: str, default: str) -> QTimeEdit:
    selected = QTime.fromString(value or default, "HH:mm")
    clock = QTimeEdit(selected if selected.isValid() else QTime.fromString(default, "HH:mm"))
    clock.setDisplayFormat("HH:mm")
    return clock


def _form(group: QGroupBox) -> QFormLayout:
    form = QFormLayout(group)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
    return form


class _Overlaid:
    """A read-only view of the settings in which some raw values are replaced (None = not stored)."""

    def __init__(self, store: Any, raw: dict[str, str | None]):
        self.store, self.raw = store, raw

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        if key in self.raw:
            return default if self.raw[key] is None else self.raw[key]
        return self.store.get_setting(key, default)


_UI_KEYS = (theme.SETTING_THEME, theme.SETTING_MODE, theme.SETTING_SPARKLE)


class _ThemeCard(QPushButton):
    """One selectable look: four color chips (rail, rail end, accent, background) in the current mode, the name and a hint."""

    def __init__(self, key: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.key = key
        self.setObjectName(f"settings.theme.card.{key}")
        self.setCheckable(True)
        self.setAutoExclusive(False)
        self.setFlat(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName(f"색 테마 · {theme.LABELS[key]}")
        self.setAccessibleDescription(theme.DESCRIPTIONS[key])
        self.setToolTip(theme.DESCRIPTIONS[key])
        self.setStyleSheet("min-height:76px;max-height:76px;padding:0;")  # the panel's QPushButton rule would force 30px
        theme.bus().changed.connect(self.update)

    def sizeHint(self):
        return QSize(150, 76)

    def minimumSizeHint(self):
        return QSize(112, 76)

    def paintEvent(self, event):
        table = theme.TABLES[self.key][theme.current_mode()]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        checked = self.isChecked()
        painter.setBrush(theme.color("selection_bg") if checked else theme.color("surface"))
        painter.setPen(QPen(theme.color("accent") if checked else theme.color("line_strong" if self.underMouse() else "line"),
                            2 if checked or self.hasFocus() else 1))
        if self.hasFocus() and not checked:
            painter.setPen(QPen(theme.color("focus"), 2))
        painter.drawRoundedRect(rect, 7, 7)
        painter.setPen(Qt.PenStyle.NoPen)
        for index, token in enumerate(("rail", "rail_end", "accent", "bg")):
            chip = QRectF(rect.left() + 10 + index * 22, rect.top() + 9, 18, 18)
            painter.setBrush(QColor(table[token]))
            painter.setPen(QPen(theme.color("line_strong"), 1))
            painter.drawEllipse(chip)
        painter.setPen(theme.color("ink_strong"))
        font = QFont(self.font())
        font.setBold(True)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        text = QRectF(rect.left() + 10, rect.top() + 32, rect.width() - 20, metrics.height())
        painter.drawText(text, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         metrics.elidedText(theme.LABELS[self.key], Qt.TextElideMode.ElideRight, int(text.width())))
        small = QFont(self.font())
        small.setPointSizeF(max(7.0, small.pointSizeF() - 1.5))
        painter.setFont(small)
        painter.setPen(theme.color("ink_muted"))
        hint = QRectF(rect.left() + 10, text.bottom() + 1, rect.width() - 20, QFontMetrics(small).height())
        painter.drawText(hint, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         QFontMetrics(small).elidedText(theme.DESCRIPTIONS[self.key], Qt.TextElideMode.ElideRight, int(hint.width())))


class PreferencesPanel(QWidget):
    """Settings apply when committed; ``log`` receives every applied change for the footer's undo."""

    def __init__(self, store: Any, changed: Callable[[], Any], parent: QWidget | None = None, *,
                 overlay: Callable[[], Any] | None = None, ordinary_workspace: bool | None = None,
                 diagnose: Callable[[], Any] | None = None, setup: Callable[[], Any] | None = None,
                 reset_workspace: Callable[[], Any] | None = None,
                 retry_reset_cleanup: Callable[[], Any] | None = None, notice: QLabel | None = None,
                 log: SettingsChangeLog | None = None, screens: Callable[[], Any] | None = None):
        super().__init__(parent)
        self.store = store
        self._screens_source = screens
        self.changed = changed
        self.log = log if log is not None else SettingsChangeLog()
        self._overlay = overlay
        self._loaders = []
        self._bindings: dict[str, Callable[..., None]] = {}
        self._errors: dict[str, tuple[QLabel, QWidget | None, str]] = {}
        self._syncing = 0
        theme.styled(self, _STYLE)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)
        self._notice = notice if notice is not None else QLabel()
        self._notice.setWordWrap(True)
        self._notice.setAccessibleName("설정 저장 결과")
        self._notice.hide()
        self._shortcut = QKeySequenceEdit()
        self._shortcut.setObjectName("prefs.hotkey")
        self._shortcut.setMaximumSequenceLength(1)
        self._shortcut.setAccessibleName("패널 숨김 단축키")
        self._quick_shortcut = QKeySequenceEdit()
        self._quick_shortcut.setObjectName("prefs.quickHotkey")
        self._quick_shortcut.setMaximumSequenceLength(1)
        self._quick_shortcut.setAccessibleName("빠른 입력 단축키")
        self._summaries = {}
        self._general_settings(root)
        self._operating_settings(root, ordinary_workspace)
        if notice is None:
            root.addWidget(self._notice)
        root.addWidget(self._section("notify", "알림 세부", self._notification_settings(), self._notification_summary))
        root.addWidget(self._section("panel", "상시 패널 세부", self._panel_settings(), self._panel_summary))
        root.addWidget(self._section("workday", "근무일·휴일 예외", self._workday_settings(), self._workday_summary))
        root.addStretch()
        # Troubleshooting controls are built here (they need the window callbacks) and placed on the
        # 문제 해결 page by the workspace; they stay unparented until then.
        self.diagnose_button = _button("버전·저장소 진단", diagnose, "prefs.diagnose") if diagnose is not None else None
        self.restart_card = self.reset_cleanup = self.reset_cleanup_hint = self.danger_card = None
        if setup is not None or retry_reset_cleanup is not None:
            self.restart_card = QGroupBox("다시 시작")
            self.restart_card.setObjectName("settingsCard")
            restart = QVBoxLayout(self.restart_card)
            if setup is not None:
                restart.addWidget(_line(_button("처음 설정 다시 열기…", setup, "prefs.setup")))
                restart.addWidget(_hint("지금 설정이 채워진 안내 창에서 패널·알림·근무 시각을 다시 고릅니다. 업무는 그대로이며 자료를 보내지 않습니다."))
            if retry_reset_cleanup is not None:
                self.reset_cleanup = _line(_button("원본 사본 정리 다시 시도", retry_reset_cleanup, "prefs.resetCleanupRetry"))
                self.reset_cleanup.hide()  # only while a cleanup is pending
                restart.addWidget(self.reset_cleanup)
                self.reset_cleanup_hint = _hint("초기화 뒤 남은 원본 사본을 다시 지웁니다. 이 PC에서만 실행하며 자료를 보내지 않습니다.")
                self.reset_cleanup_hint.hide()
                restart.addWidget(self.reset_cleanup_hint)
        if reset_workspace is not None:
            self.danger_card = QGroupBox("위험 영역")
            self.danger_card.setObjectName("settingsDanger")
            danger = QVBoxLayout(self.danger_card)
            hint = QLabel("업무 데이터를 모두 지웁니다. 확인함에서 한 번 더 승인해야 실행됩니다. 자료를 보내지 않습니다.")
            hint.setObjectName("presetHint")
            hint.setWordWrap(True)
            danger.addWidget(hint)
            danger.addWidget(_line(_button("업무 데이터 초기화…", lambda: reset_workspace(), "prefs.workspaceReset")))
        self.refresh_saved_settings()

    # -- layout helpers -------------------------------------------------------------------------------------
    def _error_line(self, key: str, field: QWidget | None = None) -> QLabel:
        label = QLabel()
        label.setObjectName(f"prefs.error.{key}")
        label.setProperty("fieldError", True)
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setAccessibleName("입력 오류")
        label.hide()
        self._errors[key] = (label, field, field.accessibleDescription() if field is not None else "")
        return label

    def _with_error(self, key: str, row: QWidget, field: QWidget | None = None) -> QWidget:
        holder = QWidget()
        layout = QVBoxLayout(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(1)
        layout.addWidget(row)
        layout.addWidget(self._error_line(key, field))
        return holder

    def _fail(self, key: str, text: str) -> None:
        label, field, _ = self._errors[key]
        label.setText(text)
        label.show()
        if field is not None:
            field.setAccessibleDescription(text)
            QTimer.singleShot(0, label, lambda: self._reveal_field_error(field, label))

    @staticmethod
    def _reveal_field_error(field: QWidget, label: QLabel) -> None:
        if not label.isVisible() or not field.isVisible():
            return
        area = label.parentWidget()
        while area is not None and not isinstance(area, QScrollArea):
            area = area.parentWidget()
        if area is not None:
            viewport = area.viewport()
            field_bounds = field.rect().translated(field.mapTo(viewport, field.rect().topLeft()))
            if viewport.rect().intersects(field_bounds):
                area.ensureWidgetVisible(label, xmargin=0, ymargin=4)

    def _clear_error(self, key: str) -> None:
        if key not in self._errors:  # the error line of a field is added after its first load
            return
        label, field, description = self._errors[key]
        label.clear()
        label.hide()
        if field is not None:
            field.setAccessibleDescription(description)

    def _bind(self, name: str, read: Callable[[], Any], show: Callable[[Any], None]) -> Callable[..., None]:
        """Show stored values in a field; reload only when they changed so an edit in progress survives page changes."""
        state = {"last": object()}

        def load(force: bool = False) -> None:
            value = read()
            if not force and value == state["last"]:
                return
            state["last"] = value
            self._syncing += 1
            try:
                show(value)
            finally:
                self._syncing -= 1
            self._clear_error(name)

        self._loaders.append(load)
        self._bindings[name] = load
        return load

    def _section(self, key, title, body, summary):
        """A collapsed-by-default section whose header keeps a one-line summary of the current values."""
        holder = QWidget()
        holder.setObjectName(f"prefs.section.{key}")
        layout = QVBoxLayout(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        toggle = QToolButton()
        toggle.setObjectName(f"prefs.sectionToggle.{key}")
        toggle.setText(title)
        toggle.setAccessibleName(title)
        toggle.setCheckable(True)
        toggle.setProperty("sectionToggle", True)
        toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        toggle.setArrowType(Qt.ArrowType.RightArrow)
        label = QLabel()
        label.setObjectName("presetHint")
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(_line(toggle))
        layout.addWidget(label)
        body.setObjectName(f"prefs.sectionBody.{key}")
        body.hide()
        layout.addWidget(body)

        def toggled(expanded):
            toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
            if expanded:
                self.refresh_saved_settings()
            body.setVisible(expanded)

        def load(force=False):
            text = summary()
            label.setText(text)
            toggle.setAccessibleDescription(text)

        toggle.toggled.connect(toggled)
        self._loaders.append(load)
        self._summaries[key] = summary
        load()
        return holder

    def status_summary(self) -> str:
        """One-line state for the settings category list."""
        value = self.store.get_setting("notification_mode")
        return "알림 " + MODE_LABELS[int(value) if value in {str(i) for i in range(len(MODE_LABELS))} else 1]

    def section_summary(self, key: str) -> str:
        return self._summaries[key]()

    def _notification_summary(self) -> str:
        values = NotificationPreferences(self.store)
        grouping = {"individual": "개별", "combined": "통합", "mixed": "혼합"}.get(
            self.store.get_setting("notification_grouping", "mixed"), "혼합")
        together = f"여러 업무 {grouping}" + ("" if grouping == "개별" else f" {values.group_minutes}분")
        quiet = (self.store.get_setting("notification_quiet_hours") or "").split("/")
        rule = f"{quiet[0]}–{quiet[1]}" if len(quiet) == 2 else "없음"
        stages = "·".join(map(str, values.aggressive_minutes))
        return (f"{together} · 적극적 마감 {stages}분 전 · 조용한 시간 {rule} · "
                f"시각 미명시 마감 {values.date_only_alert.strftime('%H:%M')}")

    def _panel_summary(self) -> str:
        value = OverlaySettings.read(self.store)
        live = self._overlay() if self._overlay else None
        summary = getattr(live, "placement_summary", None)
        where = summary() if summary else ANCHOR_LABELS[value.anchor]
        return f"위치 {where} · 크기 {size_text(value)} · 마우스를 올리면 {100 - value.hover_transparency}%만 보임 · 임박 아닌 업무 최대 {value.preparation_limit}건"

    def _workday_summary(self) -> str:
        connection = self.store._connection
        count = connection.execute(
            f"SELECT COUNT(*) FROM {settings_table(connection)} WHERE key GLOB 'workday_override:*'").fetchone()[0]
        return f"날짜별 예외 {count}건" if count else "날짜별 예외 없음"

    # -- applying and undoing -------------------------------------------------------------------------------
    def _login_enabled(self) -> bool:
        try:
            return (_read_login() or "").casefold() == _launch_command().casefold()
        except (OSError, ValueError):
            return False

    def _read_value(self, key: str) -> Any:
        if key == _LOGIN:
            return self._login_enabled()
        if key in _UI_KEYS:
            return self._look_value(key)
        return self.store.get_setting(key)

    def _look_value(self, key: str) -> str:
        """The stored look as a concrete value (an unset choice reads as its default, so undo never has to delete)."""
        value = self.store.get_setting(key)
        if key == theme.SETTING_THEME:
            return theme.usable(value if value in theme.TABLES else theme.default_theme())
        if key == theme.SETTING_MODE:
            return value if value in theme.MODES else "light"
        return "0" if value == "0" else "1"

    def _apply_values(self, values: dict[str, Any], *, rollback: bool = True) -> None:
        """Write every value through its own path (registry, live panel, database); undo what was done on failure."""
        previous = {key: self._read_value(key) for key in values}
        parts = (
            {key: value for key, value in values.items() if key == _LOGIN},
            {key: value for key, value in values.items() if key.startswith("overlay_")},
            {key: value for key, value in values.items()
             if key != _LOGIN and not key.startswith("overlay_")},
        )
        done = []
        try:
            for part in parts:
                if not part:
                    continue
                if _LOGIN in part:
                    _set_login(bool(part[_LOGIN]))
                elif next(iter(part)).startswith("overlay_"):
                    self._apply_overlay(part)
                else:
                    self._apply_plain(part)
                done.append(part)
        except Exception:
            if rollback:
                for part in reversed(done):
                    try:
                        self._apply_values({key: previous[key] for key in part}, rollback=False)
                    except Exception:
                        pass
            raise

    def _apply_plain(self, values: dict[str, str | None]) -> None:
        if any(key.startswith("notification_task:") for key in values):
            for key, value in values.items():  # these keys write their own change records
                self.store.set_setting(key, value)
            return
        with self.store._write():
            for key, value in values.items():
                self.store.set_setting(key, value)
        if any(key in _UI_KEYS for key in values):
            self._apply_look()

    def _apply_look(self) -> None:
        """Make the stored look the live one (every open window follows) and mirror it for the loading window."""
        look = tuple(self._look_value(key) for key in _UI_KEYS)
        theme.save_preferences(None, look[0], look[1], look[2] == "1")
        select_theme(look[0], look[1], look[2] == "1")

    def _apply_overlay(self, raw: dict[str, str | None]) -> None:
        live = self._overlay() if self._overlay else None
        before = OverlaySettings.read(self.store)
        requested = OverlaySettings.read(_Overlaid(self.store, raw))
        if live is not None:
            live.configure(requested)
        try:
            with self.store._write() as connection:
                for key, value in raw.items():
                    write_setting(connection, key, value)
        except DatabaseError:
            if live is not None:
                try:
                    live.configure(before)
                except Exception:
                    pass
            raise

    def _commit(self, field: str, label: str, values: dict[str, Any], *, logged: bool = True,
                log_key: str | None = None) -> bool:
        """Apply ``values`` as one change named ``label``. False means nothing changed and the error is shown."""
        old = {key: self._read_value(key) for key in values}
        if all(old[key] == value for key, value in values.items()):
            self._clear_error(field)
            return True
        try:
            self._apply_values(values)
        except (OSError, ValueError, DatabaseError) as error:
            self._bindings[field](True)
            self._fail(field, f"적용하지 못했습니다. {error}")
            return False
        self._clear_error(field)
        if logged:
            self._log_change(log_key, label, old, dict(values))
        self.refresh_saved_settings()
        self.changed()
        return True

    def commit_placement(self, label: str, values: dict[str, Any], *, logged: bool = True) -> bool:
        """The panel's own menus (header ≡, tray) apply a placement change here, like the settings page does."""
        old = {key: self._read_value(key) for key in values}
        if all(old[key] == value for key, value in values.items()):
            return True
        live = self._overlay() if self._overlay else None
        target = live.target_screen() if live is not None and hasattr(live, "target_screen") else None
        if (target is not None and "overlay_monitor" in values and old["overlay_monitor"] is None
                and values["overlay_monitor"] not in (None, MonitorRef.of(target).encode())):
            old["overlay_monitor"] = MonitorRef.of(target).encode()  # nothing was remembered: undo goes back to this screen
        try:
            self._apply_values(values)  # live.configure first; a failure restores the panel and writes nothing
        except (OSError, ValueError, DatabaseError) as error:
            self._report(f"패널 위치를 바꾸지 못했습니다. {error}")
            return False
        if logged:
            self._log_change("overlay.position", label, old, dict(values))
        self.refresh_saved_settings()
        self.changed()
        return True

    def _log_change(self, log_key: str | None, label: str, old: dict[str, Any], new: dict[str, Any]) -> None:
        keys = tuple(new)
        if len(keys) == 1:
            key = keys[0]
            self.log.record("general", log_key or key, label, old[key], new[key],
                            read=lambda: self._read_value(key), write=lambda value: self._undo_write({key: value}))
        else:
            self.log.record("general", log_key or label, label, old, new, combined=True,
                            read=lambda: {key: self._read_value(key) for key in keys},
                            write=lambda values: self._undo_write(dict(values)))

    def _undo_write(self, values: dict[str, Any]) -> None:
        self._apply_values(values)
        self.refresh_saved_settings()
        self.changed()

    # -- 이 화면 기본값으로 --------------------------------------------------------------------------------
    def _default_plan(self) -> list[tuple[str, str, Any, str, str]]:
        """(setting, label, default raw value, current text, default text) for every setting that is not at its default."""
        store = self.store
        current_overlay, default_overlay = OverlaySettings.read(store), OverlaySettings()

        def notification_mode(source):
            value = source.get_setting("notification_mode")
            return MODE_LABELS[int(value) if value in {str(i) for i in range(len(MODE_LABELS))} else 1]

        current_values = NotificationPreferences(store)
        grouping = {"individual": "개별", "combined": "통합", "mixed": "혼합"}
        rows = [
            ("notification_mode", "알림 강도", None, notification_mode(store), MODE_LABELS[1]),
            ("overlay_placement", "패널 표시 방식", None, PLACEMENTS[current_overlay.placement],
             PLACEMENTS[default_overlay.placement]),
            ("overlay_edge_rest", "가장자리로 비키기 평소 상태", None, EDGE_REST_LABELS[EDGE_RESTS.index(current_overlay.edge_rest)],
             EDGE_REST_LABELS[EDGE_RESTS.index(default_overlay.edge_rest)]),
            ("overlay_content", "패널에 표시할 업무", None, FILTERS[current_overlay.content], FILTERS[default_overlay.content]),
            ("show_academic", "학사 일정 탭 표시", None,
             "끔" if store.get_setting("show_academic") == "0" else "켬", "켬"),
            ("notification_grouping", "여러 업무 알림 방식", None,
             grouping.get(store.get_setting("notification_grouping", "mixed"), "혼합"), "혼합"),
            ("notification_group_minutes", "여러 업무 묶는 시간", None, f"{current_values.group_minutes}분", "5분"),
            ("notification_aggressive_minutes", "적극적 알림 시간", None,
             ", ".join(map(str, current_values.aggressive_minutes)) + "분 전",
             ", ".join(map(str, DEFAULT_AGGRESSIVE_MINUTES)) + "분 전"),
            ("notification_quiet_hours", "조용한 시간", None, (store.get_setting("notification_quiet_hours") or "없음"), "없음"),
            ("notification_date_only_time", "시각 미명시 마감 알림", None,
             current_values.date_only_alert.strftime("%H:%M"), DEFAULT_DATE_ONLY_ALERT_TIME.strftime("%H:%M")),
            ("overlay_side", "패널 위치·크기", None, position_text(current_overlay), position_text(default_overlay)),
            ("overlay_hover_transparency", _VISIBLE_TITLE, None, f"{100 - current_overlay.hover_transparency}%",
             f"{100 - default_overlay.hover_transparency}%"),
            ("overlay_preparation_limit", _LIMIT_TITLE, None, f"{current_overlay.preparation_limit}건",
             f"{default_overlay.preparation_limit}건"),
            ("overlay_hotkey", "패널 숨김 단축키", None, hotkey_text(current_overlay.hotkey), hotkey_text(DEFAULT_HOTKEY)),
            ("overlay_quick_hotkey", "빠른 입력 단축키", None, hotkey_text(current_overlay.quick_hotkey),
             hotkey_text(DEFAULT_QUICK_HOTKEY)),
        ]
        for item in shortcuts.CONFIGURABLE:
            if not item.storage:
                rows.append((shortcuts.SETTING_PREFIX + item.id, f"단축키 · {item.label}", None,
                             shortcuts.display(shortcuts.key_of(store, item.id)), shortcuts.display(item.default)))
        rows.append((theme.SETTING_THEME, "색 테마", theme.default_theme(), theme.LABELS[self._look_value(theme.SETTING_THEME)],
                     theme.LABELS[theme.default_theme()]))
        rows.append((theme.SETTING_MODE, "화면 모드", "light", theme.MODE_LABELS[self._look_value(theme.SETTING_MODE)],
                     theme.MODE_LABELS["light"]))
        if "chorong" in theme.available():
            rows.append((theme.SETTING_SPARKLE, "반짝임 효과", "1", "켜짐" if self._look_value(theme.SETTING_SPARKLE) == "1" else "꺼짐", "켜짐"))
        prefix = "notification_category:"
        connection = store._connection
        for (key,) in connection.execute(f"SELECT key FROM {settings_table(connection)} WHERE key GLOB ? ORDER BY key",
                                         (prefix + "*",)).fetchall():
            value = store.get_setting(key)
            rows.append((key, f"분류별 알림 예외 ‘{key[len(prefix):] or '미분류'}’", None,
                         MODE_LABELS[int(value)] if value in {"0", "1", "2", "3"} else "상속", "상속"))
        return [row for row in rows if row[3] != row[4]]

    def reset_defaults(self) -> bool:
        """Ask, then restore this page's settings to their code defaults as one undoable change."""
        plan = self._default_plan()
        if not plan:
            self._report("이 화면은 이미 기본값입니다.")
            self.log.tell("general", "이미 기본값입니다. 바꿀 것이 없습니다.")
            return False
        listing = "\n".join(f"• {label}: {current} → {default}" for _, label, _, current, default in plan)
        if not confirm_reset(
                self, "이 화면 기본값으로",
                f"일반 화면의 설정을 기본값으로 되돌립니다.\n\n{listing}\n\n"
                "근무 종료 시각과 Windows 로그인 시 실행은 그대로 둡니다. "
                "날짜별 근무 예외와 업무별 알림 예외, 업무 데이터도 바뀌지 않습니다. "
                "되돌리기로 한 번에 취소할 수 있습니다."):
            return False
        values = {key: default for key, _, default, _, _ in plan}
        if "overlay_side" in values:  # the position row stands for corner, gaps, screen rule, monitor and size together
            values.update(dict.fromkeys((*POSITION_KEYS, *SIZE_KEYS)))
        old = {key: self._read_value(key) for key in values}
        try:
            self._apply_values(values)
        except (OSError, ValueError, DatabaseError) as error:
            self.refresh_saved_settings()
            self._report(f"기본값으로 되돌리지 못했습니다. {error}")
            return False
        self._report("")
        self._log_change("defaults", "일반 설정 기본값 복원", old, {key: self._read_value(key) for key in values})
        self.refresh_saved_settings()
        self.changed()
        return True

    # -- 알림 세부 -------------------------------------------------------------------------------------------
    def _workday_settings(self) -> QWidget:
        store = self.store
        work = QWidget()
        form = QFormLayout(work)
        form.setContentsMargins(0, 4, 0, 0)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        from datetime import datetime
        today = datetime.now(KST).date()
        day = QDateEdit(QDate(today.year, today.month, today.day))
        day.setObjectName("prefs.workdayDate")
        day.setCalendarPopup(True)
        day.setDisplayFormat("yyyy-MM-dd")
        day.setAccessibleName("근무 예외 날짜")
        kind = QComboBox()
        kind.setObjectName("prefs.workdayKind")
        kind.addItems(("기본 달력", "휴무일", "일반 근무일", "단축 근무일"))
        kind.setAccessibleName("근무 예외 종류")
        special_end = _clock("", "16:30")
        special_end.setObjectName("prefs.workdayShortEnd")
        special_end.setAccessibleName("단축 근무 종료 시각")
        holiday_label = QLabel()
        holiday_label.setObjectName("prefs.workdayStatus")
        theme.styled(holiday_label, "color:@ink_muted@;font-size:9pt;")
        holiday_label.setWordWrap(True)

        def resolve_day() -> str:
            return day.date().toString("yyyy-MM-dd")

        def day_status(text: str, override: str) -> str:
            """What the chosen day is: weekday, holiday name or the user's own setting."""
            from datetime import date as _date
            chosen = _date.fromisoformat(text)
            weekday = "월화수목금토일"[chosen.weekday()] + "요일"
            holiday = KOREAN_HOLIDAYS.get(text)
            default_off = chosen.weekday() >= 5 or holiday is not None
            if override == "holiday":
                return f"{weekday} · 쉬는 날(직접 지정)"
            if override == "workday":
                return f"{weekday} · 근무일(직접 지정)" + (f" · 원래 {holiday}" if holiday else " · 원래 쉬는 날" if default_off else "")
            if override.startswith("short:"):
                return f"{weekday} · 단축 근무일(직접 지정) {override[6:]}까지"
            if holiday:
                return f"{holiday} · 공휴일(쉬는 날)"
            return f"{weekday} · 쉬는 날" if default_off else f"{weekday} · 근무일"

        def show(value):
            kind.setCurrentIndex(3 if value.startswith("short:") else {"holiday": 1, "workday": 2}.get(value, 0))
            if value.startswith("short:"):
                special_end.setTime(QTime.fromString(value[6:], "HH:mm"))
            special_end.setEnabled(kind.currentIndex() == 3)
            holiday_label.setText(day_status(resolve_day(), value))

        load_day = self._bind("workday", lambda: (resolve_day(), store.get_setting("workday_override:" + resolve_day()) or ""),
                              lambda value: show(value[1]))

        def commit_day() -> None:
            if self._syncing:
                return
            value = (None, "holiday", "workday", "short:" + special_end.time().toString("HH:mm"))[kind.currentIndex()]
            self._commit("workday", "날짜별 근무 예외", {"workday_override:" + resolve_day(): value})

        day.dateChanged.connect(lambda *_: load_day(True))
        kind.currentIndexChanged.connect(lambda index: (special_end.setEnabled(index == 3), commit_day()))
        special_end.editingFinished.connect(lambda: commit_day() if kind.currentIndex() == 3 else None)
        form.addRow("날짜별 예외", self._with_error("workday", _line(day, kind, special_end), kind))
        form.addRow("", holiday_label)
        exceptions = QListWidget()
        exceptions.setObjectName("prefs.workdayList")
        exceptions.setAccessibleName("지정한 날짜별 예외")
        exceptions.setMaximumHeight(120)
        remove = _button("선택한 예외 지우기", lambda: None, "prefs.workdayRemove")
        remove.setEnabled(False)
        remove.setAccessibleName("선택한 날짜 예외 지우기")

        def rows():
            found = store._connection.execute(
                f"SELECT key,value FROM {settings_table(store._connection)} WHERE key GLOB 'workday_override:*' ORDER BY key")
            return tuple((key.split(":", 1)[1], value) for key, value in found)

        def show_rows(items):
            exceptions.clear()
            for text, override in items:
                try:
                    from datetime import date as _date
                    weekday = "월화수목금토일"[_date.fromisoformat(text).weekday()]
                except ValueError:
                    weekday = "?"
                label = {"holiday": "휴무일", "workday": "일반 근무일"}.get(override)
                label = label or (f"단축 근무일 {override[6:]}" if override.startswith("short:") else override)
                item = QListWidgetItem(f"{text}({weekday}) · {label}", exceptions)
                item.setData(Qt.ItemDataRole.UserRole, text)
            remove.setEnabled(exceptions.currentItem() is not None)

        load_rows = self._bind("workdayList", rows, show_rows)

        def remove_selected():
            item = exceptions.currentItem()
            if item is None or self._syncing:
                return
            self._commit("workday", "날짜별 근무 예외", {"workday_override:" + item.data(Qt.ItemDataRole.UserRole): None})
            load_rows(True)

        remove.clicked.connect(remove_selected)
        exceptions.currentItemChanged.connect(lambda current, _: remove.setEnabled(current is not None))
        exceptions.itemActivated.connect(lambda item: day.setDate(QDate.fromString(item.data(Qt.ItemDataRole.UserRole), "yyyy-MM-dd")))
        form.addRow("지정한 예외", exceptions)
        form.addRow("", remove)
        return work

    def _notification_settings(self) -> QWidget:
        store = self.store
        alerts = QWidget()
        alert_form = QFormLayout(alerts)
        alert_form.setContentsMargins(0, 4, 0, 0)
        alert_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        alert_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        grouping = QComboBox()
        grouping.setObjectName("prefs.grouping")
        grouping.setAccessibleName("여러 업무 알림 방식")
        for text, value in (("개별", "individual"), ("통합", "combined"), ("혼합", "mixed")):
            grouping.addItem(text, value)
        minutes = QSpinBox()
        minutes.setObjectName("prefs.groupMinutes")
        minutes.setRange(1, 99)
        minutes.setSuffix("분")
        minutes.setAccessibleName("여러 업무 알림을 묶는 시간")

        def show_grouping(value):
            grouping.setCurrentIndex(max(0, grouping.findData(value)))
            minutes.setEnabled(grouping.currentData() != "individual")

        self._bind("grouping", lambda: store.get_setting("notification_grouping", "mixed"), show_grouping)
        self._bind("groupMinutes", lambda: NotificationPreferences(store).group_minutes, minutes.setValue)

        def commit_grouping(_index):
            minutes.setEnabled(grouping.currentData() != "individual")
            if not self._syncing:
                self._commit("grouping", "여러 업무 알림 방식", {"notification_grouping": grouping.currentData()})

        def commit_minutes():
            if not self._syncing and minutes.value() != NotificationPreferences(store).group_minutes:
                self._commit("groupMinutes", "여러 업무 묶는 시간", {"notification_group_minutes": str(minutes.value())})

        grouping.currentIndexChanged.connect(commit_grouping)
        minutes.editingFinished.connect(commit_minutes)
        alert_form.addRow("여러 업무의 알림", self._with_error("grouping", _line(grouping, minutes), grouping))
        alert_form.addRow("", self._error_line("groupMinutes", minutes))
        stages = QLineEdit()
        stages.setObjectName("prefs.stages")
        stages.setAccessibleName("적극적 알림 마감 전 분")
        stages.setToolTip("마감 전에 알릴 시간을 분으로 입력하세요. 쉼표로 나눈 각 값마다 한 번 알립니다.")
        self._bind("stages", lambda: NotificationPreferences(store).aggressive_minutes,
                   lambda value: stages.setText(", ".join(map(str, value))))

        def commit_stages():
            if self._syncing:
                return
            try:
                parsed = reminder_stages(stages.text())
            except ValueError as error:
                self._fail("stages", str(error))
                return
            self._clear_error("stages")
            if parsed != NotificationPreferences(store).aggressive_minutes:
                if not self._commit("stages", "적극적 알림 시간",
                                    {"notification_aggressive_minutes": ",".join(map(str, parsed))}):
                    return
            stages.setText(", ".join(map(str, parsed)))

        stages.editingFinished.connect(commit_stages)
        alert_form.addRow("적극적 알림 · 마감 전(분)", self._with_error("stages", stages, stages))
        quiet_enabled = QCheckBox("사용")
        quiet_enabled.setObjectName("prefs.quietEnabled")
        quiet_enabled.setAccessibleName("조용한 시간 사용")
        start = _clock("", "22:00")
        finish = _clock("", "07:00")
        start.setObjectName("prefs.quietStart")
        finish.setObjectName("prefs.quietEnd")
        start.setAccessibleName("조용한 시간 시작")
        finish.setAccessibleName("조용한 시간 종료")

        def show_quiet(value):
            parts = (value or "").split("/")
            quiet_enabled.setChecked(len(parts) == 2)
            if len(parts) == 2:
                start.setTime(QTime.fromString(parts[0], "HH:mm"))
                finish.setTime(QTime.fromString(parts[1], "HH:mm"))
            for control in (start, finish):
                control.setEnabled(quiet_enabled.isChecked())

        self._bind("quiet", lambda: store.get_setting("notification_quiet_hours"), show_quiet)

        def commit_quiet(*_):
            for control in (start, finish):
                control.setEnabled(quiet_enabled.isChecked())
            if self._syncing:
                return
            if quiet_enabled.isChecked() and start.time() == finish.time():
                self._fail("quiet", "시작과 종료 시각을 다르게 설정하세요.")
                return
            rule = f"{start.time().toString('HH:mm')}/{finish.time().toString('HH:mm')}" if quiet_enabled.isChecked() else None
            self._commit("quiet", "조용한 시간", {"notification_quiet_hours": rule})

        quiet_enabled.toggled.connect(commit_quiet)
        start.editingFinished.connect(commit_quiet)
        finish.editingFinished.connect(commit_quiet)
        alert_form.addRow("조용한 시간", self._with_error("quiet", _line(quiet_enabled, start, finish), quiet_enabled))
        date_only = _clock("", "17:00")
        date_only.setObjectName("prefs.dateOnly")
        date_only.setAccessibleName("시각 미명시 마감 알림 기준")
        date_only.setToolTip("날짜만 명시된 마감의 내부 알림 시각입니다. 근무 종료가 이보다 이르면 근무 종료에 알립니다.")
        self._bind("dateOnly", lambda: NotificationPreferences(store).date_only_alert.strftime("%H:%M"),
                   lambda value: date_only.setTime(QTime.fromString(value, "HH:mm")))

        def commit_date_only():
            value = date_only.time().toString("HH:mm")
            if not self._syncing and value != NotificationPreferences(store).date_only_alert.strftime("%H:%M"):
                self._commit("dateOnly", "시각 미명시 마감 알림", {"notification_date_only_time": value})

        date_only.editingFinished.connect(commit_date_only)
        alert_form.addRow("시각 미명시 마감 알림", self._with_error("dateOnly", date_only, date_only))
        date_only_hint = QLabel()
        date_only_hint.setObjectName("prefs.dateOnlyHint")
        theme.styled(date_only_hint, "color:@ink_muted@;font-size:9pt;")
        date_only_hint.setWordWrap(True)
        date_only_hint.hide()
        self._bind("dateOnlyHint", lambda: quiet_overlap_hint(store),
                   lambda text: (date_only_hint.setText(text), date_only_hint.setVisible(bool(text))))
        alert_form.addRow("", date_only_hint)
        self._add_override(alert_form, "분류별", "notification_category:", "overrideCategory",
                           lambda: [("미분류", ""), *((name, name) for name in store.ai_categories())], logged=True)

        def active_tasks():
            counts = {}
            tasks = [task for task in store.tasks() if task["status"] not in {"끝남", "완료", "취소", "보관"}]
            for task in tasks:
                counts[task["title"]] = counts.get(task["title"], 0) + 1
            return [(task["title"] if counts[task["title"]] == 1 else f"{task['title']} · #{task['id']}",
                     str(task["id"])) for task in tasks]

        # Task-level exceptions keep their own task change record (offer_task_undo); not in the settings log.
        self._add_override(alert_form, "업무별", "notification_task:", "overrideTask", active_tasks, logged=False)
        return alerts

    # -- 근무와 시작 -----------------------------------------------------------------------------------------
    def _operating_settings(self, layout, ordinary_workspace):
        system = QGroupBox("근무와 시작")
        system.setObjectName("preferencesOverview")
        system_form = _form(system)
        store = self.store
        end = QLineEdit()
        end.setObjectName("prefs.workEnd")
        end.setPlaceholderText("HH:MM")
        end.setMaxLength(5)
        end.setMaximumWidth(90)
        end.setAccessibleName("근무 종료 시각")
        end.setAccessibleDescription("날짜만 있는 마감의 초과 판단에 적용하는 일반 근무 종료입니다. 비우면 설정 안 함입니다.")
        problems = QLabel()
        problems.setObjectName("prefs.storedProblems")
        problems.setProperty("fieldError", True)
        problems.setWordWrap(True)
        problems.setTextFormat(Qt.TextFormat.PlainText)
        problems.setAccessibleName("읽을 수 없는 저장값")
        problems.hide()
        self._bind("storedProblems", lambda: tuple(stored_setting_problems(self.store).values()),
                   lambda texts: (problems.setText("\n".join(texts)), problems.setVisible(bool(texts))))
        end_hint = QLabel(_WORK_END_HINT)
        end_hint.setObjectName("prefs.workEndHint")
        end_hint.setProperty("presetHint", True)
        theme.styled(end_hint, "color:@ink_muted@;font-size:9pt;")
        end_hint.setWordWrap(True)
        self._bind("workEnd", lambda: store.get_setting("work_end") or "", end.setText)

        def commit_end():
            if self._syncing:
                return
            text = end.text().strip()
            if text and not _WORK_END_PATTERN.fullmatch(text):
                self._fail("workEnd", "근무 종료 시각은 24시간 형식 HH:MM으로 입력하세요.")
                return
            self._commit("workEnd", "근무 종료 시각", {"work_end": text or None})

        end.editingFinished.connect(commit_end)
        end_holder = QWidget()
        end_layout = QVBoxLayout(end_holder)
        end_layout.setContentsMargins(0, 0, 0, 0)
        end_layout.setSpacing(1)
        end_layout.addWidget(_line(end))
        end_layout.addWidget(self._error_line("workEnd", end))
        system_form.addRow("근무 종료 시각", end_holder)
        system_form.addRow(end_hint)
        system_form.addRow(problems)
        startup = QCheckBox("Windows 로그인 시 실행")
        startup.setObjectName("prefs.login")
        self._startup = startup
        can_use_startup = self._is_default_database(self.store) if ordinary_workspace is None else ordinary_workspace
        startup.setEnabled(sys.platform == "win32" and can_use_startup)
        why = QLabel("기본 업무 저장소를 쓰는 Windows에서만 설정할 수 있습니다.")
        why.setObjectName("presetHint")
        set_shown(why, not startup.isEnabled())
        if not startup.isEnabled():
            startup.setAccessibleDescription("Windows에서 기본 업무 저장소를 사용할 때 설정할 수 있습니다.")
        if startup.isEnabled():
            try:
                _migrate_login()
                current_command = _read_login() or ""
                startup.setChecked(current_command.casefold() == _launch_command().casefold())
                if current_command and not startup.isChecked():
                    missing = _registered_executable_missing(current_command)
                    self._report(f"이전에 등록한 실행 파일을 찾을 수 없습니다({missing}). 선택하면 이 위치로 바꿉니다." if missing
                                 else "다른 위치의 업무 비서가 등록되어 있습니다. 선택하면 이 위치로 바꿉니다.")
            except (OSError, ValueError) as error:
                self._report(str(error))
                startup.setEnabled(False)
        startup_holder = QWidget()
        startup_layout = QVBoxLayout(startup_holder)
        startup_layout.setContentsMargins(0, 0, 0, 0)
        startup_layout.setSpacing(1)
        startup_layout.addWidget(startup)
        startup_layout.addWidget(why)
        startup_layout.addWidget(self._error_line("login", startup))
        self._bind("login", lambda: self._login_enabled() if startup.isEnabled() else startup.isChecked(),
                   startup.setChecked)

        def commit_login(enabled):
            if not self._syncing:
                self._commit("login", "Windows 로그인 시 실행", {_LOGIN: bool(enabled)})

        startup.toggled.connect(commit_login)
        system_form.addRow("PC 시작", startup_holder)
        hide_row = _line(self._shortcut)  # these rows are shown in the 단축키 group (_shortcut_settings)
        hide_error = self._error_line("hotkey", self._shortcut)
        self._bind("hotkey", lambda: OverlaySettings.read(store).hotkey,
                   lambda value: self._shortcut.setKeySequence(QKeySequence(hotkey_text(value))))
        self._shortcut.editingFinished.connect(self._commit_hotkey)
        self._hide_warning = QLabel()
        self._hide_warning.setObjectName("prefs.warn.hideHotkey")
        self._hide_warning.setProperty("fieldError", True)
        self._hide_warning.setWordWrap(True)
        self._hide_warning.setTextFormat(Qt.TextFormat.PlainText)
        self._hide_warning.setAccessibleName("단축키 경고")
        self._hide_warning.hide()
        self._rule_warning = QLabel()
        self._rule_warning.setObjectName("prefs.warn.hotkeyRule")
        self._rule_warning.setProperty("fieldError", True)
        self._rule_warning.setWordWrap(True)
        self._rule_warning.setTextFormat(Qt.TextFormat.PlainText)
        self._rule_warning.setAccessibleName("단축키 규칙 경고")
        self._rule_warning.hide()
        self._bind("hideHotkeyWarning", self._hide_hotkey_warning, lambda text: (self._hide_warning.setText(text),
                                                                                  self._hide_warning.setVisible(bool(text))))
        self._bind("hotkeyRule", self._hotkey_rule_warning, lambda text: (self._rule_warning.setText(text),
                                                                           self._rule_warning.setVisible(bool(text))))
        quick_row = _line(self._quick_shortcut)
        quick_error = self._error_line("quickHotkey", self._quick_shortcut)
        self._quick_warning = QLabel("다른 프로그램이 사용 중이라 업무 비서 창 안에서만 동작합니다. 다른 키로 바꿔 보세요.")
        self._quick_warning.setObjectName("prefs.warn.quickHotkey")
        self._quick_warning.setProperty("fieldError", True)
        self._quick_warning.setWordWrap(True)
        self._quick_warning.setTextFormat(Qt.TextFormat.PlainText)
        self._quick_warning.setAccessibleName("단축키 경고")
        self._quick_warning.hide()
        self._bind("quickHotkey", lambda: OverlaySettings.read(store).quick_hotkey,
                   lambda value: self._quick_shortcut.setKeySequence(QKeySequence(hotkey_text(value))))
        self._bind("quickHotkeyWarning", lambda: self._quick_hotkey_failed(),
                   lambda failed: self._quick_warning.setVisible(bool(failed)))
        self._quick_shortcut.editingFinished.connect(self._commit_quick_hotkey)
        layout.addWidget(system)
        self._shortcut_settings(layout, (hide_row, hide_error, self._hide_warning, self._rule_warning),
                                (quick_row, quick_error, self._quick_warning))

    # -- 단축키 ---------------------------------------------------------------------------------------------
    def _shortcut_settings(self, layout, hide_rows: tuple, quick_rows: tuple) -> None:
        """The 단축키 card: every shortcut of the registry; the changeable ones take a new key, the rest are read-only."""
        store = self.store
        group = QGroupBox("단축키")
        group.setObjectName("prefs.shortcuts")
        grid = QGridLayout(group)
        grid.setContentsMargins(9, 7, 9, 7)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(0, 1)  # the name column gives way first: nothing here may force a horizontal scrollbar
        self._shortcut_edits: dict[str, QKeySequenceEdit] = {}
        for edit in (self._shortcut, self._quick_shortcut):
            edit.setMinimumWidth(100)
        row = 0

        def span(widget):
            nonlocal row
            grid.addWidget(widget, row, 0, 1, 3)
            row += 1

        intro = QLabel("키 칸을 누른 뒤 새 키를 누르면 바로 저장되고, 설정 변경 기록에서 되돌릴 수 있습니다. "
                       "같은 키를 이미 쓰는 동작이 있으면 저장하지 않고 알려 드립니다.")
        intro.setObjectName("presetHint")
        intro.setWordWrap(True)
        span(intro)

        def title(text):
            label = QLabel(text)
            label.setObjectName("presetTitle")
            span(label)

        def add(item, field, default_button):
            nonlocal row
            name = QWidget()
            name_layout = QVBoxLayout(name)
            name_layout.setContentsMargins(0, 0, 0, 0)
            name_layout.setSpacing(0)
            caption = QLabel(item.label)
            caption.setWordWrap(True)
            where = QLabel(item.where)
            where.setObjectName("presetHint")
            where.setWordWrap(True)
            name_layout.addWidget(caption)
            name_layout.addWidget(where)
            name.setMinimumWidth(120)
            grid.addWidget(name, row, 0)
            grid.addWidget(field, row, 1, 1, 1 if default_button is not None else 2)
            if default_button is not None:
                grid.addWidget(default_button, row, 2)
            row += 1

        def default_button(item, apply):
            button = _button("기본값", apply, f"prefs.shortcutDefault.{item.id}")
            button.setAccessibleName(f"{item.label} 기본값으로")
            return button

        title("바꿀 수 있는 단축키")
        hide, quick = shortcuts.BY_ID[shortcuts.HIDE_PANEL], shortcuts.BY_ID[shortcuts.QUICK_INPUT]
        for item, (holder, *notes), edit, commit in ((hide, hide_rows, self._shortcut, self._commit_hotkey),
                                                     (quick, quick_rows, self._quick_shortcut, self._commit_quick_hotkey)):
            def restore(_checked=False, edit=edit, commit=commit, item=item):  # clicked passes its checked flag first
                edit.setKeySequence(QKeySequence(item.default))
                commit()

            button = default_button(item, restore)
            self._bind(f"shortcutDefault.{item.id}", lambda item=item: shortcuts.key_of(store, item.id),
                       lambda key, item=item, button=button: button.setEnabled(key != shortcuts.normalize(item.default)))
            add(item, holder, button)
            for note in notes:  # the error and the warnings of the global keys sit under the row, across the card
                span(note)
        for item in shortcuts.CONFIGURABLE:
            if item.storage:
                continue
            edit = QKeySequenceEdit()
            edit.setObjectName(f"prefs.shortcut.{item.id}")
            edit.setMaximumSequenceLength(1)
            edit.setMinimumWidth(100)
            edit.setAccessibleName(f"{item.label} 단축키")
            self._shortcut_edits[item.id] = edit
            field = f"shortcut.{item.id}"
            button = default_button(item, lambda _checked=False, item=item: self._set_shortcut(item.id, item.default))
            self._bind(field, lambda item=item: shortcuts.key_of(store, item.id),
                       lambda key, edit=edit, item=item, button=button: (
                           edit.setKeySequence(QKeySequence(key)), button.setEnabled(key != shortcuts.normalize(item.default))))
            edit.editingFinished.connect(lambda item=item: self._commit_shortcut(item.id))
            add(item, _line(edit), button)
            span(self._error_line(field, edit))
        span(_line(_button("모든 단축키 기본값으로", self.reset_shortcuts, "prefs.shortcutsReset")))
        title("고정 단축키 (바꿀 수 없음)")
        for item in shortcuts.ENTRIES:
            if item.configurable:
                continue
            key = QLabel(item.default)
            key.setObjectName(f"prefs.shortcutFixed.{item.id}")
            key.setWordWrap(True)
            key.setAccessibleName(f"{item.label}: {item.default}")
            key.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            add(item, key, None)
        layout.addWidget(group)

    def _commit_shortcut(self, identifier: str) -> None:
        if self._syncing:
            return
        edit = self._shortcut_edits[identifier]
        self._set_shortcut(identifier, edit.keySequence().toString(QKeySequence.SequenceFormat.PortableText))

    def _set_shortcut(self, identifier: str, key: str) -> None:
        """Save one window or screen shortcut (the default key is stored as nothing); a refused key stays shown with the reason."""
        item, field = shortcuts.BY_ID[identifier], f"shortcut.{identifier}"
        key = shortcuts.normalize(key)
        if key == shortcuts.key_of(self.store, identifier):
            self._clear_error(field)
            self._bindings[field](True)
            return
        reason = shortcuts.problem(identifier, key, shortcuts.all_keys(self.store))
        if reason:
            self._shortcut_edits[identifier].setKeySequence(QKeySequence(key))
            self._fail(field, reason)
            return
        self._commit(field, f"단축키 · {item.label}",
                     {shortcuts.SETTING_PREFIX + identifier: None if key == shortcuts.normalize(item.default) else key})

    def _global_conflict(self, identifier: str, text: str) -> str | None:
        other = shortcuts.conflict(identifier, text, shortcuts.all_keys(self.store))
        if other is None:
            return None
        return f"{shortcuts.display(text)}은(는) ‘{other.label}’({other.where})에서 이미 씁니다. 다른 키를 입력하세요."

    def reset_shortcuts(self) -> bool:
        """Every shortcut back to its default as one undoable change (the two global keys included)."""
        values: dict[str, Any] = {}
        for item in shortcuts.CONFIGURABLE:
            if shortcuts.key_of(self.store, item.id) == shortcuts.normalize(item.default):
                continue
            if item.storage:
                values[item.storage] = str(DEFAULT_HOTKEY if item.id == shortcuts.HIDE_PANEL else DEFAULT_QUICK_HOTKEY)
            else:
                values[shortcuts.SETTING_PREFIX + item.id] = None
        if not values:
            self.log.tell("general", "단축키는 이미 기본값입니다.")
            return False
        if not self._commit("shortcuts", "단축키 모두 기본값으로", values, log_key="shortcuts.reset"):
            return False
        for item in shortcuts.CONFIGURABLE:
            self._clear_error("hotkey" if item.id == shortcuts.HIDE_PANEL else "quickHotkey" if item.storage
                              else f"shortcut.{item.id}")
        return True

    def _hide_hotkey_warning(self) -> str:
        live = self._overlay() if self._overlay else None
        wanted = getattr(live, "hide_hotkey_failed", "")
        if not wanted:
            return ""
        active = getattr(live, "hide_hotkey_active", wanted)
        if active == wanted:
            return f"다른 프로그램이 사용 중이라 {wanted}를 전역 키로 등록하지 못했습니다. 업무 비서 창 안에서만 동작합니다. 다른 키로 바꿔 보세요."
        return f"다른 프로그램이 사용 중이라 {wanted} 대신 {active}로 등록했습니다. 다른 키로 바꿔 보세요."

    def _hotkey_rule_warning(self) -> str:
        settings = OverlaySettings.read(self.store)
        found = [f"{name}: {problem}" for name, key in (("패널 숨김 단축키", settings.hotkey), ("빠른 입력 단축키", settings.quick_hotkey))
                 if (problem := hotkey_rule_problem(key))]
        return "저장된 단축키가 현재 규칙에 맞지 않습니다. 계속 쓸 수는 있지만 바꾸기를 권합니다.\n" + "\n".join(found) if found else ""

    def _quick_hotkey_failed(self) -> bool:
        live = self._overlay() if self._overlay else None
        return bool(getattr(live, "quick_hotkey_failed", False))

    def _commit_hotkey(self) -> None:
        if self._syncing:
            return
        try:
            hotkey = parse_hotkey(self._shortcut.keySequence().toString(QKeySequence.SequenceFormat.PortableText),
                                  OverlaySettings.read(self.store).quick_hotkey, "빠른 입력 단축키")
        except ValueError as exc:
            self._fail("hotkey", str(exc))
            return
        if hotkey == OverlaySettings.read(self.store).hotkey:
            self._clear_error("hotkey")
            return
        if reason := self._global_conflict(shortcuts.HIDE_PANEL, hotkey_text(hotkey)):
            self._fail("hotkey", reason)
            return
        self._commit("hotkey", "패널 숨김 단축키", {_OVERLAY_FIELDS["hotkey"]: str(hotkey)})

    def _commit_quick_hotkey(self) -> None:
        if self._syncing:
            return
        try:
            hotkey = parse_hotkey(self._quick_shortcut.keySequence().toString(QKeySequence.SequenceFormat.PortableText),
                                  OverlaySettings.read(self.store).hotkey, "패널 숨김 단축키")
        except ValueError as exc:
            self._fail("quickHotkey", str(exc))
            return
        if hotkey == OverlaySettings.read(self.store).quick_hotkey:
            self._clear_error("quickHotkey")
            return
        if reason := self._global_conflict(shortcuts.QUICK_INPUT, hotkey_text(hotkey)):
            self._fail("quickHotkey", reason)
            return
        self._commit("quickHotkey", "빠른 입력 단축키", {_OVERLAY_FIELDS["quick_hotkey"]: str(hotkey)})

    def refresh_saved_settings(self):
        for load in self._loaders:
            load()

    def showEvent(self, event):
        self.refresh_saved_settings()
        super().showEvent(event)

    def _appearance_settings(self, layout: QVBoxLayout) -> None:
        """화면 모양: color theme cards, light/dark/system mode and (Chorong only) the sparkle switch. Changes apply at once."""
        group = QGroupBox("화면 모양")
        group.setObjectName("settings.appearance")
        form = QVBoxLayout(group)
        form.setContentsMargins(9, 7, 9, 5)
        form.setSpacing(5)
        caption = QLabel("색 테마")
        caption.setObjectName("presetTitle")
        form.addWidget(caption)
        cards_row = QWidget()
        cards_row.setObjectName("settings.theme.cards")
        cards_row.setAccessibleName("색 테마")
        cards_layout = QHBoxLayout(cards_row)
        cards_layout.setContentsMargins(0, 0, 0, 0)
        cards_layout.setSpacing(6)
        cards, chosen_card = {}, QButtonGroup(cards_row)  # exclusive: clicking the chosen card cannot uncheck it
        for key in theme.available():
            card = cards[key] = _ThemeCard(key)
            chosen_card.addButton(card)
            card.clicked.connect(lambda _checked=False, key=key: self._commit("uiTheme", "색 테마", {theme.SETTING_THEME: key}))
            cards_layout.addWidget(card)
        form.addWidget(cards_row)
        form.addWidget(self._error_line("uiTheme"))
        mode_caption = QLabel("화면 모드")
        mode_caption.setObjectName("presetTitle")
        form.addWidget(mode_caption)
        mode_row = QWidget()
        mode_row.setObjectName("settings.theme.mode")
        mode_row.setAccessibleName("화면 모드")
        mode_layout = QHBoxLayout(mode_row)
        mode_layout.setContentsMargins(0, 0, 0, 0)
        mode_layout.setSpacing(0)
        modes = QButtonGroup(mode_row)
        modes.setExclusive(True)
        buttons = {}
        for index, mode in enumerate(theme.MODES):
            item = buttons[mode] = QPushButton(theme.MODE_LABELS[mode])
            item.setObjectName(f"settings.theme.mode.{mode}")
            item.setAccessibleName(f"화면 모드 · {theme.MODE_LABELS[mode]}")
            item.setCheckable(True)
            item.setProperty("themeMode", True)
            item.setProperty("seg", "first" if index == 0 else "last" if index == len(theme.MODES) - 1 else "middle")
            item.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            modes.addButton(item)
            item.clicked.connect(lambda _checked=False, mode=mode: self._commit("uiMode", "화면 모드", {theme.SETTING_MODE: mode}))
            mode_layout.addWidget(item, 1)
        form.addWidget(mode_row)
        form.addWidget(self._error_line("uiMode"))
        sparkle = QCheckBox("반짝임 효과")
        sparkle.setObjectName("settings.theme.sparkle")
        sparkle.setAccessibleName("반짝임 효과")
        sparkle.setToolTip("초롱 테마에서 위쪽 띠에 작은 별이 반짝입니다.")
        sparkle.clicked.connect(lambda checked: self._commit("uiSparkle", "반짝임 효과", {theme.SETTING_SPARKLE: "1" if checked else "0"}))
        form.addWidget(sparkle)
        form.addWidget(self._error_line("uiSparkle"))
        has_sparkle = "chorong" in theme.available()
        sparkle.setVisible(has_sparkle)

        def load(force=False):
            chosen = self._look_value(theme.SETTING_THEME)
            for key, card in cards.items():
                card.setChecked(key == chosen)
            chosen_mode = self._look_value(theme.SETTING_MODE)
            for mode, item in buttons.items():
                item.setChecked(mode == chosen_mode)
            sparkle.setChecked(self._look_value(theme.SETTING_SPARKLE) == "1")
            sparkle.setEnabled(has_sparkle and chosen == "chorong")

        load()
        self._loaders.append(load)
        for field in ("uiTheme", "uiMode", "uiSparkle"):
            self._bindings[field] = load
        layout.addWidget(group)

    def _general_settings(self, layout: QVBoxLayout) -> None:
        self._appearance_settings(layout)
        group = QGroupBox("기본 설정")
        group.setObjectName("preferencesOverview")
        form = QVBoxLayout(group)
        form.setContentsMargins(9, 7, 9, 5)
        form.setSpacing(5)

        def option(key, label, labels, read, write, effects=(), gate=None):
            """``gate``: the option is shown and enabled only while it returns True (re-checked on every load)."""
            caption = QLabel(label)
            caption.setObjectName("presetTitle")
            form.addWidget(caption)
            row = QWidget()
            row.setObjectName(key)
            row.setAccessibleName(label)
            choices = QHBoxLayout(row)
            choices.setContentsMargins(0, 0, 0, 0)
            choices.setSpacing(3)
            buttons = QButtonGroup(row)
            for index, item in enumerate(labels):
                field = QRadioButton(item)
                field.setObjectName("preferenceOption")
                field.setProperty("preset", label)
                field.setProperty("presetKey", key)
                field.setProperty("choiceIndex", index)
                field.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
                field.setAccessibleName(f"{label} · {item}")
                if effects:
                    field.setToolTip(effects[index])
                    field.setAccessibleDescription(effects[index])
                buttons.addButton(field, index)
                choices.addWidget(field, 1)
            form.addWidget(row)
            hint = None
            if effects:
                hint = QLabel()
                hint.setObjectName("presetHint")
                hint.setWordWrap(True)
                form.addWidget(hint)
            error_line = self._error_line(key)
            form.addWidget(error_line)

            def load(force=False):
                index = read()
                buttons.button(index).setChecked(True)
                if hint is not None:
                    hint.setText(effects[index])
                if gate is not None:
                    on = bool(gate())
                    for part in (caption, row, hint):
                        if part is not None:
                            part.setVisible(on)
                    for field in buttons.buttons():
                        field.setEnabled(on)
                    if not on:
                        error_line.hide()

            def set_index(index):
                if index != read():
                    write(index)
                load()

            load()
            self._loaders.append(load)
            self._bindings[key] = load
            buttons.idClicked.connect(set_index)

        def saved_index(key: str, count: int, default: int) -> int:
            value = self.store.get_setting(key)
            return int(value) if value in {str(index) for index in range(count)} else default

        def overlay_option(field, label, key, labels, effects=()):
            option(key, label, labels, lambda: getattr(OverlaySettings.read(self.store), field),
                   lambda index: self._commit(key, label, {_OVERLAY_FIELDS[field]: str(index)}), effects)

        option("notificationMode", "알림 강도", MODE_LABELS,
               lambda: saved_index("notification_mode", len(MODE_LABELS), 1),
               lambda index: self._commit("notificationMode", "알림 강도", {"notification_mode": str(index)}),
               _ALERT_EFFECTS)
        overlay_option("placement", "패널 표시 방식", "panelPlacement", PLACEMENTS, PLACEMENT_EFFECTS)
        option("panelEdgeRest", "평소 상태", EDGE_REST_LABELS,
               lambda: EDGE_RESTS.index(OverlaySettings.read(self.store).edge_rest),
               lambda index: self._commit("panelEdgeRest", "평소 상태", {_OVERLAY_FIELDS["edge_rest"]: EDGE_RESTS[index]}),
               EDGE_REST_EFFECTS, gate=lambda: OverlaySettings.read(self.store).placement == 1)
        overlay_option("content", "패널에 표시할 업무", "panelContent", FILTERS, FILTER_EFFECTS)
        academic = QCheckBox("학사 일정 탭 표시")
        academic.setObjectName("prefs.showAcademic")
        academic.setAccessibleName("학사 일정 탭 표시")
        academic_hint = _hint("끄면 위쪽 탭에서 학사 일정을 숨깁니다. 달력의 학사 일정은 그대로 보입니다.")
        academic.setAccessibleDescription(academic_hint.text())
        form.addWidget(academic)
        form.addWidget(academic_hint)
        form.addWidget(self._error_line("academicTab", academic))
        self._bind("academicTab", lambda: self.store.get_setting("show_academic") != "0", academic.setChecked)

        def commit_academic(checked):
            if not self._syncing:  # "1" is the default: showing the tab stores nothing
                self._commit("academicTab", "학사 일정 탭 표시", {"show_academic": None if checked else "0"})

        academic.toggled.connect(commit_academic)
        layout.addWidget(group)

    def screen_list(self) -> tuple[ScreenInfo, ...]:
        """The monitors the settings picture and the chooser show (the live panel's list, else Qt's)."""
        if self._screens_source is not None:
            return tuple(self._screens_source())
        live = self._overlay() if self._overlay else None
        if live is not None and hasattr(live, "screens"):
            return tuple(live.screens())
        from .qt_overlay import qt_screen_infos
        return tuple(qt_screen_infos())

    def _panel_spot(self, infos: tuple[ScreenInfo, ...], settings: OverlaySettings):
        """(index of the panel's screen, the panel's rectangle in desktop coordinates) for the picture."""
        if not infos:
            return None, None
        live = self._overlay() if self._overlay else None
        screen = live.target_screen() if live is not None and hasattr(live, "target_screen") else None
        if screen is None:
            screen = resolve_screen(infos, settings.screen_rule, settings.monitor)
        width, header, body = panel_size(screen.available, settings, screen.name)
        x, y = place_panel(screen.available, (width, header + body), settings.anchor, settings.offset)
        index = next((i for i, info in enumerate(infos) if info.name == screen.name and info.geometry == screen.geometry), None)
        return index, (x, y, width, header + body)

    def _panel_settings(self) -> QWidget:
        group = QWidget()
        form = QFormLayout(group)
        form.setContentsMargins(0, 4, 0, 0)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        store = self.store
        limit = QSpinBox()
        limit.setObjectName("prefs.preparationLimit")
        limit.setRange(1, 99)
        limit.setAccessibleName(_LIMIT_TITLE)
        transparency = QSpinBox()
        transparency.setObjectName("prefs.transparency")
        transparency.setRange(10, 100)  # the panel stays at least 10 % visible under the pointer
        transparency.setSuffix(" %")
        transparency.setAccessibleName(_VISIBLE_TITLE)
        self._bind("preparationLimit", lambda: OverlaySettings.read(store).preparation_limit, limit.setValue)
        self._bind("transparency", lambda: 100 - OverlaySettings.read(store).hover_transparency, transparency.setValue)

        # -- which screen -----------------------------------------------------------------------------------
        rule_row = QWidget()
        rule_row.setAccessibleName("표시할 화면")
        rule_layout = QHBoxLayout(rule_row)
        rule_layout.setContentsMargins(0, 0, 0, 0)
        rule_group = QButtonGroup(rule_row)
        rule_buttons = {}
        for rule in SCREEN_RULES:
            radio = QRadioButton(SCREEN_RULE_LABELS[rule])
            radio.setObjectName(f"prefs.screenRule.{rule}")
            radio.setAccessibleName(f"표시할 화면 · {SCREEN_RULE_LABELS[rule]}")
            rule_group.addButton(radio)
            rule_layout.addWidget(radio)
            rule_buttons[rule] = radio
        rule_layout.addStretch()
        monitor = QComboBox()
        monitor.setObjectName("prefs.screenMonitor")
        monitor.setAccessibleName("고정할 모니터")
        monitor.setAccessibleDescription("‘특정 모니터 고정’을 고르면 쓸 수 있습니다.")
        monitor.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        returning = QCheckBox("원래 모니터가 다시 연결되면 돌아가기")
        returning.setObjectName("prefs.returnOriginal")
        returning.setAccessibleName("원래 모니터가 다시 연결되면 돌아가기")
        picture = MonitorMap()
        picture_hint = _hint("화면을 누르면 패널이 그 화면으로, 화면 모서리의 작은 네모를 누르면 그 모서리로 옮겨 갑니다. "
                             "키보드: Tab으로 들어와 ←→ 화면, ↑↓ 화면·모서리, Enter 적용. "
                             "작은 파란 네모가 지금 패널입니다.")
        height = QComboBox()
        height.setObjectName("prefs.heightStep")
        height.setAccessibleName("패널 높이")
        for step in HEIGHT_STEPS:
            height.addItem(HEIGHT_LABELS[step], step)
        width = QComboBox()
        width.setObjectName("prefs.widthStep")
        width.setAccessibleName("패널 너비")
        for step in WIDTH_STEPS:
            width.addItem(WIDTH_LABELS[step], step)

        def show_rule(value):
            rule_buttons[value].setChecked(True)
            monitor.setEnabled(value == "fixed")

        def show_monitor(_value):
            infos = self.screen_list()
            settings = OverlaySettings.read(store)
            monitor.clear()
            for info in infos:
                monitor.addItem(screen_label(infos, info), MonitorRef.of(info).encode())
            chosen = find_monitor(infos, settings.monitor)
            if chosen is None:
                live = self._overlay() if self._overlay else None
                chosen = live.target_screen() if live is not None and hasattr(live, "target_screen") else None
            index = infos.index(chosen) if chosen in infos else 0
            if infos:
                monitor.setCurrentIndex(index)

        def show_picture(_value):
            infos = self.screen_list()
            settings = OverlaySettings.read(store)
            index, rect = self._panel_spot(infos, settings)
            picture.set_layout(infos, index, rect, settings.anchor)

        self._bind("screenRule", lambda: OverlaySettings.read(store).screen_rule, show_rule)
        self._bind("screenMonitor", lambda: (OverlaySettings.read(store).monitor, self.screen_list()), show_monitor)
        self._bind("returnOriginal", lambda: OverlaySettings.read(store).return_original, returning.setChecked)
        self._bind("monitorMap", lambda: (OverlaySettings.read(store).position_key, self.screen_list(),
                                          self._overlay().target_screen() if self._overlay and self._overlay() is not None
                                          and hasattr(self._overlay(), "target_screen") else None), show_picture)
        def panel_screen_name():
            live = self._overlay() if self._overlay else None
            screen = live.target_screen() if live is not None and hasattr(live, "target_screen") else None
            if screen is None:
                infos = self.screen_list()
                settings = OverlaySettings.read(store)
                screen = resolve_screen(infos, settings.screen_rule, settings.monitor) if infos else None
            return screen.name if screen is not None else None

        def shown_step(field):
            """The step, or "custom" while a size dragged on the panel's monitor replaces the steps."""
            settings = OverlaySettings.read(store)
            return "custom" if settings.custom_size(panel_screen_name()) is not None else getattr(settings, field)

        def show_step(combo, value):
            custom = combo.findData("custom")
            if value == "custom" and custom < 0:
                combo.addItem("직접 지정", "custom")  # only while it is true; picking it by hand does nothing
            elif value != "custom" and custom >= 0:
                combo.removeItem(custom)
            combo.setCurrentIndex(combo.findData(value))

        self._bind("heightStep", lambda: shown_step("height_step"), lambda value: show_step(height, value))
        self._bind("widthStep", lambda: shown_step("width_step"), lambda value: show_step(width, value))

        def toggle():
            live = self._overlay() if self._overlay else None
            if live is not None:
                live._toggle_visible()

        def commit_limit():
            if not self._syncing and limit.value() != OverlaySettings.read(store).preparation_limit:
                self._commit("preparationLimit", _LIMIT_TITLE,
                             {_OVERLAY_FIELDS["preparation_limit"]: str(limit.value())})

        def commit_rule(rule):
            if self._syncing or rule == OverlaySettings.read(store).screen_rule:
                return
            values = {"overlay_screen_rule": None if rule == "last" else rule}
            if rule == "fixed" and OverlaySettings.read(store).monitor is None and monitor.currentData():
                values["overlay_monitor"] = monitor.currentData()  # pin the screen the panel is on
            self._commit("screenRule", "표시할 화면", values)

        def commit_monitor(_index):
            data = monitor.currentData()
            if not self._syncing and data and monitor.isEnabled():
                self._commit("screenMonitor", "고정할 모니터", {"overlay_monitor": data})

        def commit_return(checked):
            if not self._syncing and checked != OverlaySettings.read(store).return_original:
                self._commit("returnOriginal", "원래 모니터로 돌아가기", {"overlay_return_original": None if checked else "0"})

        def commit_size(field, label, key, combo, default):
            def commit(_index):
                value = combo.currentData()
                if self._syncing or value == "custom" or value is None:
                    return
                settings = OverlaySettings.read(store)
                name = panel_screen_name()
                custom = settings.custom_size(name) is not None
                if value != getattr(settings, field) or custom:
                    values = {_SIZE_STORAGE[key]: None if value == default else value}
                    if custom:  # picking a step gives the step's size back on this monitor
                        values.update(custom_size_values(settings, name, None))
                    self._commit(key, label, values)
                    if custom:
                        self._bindings["heightStep"](True)
                        self._bindings["widthStep"](True)
            return commit

        def commit_picture(index, corner):
            infos = picture.screens
            if not 0 <= index < len(infos):
                return
            values = screen_values(OverlaySettings.read(store), infos[index])
            if corner:
                values.update(anchor_values(corner))
                values["overlay_offset"] = None  # a corner means the standard 16 px gaps
            if not self.commit_placement("패널 위치", values):
                self._bindings["monitorMap"](True)

        def commit_transparency():
            stored = 100 - transparency.value()
            if not self._syncing and stored != OverlaySettings.read(store).hover_transparency:
                self._commit("transparency", _VISIBLE_TITLE, {_OVERLAY_FIELDS["hover_transparency"]: str(stored)})

        limit.editingFinished.connect(commit_limit)
        for rule, radio in rule_buttons.items():
            radio.toggled.connect(lambda checked, chosen=rule: commit_rule(chosen) if checked else None)
        monitor.currentIndexChanged.connect(commit_monitor)
        returning.toggled.connect(commit_return)
        picture.chosen.connect(commit_picture)
        height.currentIndexChanged.connect(commit_size("height_step", "패널 높이", "heightStep", height, "auto"))
        width.currentIndexChanged.connect(commit_size("width_step", "패널 너비", "widthStep", width, "default"))
        transparency.editingFinished.connect(commit_transparency)

        def restore_default_hotkey():
            self._shortcut.setKeySequence(QKeySequence(hotkey_text(DEFAULT_HOTKEY)))
            self._commit_hotkey()
            self._quick_shortcut.setKeySequence(QKeySequence(hotkey_text(DEFAULT_QUICK_HOTKEY)))
            self._commit_quick_hotkey()

        form.addRow("표시할 화면", self._with_error("screenRule", rule_row, rule_buttons["last"]))
        form.addRow("고정할 모니터", self._with_error("screenMonitor", monitor, monitor))
        form.addRow(self._with_error("returnOriginal", returning, returning))
        form.addRow("모니터 배치", picture)
        form.addRow(picture_hint)
        form.addRow("패널 높이", self._with_error("heightStep", height, height))
        form.addRow("패널 너비", self._with_error("widthStep", width, width))
        limit_reason = QLabel()
        limit_reason.setObjectName("prefs.limitReason")
        theme.styled(limit_reason, "color:@ink_muted@;font-size:9pt;")
        limit_reason.setWordWrap(True)
        limit_reason.hide()

        def show_limit_use(content):
            useful = content in (2, 3)
            limit.setEnabled(useful)
            limit_reason.setText("" if useful else f"‘{FILTERS[content]}’에서는 건수와 상관없이 정해진 업무를 모두 보여 "
                                                    "이 설정이 쓰이지 않습니다.")
            set_shown(limit_reason, not useful)

        self._bind("limitUse", lambda: OverlaySettings.read(store).content, show_limit_use)
        form.addRow(_LIMIT_TITLE, self._with_error("preparationLimit", limit, limit))
        form.addRow("", limit_reason)
        form.addRow(_VISIBLE_TITLE, self._with_error("transparency", transparency, transparency))
        form.addRow("기본 단축키 복원", _line(_button("기본 단축키", restore_default_hotkey, "prefs.hotkeyDefault")))
        if self._overlay is not None:
            form.addRow(_line(_button("패널 표시 / 숨김", toggle, "prefs.panelToggle")))
        return group

    def _add_override(self, form: QFormLayout, label: str, prefix: str, field: str,
                      records: Callable[[], list[tuple[str, str]]], *, logged: bool) -> None:
        target, mode = QComboBox(), QComboBox()
        which = prefix.rstrip(":")
        target.setObjectName(f"prefs.overrideTarget.{which}")
        mode.setObjectName(f"prefs.overrideMode.{which}")
        target.setAccessibleName(f"{label} 알림 대상")
        mode.setAccessibleName(f"{label} 알림 강도")
        target.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        target.setMinimumContentsLength(12)
        mode.addItems(("상속",) + MODE_LABELS)

        def key() -> str:
            return prefix + str(target.currentData())

        def show_mode(value):
            mode.setCurrentIndex(int(value) + 1 if value in {"0", "1", "2", "3"} else 0)

        load = self._bind(field, lambda: (key(), self.store.get_setting(key())), lambda value: show_mode(value[1]))
        current_records = None

        def load_records(force=False):
            nonlocal current_records
            updated = records()
            if current_records == updated:
                return
            selected = target.currentData()
            current_records = updated
            self._syncing += 1
            try:
                target.clear()
                for title, identifier in updated:
                    target.addItem(title, identifier)
                    target.setItemData(target.count() - 1, title, Qt.ItemDataRole.ToolTipRole)
                if updated:
                    target.setCurrentIndex(max(0, target.findData(selected)))
                else:
                    target.addItem("열린 업무 없음")
            finally:
                self._syncing -= 1
            for control in (target, mode):
                control.setEnabled(bool(updated))
            if updated:
                load(True)

        def commit_mode(index):
            if self._syncing or not target.isEnabled():
                return
            value = str(index - 1) if index else None
            if not logged:
                self._commit_task_override(field, key(), value)
                return
            self._commit(field, f"{label} 알림 예외", {key(): value})

        target.currentIndexChanged.connect(lambda *_: None if self._syncing else load(True))
        mode.currentIndexChanged.connect(commit_mode)
        load_records()
        self._loaders.insert(self._loaders.index(load), load_records)
        form.addRow(label, self._with_error(field, _line(target, mode), mode))

    def _commit_task_override(self, field: str, key: str, value: str | None) -> None:
        """A task's notification setting writes its own task change record, so it stays out of the settings log."""
        if self.store.get_setting(key) == value:
            self._clear_error(field)
            return
        try:
            self.store.set_setting(key, value)
        except (OSError, ValueError, DatabaseError) as error:
            self._bindings[field](True)
            self._fail(field, f"적용하지 못했습니다. {error}")
            return
        self._clear_error(field)
        self.refresh_saved_settings()
        self.changed()

    @staticmethod
    def _is_default_database(store: Any) -> bool:
        from .app_paths import default_database_path

        target = default_database_path()
        return Path(store.path).resolve() == target.resolve()

    def _report(self, text: str) -> None:
        self._notice.setText(text)
        self._notice.setVisible(bool(text))
