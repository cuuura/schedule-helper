"""ScheduleHelper's Python/PySide6 Windows desktop entry point."""
from __future__ import annotations

import argparse
import os
import sys
import time
from contextlib import ExitStack, contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from sqlite3 import DatabaseError

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QKeySequence, QPalette, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox,
    QGroupBox, QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QSystemTrayIcon, QToolButton,
    QVBoxLayout, QWidget,
)

from .working_database import reset_selection, selection_broken, validate_existing_workspace, working_database
from .desktop_store import DesktopStore
from .display_text import day_label, schedule_date, schedule_with_relative, week_of_month_label
from .desktop_timing import decorate_tasks, holiday_labels, read_workday_calendar
from .agent_notice import ResultNotice
from . import qt_splash, theme
from .qt_common import SparkleLayer, select_theme, button, chevron_icon, fit_window_to_screen, funnel_icon, heading, magnifier_icon
from .qt_input import QuickInput
from . import shortcuts
from .qt_navigation import NAVIGATION_STYLE, NavigationBar
from .qt_settings_nav import SETTINGS_NAV_STYLE, SettingsArea, SettingsCategoryBar, SettingsFooter
from .settings_changes import SettingsChangeLog

KST = timezone(timedelta(hours=9))
BACKUP_REFRESH = timedelta(hours=6)  # the day's automatic backup is replaced with the current state after this long
from .planning import EXTRA_BACKUP_PREFIX  # noqa: E402
STATES = ("할 일", "하는 중", "기다리는 중", "끝남")
_RESET_CLEANUP_HELP = ("업무 데이터는 초기화했습니다. 사용 중이거나 접근할 수 없는 원본 사본의 파일 정리가 남아 있습니다. "
                       "파일을 사용하는 프로그램을 닫고 설정 → 문제 해결에서 ‘원본 사본 정리 다시 시도’를 선택하세요.")
STYLE = """
* { font-family:'Malgun Gothic','Noto Sans CJK KR',sans-serif; font-size:10pt; color:@ink@; }
QMainWindow,QDialog,QWidget#page {background:@bg@;}
QFrame#rail {background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 @rail@,stop:1 @rail_end@);}
QLabel#brand {color:@rail_ink@;font-size:15pt;font-weight:700;}
QLabel#dateStamp {color:@rail_sub@;font-size:9pt;}
QPushButton {min-height:18px;padding:5px 14px;background:@surface@;color:@ink_soft@;font-weight:600;border:1px solid @line@;border-radius:7px;}
QPushButton:hover {background:@surface_hover@;border-color:@line_strong@;}
QPushButton:pressed {background:@surface_pressed@;}
QPushButton:focus {background:@surface@;border:1px solid @focus@;}
QPushButton:disabled {color:@ink_disabled@;background:@disabled_bg@;border-color:@line@;}
QPushButton[primary="true"] {background:@primary@;color:@primary_ink@;border:1px solid @primary@;font-weight:700;}
QPushButton[primary="true"]:hover {background:@primary_hover@;border-color:@primary_hover@;}
QPushButton[primary="true"]:pressed {background:@primary_pressed@;border-color:@primary_pressed@;}
QPushButton[primary="true"]:focus {background:@primary@;border:2px solid @primary_pressed@;}
QPushButton[primary="true"]:disabled {background:@disabled_bg@;color:@ink_disabled@;border-color:@line@;}
QPushButton[ghost="true"] {background:transparent;border:1px solid transparent;color:@ink_soft@;}
QPushButton[ghost="true"]:hover {background:@surface_hover@;border-color:transparent;}
QPushButton[ghost="true"]:pressed {background:@surface_pressed@;}
QPushButton[ghost="true"]:focus {background:transparent;border:1px solid @focus@;}
QPushButton[notice="true"] {background:@warning_bg@;border:1px solid @warning_border@;color:@warning_ink@;border-radius:15px;}
QPushButton[notice="true"]:hover {background:@warning_bg~warning_border~25@;border-color:@warning_border~warning_line~30@;}
QPushButton[notice="true"]:pressed {background:@warning_bg~warning_border~50@;}
QPushButton[notice="true"]:focus {background:@warning_bg@;border:1px solid @focus@;}
QLabel#heading {font-size:20pt;font-weight:700;color:@ink_strong@;}
QLabel#subhead {font-size:12pt;font-weight:700;color:@ink_soft@;}
QLabel#muted {color:@ink_muted@;font-size:9pt;}
QLabel[emptyState="true"] {color:@ink_muted@;font-size:10pt;background:transparent;border:0;}
QFrame#surface,QListWidget,QTextBrowser,QTextEdit,QPlainTextEdit,QLineEdit,QComboBox,QAbstractSpinBox {background:@surface@;color:@ink@;border:1px solid @line@;border-radius:6px;}
QListWidget {padding:4px;}
QListWidget::item {padding:8px;border-bottom:1px solid @line_soft@;}
QListWidget::item:selected {background:@selection_bg@;color:@selection_ink@;}
QLineEdit,QComboBox,QAbstractSpinBox {min-height:28px;padding:0 10px;border:1px solid @line@;border-radius:7px;selection-background-color:@accent@;selection-color:@primary_ink@;}
QTextEdit,QPlainTextEdit {border-color:@line@;border-radius:7px;}
QLineEdit:hover,QComboBox:hover,QAbstractSpinBox:hover,QTextEdit:hover,QPlainTextEdit:hover {border-color:@line_strong@;}
QLineEdit:focus,QComboBox:focus,QAbstractSpinBox:focus,QTextEdit:focus,QPlainTextEdit:focus {border:1px solid @focus@;}
QLineEdit:disabled,QComboBox:disabled,QAbstractSpinBox:disabled,QTextEdit:disabled,QPlainTextEdit:disabled {background:@disabled_bg@;color:@ink_disabled@;border-color:@line@;}
QCheckBox:disabled,QRadioButton:disabled {color:@ink_disabled@;}
QComboBox {padding-right:26px;}
QComboBox::drop-down {subcontrol-origin:padding;subcontrol-position:center right;width:24px;border:0;}
QComboBox::down-arrow,QDateEdit::down-arrow,QAbstractSpinBox::down-arrow {image:url(@ARROW_DOWN@);width:10px;height:6px;}
QComboBox::down-arrow:disabled,QDateEdit::down-arrow:disabled,QAbstractSpinBox::down-arrow:disabled,QAbstractSpinBox::down-arrow:off {image:url(@ARROW_DOWN_OFF@);}
QAbstractSpinBox::up-arrow {image:url(@ARROW_UP@);width:10px;height:6px;}
QAbstractSpinBox::up-arrow:disabled,QAbstractSpinBox::up-arrow:off {image:url(@ARROW_UP_OFF@);}
QAbstractSpinBox {padding-right:24px;}
QAbstractSpinBox::up-button,QAbstractSpinBox::down-button {subcontrol-origin:border;width:22px;border:0;background:transparent;}
QAbstractSpinBox::up-button {subcontrol-position:top right;border-top-right-radius:6px;}
QAbstractSpinBox::down-button {subcontrol-position:bottom right;border-bottom-right-radius:6px;}
QAbstractSpinBox::up-button:hover,QAbstractSpinBox::down-button:hover {background:@surface_hover@;}
QDateEdit::drop-down {subcontrol-origin:padding;subcontrol-position:center right;width:24px;border:0;}
QComboBox QAbstractItemView,QMenu {background:@surface@;color:@ink@;selection-background-color:@accent@;selection-color:@primary_ink@;border:1px solid @line_strong@;}
QMenu::item:selected {background:@accent@;color:@primary_ink@;}
QMenu::item:disabled {color:@ink_disabled@;}
QToolTip {background:@tooltip_bg@;color:@ink@;border:1px solid @line_strong@;}
QLabel#material {background:@info_bg@;color:@info_ink@;padding:10px 12px;border-radius:5px;}
QFrame#segmented {background:@surface@;border:1px solid @line@;border-radius:7px;}
QFrame#segmented QPushButton {border:0;border-radius:0;background:transparent;padding:0 12px;min-height:28px;}
QFrame#segmented QPushButton:hover {background:@surface_hover@;}
QFrame#segmented QPushButton:pressed {background:@surface_pressed@;}
QFrame#segmented QPushButton:focus {background:@surface_hover@;border:0;}
QFrame#segmented QPushButton[seg="first"] {border-top-left-radius:6px;border-bottom-left-radius:6px;}
QFrame#segmented QPushButton[seg="last"] {border-top-right-radius:6px;border-bottom-right-radius:6px;}
QFrame#segmented QFrame#segDivider {background:@line_soft@;border:0;}
QTabWidget::pane,QGroupBox {border:1px solid @line@;border-radius:6px;background:@surface@;}
QGroupBox {margin-top:15px;padding:15px 10px 8px;}
QGroupBox::title {subcontrol-origin:margin;left:10px;padding:0 6px;font-weight:bold;color:@ink_soft@;}
QTabBar::tab {padding:7px 13px;border-bottom:2px solid transparent;background:@surface_header@;color:@ink_soft@;}
QTabBar::tab:selected {border-bottom:2px solid @accent@;color:@selection_ink@;background:@surface@;font-weight:700;}
QTableWidget {background:@surface@;alternate-background-color:@surface_alt@;border:1px solid @line@;border-radius:5px;selection-background-color:@selection_bg@;selection-color:@selection_ink@;}
QTableWidget::item {padding:3px 6px;border-bottom:1px solid @line_soft@;}
QHeaderView::section {background:@surface_header@;color:@ink_soft@;border:0;border-bottom:1px solid @line@;padding:6px;font-weight:bold;}
QFrame#quickSplit {background:@accent@;border:1px solid @accent@;border-radius:6px;}
QFrame#quickSplit QPushButton {background:transparent;color:@primary_ink@;border:1px solid transparent;border-radius:5px;font-weight:700;padding:5px 4px 5px 11px;text-align:left;min-height:0;}
QFrame#quickSplit QPushButton:hover {background:@accent~primary_ink~6@;}
QFrame#quickSplit QPushButton:pressed,QFrame#quickSplit QToolButton:pressed {background:@accent~shadow~20@;}
QFrame#quickSplit QPushButton:focus {border:1px solid @primary_ink@;}
QFrame#quickSplit QLabel#quickHint {background:transparent;border:0;color:@rail_sub@;font-size:8pt;padding:0 8px 0 2px;}
QFrame#quickSplit QLabel#quickHint[failed="true"] {color:@rail_sub~rail~45@;font-style:italic;}
QFrame#quickSplit QToolButton {background:transparent;color:@primary_ink@;border:1px solid transparent;border-radius:5px;padding:5px 7px;}
QFrame#quickSplit QFrame#quickDivider {background:@accent~primary_ink~30@;border:0;}
QFrame#quickSplit QToolButton:hover {background:@accent~primary_ink~6@;}
QFrame#quickSplit QToolButton:focus {background:@accent~primary_ink~6@;border:1px solid @primary_ink@;}
QFrame#quickSplit QToolButton::menu-indicator {image:none;width:0;}
QFrame#rail QPushButton[agentChip="true"] {background:transparent;color:@rail_sub@;border:1px solid @rail_sub~rail~45@;border-radius:11px;padding:4px 12px;font-weight:600;min-height:0;}
QFrame#rail QPushButton[agentChip="true"][connected="true"] {color:@rail_ink@;border-color:@success_line~primary_ink~55@;}
QFrame#rail QPushButton[agentChip="true"]:hover,QFrame#rail QPushButton[agentChip="true"]:focus {background:@rail~primary_ink~8@;border-color:@rail_sub@;}
QFrame#rail QPushButton[agentChip="true"]:pressed {background:@rail~primary_ink~3@;border-color:@rail_sub@;}
QFrame#rail QPushButton[inboxBell="true"] {background:transparent;color:@rail_sub@;border:1px solid @rail_sub~rail~45@;border-radius:11px;padding:4px 10px;font-weight:600;min-height:0;}
QFrame#rail QPushButton[inboxBell="true"][unread="true"] {color:@primary_ink@;background:@accent@;border-color:@accent@;}
QFrame#rail QPushButton[inboxBell="true"][pending="true"] {border-color:@warning_line@;}
QFrame#rail QPushButton[inboxBell="true"]:hover,QFrame#rail QPushButton[inboxBell="true"]:focus {border-color:@rail_sub@;}
""" + NAVIGATION_STYLE + SETTINGS_NAV_STYLE


def _arrow_style(style):
    """Fill the @ARROW_*@ tokens: thin stroked chevron PNGs (20x12 for a 10x6 display size) written once per color to the temp folder (Qt style sheets cannot draw them)."""
    import tempfile
    from pathlib import Path

    from PySide6.QtGui import QImage, QPainter, QPen
    from PySide6.QtCore import QPointF

    folder = Path(tempfile.gettempdir()) / "ScheduleHelperUI-arrows-3"
    names = {}
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for token, up, color in (("ARROW_DOWN", False, theme.hex_("ink_soft")), ("ARROW_DOWN_OFF", False, theme.hex_("ink_disabled")),
                                 ("ARROW_UP", True, theme.hex_("ink_soft")), ("ARROW_UP_OFF", True, theme.hex_("ink_disabled"))):
            target = folder / f"{token.lower()}_{color.lstrip('#')}.png"
            if not target.exists():
                image = QImage(20, 12, QImage.Format.Format_ARGB32)
                image.fill(Qt.GlobalColor.transparent)
                painter = QPainter(image)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(QPen(QColor(color), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                points = [(2, 10), (10, 2), (18, 10)] if up else [(2, 2), (10, 10), (18, 2)]
                painter.drawPolyline([QPointF(x, y) for x, y in points])
                painter.end()
                image.save(str(target))
            names[token] = target.as_posix()
    except OSError:
        pass
    for token in ("ARROW_DOWN_OFF", "ARROW_UP_OFF", "ARROW_DOWN", "ARROW_UP"):
        style = style.replace(f"@{token}@", names.get(token, ""))
    return style


def _palette(style):
    """The Qt palette for the current theme and mode; Standard light keeps the values it had before themes."""
    role, group = QPalette.ColorRole, QPalette.ColorGroup
    c = theme.hex_
    normal = {
        role.Window: c("bg"), role.WindowText: c("ink"),
        role.Base: c("surface"), role.AlternateBase: c("surface_alt"), role.Text: c("ink"),
        role.PlaceholderText: c("ink_muted"), role.Button: c("surface"), role.ButtonText: c("ink"),
        role.Highlight: c("accent"), role.HighlightedText: c("primary_ink"), role.Accent: c("accent"),
        role.ToolTipBase: c("tooltip_bg"), role.ToolTipText: c("ink"),
        role.Link: c("link"), role.LinkVisited: theme.mix("link", "ink_muted", 0.5), role.BrightText: c("primary_ink"),
        role.Light: c("surface"), role.Midlight: theme.mix("surface_header", "line_soft", 0.5), role.Mid: c("line_strong"),
        role.Dark: c("ink_muted"), role.Shadow: c("ink"),
    }
    disabled = {
        role.WindowText: c("ink_disabled"), role.Base: c("disabled_bg"), role.Text: c("ink_disabled"),
        role.PlaceholderText: c("ink_disabled"), role.Button: c("disabled_bg"), role.ButtonText: c("ink_disabled"),
        role.Highlight: theme.mix("selection_bg", "line", 0.4), role.HighlightedText: c("selection_ink"),
        role.Accent: theme.mix("selection_bg", "line", 0.4),
    }
    palette = style.standardPalette()
    for state in (group.Active, group.Inactive, group.Disabled):
        for target, color in ({**normal, **disabled} if state == group.Disabled else normal).items():
            palette.setColor(state, target, QColor(color))
    return palette


def _start_preferences(store, snapshot):
    """The look to start with: stored choice, or edition defaults (plus SCHEDULEHELPER_THEME) for snapshots, which ignore the user's profile."""
    if not snapshot:
        return theme.read_preferences(store)
    key, _, mode = os.environ.get("SCHEDULEHELPER_THEME", "").partition(":")
    return theme.usable(key if key in theme.TABLES else theme.default_theme()), mode if mode in theme.MODES else "light", True


def _paint_theme(app):
    follow = theme.preferred_mode() == "system"  # Unknown lets Qt keep reporting the real Windows scheme
    app.styleHints().setColorScheme(Qt.ColorScheme.Unknown if follow else
                                    Qt.ColorScheme.Dark if theme.current_mode() == "dark" else Qt.ColorScheme.Light)
    signature = (theme.current_key(), theme.current_mode(), id(app.style()))
    if getattr(app, "_theme_signature", None) == signature and app.styleSheet() == getattr(app, "_theme_css", None):
        return  # same look already applied; re-setting the app style sheet repolishes every widget
    app._theme_signature = signature
    app.setPalette(_palette(app.style()))
    app._theme_css = _arrow_style(theme.css(STYLE))
    app.setStyleSheet(app._theme_css)


class _WindowTrace(QObject):
    """Diagnosis (``SCHEDULEHELPER_TRACE_WINDOWS=<log file>``): every top-level widget that gets a native window, shows
    or hides, with the Python stack at that moment, so a window that blinks for a few ms on one PC can be traced."""

    def __init__(self, path):
        super().__init__()
        self.path, self.started = path, time.perf_counter()

    def eventFilter(self, obj, event):
        kind = {QEvent.Type.Show: "show", QEvent.Type.Hide: "hide", QEvent.Type.WinIdChange: "native"}.get(event.type())
        if kind and isinstance(obj, QWidget) and obj.isWindow():
            import traceback

            try:
                with open(self.path, "a", encoding="utf-8") as log:
                    log.write(f"{time.perf_counter() - self.started:8.3f} {kind} {type(obj).__module__}.{type(obj).__name__}"
                              f" #{obj.objectName()} title={obj.windowTitle()!r} size={obj.width()}x{obj.height()}"
                              f" parent={obj.parentWidget() is not None}\n")
                    log.writelines("    " + line for line in traceback.format_stack(limit=25)[:-1])
            except OSError:
                pass
        return False


def _install_window_trace(app):
    path = os.environ.get("SCHEDULEHELPER_TRACE_WINDOWS", "").strip()
    if path:
        app._window_trace = _WindowTrace(path)
        app.installEventFilter(app._window_trace)


class _TitleBars(QObject):
    """Dark or light caption for every top-level window, including ones shown later."""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Show and isinstance(obj, QWidget) and obj.isWindow():
            theme.set_dark_title_bar(obj)
        return False


def _refresh_title_bars(app):
    for widget in app.topLevelWidgets():
        if widget.isVisible():
            theme.set_dark_title_bar(widget)


def apply_theme(app):
    """Build the palette and application style sheet for the current theme and mode, and keep them following switches."""
    from .qt_locale import install_korean_ui

    install_korean_ui(app)
    from .qt_gc import install as install_safe_gc

    install_safe_gc(app)  # CH-03: the cyclic collector runs from the event loop only
    if not getattr(app, "_fusion_style", False):  # setStyle repolishes every live widget; once per app is enough
        app._fusion_style = True
        app.setStyle("Fusion")
    theme.select(app=app)
    _paint_theme(app)
    if not getattr(app, "_theme_wired", False):
        app._theme_wired = True
        theme.bus().changed.connect(lambda: (_paint_theme(app), _refresh_title_bars(app)))
        app._title_bars = _TitleBars(app)
        app.installEventFilter(app._title_bars)
        theme.follow_system(app)


def today():
    return datetime.now(KST).date()


def make_agent_page(store, parent=None):
    """Settings › AI 연결: the AI-app connection page (qt_agent_connection) or a placeholder until it exists."""
    try:
        from .qt_agent_connection import AgentConnectionPage
    except ImportError:
        page = QLabel("AI 연결 화면 준비 중")
        page.setObjectName("agent.placeholder")
        page.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        page.setContentsMargins(12, 12, 12, 12)
        return page
    from .agent_registration import explicit_db_from_argv

    return AgentConnectionPage(store, explicit_db_from_argv(), parent=parent)


RIGHT_CLICK_HINT = "행을 오른쪽 클릭하면 더 많은 작업(상세 열기, 구분 변경, 제목 복사…)을 고를 수 있습니다."


SEARCH_HINT = "검색은 업무에만 적용됩니다. 학사 일정과 반복·예상 표시는 그대로 보입니다."


def label(text, name):
    result = QLabel(text)
    result.setTextFormat(Qt.PlainText)
    result.setObjectName(name)
    return result


def reset(layout):
    while layout.count():
        item = layout.takeAt(0)
        if widget := item.widget():
            widget.hide()
            widget.deleteLater()


NAV_KEYS = {"통합 현황": "dashboard", "달력": "calendar", "업무 진행판": "board", "일자별 업무": "daily",
            "브리핑": "briefing", "연간 업무": "annual", "업무 기록": "records", "학사 일정": "academic", "확인함": "review",
            "미처리 자료함": "materials", "설정": "settings"}


class QuickSplitButton(QPushButton):
    """The left segment of the masthead split button: label plus the dimmer shortcut text, one clickable control."""

    def __init__(self, text):
        super().__init__(text)
        self.hint = QLabel("", self)
        self.hint.setObjectName("quickHint")
        self.hint.setAccessibleName("")
        self.hint.setAttribute(Qt.WA_TransparentForMouseEvents)  # clicks and hover fall through to the button

    def _hint_width(self):
        return self.hint.sizeHint().width()

    def fit_hint(self):
        self.hint.adjustSize()
        self.updateGeometry()
        self._place_hint()

    def _place_hint(self):
        width = self._hint_width()
        self.hint.setGeometry(max(0, self.width() - width - 1), 1, width, max(0, self.height() - 2))

    def sizeHint(self):
        base = super().sizeHint()
        base.setWidth(base.width() + self._hint_width())
        return base

    def minimumSizeHint(self):
        return self.sizeHint()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_hint()


class _UndoKeyFilter(QObject):
    """The single Ctrl+Z handler: presses the 변경 취소 that the main window is offering (SW-01/SW-12).

    A focused text field keeps its own typing undo (the key is not taken); a modal dialog blocks it."""

    def __init__(self, window):
        super().__init__(window)
        self._window = window

    def eventFilter(self, watched, event):
        if event.type() != QEvent.Type.KeyPress or event.key() != Qt.Key.Key_Z or event.isAutoRepeat():
            return False
        if (event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier) != Qt.KeyboardModifier.ControlModifier:
            return False
        return bool(self._window.undo_shortcut(watched))


class Workspace(QMainWindow):
    MINIMUM_WIDTH = 700
    workspace_reset_completed = Signal()

    def __init__(self, store, *, adopt_restored=None):
        super().__init__()
        from .qt_gc import install as install_safe_gc
        install_safe_gc()  # CH-03
        self.store = store
        from .planning import PlanningStore
        self.planning = PlanningStore(store)
        from .confirmations import install
        install(store)
        self.runtime = None
        self.result_notices = []
        from . import agent_notice
        agent_notice.baseline(store)  # batches an AI app wrote before this start are not announced
        self.tray_quick_action = None
        self._tray_opened_at = -1e9
        self._workspace_reset_active = False
        self.habit_signature = None
        self.backup_day = None
        self.backup_at = None
        self.backup_extra_failure = ""
        self.backup_extra_retry_at = None
        self.backup_failure = ""
        self.backup_job = None
        from .backup_guard import BackupGuard
        self.backup_guard = BackupGuard()  # shared by the automatic backup and the manual backup/restore jobs
        self.backup_retry_at = None
        self.backup_plan = None
        self.task_selection = None
        self.view_month = today().replace(day=1)
        self.section = "통합 현황"
        self.selected_day = None
        self._day_auto = False  # the day list opened on today by itself (it follows midnight)
        self._day_picked_on = None  # what today was when the user chose the shown day (DI-11)
        self._focus_day = None  # calendar cell to focus after the next redraw
        self.week_anchor = today()
        self.dialog = self.overlay = self.tray = self.entry = None
        self.task_undo_button = None
        self._popup_all = False
        self._hidden_with_window = []
        self.task_undo_transaction = None
        self._tray_undo = None  # (transaction, token, shown at) of the registration balloon that may still be on screen
        self._tray_token = 0
        # Ctrl+Z is ONE application-level handler (never a QShortcut, which Qt drops when two share the key): it works
        # from the main window, the quick popup and the day popup and leaves a focused text field its own undo.
        self._undo_filter = _UndoKeyFilter(self)  # installed only while 변경 취소 is offered (see _arm_undo_key)
        self.day_popup = None  # the "M/D(요일) 업무" popup (qt_day_popup), made on the first day click
        self._overdue = {}
        from .academic_calendar import display_settings

        self._academic = []  # 학사 일정 as of the last refresh (read once per refresh, shared by every view)
        self._academic_display = display_settings(None)
        self.setWindowTitle("업무 비서 · ScheduleHelper")
        area = self.screen().availableGeometry()
        self.resize(min(1240, area.width() - 16), min(820, area.height() - 48))
        # Below ~700 px the calendar, the board lanes and the settings pages need a horizontal scroll bar (SW-10): the
        # window does not shrink that far (a narrower work area still wins).
        self.setMinimumWidth(min(self.MINIMUM_WIDTH, max(502, area.width() - 16)))
        self._screen_tracking = False
        base = QWidget()
        self.setCentralWidget(base)
        shell = QVBoxLayout(base)
        shell.setContentsMargins(0,0,0,0)
        shell.setSpacing(0)
        mast = QFrame()
        mast.setObjectName("rail")
        self.sparkles = SparkleLayer(mast)  # twinkling stars, only while the Chorong theme has them on
        masthead = QHBoxLayout(mast)
        masthead.setContentsMargins(21, 8, 21, 8)
        mark = QLabel()
        mark.setPixmap(QIcon(str(Path(__file__).parent / "assets" / "calendar.ico")).pixmap(24, 24))
        masthead.addWidget(mark)
        masthead.addWidget(label("업무 비서", "brand"))

        self.stamp = label("", "dateStamp")
        self.stamp.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)  # never widens the minimum window width
        masthead.addSpacing(10)
        masthead.addWidget(self.stamp, 1, Qt.AlignLeft)
        split = QFrame()
        split.setObjectName("quickSplit")
        split_layout = QHBoxLayout(split)
        split_layout.setContentsMargins(0, 0, 0, 0)
        split_layout.setSpacing(0)
        quick = QuickSplitButton("＋  빠른 입력")
        quick.clicked.connect(lambda: self.open_quick_entry())
        quick.setObjectName("masthead.quickInput")
        quick.setAccessibleName("＋  빠른 입력")
        hint = quick.hint  # the shortcut text lives inside the button, so hover, focus and clicks cover the whole segment
        self.quick_button, self.quick_hint = quick, hint
        self._refresh_quick_hint()
        split_layout.addWidget(quick)
        divider = QFrame()
        divider.setObjectName("quickDivider")
        divider.setFixedWidth(1)
        split_layout.addWidget(divider)
        arrow = QToolButton()
        arrow.setObjectName("masthead.quickMenu")
        arrow.setText("▾")
        arrow.setAccessibleName("빠른 입력 메뉴")
        arrow.setToolTip("빠른 입력 메뉴")
        arrow.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        quick_menu = QMenu(arrow)
        manual_action = quick_menu.addAction("직접 등록", self.manual)
        manual_action.setObjectName("masthead.manual")
        paste_action = quick_menu.addAction("원문 붙여넣기(입력함)", lambda: self.open_input())
        paste_action.setObjectName("masthead.pasteInbox")
        arrow.setMenu(quick_menu)
        self.quick_menu = quick_menu
        split_layout.addWidget(arrow)
        masthead.addWidget(split)
        masthead.addSpacing(8)
        from .qt_alert_inbox import bell_icon
        self.inbox_button = button("알림", self.open_alert_inbox)
        self.inbox_button.setObjectName("masthead.inbox")
        self.inbox_button.setProperty("inboxBell", True)
        self.inbox_button.setProperty("unread", False)
        self.inbox_button.setProperty("pending", False)
        self.inbox_button.setIcon(bell_icon(theme.hex_("rail_sub")))
        self.inbox_button.setIconSize(QSize(16, 16))
        self.inbox_button.setAccessibleName("알림함")
        self.inbox_button.setToolTip("알림함: 새 알림과 놓친 알림을 한곳에서 처리합니다.")
        masthead.addWidget(self.inbox_button)
        masthead.addSpacing(6)
        self.agent_chip = button("AI 연결 안 됨", self.open_agent_settings)
        self.agent_chip.setObjectName("masthead.agent")
        self.agent_chip.setProperty("agentChip", True)
        self.agent_chip.setProperty("connected", False)
        self.agent_chip.setAccessibleName("AI 연결 안 됨")  # UI Automation finds the chip by its visible state
        self.agent_chip.setToolTip("설정 › AI 연결 열기")
        masthead.addWidget(self.agent_chip)
        shell.addWidget(mast)
        self.navbar = NavigationBar(self, NAV_KEYS, self.navigate, key_of=self.shortcut_key)
        self.links = self.navbar.actions_by_name
        shell.addWidget(self.navbar)
        root = QHBoxLayout()
        root.setSpacing(0)
        shell.addLayout(root,1)
        self.page = QWidget()
        self.page.setObjectName("page")
        viewport = QScrollArea()
        viewport.setFrameShape(QFrame.NoFrame)
        viewport.setWidgetResizable(True)
        viewport.setWidget(self.page)
        root.addWidget(viewport, 1)
        layout = QVBoxLayout(self.page)
        layout.setContentsMargins(20,14,20,16)
        layout.setSpacing(8)
        bar = QHBoxLayout()
        self.title = heading(self.section)
        bar.addWidget(self.title)
        from .qt_common import SummaryLabel
        self.summary = SummaryLabel("")
        self.summary.setObjectName("muted")
        self.summary.setTextFormat(Qt.TextFormat.RichText)
        summary_size = self.summary.sizePolicy()
        summary_size.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
        self.summary.setSizePolicy(summary_size)
        bar.addSpacing(6)
        bar.addWidget(self.summary, 1)
        from .reference_notices import edit_notices
        self.reference_settings = button("브리핑·학사 알림…", lambda: edit_notices(self))
        bar.addWidget(self.reference_settings)
        self.reference_button = button("", self.open_reference_notice)
        self.reference_button.hide()
        self.reference_queue = []
        bar.addWidget(self.reference_button)
        layout.addLayout(bar)
        self.academic_line = button("", lambda: self.open_academic_screen())
        self.academic_line.setObjectName("academic.line")
        self.academic_line.setFlat(True)
        self.academic_line.setCursor(Qt.CursorShape.PointingHandCursor)
        theme.styled(self.academic_line, "text-align:left;border:0;padding:2px 4px;color:@ink_soft@;")
        self.academic_line.hide()
        layout.addWidget(self.academic_line)

        tools = QHBoxLayout()
        self.prev = button("", lambda: self.navigate_period(-1))
        self.month_title = label("", "subhead")
        self.month_title.setStyleSheet("font-size:13pt;font-weight:700;")
        self.nxt = button("", lambda: self.navigate_period(1))
        self.current = button("오늘", self.go_today)
        self._chevrons = ((self.prev, "left"), (self.nxt, "right"))
        for control, accessible_name, direction in ((self.prev, "이전 달", "left"), (self.nxt, "다음 달", "right")):
            control.setIcon(chevron_icon(direction))
            control.setIconSize(QSize(14, 14))
            control.setFixedSize(30, 30)
            control.setAccessibleName(accessible_name)
            control.setToolTip(accessible_name)
        self.prev.setProperty("seg", "first")
        self.nxt.setProperty("seg", "last")
        self.current.setFixedHeight(30)
        self._period_group = QFrame()  # prev / 오늘 / next read as one segmented control
        self._period_group.setObjectName("segmented")
        group = QHBoxLayout(self._period_group)
        group.setContentsMargins(0, 0, 0, 0)
        group.setSpacing(0)
        for position, control in enumerate((self.prev, self.current, self.nxt)):
            if position:
                divider = QFrame()
                divider.setObjectName("segDivider")
                divider.setFixedWidth(1)
                group.addWidget(divider)
            group.addWidget(control)
        tools.setSpacing(8)
        tools.addWidget(self.month_title)
        tools.addSpacing(2)
        tools.addWidget(self._period_group)
        self.calendar_period = QComboBox()
        self.calendar_period.setAccessibleName("달력 보기")
        self.calendar_period.addItems(["월간", "주간"])
        self.calendar_period.currentIndexChanged.connect(self.change_calendar_period)
        tools.addWidget(self.calendar_period)
        tools.addStretch()
        self.search = QLineEdit()
        self.search.setPlaceholderText("업무 검색")
        self.search.setMaximumWidth(200)
        self.search.setClearButtonEnabled(True)
        self._magnifier = self.search.addAction(magnifier_icon(), QLineEdit.ActionPosition.LeadingPosition)
        self.search.textChanged.connect(self.refresh)
        theme.bus().changed.connect(self._theme_changed)
        self.category = QComboBox()
        self.category.setAccessibleName("업무 구분")
        self.category.setMaximumWidth(200)
        self.category.addItem("전체 구분", "")
        self.category.currentIndexChanged.connect(self.refresh)
        self._filters = QWidget()  # the 구분 box and the search box travel together (UA-25: no lone row under the title)
        filters = QHBoxLayout(self._filters)
        filters.setContentsMargins(0, 0, 0, 0)
        filters.setSpacing(6)
        self._filter_mark = QLabel()  # decorative funnel; part of _filters so it moves with the boxes
        self._filter_mark.setPixmap(funnel_icon().pixmap(QSize(16, 16), 2.0))
        self._filter_mark.setFixedSize(16, 16)
        self._filter_mark.setAccessibleName("업무 필터")
        self._filter_mark.setToolTip("업무 필터")
        filters.addWidget(self._filter_mark)
        filters.addWidget(self.category)
        filters.addWidget(self.search)
        self._tools_layout, self._title_bar = tools, bar
        self._filters_in_title = False
        tools.addWidget(self._filters)
        layout.addLayout(tools)
        self.search_hint = label(SEARCH_HINT, "muted")  # shown only while the search box has text
        self.search_hint.setWordWrap(True)
        self.search_hint.setVisible(False)
        layout.addWidget(self.search_hint)
        self.search.setToolTip(SEARCH_HINT)
        self.cal = QFrame()
        self.cal.setObjectName("surface")
        self.grid = QGridLayout(self.cal)
        self.grid.setSpacing(1)
        self.grid.setContentsMargins(2,2,2,2)
        layout.addWidget(self.cal,3)
        self.board_title = label("업무 진행판", "subhead")
        layout.addWidget(self.board_title)
        self.board = QWidget()
        self.board_grid = QHBoxLayout(self.board)
        self.board_grid.setContentsMargins(0,0,0,0)
        layout.addWidget(self.board,2)
        from .qt_work_list import WorkListDelegate
        self.entries = QListWidget()
        self.entries.setItemDelegate(WorkListDelegate(self.entries))
        self.entries.setUniformItemSizes(False)
        self.entries.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)  # a 20px overflow scrolls 20px, not a whole row
        self.entries.setToolTip(RIGHT_CLICK_HINT)
        self.entries.itemActivated.connect(self.open_row)
        self._briefing_open = set()  # the folded 브리핑 sections that are open
        self.entries.itemClicked.connect(self._entry_clicked)
        from .qt_task_menu import install as install_task_menu
        install_task_menu(self.entries, self, lambda index: index.data(Qt.UserRole) if isinstance(index.data(Qt.UserRole), int) else None)
        from .qt_list_menu import install_review_menu
        install_review_menu(self)  # 확인함 rows (task rows keep the task menu above)
        self.day_notice = button("오늘이 바뀌었습니다 · 오늘로 이동", self.go_today)
        self.day_notice.setObjectName("daily.todayChanged")
        self.day_notice.setAccessibleName("오늘이 바뀌었습니다. 오늘로 이동")
        self.day_notice.hide()
        layout.addWidget(self.day_notice)
        layout.addWidget(self.entries,1)
        from .qt_common import EmptyState
        self.empty_note = EmptyState(self.entries, "", "entries.empty")  # centred inside the list itself
        self._day_step_shortcuts = {}
        for identifier, step in ((shortcuts.DAY_PREV, -1), (shortcuts.DAY_NEXT, 1)):
            self._day_step_shortcuts[identifier] = QShortcut(
                QKeySequence(self.shortcut_key(identifier)), self, activated=lambda step=step: self._step_day(step))
        self._day_escape = QShortcut(QKeySequence("Esc"), self, activated=lambda: self.navigate("달력"))
        self._day_escape.setEnabled(False)
        self._install_key_hints()
        from .qt_review_actions import ReviewActions
        self.review_actions = ReviewActions(store)
        self.review_actions.finished.connect(self._review_action_done)
        self.review_actions.open_requested.connect(lambda: self.open_row(self.entries.currentItem()))
        self.entries.currentItemChanged.connect(lambda *_: self._sync_review_actions())
        self._review_fallback_row = None
        layout.addWidget(self.review_actions)
        from .qt_inbox import MaterialsInbox
        self.inbox = MaterialsInbox(store, self.process_inbox_source, lambda: self.refresh())
        layout.addWidget(self.inbox, 1)
        from .planning_ui import PlanningPanel
        from .qt_preferences import PreferencesPanel
        self.plan_panel = PlanningPanel(store, self.refresh)
        self.plan_panel.open_review = lambda: self.navigate("확인함")
        self.plan_panel.open_academic = lambda: self.open_academic_screen()
        layout.addWidget(self.plan_panel, 1)
        from .qt_academic import AcademicPanel
        self.academic_panel = AcademicPanel(self)
        layout.addWidget(self.academic_panel, 1)
        self._academic_undo_button = None
        self.settings_area = SettingsArea()
        self.settings_area.setObjectName("settingsArea")
        area = QVBoxLayout(self.settings_area)
        area.setContentsMargins(0, 0, 0, 0)
        area.setSpacing(6)
        body = QHBoxLayout()
        body.setSpacing(10)
        self.settings_bar = self.settings_area.bar = SettingsCategoryBar()
        body.addWidget(self.settings_bar, alignment=Qt.AlignmentFlag.AlignTop)
        self.settings_page = QStackedWidget()
        self.settings_page.setObjectName("settingsPages")
        body.addWidget(self.settings_page, 1)
        area.addLayout(body, 1)
        self.settings_pages = {}
        # One in-session log of applied settings changes; every page footer shows the last change of its category.
        self.settings_log = SettingsChangeLog()

        def add_page(key, content, reset=None):
            page = QWidget()
            page.setObjectName(f"settingsPage.{key}")
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(0, 0, 0, 0)
            page_layout.setSpacing(0)
            # The page scrolls by itself, so its size hint must not count: with the hint (a few hundred px) the
            # workspace's outer scroll area overflowed by ~10px and showed a second vertical scroll bar.
            content.setSizePolicy(content.sizePolicy().horizontalPolicy(), QSizePolicy.Policy.Ignored)
            page_layout.addWidget(content, 1)
            page.footer = SettingsFooter(key, self.settings_log, reset)
            page_layout.addWidget(page.footer)
            self.settings_pages[key] = page
            self.settings_page.addWidget(page)
            return page

        def scrolled(content):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidget(content)
            return scroll

        general_page = QWidget()
        general_layout = QVBoxLayout(general_page)
        general_layout.setContentsMargins(0, 0, 0, 0)
        general_layout.setSpacing(0)
        options = QWidget()
        settings_layout = QVBoxLayout(options)
        settings_layout.setContentsMargins(0, 0, 0, 0)  # same left edge as the other categories' cards
        notice = QLabel()
        notice.setObjectName("muted")
        notice.setContentsMargins(12, 2, 12, 4)
        self.preferences_panel = PreferencesPanel(
            store, self.refresh, overlay=lambda: self.overlay, ordinary_workspace=adopt_restored is not None,
            diagnose=self.diagnose, setup=lambda: self.open_setup(True),
            reset_workspace=self.request_workspace_reset, retry_reset_cleanup=self.retry_workspace_reset_cleanup,
            notice=notice, log=self.settings_log,
        )
        settings_layout.addWidget(self.preferences_panel)
        general = scrolled(options)  # the same borderless, single scroll area as the other categories
        general.setObjectName("preferencesScroll")
        general_layout.addWidget(general, 1)
        general_layout.addWidget(notice)
        add_page("general", general_page, lambda: self.preferences_panel.reset_defaults())
        from .qt_sync_settings import SyncController, SyncSettings
        self.sync_controller = SyncController(store, self.refresh, self)
        self.sync_settings = SyncSettings(store, self.sync_controller, self.settings_log)
        self.sync_settings.status_changed.connect(self._refresh_settings_status)
        self.sync_settings.open_ai.connect(lambda: self.show_settings_category("ai"))
        add_page("sync", scrolled(self.sync_settings))
        from .qt_workspace_metadata import WorkspaceMetadataPanel
        self.metadata_settings = WorkspaceMetadataPanel(store, self.refresh)
        self.metadata_settings.log = self.settings_log  # footer messages such as "이미 기본값입니다" (ES-23)
        add_page("categories", scrolled(self.metadata_settings.categories_section), lambda: self.metadata_settings.reset_category_defaults())
        add_page("habits", scrolled(self.metadata_settings.habits_section), lambda: self.metadata_settings.reset_habit_defaults())
        from .qt_academic import AcademicSettings
        from .reference_notices import edit_notices
        self.academic_settings = AcademicSettings(store, self.refresh, self.settings_log, lambda: edit_notices(self))
        add_page("academic", scrolled(self.academic_settings), lambda: self.academic_settings.reset_defaults())
        self.agent_page = make_agent_page(store, self)
        if hasattr(self.agent_page, "summary_changed"):
            self.agent_page.summary_changed.connect(lambda _summary: self._refresh_settings_status())
        if hasattr(self.agent_page, "open_sync"):
            self.agent_page.open_sync.connect(lambda: self.show_settings_category("sync"))
        if hasattr(self.agent_page, "refresh_server_card"):
            self.sync_settings.status_changed.connect(self.agent_page.refresh_server_card)
        if hasattr(self.agent_page, "connection_changed"):
            self.agent_page.connection_changed.connect(lambda: self.refresh_agent_chip())
        if isinstance(self.agent_page, QLabel):  # the placeholder: a short text at the top of a scrollable page
            ai_options = QWidget()
            ai_layout = QVBoxLayout(ai_options)
            ai_layout.addWidget(self.agent_page)
            ai_layout.addStretch()
            self.ai_page = add_page("ai", scrolled(ai_options))
        else:  # the connection page scrolls by itself: wrapping it again left it at its hint height above an empty band
            self.ai_page = add_page("ai", self.agent_page)
        from .qt_backup_settings import BackupSettings
        self.backup_settings = BackupSettings(store, self.backup_guard, self.refresh, adopt_restored=adopt_restored,
                                              log=self.settings_log)
        self.backup_settings.status_changed.connect(self._refresh_settings_status)
        from .metadata_bus import follow

        follow(self.metadata_settings, lambda: self._refresh_settings_status())  # "습관 N개" / "구분 N개" stay current
        add_page("backup", scrolled(self.backup_settings), lambda: self.backup_settings.reset_defaults())
        # 문제 해결: 버전·저장소 진단 · 처음 설정 · 위험 영역.
        trouble = QWidget()
        trouble_layout = QVBoxLayout(trouble)
        diagnostics = QGroupBox("진단")
        diagnostics.setObjectName("settingsCard")
        diagnostics_layout = QVBoxLayout(diagnostics)
        if self.preferences_panel.diagnose_button is not None:
            holder = QHBoxLayout()
            holder.addWidget(self.preferences_panel.diagnose_button)
            holder.addStretch()
            diagnostics_layout.addLayout(holder)
            from .qt_common import troubleshoot_hint
            diagnostics_layout.addWidget(troubleshoot_hint(
                "앱 버전, 저장소 위치와 무결성, 최근 자동 백업을 보여 줍니다. 이 PC에서만 확인하며 자료를 보내지 않습니다."))
        trouble_layout.addWidget(diagnostics)
        from .crash_log import make_settings_card
        trouble_layout.addWidget(make_settings_card())
        for card in (self.preferences_panel.restart_card, self.preferences_panel.danger_card):
            if card is not None:
                trouble_layout.addWidget(card)
        trouble_layout.addStretch()
        add_page("troubleshoot", scrolled(trouble))
        self.settings_bar.category_changed.connect(self._show_settings_page)
        layout.addWidget(self.settings_area, 1)
        self.entries.itemClicked.connect(lambda item: self.select_task(item.data(Qt.UserRole)) if self.section in ("일자별 업무","브리핑") else None)
        self.refresh()
        self.clock = QTimer(self, interval=30000)
        self.clock.timeout.connect(self.refresh)
        self.clock.start()
        self.sync_controller.start()  # 서버에 연결돼 있으면 시작 때·변경 10초 뒤·5분마다 백그라운드 동기화

    def select_task(self, ident):
        if not isinstance(ident, int):
            return
        self.task_selection = ident

    def _show_settings_page(self, key):
        self.settings_page.setCurrentWidget(self.settings_pages[key])

    def show_settings_category(self, key):
        """Open a settings category (general, categories, habits, ai, backup, troubleshoot) like a click on its button."""
        self.settings_bar.select(key)

    def settings_category(self):
        return self.settings_bar.current

    def _refresh_settings_status(self, cleanup_waiting=None):
        """One truthful status line per category, shown at the right edge of its button."""
        if not hasattr(self, "backup_settings") or self.store.closed:
            return
        if cleanup_waiting is None:
            from .workspace_reset import cleanup_pending
            cleanup_waiting = cleanup_pending(self.store)
        enabled = sum(1 for habit in self.store.work_habits() if habit["enabled"])
        for key, text in (
            ("general", self.preferences_panel.status_summary()),
            ("sync", self.sync_settings.status_summary()),
            ("categories", f"구분 {len(self.store.categories())}개"),
            ("habits", f"습관 {enabled}개"),
            ("academic", self.academic_settings.summary()),
            ("ai", self._agent_status()),
            ("backup", self.backup_settings.status_summary()),
            ("troubleshoot", "원본 사본 정리 대기" if cleanup_waiting else ""),
        ):
            self.settings_bar.set_status(key, text)

    def _agent_status(self):
        summary = getattr(self.agent_page, "status_summary", None)
        return str(summary()) if callable(summary) else ""

    def open_agent_settings(self):
        """The title-bar chip and every 'AI 연결' link: the settings category of the AI app connection."""
        self.navigate("설정")
        self.show_settings_category("ai")
        self.open_dashboard()

    def refresh_agent_chip(self):
        from .agent_notice import connection_state

        label, state = connection_state(self.store)
        client = label if state == "used" else None  # initialize alone ("불러옴") is not a working connection
        if state == "used":
            text = f"● {label} 연결됨"
        elif state == "loaded":
            text = f"{label} 불러옴 · 사용 전"
        else:
            text = "AI 연결 안 됨"
        self.agent_chip.setText(text)
        self.agent_chip.setAccessibleName(text)
        self.agent_chip.setAccessibleDescription("설정 › AI 연결 열기")
        self.agent_chip.setProperty("connected", bool(client))
        self.agent_chip.style().unpolish(self.agent_chip)
        self.agent_chip.style().polish(self.agent_chip)

    def open_setup(self, reopened=False):
        from .onboarding import SetupWizard
        wizard = SetupWizard(self, reopened=bool(reopened))
        wizard.exec()
        self.preferences_panel.refresh_saved_settings()
        self.refresh_agent_chip()
        wizard.deleteLater()

    def request_workspace_reset(self, question=None):
        from .command_store import CommandService

        if self._workspace_reset_active:
            return False
        try:
            commands = CommandService(self.store)
            row = commands.request_workspace_reset() if question is None else commands.request_workspace_reset(question)
        except (OSError, ValueError, DatabaseError) as error:
            QMessageBox.warning(self, "업무 데이터 초기화", str(error))
            return False
        self.open_queue("확인함")
        for index, item in enumerate(self.review_items):
            if item["kind"] == "workspace_reset" and item["target"] == row["id"]:
                self.entries.setCurrentRow(index)
                self.entries.setFocus()
                break
        return True

    def _workspace_reset_blocker(self):
        quick = self.dialog
        if (quick and (quick.isVisible() or quick.attachment_job is not None)) or (self.entry and self.entry.isVisible()):
            return "빠른 입력의 첨부를 마친 뒤 창을 닫고 다시 확인하세요."
        if getattr(getattr(self, "voice", None), "session", None) is not None:
            return "음성 입력을 마친 뒤 다시 확인하세요."
        if self.backup_guard.busy:
            return "진행 중인 백업 또는 복원을 마친 뒤 다시 확인하세요."
        if getattr(self.plan_panel, "_history_read_job", None) is not None:
            return "업무일지 가져오기를 마친 뒤 다시 확인하세요."
        return ""

    def refresh_tray_summary(self, review_count, pending_count):
        """Counts on the tray menu entries and the tray tooltip (the same numbers as the navigation badges)."""
        self._tray_counts = (review_count, pending_count)
        for action, caption, count in ((getattr(self, "tray_review_action", None), "확인함", review_count),
                                       (getattr(self, "tray_inbox_action", None), "미처리 자료함", pending_count)):
            if action is not None:
                action.setText(f"{caption} {count}" if count else caption)
        if self.tray is not None:
            self.tray.setToolTip(self.tray_tooltip())

    def tray_tooltip(self):
        review_count, pending_count = getattr(self, "_tray_counts", (0, 0))
        text = f"업무 비서 · 확인함 {review_count} · 미처리 {pending_count}"
        unread = getattr(self, "_inbox_unread", 0)
        return text + f" · 알림 {unread}" if unread else text

    def check_agent_notices(self):
        """Tell the user once about every batch an AI app wrote since the last look (보기 · 되돌리기)."""
        from . import agent_notice

        try:
            found = agent_notice.new_batches(self.store)
        except DatabaseError:
            return
        for batch in found:
            self.show_result_notice(self._agent_notice(batch))

    def _agent_notice(self, batch):
        return ResultNotice("agent", batch.title, batch.detail, batch.id,
                            [("보기", lambda batch=batch: self.show_agent_batch(batch)),
                             ("되돌리기", lambda batch=batch: self.undo_agent_batch(batch))], batch)

    def show_agent_batch(self, batch):
        """Open the first task of the batch (a single task: its detail; several: the daily list of its day).
        A batch of academic events opens the calendar on the first event's month."""
        if batch.annual:  # 업무일지 observations feed 연간 업무; their numbers are not task numbers
            self.open_dashboard()
            self.navigate("연간 업무")
            return
        if batch.academic:
            self.open_dashboard()
            if batch.days:
                first = date.fromisoformat(batch.days[0])
                self.selected_day, self.view_month = first, first.replace(day=1)
                self.week_anchor = first
                self._day_auto, self._day_picked_on = False, today()
            self.navigate("달력")
            return
        tasks = {task["id"]: task for task in self.store.tasks()}
        found = [tasks[ident] for ident in batch.task_ids if ident in tasks]
        self.open_dashboard()
        if not found:
            return
        if len(found) == 1:
            self.detail(found[0]["id"])
            return
        due = next((t["due"] for t in found if t.get("due")), None)
        if due:
            self.selected_day = date.fromisoformat(due[:10])
            self._day_auto, self._day_picked_on = False, today()
        self.navigate("일자별 업무")

    def show_overview(self):
        """The panel's 미완료 chip: the main window's 통합 현황."""
        self.navigate("통합 현황")
        self.open_dashboard()

    def show_task_day(self, ident):
        """A double click on a panel card: 일자별 업무 of the task's day (its due date; today without one), task selected."""
        task = next((t for t in self.store.tasks() if t["id"] == ident), None)
        if task is None:
            return self.open_dashboard()
        day = today()
        if task.get("due"):
            try:
                day = date.fromisoformat(str(task["due"])[:10])
            except ValueError:
                pass
        self.selected_day = day
        self._day_auto, self._day_picked_on = False, today()
        self.navigate("일자별 업무")
        self.select_task(ident)
        for row in range(self.entries.count()):
            if self.entries.item(row).data(Qt.UserRole) == ident:
                self.entries.setCurrentRow(row)
                break
        self.open_dashboard()

    def snooze_panel_task(self, ident, when):
        """The panel menu's 알림 미루기: the reminder engine's own snooze, 1시간 뒤 or tomorrow 09:00 (KST)."""
        if self.runtime is None:
            return False
        now = datetime.now(KST)
        if when == "10m":
            self.runtime.snooze(ident, 10)
            return True
        if when == "morning":
            tomorrow = now.date() + timedelta(days=1)
            target = datetime(tomorrow.year, tomorrow.month, tomorrow.day, 9, 0, tzinfo=KST)
            minutes = max(1, -int(-(target - now).total_seconds() // 60))
        else:
            minutes = 60
        self.runtime.snooze(ident, minutes)
        return True

    def undo_agent_batch(self, batch):
        from . import agent_notice

        question = f"{batch.client}가 한 변경을 되돌릴까요?\n" + batch.detail
        if QMessageBox.question(self, "AI 앱 변경 되돌리기", question) != QMessageBox.Yes:
            return False
        try:
            agent_notice.undo_batch(self.store, batch.id)
        except ValueError as error:
            self.show_result_notice(ResultNotice("failed", "되돌리지 못했습니다", str(error), batch.id, []))
            return False
        self.refresh()
        self.show_result_notice(ResultNotice("undone", f"{batch.client}가 한 변경 {batch.count}건을 되돌렸습니다", "", batch.id, []))
        return True

    def show_result_notice(self, notice):
        self.result_notices.append(notice)
        if self.overlay is not None:
            self.overlay.show_result_notice(notice.title, notice.detail, notice.actions, persistent=notice.kind == "failed")
        elif self.tray is not None:
            self._toast(notice.title, notice.detail)

    def running_work(self):
        """Names of long-running jobs that quitting would interrupt (attachments, voice, backup, log import)."""
        running = []
        quick = self.dialog
        if quick is not None and quick.attachment_job is not None:
            running.append("첨부 파일 읽기")
        if getattr(getattr(self, "voice", None), "session", None) is not None:
            running.append("음성 입력")
        if self.backup_guard.busy:
            running.append("백업 또는 복원")
        if getattr(self.plan_panel, "_history_read_job", None) is not None:
            running.append("업무일지 읽기")
        return running

    def retry_workspace_reset_cleanup(self):
        from .command_store import CommandService

        try:
            finished = CommandService(self.store).retry_reset_cleanup()
        except (OSError, ValueError, DatabaseError):
            finished = False
        if not finished:
            QMessageBox.warning(self, "원본 사본 정리 대기", _RESET_CLEANUP_HELP)
        self.refresh()

    def _review_workspace_reset(self, identifier):
        from .command_store import CommandService
        from .qt_workspace_reset import WorkspaceResetDialog

        if self._workspace_reset_active:
            return
        commands = CommandService(self.store)
        row = commands.review(identifier)
        if not row or not row.get("reset"):
            self.refresh()
            return
        if reason := self._workspace_reset_blocker():
            QMessageBox.information(self, "업무 데이터 초기화", reason)
            return
        self._workspace_reset_active = True
        applied = False
        try:
            # A request made earlier may describe old numbers: count again now (an outdated request is replaced).
            current = commands.request_workspace_reset(row["question"])
            if current is not None and current["id"] != identifier:
                row, identifier = current, current["id"]
            backup_folder = str(commands.reset_backup_directory())
            summary = row["summary"]
            if backup_folder not in summary:
                summary += f"\n복원 사본 폴더 · {backup_folder}"
            import json as _json

            counts = (_json.loads(row["targets"]).get("_reset") or {}).get("counts")
            prompt = WorkspaceResetDialog(self, summary, str(self.store.path), backup_folder, counts)
            if prompt.exec() != QDialog.DialogCode.Accepted:
                commands.dismiss(identifier)
                return
            skip_copy = prompt.skip_backup.isChecked()
            if skip_copy:
                answer = QMessageBox(QMessageBox.Icon.Warning, "복원 사본 없이 초기화",
                                     "복원 사본 없이 초기화하면 지운 업무와 원본을 앱에서 되살릴 수 없습니다.\n"
                                     "정말 복원 사본을 만들지 않고 초기화할까요?",
                                     QMessageBox.StandardButton.NoButton, self)
                go = answer.addButton("복원 사본 없이 초기화", QMessageBox.ButtonRole.DestructiveRole)
                stop = answer.addButton("취소", QMessageBox.ButtonRole.RejectRole)
                answer.setDefaultButton(stop)
                answer.setEscapeButton(stop)
                answer.exec()
                if answer.clickedButton() is not go:
                    return
            if reason := self._workspace_reset_blocker():
                QMessageBox.information(self, "업무 데이터 초기화", reason)
                return
            applied = bool(commands.apply(identifier, row["fingerprint"], permanent=True, skip_recovery_copy=skip_copy))
        except (OSError, ValueError, DatabaseError) as error:
            QMessageBox.warning(self, "업무 데이터 초기화", str(error))
        finally:
            if not applied:
                self._workspace_reset_active = False
                self.refresh()
        if not applied:
            return
        self.clock.stop()
        if self.entry:
            self.entry.hide()
            self.entry.deleteLater()
            self.entry = None
        # Closing Quick Input normally commits its text and memo. Discard that editor on reset.
        if self.dialog:
            self.dialog.hide()
            self.dialog.deleteLater()
            self.dialog = None
        self.reference_queue.clear()
        self.review_items.clear()
        self.entries.clear()
        if self.overlay:
            self.overlay.close()
            self.overlay = None
        if self.tray:
            self.tray.hide()
        if commands.reset_cleanup_pending():
            QMessageBox.warning(self, "원본 사본 정리 대기", _RESET_CLEANUP_HELP)
        self.hide()
        self.workspace_reset_completed.emit()

    def navigate(self, section):
        if self._workspace_reset_active:
            return
        if self.day_popup is not None:
            self.day_popup.hide()
        if section == "연간 업무·기록":
            section = "연간 업무"
        if section in ("연간 업무", "업무 기록"):
            self.plan_panel.select_section(section)
        self.section = section
        self.refresh()

    def change_calendar_period(self):
        if self.calendar_period.currentIndex() == 1:
            if self.selected_day and self.selected_day.replace(day=1) == self.view_month:
                self.week_anchor = self.selected_day
            elif self.week_anchor.replace(day=1) != self.view_month:
                self.week_anchor = self.view_month
        self.refresh()

    def _theme_changed(self):
        for control, direction in self._chevrons:
            control.setIcon(chevron_icon(direction))
        self._magnifier.setIcon(magnifier_icon())
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        handle = self.windowHandle()
        if handle and not self._screen_tracking:
            handle.screenChanged.connect(self._on_screen_changed)
            self._screen_tracking = True
        again, self._hidden_with_window = self._hidden_with_window, []
        for child in again:  # popups that went with the X come back with the window
            try:
                child.show()
            except RuntimeError:  # closed for good meanwhile
                pass

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # The date stamp has no room beside the quick-entry button in a narrow window: hide it, do not show "12…".
        self.stamp.setVisible(event.size().width() >= 700)

    def _on_screen_changed(self, screen):
        if screen and not self.isMaximized() and not self.isFullScreen():
            fit_window_to_screen(self, screen)

    _VIEW_FIRST, _VIEW_LAST = date(1, 2, 1), date(9999, 11, 30)  # the grey days of the month grid must stay drawable

    @classmethod
    def _in_view_range(cls, day):
        return cls._VIEW_FIRST <= day <= cls._VIEW_LAST

    def _step_day(self, amount):
        if self.section == "일자별 업무":
            try:
                target = (self.selected_day or today()) + timedelta(days=amount)
            except OverflowError:
                return
            if not self._in_view_range(target):
                return
            self.selected_day = target
            self._day_auto, self._day_picked_on = False, today()
            self.refresh()

    def calendar_request(self, action, day, amount=0):
        """A calendar key that leaves the drawn cells: go to another day/month and keep the focus there."""
        if action == "month":
            month = day.year * 12 + day.month - 1 + amount
            year, number = divmod(month, 12)
            if not 1 <= year <= 9999:
                return
            from calendar import monthrange
            target = date(year, number + 1, min(day.day, monthrange(year, number + 1)[1]))
        else:
            target = today() if action == "today" else day
        if not self._in_view_range(target):
            return
        self._focus_day = target
        self.view_month = target.replace(day=1)
        self.week_anchor = target
        self.refresh()

    def _visible_span(self):
        """First and last day the calendar draws (month view includes the grey days of the neighbours)."""
        if self.section == "달력" and self.calendar_period.currentIndex() == 1:
            monday = self.week_anchor - timedelta(days=self.week_anchor.weekday())
            return monday, monday + timedelta(days=6)
        from calendar import Calendar
        weeks = Calendar().monthdatescalendar(self.view_month.year, self.view_month.month)
        return weeks[0][0], weeks[-1][-1]

    def _install_key_hints(self):
        """Hold Ctrl, Alt or Ctrl+Alt: the controls on screen that such a key runs get a label with the key (qt_key_hints).

        빠른 입력 already prints its key inside the button, so it gets no label."""
        from .qt_key_hints import KeyHints

        hints = KeyHints(self)
        for name, control in self.navbar.buttons.items():
            identifier = shortcuts.TAB_IDS.get(name) or (shortcuts.SETTINGS_ID if name == "설정" else None)
            if identifier:
                hints.add(control, lambda identifier=identifier: self.shortcut_key(identifier))
        daily = lambda identifier: (lambda: self.shortcut_key(identifier) if self.section == "일자별 업무" else "")
        hints.add(self.prev, daily(shortcuts.DAY_PREV))
        hints.add(self.nxt, daily(shortcuts.DAY_NEXT))
        hints.add(lambda: self.task_undo_button, lambda: "Ctrl+Z")
        self.key_hints = hints

    def shortcut_key(self, identifier):
        """The key now in force for a shortcut of the registry (settings › 일반 › 단축키)."""
        return shortcuts.key_of(self.store, identifier)

    def _apply_shortcuts(self):
        """Follow a changed 단축키 setting: tab, settings and day-step keys (the tooltips follow in refresh)."""
        self.navbar.apply_keys(self.shortcut_key)
        for identifier, shortcut in self._day_step_shortcuts.items():
            key = QKeySequence(self.shortcut_key(identifier))
            if shortcut.key() != key:
                shortcut.setKey(key)

    def _sync_period_tooltips(self, daily, weekly):
        """Action + the keyboard shortcut that really exists for it (accessible names stay the plain action).

        일자별 업무: the day-step keys of the registry (a window shortcut). Calendar views: PageUp/PageDown (month) and Home
        (today) work while a calendar day cell has focus; the weekly view has no key that steps a week. 오늘 on the day list has none.
        """
        if daily:
            tips = (f"이전 날 ({shortcuts.display(self.shortcut_key(shortcuts.DAY_PREV))})",
                    f"다음 날 ({shortcuts.display(self.shortcut_key(shortcuts.DAY_NEXT))})", "오늘로 이동")
        elif weekly:
            tips = ("이전 주", "다음 주", "오늘로 이동 (달력 날짜에서 Home)")
        else:
            tips = ("이전 달 (달력 날짜에서 PageUp)", "다음 달 (달력 날짜에서 PageDown)", "오늘로 이동 (달력 날짜에서 Home)")
        for control, tip in zip((self.prev, self.nxt, self.current), tips):
            control.setToolTip(tip)

    def navigate_period(self, amount):
        if self.section == "일자별 업무":
            self._step_day(amount)
            return
        if self.section == "달력" and self.calendar_period.currentIndex() == 1:
            try:
                anchor = self.week_anchor + timedelta(weeks=amount)
            except OverflowError:
                return
            if not self._in_view_range(anchor):
                return
            self.week_anchor = anchor
            self.view_month = self.week_anchor.replace(day=1)
            self.refresh()
            return
        month = self.view_month.year*12 + self.view_month.month-1 + amount
        target = date(month//12, month%12+1, 1) if 1 <= month//12 <= 9999 else None
        if target is None or not self._in_view_range(target):
            return
        self.view_month = target
        self.refresh()

    def show_crash_notice(self):
        """One slim, non-modal banner under the navigation after an abnormal exit; it never takes focus."""
        from .crash_log import make_notice

        self.crash_notice = make_notice(self.centralWidget())
        self.centralWidget().layout().insertWidget(2, self.crash_notice)
        self.crash_notice.show()

    def diagnose(self):
        from PySide6 import __version__ as qt_version
        from . import __version__
        from . import app_paths
        from .qt_diagnosis import DiagnosisDialog, UPDATE_NOTE
        from .working_database import SCHEMA_VERSION

        newest = self.planning.latest_backup_at()
        latest = f"{newest:%Y-%m-%d %H:%M}" if newest else "아직 없음"
        extra = self.store.get_setting("additional_backup_root")
        extra_text = "없음" if not extra else extra + ("" if Path(extra).is_dir() else " · 연결 필요")
        failures = " / ".join(filter(None, (self.backup_failure, self.backup_extra_failure))) or "없음"
        default = self.preferences_panel._is_default_database(self.store)
        stored = self.store._connection.execute("PRAGMA user_version").fetchone()[0]
        details = [
            f"ScheduleHelper {__version__} · PySide6 {qt_version}",
            f"업무 저장소  {self.store.path}" + ("" if default else "  (기본 저장소가 아닙니다)"),
            f"저장 형식  {stored or '기록 없음'} (이 앱 {SCHEMA_VERSION})",
            *app_paths.describe(),
            f"자동 백업  {self.planning.backup_directory}\n최근 자동 백업  {latest}\n추가 백업 폴더  {extra_text}\n백업 상태  {failures}",
            UPDATE_NOTE,
        ]
        dialog = DiagnosisDialog(self, details, self.store.path)
        dialog.exec()
        dialog.deleteLater()

    def go_today(self):
        self.week_anchor = today()
        self.view_month = today().replace(day=1)
        self.selected_day = today()
        self._day_auto, self._day_picked_on = self.section == "일자별 업무", None
        self.refresh()

    def _refresh_must_wait(self):
        """A menu, a modal dialog or a card drag runs its own event loop on top of the widgets that refresh() rebuilds
        (the board cards, the day list, the panel rows): deleting them there is a use-after-free in Qt (CH-01)."""
        from .qt_board import drag_active

        return (QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None
                or drag_active())

    def refresh(self, *_):
        if self.store.closed or self._workspace_reset_active:
            return
        if self._refresh_must_wait():
            retry = getattr(self, "_refresh_retry", None)
            if retry is None:
                retry = self._refresh_retry = QTimer(self)
                retry.setSingleShot(True)
                retry.setInterval(250)
                retry.timeout.connect(self.refresh)
            if not retry.isActive():
                retry.start()  # the redraw follows as soon as the menu / dialog / drag has ended
            return
        if getattr(self, "_refreshing", False):
            self._refresh_again = True  # a handler called refresh() while it ran: once more afterwards, never nested
            return
        self._refreshing = True
        try:
            self._refresh_now()
        finally:
            self._refreshing = False
        controller = getattr(self, "sync_controller", None)
        if controller is not None:
            controller.note_refresh()
        if getattr(self, "_refresh_again", False):
            self._refresh_again = False
            QTimer.singleShot(0, self, self.refresh)

    def _apply_academic_tab(self):
        """설정 "show_academic" (missing = shown): hide or restore the 학사 일정 tab; the calendar and dashboard keep the events.

        Only the switch itself moves the user: turning the tab off while on that page goes to 통합 현황.
        A later explicit navigate("학사 일정") still opens the page (its tab shows while it is current)."""
        hidden = self.store.get_setting("show_academic", "1") == "0"
        if hidden == getattr(self, "_academic_tab_hidden", False):
            return
        self._academic_tab_hidden = hidden
        if hidden and self.section == "학사 일정":
            self.section = "통합 현황"
        self.navbar.set_hidden("학사 일정", hidden)

    def _refresh_now(self):
        self._apply_academic_tab()
        if self.dialog is not None and self.dialog.isVisible():
            self.dialog.sync_source_state()
        now = datetime.now(KST)
        occurrences = self.planning.refresh_today() if self.runtime else (0, 0)
        tasks = self.store.tasks()
        signature = tuple((t["id"],t["completed_utc"],t["title"],t["category"]) for t in tasks if t["completed_utc"])
        if self.runtime and signature != self.habit_signature:
            self.planning.refresh_habits()
            self.habit_signature = signature
        if self.runtime:
            self._schedule_backup(now)
        show_inbox = self.section == "미처리 자료함"
        sources = self.store.sources(include_dismissed=show_inbox)
        active = [t for t in tasks if t["status"] not in ("완료","끝남")]
        term = self.search.text().strip().casefold()
        categories = [row["name"] for row in self.store.categories()]
        categories.extend(sorted({t["category"] for t in tasks if t["category"]} - set(categories) - {""}))
        current_category = self.category.currentData()
        meta = getattr(self, "metadata_settings", None)
        if meta is not None and (meta.categories_section.isVisible() or meta.habits_section.isVisible()):
            meta.refresh_if_changed()  # the AI app may have changed the 업무 구분 list
        # Open forms (빠른 입력 popup) follow a 구분/습관 change made by another process (MCP) too, whether or not the
        # settings page is open (SW-08).
        metadata_state = repr((self.store.categories(include_archived=True), self.store.work_habits()))
        previous_state, self._metadata_state = getattr(self, "_metadata_state", None), metadata_state
        if previous_state is not None and previous_state != metadata_state:
            from .metadata_bus import notify

            notify()
        if categories != [self.category.itemData(i) for i in range(1, self.category.count())]:
            self.category.blockSignals(True)
            self.category.clear()
            self.category.addItem("전체 구분","")
            for name in categories:
                self.category.addItem(name, name)
            self.category.setCurrentIndex(max(0, self.category.findData(current_category)))
            self.category.blockSignals(False)
        visible = [t for t in tasks if term in t["title"].casefold() and
                   (not self.category.currentData() or t["category"] == self.category.currentData())]
        panel_tasks = (self.runtime.refresh(tasks, new_occurrences=sum(occurrences)) if self.runtime else
                       decorate_tasks(tasks, read_workday_calendar(self.store), now))
        overdue = {task["id"]: task["deadline_status"] for task in panel_tasks if task["deadline_overdue"]}
        self._overdue = overdue
        from .academic_calendar import display_settings
        from .academic_events import AcademicEvents
        from .operations import calendar_entries
        span = self._visible_span()
        self._academic = AcademicEvents(self.store).events(today=today())  # 학사 일정: never hidden by the 검색·구분 filter
        self._academic_display = display_settings(self.store)
        dates = calendar_entries(self.store, self.planning, self.view_month.year, tasks, today(), span=span,
                                 academic_events=self._academic)
        visible_ids = {task["id"] for task in visible}
        self._dates_all = dates
        self.dates = {day: [entry for entry in entries
                            if entry[2] is None or isinstance(entry[2], str) or entry[2] in visible_ids]
                      for day, entries in dates.items()}
        starts = {ident: day for day, entries in dates.items()
                  for kind, _, ident in entries if kind == "권장 착수"}
        for day, entries in dates.items():
            for kind, _, ident in entries:
                if kind == "습관 착수":
                    starts.setdefault(ident, day)
        from .confirmations import entries
        self.review_items = entries(self.store)
        review_count = len(self.review_items)
        pending_count = sum(r["state"]=="pending" for r in sources)
        self.navbar.set_count("확인함", review_count)
        self.navbar.set_count("미처리 자료함", pending_count)
        self.refresh_tray_summary(review_count, pending_count)
        self.navbar.set_current(self.section)
        self.stamp.setText(f"{now.month}월 {now.day}일({'월화수목금토일'[now.weekday()]}) {now:%H:%M}")
        self.title.setText(self.section)
        late_count = sum(task["id"] in overdue for task in active)
        today_count = sum(task["due"] == today().isoformat() and task["id"] not in overdue for task in active)
        summary = ""
        if self.section == "통합 현황":
            pieces = [f"미완료 {len(active)}", f"마감 초과 {late_count}", f"오늘 마감 {today_count}"]
            counts = (len(active), late_count, today_count)
            if hidden_on_board := sum(not t.get("category_board", True) for t in active):
                pieces.append(f"진행판에서 숨긴 구분 {hidden_on_board}건")
                counts += (hidden_on_board,)
            plain_pieces = list(pieces)
            summary = "  ·  ".join(f'<span style="color:{theme.mix('ink_muted', 'surface', 0.3)}">{text}</span>' if not count else text
                                   for text, count in zip(pieces, counts))
        else:
            plain_pieces = []
        from .workspace_reset import cleanup_pending

        reset_cleanup_waiting = cleanup_pending(self.store)
        self.preferences_panel.reset_cleanup.setVisible(reset_cleanup_waiting)
        if self.preferences_panel.reset_cleanup_hint is not None:
            self.preferences_panel.reset_cleanup_hint.setVisible(reset_cleanup_waiting)
        self._refresh_settings_status(reset_cleanup_waiting)
        from html import escape
        if reset_cleanup_waiting:
            summary = "    ·    ".join(filter(None, (summary, "원본 사본 정리 대기 · 설정의 문제 해결에서 다시 시도")))
            plain_pieces.append("원본 사본 정리 대기 · 설정의 문제 해결에서 다시 시도")
        for notice in (self.backup_failure, self.backup_extra_failure):
            if notice:
                summary = "    ·    ".join(filter(None, (summary, escape(notice, quote=False))))
                plain_pieces.append(notice)
        self.summary.setText(summary)
        self.summary.setAccessibleName("  ·  ".join(plain_pieces))
        self._sync_academic_line()
        self.reference_settings.setVisible(self.section in ("브리핑","달력","학사 일정"))
        self.refresh_agent_chip()
        self.check_agent_notices()
        if self.runtime and self.tray:
            from .reference_notices import claim_notices
            notices = claim_notices(self.store, now)
            if notices:
                self.reference_queue.extend(notices)
                self.update_reference_button()
                from .reference_notices import toast_text
                message = toast_text(notices, today(), {"overdue": late_count, "today": today_count})
                if self.overlay:
                    self.overlay.supersede_tray_message()  # the next click belongs to this notice, not to a reminder
                self._toast("업무 비서", message)
        self.month_title.setText(f"{self.view_month.year}년 {self.view_month.month}월")
        show_cal = self.section in ("달력","통합 현황")
        weekly = self.section == "달력" and self.calendar_period.currentIndex() == 1
        self.calendar_period.setVisible(self.section == "달력")
        daily = self.section == "일자별 업무"
        for control, name in ((self.prev, "이전 날" if daily else "이전 주" if weekly else "이전 달"),
                              (self.nxt, "다음 날" if daily else "다음 주" if weekly else "다음 달")):
            control.setAccessibleName(name)
        self._apply_shortcuts()
        self._sync_period_tooltips(daily, weekly)
        if weekly:
            monday = self.week_anchor - timedelta(days=self.week_anchor.weekday())
            self.month_title.setText(f"{day_label(monday, today())} – {day_label(monday + timedelta(days=6), today())}"
                                     f" · {week_of_month_label(monday)}")
        show_board = self.section in ("업무 진행판","통합 현황")
        self.cal.setVisible(show_cal)
        self.board.setVisible(show_board)
        self.board_title.setVisible(show_board and self.section == "통합 현황")
        self.category.setVisible(show_cal or show_board or self.section in ("일자별 업무", "브리핑"))
        in_title = self.section in ("브리핑", "업무 진행판")  # these pages have no month/day controls, so the filters share the title row
        if in_title != self._filters_in_title:
            (self._title_bar if not in_title else self._tools_layout).removeWidget(self._filters)
            if in_title:
                self._title_bar.insertWidget(self._title_bar.indexOf(self.reference_settings), self._filters)
            else:
                self._tools_layout.addWidget(self._filters)
            self._filters_in_title = in_title
        show_plan = self.section in ("연간 업무", "업무 기록")
        self.plan_panel.setVisible(show_plan)
        self.settings_area.setVisible(self.section == "설정")
        self.academic_panel.setVisible(self.section == "학사 일정")
        if self.section == "학사 일정":
            self.academic_panel.refresh(self._academic)
        self.search.setVisible(self.section in ("일자별 업무","업무 진행판","통합 현황","달력","브리핑"))
        self._filters.setVisible(not (self.category.isHidden() and self.search.isHidden()))
        self.search_hint.setVisible(bool(self.search.text().strip())
                                    and self.section in ("통합 현황", "달력", "일자별 업무"))
        if show_plan:
            self.plan_panel.refresh()
        self.entries.setVisible(self.section in ("일자별 업무","브리핑","확인함"))
        self.inbox.setVisible(show_inbox)
        if show_inbox:
            self.refresh_inbox(sources)
        for w in (self.prev,self.nxt,self.current,self._period_group):
            w.setVisible(show_cal or daily)
        self.month_title.setVisible(show_cal)
        self._day_escape.setEnabled(daily)
        if show_cal:
            self.draw_calendar(overdue)
        if show_board:
            self.draw_board(visible, overdue)
        if self.entries.isVisible() or not (show_cal or show_board):
            kept = self._current_review_key()
            self.entries.blockSignals(True)
            self.entries.clear()
            if self.section == "일자별 업무":
                from .task_semantics import deadline_note

                if self.selected_day is None or (self._day_auto and self.selected_day != today()):
                    self.selected_day, self._day_auto, self._day_picked_on = today(), True, None
                self.title.setText(f"{schedule_date(self.selected_day, today())} 업무")
                by_id = {task["id"]: task for task in tasks}
                for kinds, caption, ident in self._merge_day_entries(self.dates.get(self.selected_day.isoformat(), ()), by_id):
                    action = ("tab/repeat" if kinds[0] == "반복 예정" else "academic/" + self.selected_day.isoformat()
                              if isinstance(ident, str) else "tab/annual")
                    note = self._day_note_merged(kinds, by_id.get(ident), overdue.get(ident, ""))
                    mark = " \U0001F517" if (by_id.get(ident) or {}).get("links") else ""  # the task has links
                    self.add_row(self.entries, caption+mark+"\n"+note, ident if isinstance(ident, int) else action)
                from .academic_calendar import daily_rows, shown
                for event, note in daily_rows(shown(self._academic, self._academic_display, "calendar"),
                                              self.selected_day, today()):  # a period appears on its first and last day and today
                    self.add_row(self.entries, event["title"] + "\n" + note, "academic/" + event["start"])
                self.empty_note.setText("이 날 할 일이 없습니다")
            elif self.section == "브리핑":
                from .academic_calendar import shown
                from .briefing import briefing_plan

                academic_today = shown(self._academic, self._academic_display, "briefing")
                chosen = self.category.currentData()
                active = [t for t in active if not chosen or t["category"] == chosen]  # the 구분 box is shown here too
                recommended = {ident for kind, _, ident in self._dates_all.get(today().isoformat(), ())
                               if kind in ("권장 착수", "습관 착수") and isinstance(ident, int)}
                lines = briefing_plan(active, {k: v for k, v in overdue.items() if k in {t["id"] for t in active}},
                                      today(), academic_today, term=term, recommended=recommended,
                                      review_kinds=[row["kind"] for row in self.review_items], pending=pending_count,
                                      ai_changes=self._recent_ai_changes(), opened=frozenset(self._briefing_open))
                for line in lines:
                    if line[0] == "row":
                        self.add_row(self.entries, line[2] + "\n" + line[3], line[1])
                    elif line[0] == "heading":
                        _, key, text, collapsed = line
                        if collapsed is None:
                            self.add_heading(self.entries, text)
                        else:  # a folding section: click or Enter opens and closes it
                            self.add_heading(self.entries, text + (" · 눌러서 펼치기" if collapsed else " · 눌러서 접기"), toggle="briefing/toggle/" + key)
                    else:
                        self.add_heading(self.entries, line[-1], {"summary": "summary", "sub": "sub", "note": "note"}[line[0]])
                self.empty_note.setText("오늘 확인할 일이 없습니다")
            else:
                if self.section == "확인함":
                    for idx, row in enumerate(self.review_items):
                        title = (row["title"] or row["caption"]).splitlines()[0]
                        caption_text = row["caption"]
                        if caption_text.startswith(title):  # "업무 데이터 초기화" / "업무 데이터 초기화 확인" said the same thing twice
                            caption_text = caption_text[len(title):].strip(" ·") or "확인 요청"
                        caption = " · ".join(filter(None, (caption_text, row["category"])))
                        self.add_row(self.entries, title + "\n" + caption, f"review/{idx}")
                    self.empty_note.setText("확인할 항목이 없습니다")
            self.entries.blockSignals(False)
            self._restore_review_selection(kept)
        self.empty_note.sync(self.section in ("일자별 업무", "브리핑", "확인함") and not self.entries.count())
        self.day_notice.setVisible(daily and not self._day_auto and self._day_picked_on is not None
                                   and self._day_picked_on != today() and self.selected_day != today())
        if self.section != "확인함":
            self.review_actions.show_item(None)
        if self.overlay:
            self.overlay.set_queue_counts(review_count, pending_count)
            self.overlay.today_source = today
            self.overlay.sync_academic(*self._panel_academic_line())
            self.overlay.update([dict(task, recommended_start=task.get("recommended_start") or starts.get(task["id"]))
                                 for task in panel_tasks])
        self._sync_day_popup()

    def _panel_academic_line(self):
        """The always-on panel's one 학사 일정 line (설정 › 학사 일정): what is in progress today, per the saved choices."""
        from .academic_calendar import panel_line, shown

        return panel_line(shown(self._academic, self._academic_display, "panel"), today(), self._academic_display["panel_mode"])

    def _sync_academic_line(self):
        """통합 현황: one line under the numbers for the 학사 일정 in progress today and those starting within a week."""
        from .academic_calendar import shown, status_line

        text, lines = ("", [])
        if self.section == "통합 현황":
            text, lines = status_line(shown(self._academic, self._academic_display, "dashboard"), today())
        self.academic_line.setText(text)
        self.academic_line.setToolTip("\n".join(lines))
        self.academic_line.setAccessibleName(text)
        self.academic_line.setAccessibleDescription("\n".join(lines) + ("\n" if lines else "") + "학사 일정에서 보기")
        self.academic_line.setVisible(bool(text))

    def open_academic_event(self, event_id):
        """A 학사 일정 row opened (double click / Enter): its edit dialog."""
        from .qt_academic import edit_event

        edit_event(self, event_id)

    def open_academic_screen(self, day=None, event_id=None):
        """The place a 학사 일정 line or row leads to: the 학사 일정 tab, showing only what is on ``day`` (today when not given)."""
        self.navigate("학사 일정")
        self.academic_panel.focus_day(day or today())
        self.academic_panel.refresh(self._academic)
        if event_id is not None:
            self.academic_panel.select_event(event_id)

    def show_academic_today(self):
        """The panel's 학사 일정 line: the window with the 학사 일정 tab filtered to today."""
        self.open_academic_screen()
        self.open_dashboard()

    def show_calendar_day(self, day):
        """The 학사 일정 tab's 달력에서 보기: the calendar on that day."""
        self.selected_day, self.view_month, self.week_anchor = day, day.replace(day=1), day
        self.navigate("달력")

    def add_academic_event(self, day=None):
        from .qt_academic import add_event

        add_event(self, day)

    def show_academic_menu(self, event_id, point):
        """Right click on a calendar band or one-day chip."""
        from .qt_academic import event_menu
        from .qt_task_menu import _run

        menu = event_menu(self, event_id, self)
        if menu is not None:
            _run(menu, point)

    def academic_changed(self, text, mark, refresh=True):
        """An action on 학사 일정 finished: say what happened (tab line, status bar) and offer to take it back."""
        self.academic_panel.set_result(text, mark)
        self.statusBar().showMessage(text, 8000)
        self.statusBar().show()
        if mark is not None:
            self._offer_academic_undo(text, mark)
        if refresh:
            self.refresh()

    def _offer_academic_undo(self, text, mark):
        """A 변경 취소 button in the status bar for the last 학사 일정 change (the tab's 되돌리기 keeps it afterwards)."""
        bar = self.statusBar()
        previous = self._academic_undo_button
        if previous is not None:
            bar.removeWidget(previous)
            previous.deleteLater()
        action = QPushButton("학사 일정 변경 취소")
        action.setObjectName("academic.statusUndo")
        action.setToolTip(text)
        self._academic_undo_button = action
        bar.addPermanentWidget(action)

        def hide():
            if self._academic_undo_button is action:
                self._academic_undo_button = None
                bar.removeWidget(action)
                action.deleteLater()
                if getattr(self, "task_undo_button", None) is None:
                    bar.hide()

        def undo():
            hide()
            self.academic_panel.undo()

        action.clicked.connect(undo)
        QTimer.singleShot(15000, bar, hide)

    def _current_review_key(self):
        item = self.entries.currentItem() if self.section == "확인함" else None
        ident = item.data(Qt.UserRole) if item else None
        if isinstance(ident, str) and ident.startswith("review/") and int(ident.split("/")[1]) < len(self.review_items):
            row = self.review_items[int(ident.split("/")[1])]
            return row["kind"], row["target"], row["title"]
        return None

    def _restore_review_selection(self, kept):
        fallback, self._review_fallback_row = self._review_fallback_row, None
        if self.section != "확인함" or not self.entries.count():
            self._sync_review_actions()
            return
        row = next((i for i, r in enumerate(self.review_items) if kept == (r["kind"], r["target"], r["title"])), None)
        if row is None and fallback is not None:
            row = min(fallback, self.entries.count() - 1)
        if row is not None:
            self.entries.blockSignals(True)
            self.entries.setCurrentRow(row)
            self.entries.blockSignals(False)
        self._sync_review_actions()

    def _sync_review_actions(self, force=False):
        review = None
        if self.section == "확인함":
            item = self.entries.currentItem()
            ident = item.data(Qt.UserRole) if item else None
            if isinstance(ident, str) and ident.startswith("review/") and int(ident.split("/")[1]) < len(self.review_items):
                review = self.review_items[int(ident.split("/")[1])]
        self.review_actions.show_item(review, force=force)

    def _review_action_done(self, message):
        from .qt_review_actions import STALE

        self._review_fallback_row = max(0, self.entries.currentRow())
        self.refresh()
        self._sync_review_actions(force=message == STALE)
        self.review_actions.set_status(message)

    @staticmethod
    def add_heading(widget, text, kind=True, toggle=None):
        """A heading line; ``toggle`` (an id) makes it selectable so that Enter or a click can fold the section below."""
        from .qt_work_list import HEADING_ROLE

        item = QListWidgetItem(text)
        item.setData(HEADING_ROLE, kind)
        flags = Qt.ItemFlag.ItemIsEnabled
        if toggle is not None:
            item.setData(Qt.ItemDataRole.UserRole, toggle)
            flags |= Qt.ItemFlag.ItemIsSelectable
        item.setFlags(flags)
        widget.addItem(item)

    def _recent_ai_changes(self):
        """[(task id or None, title, note)] the AI app changed in the last week and that can still be undone, newest first."""
        from .briefing import AI_CHANGE_DAYS
        from .command_store import CommandService

        existing = {task["id"] for task in self.store.tasks()}
        first = today() - timedelta(days=AI_CHANGE_DAYS)
        rows = []
        for item in CommandService(self.store).task_change_history(limit=300):
            if item.get("actor") != "agent" or item["closed"]:
                continue
            try:
                moment = datetime.fromisoformat(item["at_utc"]).astimezone(KST)
            except ValueError:
                continue
            if moment.date() >= first:
                rows.append((item["task_id"] if item["task_id"] in existing else None, item["title"],
                             f"{item['event']} · {moment.month}/{moment.day} {moment:%H:%M}"))
        return rows

    def _toggle_briefing_section(self, key):
        self._briefing_open.symmetric_difference_update({key})
        self.refresh()
        ident = "briefing/toggle/" + key
        for index in range(self.entries.count()):
            if self.entries.item(index).data(Qt.ItemDataRole.UserRole) == ident:
                self.entries.setCurrentRow(index)
                break

    def _entry_clicked(self, item):
        ident = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(ident, str) and ident.startswith("briefing/toggle/"):
            self._toggle_briefing_section(ident.rsplit("/", 1)[1])

    @staticmethod
    def add_row(widget, title, identifier):
        item = QListWidgetItem(title)
        item.setToolTip(title)
        item.setData(Qt.ItemDataRole.UserRole,identifier)
        widget.addItem(item)

    def draw_calendar(self, overdue):
        from .qt_board import CalendarDay, fill_calendar

        focused = QApplication.focusWidget()
        focused_day = self._focus_day or (focused.day if isinstance(focused, CalendarDay) and focused.parent() is self.cal else None)
        self._focus_day = None
        reset(self.grid)
        hidden = {task["id"] for task in self.store.tasks() if not task.get("category_calendar", True)}
        closed = frozenset(task["id"] for task in self.store.tasks()
                           if task.get("completed_utc") or task.get("status") in ("완료", "끝남", "취소", "보관"))
        calendar_dates = {day: [entry for entry in entries if entry[2] not in hidden] for day, entries in self.dates.items()}
        categories = {task["id"]: (task["category"], task["category_color"]) for task in self.store.tasks()
                      if task.get("category") and task.get("category_color")}
        from .academic_calendar import color_of, is_period, shown
        academic = shown(self._academic, self._academic_display, "calendar")
        colors = self._academic_display["colors"]
        chip_kinds = {f"academic:{event['id']}": (event["kind"], color_of(event["kind"], self._academic_display))
                      for event in academic if not is_period(event)}
        calendar_dates = {day: [entry for entry in entries if entry[0] != "학사" or entry[2] in chip_kinds]
                          for day, entries in calendar_dates.items()}
        cells = fill_calendar(self.grid, self.view_month, today(), self.selected_day, calendar_dates, overdue, self.show_day_tasks,
                              week_anchor=self.week_anchor if self.section == "달력" and self.calendar_period.currentIndex() == 1 else None,
                              closed=closed, request=self.calendar_request, stop=focused_day, categories=categories,
                              open_task=self.open_calendar_task, periods=[event for event in academic if is_period(event)],
                              academic=chip_kinds, colors=colors, academic_menu=self.show_academic_menu,
                              holidays=holiday_labels(read_workday_calendar(self.store), *self._visible_span()))
        if focused_day in cells:
            cell = cells[focused_day]
            cell.show()
            cell.setFocus()

    @staticmethod
    def _day_note(kind, task, overdue_text=""):
        """The second line of a day entry (일자별 업무 list and the day popup)."""
        from .task_semantics import deadline_note

        if kind == "마감" and task:
            if task["completed_utc"] or task["status"] in ("완료", "끝남"):
                return "끝남 · 마감 " + schedule_date(task["due"], today(), task.get("due_time"))
            note = deadline_note(task, today(), overdue_text)
            return note if note.startswith("마감 초과") else "마감 " + note
        return kind

    @staticmethod
    def _merge_day_entries(entries, by_id):
        """One row per task and day: ``[(kinds, caption, ident)]``. Entries of the same task (마감 + 권장 착수 on one day, ...)
        become one row listing every kind; entries without a task (학사, 예상, 반복 예정) stay as they are."""
        merged, groups = [], {}
        for kind, caption, ident in entries:
            if isinstance(ident, int) and not isinstance(ident, bool) and ident in by_id:
                if ident in groups:
                    group = groups[ident]
                    if kind not in group[0]:
                        group[0].append(kind)
                    if kind == "마감":
                        group[1] = caption
                    continue
                groups[ident] = group = [[kind], caption, ident]
                merged.append(group)
            else:
                merged.append([[kind], caption, ident])
        return [(tuple(kinds), caption, ident) for kinds, caption, ident in merged]

    @classmethod
    def _day_note_merged(cls, kinds, task, overdue_text=""):
        """The second line of a merged day row: badges [마감] · [착수] · [반복] (only those that apply)."""
        kinds = list(kinds)
        closed = bool(task) and bool(task["completed_utc"] or task["status"] in ("완료", "끝남"))
        if closed and "마감" in kinds:  # a finished task is one 끝남 row: the 착수 hint no longer matters
            kinds = [kind for kind in kinds if kind not in ("권장 착수", "습관 착수")]
        if len(kinds) == 1 or not task:
            return cls._day_note(kinds[0], task, overdue_text)
        recurring = task.get("deadline_source") == "recurrence"
        parts, start_seen = [], False
        for kind in kinds:
            if kind == "마감":
                text = cls._day_note("마감", task, overdue_text)
                text = text.removesuffix(" · 반복 규칙") if recurring else text
                parts.insert(0, text if closed else "[마감] " + text.removeprefix("마감 "))
            elif kind in ("권장 착수", "습관 착수"):
                if not start_seen:
                    parts.append("[착수]")
                start_seen = True
            else:
                parts.append(f"[{kind}]")
        if recurring:
            parts.append("[반복]")
        return " · ".join(parts)

    def day_rows(self, day, *, unfiltered=False):
        """What the calendar cell of ``day`` shows, as rows for the day popup (``unfiltered``: ignoring 검색 and 구분)."""
        by_id = {task["id"]: task for task in self.store.tasks()}
        hidden = {ident for ident, task in by_id.items() if not task.get("category_calendar", True)}
        rows = []
        from .academic_calendar import color_of, day_events, shown
        for event, subtitle in day_events(shown(self._academic, self._academic_display, "calendar"), day, today()):
            rows.append({"id": None, "academic": event["id"], "title": event["title"], "subtitle": subtitle, "status": "",
                         "category": "", "color": color_of(event["kind"], self._academic_display)})
        source = getattr(self, "_dates_all", self.dates) if unfiltered else self.dates
        for kinds, caption, ident in self._merge_day_entries(source.get(day.isoformat(), ()), by_id):
            if ident in hidden or kinds[0] == "학사":  # the academic events were listed above (all of them, periods too)
                continue
            task = by_id.get(ident)
            note = self._day_note_merged(kinds, task, self._overdue.get(ident, ""))
            if task:
                status = "끝남" if task["completed_utc"] or task["status"] in ("완료", "끝남") else task["status"]
                clock = task.get("due_time") or ""
                parts = [note, clock if clock and clock not in note and "마감" in kinds else "",
                         "" if status == "끝남" and note.startswith("끝남") else status]  # the note already says 끝남 (SW-07)
                subtitle = " · ".join(dict.fromkeys(part for part in parts if part))
            else:
                status, subtitle = "", note
            rows.append({"id": ident if task else None, "title": caption, "subtitle": subtitle, "status": status,
                         "category": (task or {}).get("category") or "", "color": (task or {}).get("category_color"),
                         "links": bool((task or {}).get("links"))})
        return rows

    def show_day_tasks(self, day):
        """A click on the empty part of a calendar day (or Enter on it): the day's task list popup."""
        self.selected_day = day
        self._day_auto, self._day_picked_on = False, today()
        self._focus_day = day
        self.refresh()
        from .qt_day_popup import DayTasksDialog

        if self.day_popup is None:
            self.day_popup = DayTasksDialog(self)
        self._popup_all = False
        self._fill_day_popup(day)
        self.day_popup.show()
        self.day_popup.raise_()
        self.day_popup.activateWindow()

    def _sync_day_popup(self):
        popup = self.day_popup
        if popup is not None and popup.isVisible() and popup.day is not None:
            self._fill_day_popup(popup.day)

    def _fill_day_popup(self, day):
        """The popup follows the 검색·구분 filter like the calendar, and says so (with the hidden count) instead of silently."""
        shown = self.day_rows(day)
        everything = self.day_rows(day, unfiltered=True)
        hidden = len(everything) - len(shown)
        filtering = bool(self.search.text().strip() or self.category.currentData())
        if getattr(self, "_popup_all", False) and filtering:
            self.day_popup.show_day(day, everything, hidden=hidden, showing_all=True)
        else:
            self.day_popup.show_day(day, shown, hidden=hidden if filtering else 0)

    def set_day_popup_all(self, value):
        self._popup_all = bool(value)
        if self.day_popup is not None and self.day_popup.day is not None:
            self._fill_day_popup(self.day_popup.day)

    def open_calendar_task(self, day, ident):
        """A click on a task's chip in a calendar cell: its detail popup (an entry without a task opens the day list)."""
        if any(task["id"] == ident for task in self.store.tasks()):
            self.select_task(ident)
            self.detail(ident)
        else:
            self.show_day_tasks(day)

    def register_on_day(self, day):
        """The day popup's 이 날짜로 등록…: the 빠른 입력 popup with the date filled in (same registration and undo)."""
        return self.open_quick_entry(due=day.isoformat())

    def move_board_task(self, ident, state):
        """A card dropped on a board lane: the same change as the task menu (qt_task_menu.move_task)."""
        from .qt_task_menu import move_task

        self.select_task(ident)
        move_task(self, ident, state)
        # The redraw gives the keyboard focus back to the lane the card came from, which would select that lane's
        # first card: put the selection and the focus on the moved card (or on where it stayed).
        for rows in self._dashboard_board_rows.values():
            for index in range(rows.count()):
                if rows.item(index).data(Qt.ItemDataRole.UserRole) == ident:
                    rows.setCurrentRow(index)
                    rows.setFocus()
        self.select_task(ident)

    def day(self,day):
        self.selected_day = day
        self._day_auto, self._day_picked_on = False, today()
        self.navigate("일자별 업무")

    def draw_board(self, tasks, overdue):
        from .qt_board import make_lane
        from .qt_task_menu import install as install_task_menu

        current = today()
        earliest = current - timedelta(days=6)
        previous = getattr(self, "_dashboard_board_rows", {})
        positions = {state: (rows.verticalScrollBar().value(), rows.hasFocus()) for state, rows in previous.items()}
        self._dashboard_board_rows = {}
        reset(self.board_grid)
        progress = self.store.work_group_progress()
        archived = self.store.work_group_archived()
        tasks = [dict(task, group_progress=progress.get(task.get("group_id")), group_archived=archived.get(task.get("group_id"), 0))
                 for task in tasks if task.get("category_board", True)]
        from .task_semantics import board_order

        for state in STATES:
            group = [task for task in tasks if ("끝남" if task["status"] == "완료" else task["status"]) == state]
            if state == "끝남":
                group = [task for task in group if task["completed_utc"] and
                         datetime.fromisoformat(task["completed_utc"]).astimezone(KST).date() >= earliest]
                group.sort(key=lambda task: task["completed_utc"], reverse=True)
            else:
                group = board_order(group, set(overdue), current)
            pane, rows = make_lane(state, group, current, KST, self.task_selection, self.select_task, self.detail, overdue=overdue,
                                   wait=self.wait_task, context=lambda view: install_task_menu(view, self),
                                   move=self.move_board_task, first_task=not tasks and not self.search.text().strip() and not self.category.currentData())
            self._dashboard_board_rows[state] = rows
            self.board_grid.addWidget(pane, 1)
        self.board_grid.activate()
        for state, rows in self._dashboard_board_rows.items():
            offset, had_focus = positions.get(state, (0, False))
            if offset:
                rows.doItemsLayout()
                rows.verticalScrollBar().setValue(offset)
            if had_focus:
                rows.setFocus()

    def open_row(self,item):
        ident = item.data(Qt.UserRole)
        if ident is None:
            return
        if isinstance(ident, str) and ident.startswith("briefing/toggle/"):
            self._toggle_briefing_section(ident.rsplit("/", 1)[1])
        elif isinstance(ident, str) and ident.startswith("go/"):
            self.navigate(ident.split("/", 1)[1])
        elif isinstance(ident, str) and ident.startswith("filter/"):  # a 구분 row of the workload table: filter by it
            index = self.category.findData(ident.split("/", 1)[1])
            if index >= 0:
                self.category.setCurrentIndex(index)
        elif isinstance(ident, str) and ident.startswith("note/"):
            return
        elif isinstance(ident,str) and ident.startswith("review/"):
            review = self.review_items[int(ident.split("/")[1])]
            kind = review["kind"]
            if kind == "workspace_reset":
                self._review_workspace_reset(review["target"])
            elif kind == "annual":
                self.navigate("연간 업무")
                self.plan_panel.select_annual_review(review)
            elif kind == "academic_impact":
                self.open_academic_impact(review["target"])
            elif kind in ("waiting", "habit"):
                self.entries.setCurrentItem(item)  # the actions open below the list; no navigation away
                self._sync_review_actions()
                self.review_actions.setFocus()
            else:
                table = self.plan_panel.cancellations
                self.navigate("연간 업무")
                self.plan_panel.show_tab("annual")
                for idx in range(table.rowCount()):
                    row = table.item(idx,0).data(Qt.UserRole)
                    if row["id"]==review["target"]:
                        table.selectRow(idx)
                        break
        elif isinstance(ident,str) and ident.startswith("tab/"):
            self.navigate("연간 업무")
            self.plan_panel.show_tab(ident.split("/")[1])
        elif isinstance(ident,str) and ident.startswith("academic/"):
            self.open_academic_screen(date.fromisoformat(ident.split("/")[1]))
        elif self.section in ("일자별 업무","브리핑"):
            self.detail(ident)
        else:
            self.open_input(ident)

    def open_academic_impact(self, identifier):
        from .academic_impact import acknowledge, apply_proposal, review

        item = review(self.store, identifier)
        if item is None:
            self.refresh()
            return
        message = QMessageBox(self)
        message.setWindowTitle("학사 일정 변경 영향")
        message.setTextFormat(Qt.PlainText)
        message.setText(f"{item['title']}\n{item['event']} · {schedule_date(item['old_day'], today())} → {schedule_date(item['new_day'], today())}")
        due = schedule_with_relative(item["due"], today(), item["due_time"]) if item["due"] else "미정"
        proposal = (f"\n새 일정 기준 제안 마감 {schedule_date(item['proposed_due'], today())}"
                    if item.get("proposed_due") else "")
        message.setInformativeText(f"{item['reason']}\n현재 실제 마감 {due}{proposal}\n업무 일정 조정이 필요한지 확인하세요.")
        open_task = message.addButton("업무 상세…", QMessageBox.ActionRole)
        move = (message.addButton(f"마감을 {schedule_date(item['proposed_due'], today())}로 옮기기", QMessageBox.ActionRole)
                if item.get("proposed_due") else None)
        reviewed = message.addButton("검토 완료", QMessageBox.AcceptRole)
        cancel = message.addButton("닫기", QMessageBox.RejectRole)
        message.setDefaultButton(cancel)
        message.exec()
        if message.clickedButton() is open_task:
            self.detail(item["task_id"])
        elif move is not None and message.clickedButton() is move:
            apply_proposal(self.store, identifier)
            self.refresh()
        elif message.clickedButton() is reviewed:
            acknowledge(self.store, identifier)
            self.refresh()

    def manual(self):
        self.open_quick_entry()

    def open_quick_entry(self, due=""):
        """빠른 입력: the compact manual entry popup (업무명 · 마감 · 구분 · 중요도 · 메모). Open already: it comes forward
        (what is typed there is kept; ``due`` only fills a new popup, e.g. the day popup's 이 날짜로 등록…)."""
        if self._workspace_reset_active:
            return
        if self.entry is not None and self.entry.isVisible():
            self.entry.raise_()
            self.entry.activateWindow()
            if due and self.entry.due_text().strip() != due:
                self._offer_due(due)
            return self.entry
        if self.entry is not None and self.entry in self._hidden_with_window:
            # The main window's X hid the popup together with the window: it comes back with what was typed (SW-04);
            # it is discarded only by its own cancel / register.
            kept = self.entry
            self._hidden_with_window = [child for child in self._hidden_with_window if child is not kept]
            try:
                kept.show()
                kept.raise_()
                kept.activateWindow()
            except RuntimeError:  # already deleted: build a new one below
                self.entry = None
            else:
                if due and kept.due_text().strip() != due:
                    self._offer_due(due)
                return kept
        from .qt_common import manual_form, place_compact_popup
        closed = self.entry
        self.entry = manual_form(self, due=due, quick=True, register=self._register_quick, switch_to_paste=self._switch_to_paste)
        if closed is not None:
            closed.deleteLater()
        place_compact_popup(self.entry, self)
        self.entry.show()
        self.entry.raise_()
        self.entry.activateWindow()
        return self.entry

    def _offer_due(self, due):
        """The day popup's 이 날짜로 등록 while the popup is open: an empty or untouched date follows, a typed one is asked."""
        entry = self.entry
        current = entry.due_text().strip()
        if current and entry.due_touched():
            day = date.fromisoformat(due)
            if QMessageBox.question(entry, "직접 등록", f"마감을 {day.month}/{day.day}로 바꿀까요?",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) != QMessageBox.Yes:
                return
        entry.set_due(due)

    def undo_last_registration(self):
        """Ctrl+Z right after a registration (or any task change that still offers 변경 취소): the same undo as that button."""
        button = getattr(self, "task_undo_button", None)
        if button is None:
            return False
        button.click()
        return True

    def _panel_visible(self):
        overlay = self.overlay
        return bool(overlay is not None and any(getattr(overlay, part, None) is not None and getattr(overlay, part).isVisible()
                                                for part in ("header", "body")))

    _CHANGE_WORDS = {"등록": ("등록함", "등록"), "완료": ("완료함", "완료"), "변경": ("변경함", "변경")}

    def _tell_registered(self, title, transaction, word="등록"):
        """Neither this window nor the panel is on screen: the tray says what changed. A click on that balloon opens the
        window with 변경 취소 visible; it never undoes by itself (SW-02: undo is a deliberate button press)."""
        if self.tray is None or self.isVisible() or self._panel_visible():
            return
        self._tray_token += 1
        self._tray_undo = (transaction, self._tray_token, time.monotonic())
        self.tray.showMessage(f"{self._CHANGE_WORDS[word][0]} · 되돌리기",
                              f"{title}\n이 알림을 누르면 창이 열리고 ‘변경 취소’ 단추로 되돌릴 수 있습니다.")

    def _toast(self, title, text):
        """Any other tray message takes the balloon slot: a registration balloon is no longer what a click means."""
        self._tray_undo = None
        self.tray.showMessage(title, text)

    def _register_quick(self, fields):
        """Store the popup's task, then offer 변경 취소 on the main window and the panel."""
        from .command_store import CommandService

        task_id = self.store.add_manual(*fields[:2], actor="manual", **getattr(fields, "extra", {}))
        self.refresh()
        change = CommandService(self.store).recent_task_change(task_id)
        if change:
            self.offer_task_undo(change["transaction"])  # the bar, the panel row and (window hidden) the tray message

    def _switch_to_paste(self, title="", memo="", clipboard=False, files=()):
        """The popup hands what it holds (typed title, memo, the clipboard) to the original/capture window."""
        if not self._show_input(None):
            return
        quick = self.dialog
        merged = False
        for value, field in ((title, quick.typed), (memo, quick.memo)):
            if not value or value in field.text():
                continue
            if not field.text():
                field.setText(value)
            elif len(field.text()) + len(value) + 3 <= field.maxLength():
                field.setText(f"{field.text()} · {value}")  # the window already holds text: both are kept
                merged = True
            elif quick.add(text=value):
                merged = True
        if merged:
            quick.message.setText("빠른 입력 팝업에 적은 내용을 이 창의 기존 글에 덧붙였습니다.")
        if files:
            quick._attach_paths([Path(path) for path in files])
        if clipboard:
            quick.paste()

    def detail(self,ident):
        task = next((t for t in self.store.tasks() if t["id"]==ident), None)
        if not task:
            return
        from .qt_details import show_task
        if show_task(self,self.store,task):
            self.refresh()

    def _refresh_quick_hint(self):
        """The masthead hint, its tooltip and the tray item show the quick-input key and whether Windows gave it to us."""
        overlay = self.overlay
        key = overlay.quick_hotkey_text if overlay is not None else "Ctrl+Space"
        failed = bool(overlay is not None and overlay.quick_hotkey_failed)
        tip = f"빠른 입력 ({key})"
        if failed:
            tip += "\n다른 프로그램이 사용 중이라 업무 비서 창 안에서만 동작합니다."
        self.quick_hint.setText(key)
        self.quick_hint.setProperty("failed", failed)
        self.quick_hint.style().unpolish(self.quick_hint)
        self.quick_hint.style().polish(self.quick_hint)
        self.quick_button.setToolTip(tip)
        self.quick_button.setAccessibleDescription(key)
        self.quick_button.fit_hint()
        self.quick_hint.setToolTip(tip if failed else "")
        if self.tray_quick_action is not None:
            self.tray_quick_action.setText(f"빠른 입력\t{key}")
            self.tray_quick_action.setToolTip(tip if failed else "")
        panel = getattr(self, "preferences_panel", None)
        if panel is not None:
            panel.refresh_saved_settings()

    def open_input(self, ident=None):
        if self._workspace_reset_active:
            return
        if isinstance(ident, bool):  # a signal's checked flag, not a source
            ident = None
        self._show_input(ident)

    def _show_input(self, ident=None):
        """Show Quick Input on ``ident`` (a new blank one when None). False: open work kept the window and ``ident`` is not shown."""
        if self.dialog and self.dialog.isVisible():
            if ident is not None and self.dialog.source_id != ident:
                if self.dialog.has_work():
                    self.dialog.raise_()
                    self.dialog.activateWindow()
                    return False
                self.dialog.reject()
                if self.dialog.isVisible():
                    return False
            else:
                self.dialog.raise_()
                self.dialog.activateWindow()
                return True
        closed = self.dialog
        self.dialog = QuickInput(self.store,self,ident,voice=getattr(self,"voice",None))
        if closed is not None and closed is not self.dialog and not closed.isVisible():
            # A closed Quick Input would otherwise stay a hidden child of this window for the whole resident session.
            closed.deleteLater()
        self.dialog.finished.connect(lambda _: self.refresh_inbox())
        self.dialog.updated.connect(self.refresh)
        self.dialog.show()
        self.dialog.activateWindow()
        return True

    def refresh_inbox(self, records=None):
        if self.section != "미처리 자료함":
            return
        if records is None:
            records = self.store.sources(include_dismissed=True)
        self.inbox.refresh(records)

    def process_inbox_source(self, ident):
        record = self.store.source(ident)
        if not record or record["state"] not in ("pending", "ready", "analysing", "failed"):
            self.refresh()
            return
        if self.dialog and self.dialog.isVisible() and self.dialog.source_id != ident:
            self.dialog.reject()
            if self.dialog.isVisible():
                return
        self.open_input(ident)

    def wait_task(self, ident):
        from . import planning_ui
        from .waiting import auto_return_enabled, parse_recheck
        current = next((task for task in self.store.tasks() if task["id"] == ident), None)
        if current is None or current.get("completed_utc") or current.get("status") in ("끝남", "완료"):
            QMessageBox.information(self, "대기 재확인", "이미 끝났거나 보관된 업무입니다.")
            self.refresh()
            return
        waiting = current["status"] == "기다리는 중" and current["recheck_date"]
        answer = planning_ui.ask_wait_settings(
            self, current["recheck_date"] if waiting else (today()+timedelta(days=1)).isoformat(),
            clock=(current.get("recheck_time") or "") if waiting else "",
            auto_return=bool(waiting and auto_return_enabled(self.store._connection, ident)))
        if answer:
            value, auto_return = answer
            try:
                day, clock = parse_recheck(*value.strip().partition(" ")[::2])
                if not self.planning.set_waiting(ident, day, recheck_time=clock, auto_return=auto_return):
                    QMessageBox.information(self, "대기 재확인", "완료했거나 보관한 업무는 대기로 전환할 수 없습니다.")
                self.refresh()
            except ValueError as error:
                QMessageBox.information(self,"대기 재확인",str(error))

    def complete(self, ident):
        """Finish a task from the always-on panel. Only a 완료 확인 문구 set for this task is asked; there is no generic
        confirmation, because the panel offers 되돌리기. Returns the change transaction (to undo it), or None when the
        answer was No or nothing changed."""
        from .command_store import CommandService
        from .operations import task_plan
        from .qt_details import confirm_completion
        from .desktop_store import completion_question
        current = next((task for task in self.store.tasks() if task["id"] == ident), None)
        if current is None or current.get("completed_utc") or current.get("status") in ("끝남", "완료"):
            QMessageBox.information(self, "업무 완료", "이미 끝났거나 보관된 업무입니다.")
            self.refresh()
            return None
        question = (task_plan(self.store, ident).get("completion_check") or "").strip()
        title = current["title"]
        # Every new task is stored with the stock question "‘제목’ 업무를 완료하셨나요?": that one is not a deliberate
        # 완료 확인 문구, so only a question that differs from it is asked.
        if question and question != completion_question(title) and not confirm_completion(self, question):
            return None
        commands = CommandService(self.store)
        prior = commands.recent_task_change(ident)
        if not self.store.set_status(ident, "끝남"):
            return None
        change = commands.recent_task_change(ident)
        self.refresh()
        if change and (not prior or prior["transaction"] != change["transaction"]):
            self.offer_task_undo(change["transaction"])  # the panel, the reminder card and the menu all leave 변경 취소 here
            return change["transaction"]
        return None

    def undo_task_change(self, transaction):
        """The panel row's 되돌리기 (and the other undo paths): the 변경 취소 bar and panel row of that change go away."""
        from .command_store import CommandService

        restored = 0
        try:
            restored = CommandService(self.store).restore_transaction(transaction)
        except (OSError, ValueError, DatabaseError) as error:
            QMessageBox.warning(self, "업무 변경 복원", str(error))
        self._forget_undo_offers(transaction)
        self.refresh()
        if not restored:
            self.statusBar().showMessage("이미 되돌렸거나 되돌릴 수 있는 기록이 없습니다.", 6000)

    def _forget_undo_offers(self, transaction):
        """A change was undone: its 변경 취소 button and panel row must not stay behind and claim it can still be undone."""
        if self.task_undo_transaction == transaction:
            self.task_undo_transaction = None
            button = getattr(self, "task_undo_button", None)
            if button is not None:
                self.task_undo_button = None
                self._arm_undo_key(False)
                self.statusBar().removeWidget(button)
                button.deleteLater()
                self.statusBar().hide()
        if self.overlay is not None and hasattr(self.overlay, "forget_done_rows"):
            self.overlay.forget_done_rows(transaction)

    def _arm_undo_key(self, on):
        """The Ctrl+Z filter sees every event of the application: it exists only while a 변경 취소 is on offer."""
        app = QApplication.instance()
        if on:
            app.installEventFilter(self._undo_filter)
        else:
            app.removeEventFilter(self._undo_filter)

    def undo_shortcut(self, receiver=None):
        """Ctrl+Z (the single application handler): presses 변경 취소 for the change the bar names. A text field that has
        the focus keeps its own undo, and a modal dialog in front blocks it. True when the key was used."""
        from PySide6.QtWidgets import QAbstractSpinBox, QPlainTextEdit, QTextEdit

        if QApplication.activeModalWidget() is not None:
            return False
        text_fields = (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox)
        if isinstance(QApplication.focusWidget(), text_fields) or isinstance(receiver, text_fields):
            return False
        return self.undo_last_registration()

    def _describe_change(self, transaction):
        """(bar text, word, history row) of a logged task change: ‘보고서 제출’ 등록 취소."""
        from .command_store import CommandService

        try:
            rows = CommandService(self.store).task_change_history(limit=60)
        except (OSError, ValueError, DatabaseError):
            rows = []
        row = next((item for item in rows if item["transaction"] == transaction), None)
        if row is None:
            return "업무 변경 취소", "변경", None
        first = row["event"].split(" · ")[0]
        word = "등록" if row["event"] == "업무 등록" else "완료" if first.startswith("상태") and first.endswith(("끝남", "완료")) else "변경"
        return f"‘{row['title']}’ {word} 취소", word, row

    def closeEvent(self, event):
        """The X hides the window to the tray: popups that belong to it (day list, detail, quick entry) go with it and
        come back when the window is shown again, so no orphan stays on the screen and no typed draft is lost."""
        from .qt_day_popup import DayTasksDialog

        hidden = []
        for child in self.findChildren(QDialog):
            if child.isVisible() and (isinstance(child, DayTasksDialog) or not child.isModal()):
                child.hide()
                hidden.append(child)
        self._hidden_with_window = hidden
        super().closeEvent(event)

    def offer_task_undo(self, transaction):
        from .command_store import CommandService

        bar = self.statusBar()
        previous = getattr(self, "task_undo_button", None)
        if previous is not None:
            bar.removeWidget(previous)
            previous.deleteLater()
        label, word, row = self._describe_change(transaction)
        action = QPushButton("변경 취소")
        action.setToolTip(label)
        self.task_undo_button = action
        self.task_undo_transaction = transaction
        self._arm_undo_key(True)
        bar.addPermanentWidget(action)
        # The bar names the one change that 변경 취소 and Ctrl+Z undo (a newer change replaces it).
        bar.showMessage(f"{label} · 12초 안에 ‘변경 취소’ 단추 또는 Ctrl+Z")
        bar.show()

        def hide():
            if getattr(self, "task_undo_button", None) is action:
                self.task_undo_button = None
                self.task_undo_transaction = None
                self._arm_undo_key(False)
                bar.removeWidget(action)
                action.deleteLater()
                bar.hide()

        def undo():
            hide()
            try:
                CommandService(self.store).restore_transaction(transaction)
                if self.overlay is not None and hasattr(self.overlay, "forget_done_rows"):
                    self.overlay.forget_done_rows(transaction)
                self.refresh()
            except (OSError, ValueError, DatabaseError) as error:
                QMessageBox.warning(self, "업무 변경 복원", str(error))

        action.clicked.connect(undo)
        QTimer.singleShot(12000, bar, hide)  # long enough to notice and press 변경 취소 (or Ctrl+Z)
        # Registrations always get a panel row; any other change only when this window is hidden (SW-05): then the panel
        # row or, with nothing on screen, the tray message is the only way to see and use the undo.
        if row is not None and self.overlay is not None and hasattr(self.overlay, "offer_registration_undo") \
                and (word == "등록" or not self.isVisible()):
            text, verb = self._CHANGE_WORDS[word]
            self.overlay.offer_registration_undo(row["task_id"], row["title"], transaction, label=text, verb=verb)
        if row is not None and not self.isVisible():
            self._tell_registered(row["title"], transaction, word)

    def finish_background_jobs(self, timeout=15.0):
        """Let a running automatic backup finish and deliver its result, so that nothing still holds the database file.

        The backup thread opens the workspace file read-only and writes into ``<name>-automatic-backups`` beside it; a
        test (or an uninstaller) that deletes the folder while the thread runs fails with PermissionError on Windows.
        """
        job = self.backup_job
        if job is not None and hasattr(job, "wait"):
            job.wait(timeout)
        QApplication.processEvents()

    def _schedule_backup(self, now):
        if self.backup_job is not None or self.backup_guard.busy:
            return  # a manual backup or restore runs: the next clock tick tries again
        plan = (self.store.get_setting("automatic_backup"), self.store.get_setting("additional_backup_root"))
        if plan != self.backup_plan:
            self.backup_day = self.backup_retry_at = None
            self.backup_plan = plan
        if self.backup_retry_at is not None and now < self.backup_retry_at:
            return
        # One file per day, but replaced with the current state when the last copy is several hours old.
        due_local = (self.backup_day != now.date() or self.backup_at is None
                     or now - self.backup_at >= BACKUP_REFRESH)
        due_extra = bool(self.backup_extra_failure) and (self.backup_extra_retry_at is None or now >= self.backup_extra_retry_at)
        if not due_local and not due_extra:
            return
        from .qt_backups import BackupJob

        self.backup_guard.acquire("automatic")
        local_day = now.date()
        extra_only = not due_local

        def failed(error):
            self.backup_job = None
            self.backup_guard.release("automatic")
            self.backup_failure = "자동 백업 확인 필요 · " + error
            self.backup_retry_at = datetime.now(KST) + timedelta(minutes=5)

        try:
            job = self.backup_job = BackupJob(self)
        except Exception:
            failed("백업을 시작하지 못했습니다.")
            return

        def finished(_, error):
            self.backup_job = None
            self.backup_guard.release("automatic")
            job.deleteLater()
            if self.store.closed:
                return
            moment = datetime.now(KST)
            if error.startswith(EXTRA_BACKUP_PREFIX):
                # The local copy is safe; only the additional folder needs attention (and is retried without re-checking the local file).
                self.backup_failure = ""
                if not extra_only:
                    self.backup_day, self.backup_at = local_day, moment
                self.backup_extra_failure = "추가 백업 폴더 연결 필요" + error[len(EXTRA_BACKUP_PREFIX):]
                self.backup_extra_retry_at = moment + timedelta(minutes=30)
            elif error:
                self.backup_failure = "자동 백업 확인 필요 · " + error
                self.backup_retry_at = moment + timedelta(minutes=5)
            else:
                self.backup_failure = self.backup_extra_failure = ""
                self.backup_extra_retry_at = None
                if not extra_only:
                    self.backup_day, self.backup_at = local_day, moment
            self.backup_settings.refresh_backups()
            if not self.store.collect_attachment_objects(sweep=True) and not self.backup_failure:
                self.backup_failure = "원본 저장소 확인 필요 · 정리하지 못한 파일을 다시 확인합니다."
            self.refresh()

        job.completed.connect(finished, Qt.QueuedConnection)
        try:
            job.start(self.store.path, lambda planning: planning.daily_backup(local_day, extra_only=extra_only))
        except Exception:
            job.deleteLater()
            failed("백업을 시작하지 못했습니다.")
            self.refresh()

    def update_reference_button(self):
        self.reference_button.setVisible(bool(self.reference_queue))
        if self.reference_queue:
            kind, title, _ = self.reference_queue[0]
            caption = "브리핑 확인" if kind == "브리핑" else title
            self.reference_button.setText(caption if len(self.reference_queue) == 1
                                          else f"브리핑·학사 알림 {len(self.reference_queue)}건")

    def tray_message_clicked(self):
        """A click on the tray's message: the reminder that was shown last, else the reference notice."""
        pending = getattr(self, "_tray_undo", None)
        if pending is not None:
            transaction, _token, shown = pending
            self._tray_undo = None
            newer = getattr(self.overlay, "tray_message_at", -1e9) if self.overlay is not None else -1e9
            # Only the balloon that was shown last (and is still on screen) can be the one that was clicked. A click on it
            # opens the window with 변경 취소 offered: the undo itself is a deliberate button press (SW-02).
            if time.monotonic() - shown < 20 and newer <= shown:
                self.open_dashboard()
                if self._change_restorable(transaction):
                    self.offer_task_undo(transaction)
                return
        if self.overlay is not None and self.overlay.handle_tray_click():
            return
        self.open_reference_notice()

    def _change_restorable(self, transaction):
        from .command_store import CommandService

        try:
            return any(row["transaction"] == transaction and row["restorable"]
                       for row in CommandService(self.store).task_change_history(limit=60))
        except (OSError, ValueError, DatabaseError):
            return False

    def open_reference_notice(self):
        if not self.reference_queue:
            return
        kind, _, day = self.reference_queue.pop(0)
        self.update_reference_button()
        if kind == "학사":
            self.day(date.fromisoformat(day))
        else:
            self.navigate("브리핑")
        self.open_dashboard()

    def open_dashboard(self):
        if self._workspace_reset_active:
            return
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def tray_activated(self, reason):
        """One click opens the dashboard; the double click that follows it must not open it a second time."""
        now = time.monotonic()
        if reason == QSystemTrayIcon.Trigger:
            self._tray_opened_at = now
        elif reason == QSystemTrayIcon.DoubleClick:
            if self.isVisible() and not self.isMinimized() and now - self._tray_opened_at < 2 * QApplication.doubleClickInterval() / 1000:
                return
        else:
            return
        self.open_dashboard()

    def open_queue(self, section):
        self.navigate(section)
        self.open_dashboard()

    def attach_overlay(self, overlay):
        self.overlay = overlay
        if getattr(self, "key_hints", None) is not None and getattr(overlay, "header", None) is not None:
            # The panel never takes focus, so its hide key is shown from here while the panel is on screen.
            layer = self.key_hints.add_window(overlay.header)
            layer.add(overlay._heading, lambda: overlay.hide_hotkey_active)
        overlay.quick_hotkey_changed.connect(self._refresh_quick_hint)
        self._refresh_quick_hint()
        overlay.set_workspace(self)
        overlay.set_placement_committer(self.preferences_panel.commit_placement)
        overlay.inbox_changed.connect(self.show_inbox_count)
        overlay.refresh_inbox()

    def show_inbox_count(self, unread, pending=False):
        """The bell: 알림 N with the new alerts, a warm border while a recovery summary is waiting, the same count on the tray."""
        self._inbox_unread = unread
        button = self.inbox_button
        button.setText(f"알림 {unread}" if unread else "알림")
        pending_text = ", 확인하지 않은 복구 요약 있음" if pending else ""
        name = f"알림함, 새 알림 {unread}건{pending_text}" if unread or pending else "알림함"
        button.setAccessibleName(name)
        for key, value in (("unread", unread > 0), ("pending", bool(pending))):
            button.setProperty(key, value)
        button.style().unpolish(button)
        button.style().polish(button)
        action = getattr(self, "tray_inbox_view_action", None)
        if action is not None:
            action.setText(f"알림함 ({unread})" if unread else "알림함")
        if self.tray is not None:
            self.tray.setToolTip(self.tray_tooltip())

    def open_alert_inbox(self):
        if self.overlay:
            self.overlay.open_inbox(anchor=self.inbox_button, parent=self)


def default_path():
    from .working_database import default_database_path

    return default_database_path()


def legacy_default_path():
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ScheduleHelperSample" / "tasks.sqlite3"


def _ask_import_previous(offer):
    """The new workspace database is empty while the old location still holds tasks: True to import them."""
    from . import profile_move

    ask = QMessageBox(QMessageBox.Question, "이전 업무 가져오기",
                      f"이전 위치({offer['old']})에 업무 {offer['tasks']}건이 있습니다. 지금 쓰는 업무 DB는 비어 있습니다.\n"
                      "이전 업무를 가져올까요? 지금 DB는 백업해 둡니다.")
    ask.setTextFormat(Qt.PlainText)
    accept = ask.addButton("가져오기", QMessageBox.AcceptRole)
    ask.addButton("이대로 쓰기", QMessageBox.RejectRole)
    ask.setDefaultButton(accept)
    with qt_splash.suspended():
        ask.exec()
    answer = ask.clickedButton() == accept
    profile_move.log("import-offer", "ok", "accepted" if answer else "declined")
    return answer


@contextmanager
def _open_workspace_database(explicit, snapshot):
    from .operations import resume_startup
    from .workspace_recovery import RELEASES, startup_recovery_details

    default, legacy = default_path(), legacy_default_path()
    attempted = None
    with ExitStack() as opened:
        try:
            from . import app_paths, profile_move

            previous_root = app_paths.layout().previous_root
            answer = None
            if explicit is None and not snapshot:
                offer = profile_move.previous_data_offer(default, previous_root)
                if offer is not None:
                    answer = _ask_import_previous(offer)
            selected = opened.enter_context(working_database(default, explicit, legacy=legacy,
                                                              previous_root=previous_root, import_previous=answer))
            attempted = selected.path
            if not selected.create:
                validate_existing_workspace(selected.path)
            store = opened.enter_context(DesktopStore(selected.path, product_profile=not snapshot,
                                                       require_existing=not selected.create))
            if selected.remember_opened is not None:
                selected.remember_opened()
            resume_startup(store)
        except (OSError, ValueError, RuntimeError, DatabaseError) as error:
            if snapshot:
                raise
            opened.close()
            notice = QMessageBox(QMessageBox.Warning, "업무 저장소 열기 실패",
                                 "업무 저장소를 열지 못해 시작을 중단했습니다.\n"
                                 "세부 정보에서 DB 경로, 백업 후보, 복원에 사용할 버전을 확인할 수 있습니다.")
            notice.setTextFormat(Qt.PlainText)
            notice.setDetailedText(startup_recovery_details(error, default, legacy, explicit=explicit,
                                                             attempted=attempted))
            use_default = None
            if explicit is None and selection_broken(default):
                notice.setInformativeText("선택해 둔 업무 파일을 찾을 수 없습니다. 기본 업무 폴더의 파일은 그대로 있습니다. "
                                          "[기본 저장소로 열기]를 누르면 그 파일로 시작합니다(파일은 지우지 않습니다).")
                use_default = notice.addButton("기본 저장소로 열기", QMessageBox.AcceptRole)
            versions = notice.addButton("이전 버전 목록 열기", QMessageBox.ActionRole)
            notice.addButton(QMessageBox.Close)
            notice.setDefaultButton(use_default or QMessageBox.Close)
            with qt_splash.suspended():
                notice.exec()
            if notice.clickedButton() == versions:
                QDesktopServices.openUrl(QUrl(RELEASES))
            elif use_default is not None and notice.clickedButton() == use_default:
                try:
                    reset_selection(default)
                except (OSError, ValueError):
                    pass
                else:
                    with _open_workspace_database(explicit, snapshot) as reopened:
                        yield reopened
                    return
            yield None
            return
        yield selected, store


def install_tray(window, app):
    tray = QSystemTrayIcon(app.windowIcon(),window)
    menu = QMenu()
    menu.addAction("대시보드",window.open_dashboard)
    window.tray_review_action = menu.addAction("확인함", lambda: window.open_queue("확인함"))
    window.tray_inbox_action = menu.addAction("미처리 자료함", lambda: window.open_queue("미처리 자료함"))
    window.tray_quick_action = menu.addAction("빠른 입력", lambda: window.open_quick_entry())  # not the checked flag as ident
    window._refresh_quick_hint()
    menu.addAction("상시 패널 표시 / 숨김",window.overlay._toggle_visible)
    window.overlay.add_tray_position_menu(menu)
    window.tray_inbox_view_action = menu.addAction("알림함", window.open_alert_inbox)
    window.show_inbox_count(window.overlay.inbox_unread, window.overlay.summary_pending)
    menu.addAction("설정", lambda: window.open_queue("설정"))
    def quit_app():
        text = "종료하면 업무 알림이 멈춥니다. 종료할까요?"
        if running := window.running_work():
            text = ("지금 진행 중인 작업이 있습니다: " + ", ".join(running) + ".\n종료하면 이 작업이 중단됩니다.\n\n"
                    "종료하면 업무 알림도 멈춥니다. 그래도 종료할까요?")
        if QMessageBox.question(window,"업무 비서 종료",text)==QMessageBox.Yes:
            app.quit()
    menu.addAction("종료",quit_app)
    window.tray = tray
    if window.overlay is not None:
        window.overlay.attach_tray(tray)  # reminders use this one icon; no second icon appears
    tray.messageClicked.connect(window.tray_message_clicked)
    tray.setToolTip("업무 비서")
    window.refresh_tray_summary(*getattr(window, "_tray_counts", (0, 0)))
    tray.setContextMenu(menu)
    tray.activated.connect(window.tray_activated)
    tray.show()
    return tray


def main(argv=None):
    try:
        return _run(argv)
    finally:
        qt_splash.dispose()  # an early return or an exception must not leave the loading window behind


def _run(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path)
    parser.add_argument("--dashboard",action="store_true")
    parser.add_argument("--snapshot",choices=("dashboard","overlay","capture","settings","advanced","planning","inbox","reminder","connection","agent-notice","materials","history","setup","setup-ai","records","backup","troubleshoot","review-actions","compact"))
    parser.add_argument("--output",type=Path)
    args = parser.parse_args(argv)
    if args.snapshot and (not args.output or args.db is None or args.db.resolve() == default_path().resolve()):
        parser.error("--snapshot requires an explicit fixture --db and --output")
    app = QApplication(sys.argv[:1])
    app.setApplicationName("ScheduleHelper")
    _install_window_trace(app)
    select_theme(*_start_preferences(None, args.snapshot), app=app)  # the stored look (QSettings mirror) before any window, so the loading window can follow it
    from . import crash_log
    if crash_log.is_installed():
        crash_log.install_qt_handler()
    instance = None
    if not args.snapshot:
        from .single_instance import instance_name, notify_existing

        instance = instance_name(args.db, default_path())
        if notify_existing(instance):
            return 0  # this profile is already running (maybe only in the tray): its window comes to the front
        qt_splash.start()
    abnormal_exit = None
    if not args.snapshot and crash_log.is_installed():
        abnormal_exit = crash_log.begin_session()  # session.json "running"; the previous one still "running" with a dead pid = crash
        app.aboutToQuit.connect(crash_log.end_session)
        crash_log.apply_debug(app)
    app.setWindowIcon(QIcon(str(Path(__file__).parent / "assets" / "calendar.ico")))
    if args.snapshot == "advanced":
        from ._advanced_snapshot import check_advanced, open_advanced, seed_dark_host

        seed_dark_host(app)
    apply_theme(app)
    from .qt_overlay import OverlayController
    qt_splash.step("업무 목록을 불러오는 중…")
    with _open_workspace_database(args.db, args.snapshot) as opened:
        if opened is None:
            return 2
        selected, store = opened
        select_theme(*_start_preferences(store, args.snapshot), app=app)  # the work DB is the source of truth; before Workspace so nothing flashes
        window = Workspace(store, adopt_restored=selected.adopt)
        window.workspace_reset_completed.connect(app.quit)
        qt_splash.step("패널과 알림을 켜는 중…")
        from .qt_voice import VoiceInputController
        window.voice = VoiceInputController(window.open_input,window)
        window.attach_overlay(OverlayController(window.open_dashboard, window.open_quick_entry, window.complete, settings=store,
            open_review=lambda: window.open_queue("확인함"), open_pending=lambda: window.open_queue("미처리 자료함"),
            open_task=window.detail, wait_task=window.wait_task, undo_task=window.undo_task_change,
            open_task_day=window.show_task_day, open_overview=window.show_overview, snooze_task=window.snooze_panel_task,
            open_academic=window.show_academic_today))
        from .desktop_timing import ReminderRuntime
        window.runtime = ReminderRuntime(store,window.overlay)
        window.overlay.set_resume_callback(window.runtime.resume)
        window.refresh()
        if abnormal_exit:
            window.show_crash_notice()
        first_setup = False
        if not args.snapshot and args.db is None:
            from .onboarding import setup_needed
            first_setup = setup_needed(store)
        if not first_setup:  # first run: the setup window covers the panel, which would show for a second and step aside
            window.overlay.show()
        if not args.snapshot:
            import threading
            from . import agent_registration

            threading.Thread(target=lambda: agent_registration.repair_on_start(None if args.db is None else str(args.db)),
                             name="mcp-repair", daemon=True).start()  # keeps AI app entries pointing at this exe; never delays startup
        tray = install_tray(window, app)
        app.setQuitOnLastWindowClosed(False)
        qt_splash.finish()
        if instance is not None:
            from .single_instance import InstanceServer

            window.instance_server = InstanceServer(instance, window.open_dashboard, window, refresh=window.refresh)
            app.aboutToQuit.connect(window.instance_server.close)  # a quitting app must not accept (and swallow) a new launch
            if selected.notice:
                qt_splash.when_closed(lambda: QMessageBox.information(window if window.isVisible() else None,
                                                                      "복원 결과", selected.notice))
        if args.dashboard or not tray.isSystemTrayAvailable():
            window.show()
        if args.snapshot:
            window.show()
            target = window
            if args.snapshot == "capture":
                source = next(s for s in store.sources() if s["state"] == "pending" and s["image_count"])
                window.open_input(source["id"])
                target = window.dialog
            elif args.snapshot == "records":
                window.navigate("업무 기록")
                window.plan_panel.record_kind.setCurrentText("업무 기록")
            elif args.snapshot in ("setup", "setup-ai"):
                from .onboarding import PAGE_AGENT, PAGE_LAST, SetupWizard
                target = SetupWizard(window)
                target.setStartId(PAGE_AGENT if args.snapshot == "setup-ai" else PAGE_LAST)
                target.show()
            elif args.snapshot == "history":
                from .qt_log_import import HistoricalDraftDialog
                window.navigate("연간 업무")
                draft = next(d for d in window.planning.history_drafts() if d["file_name"])
                target = HistoricalDraftDialog(window.planning, draft, window)
                target.show()
            elif args.snapshot in ("settings", "planning"):
                window.navigate("설정" if args.snapshot == "settings" else "연간 업무")
            elif args.snapshot == "advanced":
                advanced_view = open_advanced(window)
            elif args.snapshot in ("backup", "troubleshoot"):
                window.navigate("설정")
                window.show_settings_category(args.snapshot)
            elif args.snapshot == "review-actions":
                window.navigate("확인함")
                row = next(i for i, item in enumerate(window.review_items) if item["kind"] == "waiting")
                window.entries.setCurrentRow(row)
                if not window.review_actions.body.isVisibleTo(window.review_actions):
                    app.exit(2)
            elif args.snapshot == "compact":
                window.resize(window.navbar.threshold - 120, window.height())
            elif args.snapshot == "connection":
                window.navigate("설정")
                window.show_settings_category("ai")
            elif args.snapshot == "agent-notice":
                from .agent_notice import AgentBatch, ResultNotice
                batch = AgentBatch(0, "Claude", "created", [1, 2], ["교과목 개설 신청 · 12/18 17:00", "연구비 영수증 제출 · 12/11"])
                window.show_result_notice(ResultNotice("agent", batch.title, batch.detail, 0, [("보기", lambda: None), ("되돌리기", lambda: None)], batch))
                target = window.overlay._result_card
            elif args.snapshot in ("inbox", "materials"):
                window.navigate("확인함" if args.snapshot == "inbox" else "미처리 자료함")
            elif args.snapshot == "reminder":
                task = next(t for t in store.tasks() if t["status"] == "하는 중")
                window.overlay.show_reminder(task["title"], "마감 10분 전 · 확인서를 모두 취합했나요?",
                    mode="persistent", task_id=task["id"], snooze=lambda: window.runtime.snooze(task["id"]))
                target = window.overlay._alert
            def capture():
                try:
                    if args.snapshot == "advanced":
                        check_advanced(*advanced_view)
                    elif args.snapshot == "settings":
                        from ._advanced_snapshot import check_general

                        check_general(window.preferences_panel)
                    if args.snapshot == "overlay":
                        image = window.overlay.header.grab()
                        body = window.overlay.body.grab()
                        from PySide6.QtGui import QPainter
                        composed = QPixmap(max(image.width(),body.width()),image.height()+body.height())
                        composed.fill(theme.color("bg"))
                        painter = QPainter(composed)
                        painter.drawPixmap(0,0,image)
                        painter.drawPixmap(0,image.height(),body)
                        painter.end()
                        image = composed
                    else:
                        image = target.grab()
                    app.exit(0 if image.save(str(args.output)) else 2)
                except Exception:
                    import traceback
                    traceback.print_exc()
                    app.exit(2)
            QTimer.singleShot(700,capture)
        if first_setup:
            def run_setup():
                try:
                    window.open_setup()
                finally:
                    window.overlay.show()  # the panel comes in once the setup window is done (or closed)
            qt_splash.when_closed(run_setup)
        result = app.exec()
        if getattr(window,"voice",None):
            window.voice.close()
        if window.overlay:
            window.overlay.close()
        tray.hide()
        return result


if __name__=="__main__":
    raise SystemExit(main())
