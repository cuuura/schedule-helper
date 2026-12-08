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

from PySide6.QtCore import QEvent, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QKeySequence, QPalette, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox,
    QGroupBox, QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QStyle, QSystemTrayIcon, QToolButton,
    QTextBrowser, QVBoxLayout, QWidget,
)

from .working_database import reset_selection, selection_broken, validate_existing_workspace, working_database
from .desktop_store import DesktopStore
from .display_text import day_label, schedule_date, schedule_with_relative
from .desktop_timing import decorate_tasks, holiday_labels, read_workday_calendar
from .qt_input import QuickInput, button, finish_analysis, fit_window_to_screen, heading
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
* { font-family:'Malgun Gothic','Noto Sans CJK KR',sans-serif; font-size:10pt; color:#20334c; }
QMainWindow,QDialog,QWidget#page {background:#f3f6fa;}
QFrame#rail {background:#172c47;}
QLabel#brand {color:#ffffff;font-size:15pt;font-weight:700;}
QLabel#dateStamp {color:#d8e4f1;font-size:9pt;}
QPushButton {background:#ffffff;border:1px solid #bdcbd9;border-radius:6px;padding:6px 12px;}
QPushButton:hover {background:#edf3fa;border-color:#7897b7;}
QPushButton:focus {border-color:#316ba7;background:#eaf2fe;}
QPushButton:disabled {color:#69798a;background:#edf1f5;border-color:#d8e0e8;}
QPushButton[primary="true"] {background:#245c97;color:white;border:1px solid #245c97;font-weight:700;}
QPushButton[primary="true"]:hover {background:#184a80;}
QPushButton[primary="true"]:focus {border:2px solid #122f52;}
QPushButton[primary="true"]:disabled {background:#dde5ef;color:#647488;border-color:#d4deea;}
QLabel#heading {font-size:20pt;font-weight:700;color:#172b43;}
QLabel#subhead {font-size:12pt;font-weight:700;color:#263f5b;}
QLabel#muted {color:#54667b;font-size:9pt;}
QFrame#surface,QListWidget,QTextBrowser,QTextEdit,QPlainTextEdit,QLineEdit,QComboBox,QAbstractSpinBox {background:#ffffff;color:#20334c;border:1px solid #d3dde8;border-radius:6px;}
QListWidget {padding:4px;}
QListWidget::item {padding:8px;border-bottom:1px solid #e3e9f0;}
QListWidget::item:selected {background:#e1edfa;color:#173e69;}
QLineEdit,QComboBox,QAbstractSpinBox {padding:6px 9px;selection-background-color:#275f9c;selection-color:#ffffff;}
QLineEdit:focus,QComboBox:focus,QAbstractSpinBox:focus,QTextEdit:focus,QPlainTextEdit:focus {border:1px solid #386da4;}
QLineEdit:disabled,QComboBox:disabled,QAbstractSpinBox:disabled,QTextEdit:disabled,QPlainTextEdit:disabled {background:#edf2f7;color:#566881;border-color:#d3dce6;}
QCheckBox:disabled,QRadioButton:disabled {color:#566881;}
QComboBox QAbstractItemView,QMenu {background:#ffffff;color:#20334c;selection-background-color:#245c97;selection-color:#ffffff;border:1px solid #bccddd;}
QMenu::item:selected {background:#245c97;color:white;}
QMenu::item:disabled {color:#566881;}
QToolTip {background:#fffaf0;color:#20334c;border:1px solid #bccddd;}
QLabel#material {background:#e8eff7;color:#254769;padding:10px 12px;border-radius:5px;}
QPushButton#monthArrow {font-size:12pt;font-weight:700;padding:2px 4px;}
QTabWidget::pane,QGroupBox {border:1px solid #d0dbe7;border-radius:6px;background:#fff;}
QGroupBox {margin-top:15px;padding:15px 10px 8px;}
QGroupBox::title {subcontrol-origin:margin;left:10px;padding:0 6px;font-weight:bold;color:#284967;}
QTabBar::tab {padding:7px 13px;border-bottom:2px solid transparent;background:#eef2f7;color:#445c76;}
QTabBar::tab:selected {border-bottom:2px solid #245c97;color:#1e4d7a;background:white;font-weight:700;}
QWidget#task-chat {background:white;border-left:1px solid #c9d6e4;}
QTableWidget {background:white;alternate-background-color:#f7f9fc;border:1px solid #d3dce6;border-radius:5px;selection-background-color:#dae8f8;selection-color:#193e65;}
QTableWidget::item {padding:3px 6px;border-bottom:1px solid #e6ecf2;}
QHeaderView::section {background:#eef3f8;color:#405872;border:0;border-bottom:1px solid #ccd8e5;padding:6px;font-weight:bold;}
QFrame#chatReview {background:#fffaef;border:1px solid #dfc48b;border-radius:6px;}
QTextBrowser#chatHistory {background:white;border:0;}
QFrame#quickSplit {background:#245c97;border:1px solid #245c97;border-radius:6px;}
QFrame#quickSplit QPushButton {background:transparent;color:#ffffff;border:1px solid transparent;border-radius:4px;font-weight:700;padding:5px 4px 5px 11px;}
QFrame#quickSplit QPushButton:hover {background:#2c689f;}
QFrame#quickSplit QPushButton:focus {border:1px solid #ffffff;}
QFrame#quickSplit QLabel#quickHint {background:transparent;border:0;color:#cfe0f3;font-size:8pt;padding:0 8px 0 2px;}
QFrame#quickSplit QLabel#quickHint[failed="true"] {color:#8fa9c6;font-style:italic;}
QFrame#quickSplit QToolButton {background:transparent;color:#ffffff;border:0;border-left:1px solid #5a86b6;border-radius:0;padding:6px 8px;}
QFrame#quickSplit QToolButton:hover,QFrame#quickSplit QToolButton:focus {background:#184a80;}
QFrame#quickSplit QToolButton::menu-indicator {image:none;width:0;}
QFrame#rail QPushButton[chatToggle="true"] {background:transparent;color:#ffffff;border:1px dashed #7f97b3;font-weight:700;}
QFrame#rail QPushButton[chatToggle="true"]:hover,QFrame#rail QPushButton[chatToggle="true"]:focus {background:#223d5d;border-color:#c9d8e8;}
""" + NAVIGATION_STYLE + SETTINGS_NAV_STYLE


def apply_theme(app):
    """Keep the application's light surfaces paired with matching Qt colors."""
    from .qt_locale import install_korean_ui

    install_korean_ui(app)
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    app.setStyle("Fusion")
    role = QPalette.ColorRole
    normal = {
        role.Window: "#f3f6fa", role.WindowText: "#20334c",
        role.Base: "#ffffff", role.AlternateBase: "#f7f9fc", role.Text: "#20334c",
        role.PlaceholderText: "#53677e", role.Button: "#ffffff", role.ButtonText: "#20334c",
        role.Highlight: "#245c97", role.HighlightedText: "#ffffff", role.Accent: "#245c97",
        role.ToolTipBase: "#fffaf0", role.ToolTipText: "#20334c",
        role.Link: "#205889", role.LinkVisited: "#574883", role.BrightText: "#ffffff",
        role.Light: "#ffffff", role.Midlight: "#e8eef5", role.Mid: "#adbcd0",
        role.Dark: "#596e85", role.Shadow: "#20334c",
    }
    disabled = {
        role.WindowText: "#566881", role.Base: "#edf2f7", role.Text: "#566881",
        role.PlaceholderText: "#566881", role.Button: "#edf2f7", role.ButtonText: "#566881",
        role.Highlight: "#d5e0ed", role.HighlightedText: "#415975", role.Accent: "#d5e0ed",
    }
    palette = app.style().standardPalette()
    for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive, QPalette.ColorGroup.Disabled):
        colors = {**normal, **disabled} if group == QPalette.ColorGroup.Disabled else normal
        for target, color in colors.items():
            palette.setColor(group, target, QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)


def today():
    return datetime.now(KST).date()


def _notice(kind, title, detail, source_id, actions=()):
    from .background_analysis import ResultNotice

    return ResultNotice(kind, title, detail, source_id, list(actions))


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
            "브리핑": "briefing", "연간 업무": "annual", "업무 기록": "records", "확인함": "review",
            "미처리 자료함": "materials", "설정": "settings"}


class Workspace(QMainWindow):
    workspace_reset_completed = Signal()

    def __init__(self, store, *, adopt_restored=None):
        super().__init__()
        self.store = store
        from .planning import PlanningStore
        self.planning = PlanningStore(store)
        from .confirmations import install
        install(store)
        self.runtime = self.chat = None
        self._chat_return_state = None
        from .background_analysis import AnalysisManager
        self.analyses = AnalysisManager(store, finish_analysis, self)
        self.result_notices = []
        self.analyses.completed.connect(self._analysis_finished)
        self.analyses.changed.connect(self._analysis_state_changed)
        self._input_source = None
        self._input_return_pending = False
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
        self.dialog = self.overlay = self.tray = None
        self.setWindowTitle("업무 비서 · ScheduleHelper")
        area = self.screen().availableGeometry()
        self.resize(min(1240, area.width() - 16), min(820, area.height() - 48))
        self._screen_tracking = False
        base = QWidget()
        self.setCentralWidget(base)
        shell = QVBoxLayout(base)
        shell.setContentsMargins(0,0,0,0)
        shell.setSpacing(0)
        mast = QFrame()
        mast.setObjectName("rail")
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
        quick = button("＋  빠른 입력", lambda: self.open_input())
        quick.setObjectName("masthead.quickInput")
        quick.setAccessibleName("＋  빠른 입력")
        split_layout.addWidget(quick)
        hint = label("Ctrl+Space", "quickHint")
        hint.setAccessibleName("")
        self.quick_button, self.quick_hint = quick, hint
        self._refresh_quick_hint()
        split_layout.addWidget(hint)
        arrow = QToolButton()
        arrow.setObjectName("masthead.quickMenu")
        arrow.setText("▾")
        arrow.setAccessibleName("빠른 입력 메뉴")
        arrow.setToolTip("빠른 입력 메뉴")
        arrow.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        quick_menu = QMenu(arrow)
        manual_action = quick_menu.addAction("직접 등록", self.manual)
        manual_action.setObjectName("masthead.manual")
        arrow.setMenu(quick_menu)
        self.quick_menu = quick_menu
        split_layout.addWidget(arrow)
        masthead.addWidget(split)
        masthead.addSpacing(8)
        self.chat_toggle = button("AI 대화 ▸", self.toggle_chat)
        self.chat_toggle.setObjectName("masthead.chat")
        self.chat_toggle.setProperty("chatToggle", True)
        self.chat_toggle.setAccessibleName("AI 대화")
        self.chat_toggle.setToolTip("AI 대화 열기")
        masthead.addWidget(self.chat_toggle)
        shell.addWidget(mast)
        self.navbar = NavigationBar(self, NAV_KEYS, self.navigate)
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
        self.summary = label("", "muted")
        self.summary.setTextFormat(Qt.TextFormat.RichText)
        self.summary.setWordWrap(True)
        summary_size = self.summary.sizePolicy()
        summary_size.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
        self.summary.setSizePolicy(summary_size)
        bar.addSpacing(6)
        bar.addWidget(self.summary, 1)
        self.analysis_status = label("", "workspace.analysisStatus")
        self.analysis_status.setStyleSheet("color:#245c97;font-weight:700")
        self.analysis_status.hide()
        bar.addWidget(self.analysis_status)
        from .reference_notices import edit_notices
        self.reference_settings = button("브리핑·학사 알림…", lambda: edit_notices(self))
        bar.addWidget(self.reference_settings)
        self.reference_button = button("", self.open_reference_notice)
        self.reference_button.hide()
        self.reference_queue = []
        bar.addWidget(self.reference_button)
        self.recovery_button = button("복구 요약…", self.open_reminder_recovery)
        self.recovery_button.hide()
        bar.addWidget(self.recovery_button)
        layout.addLayout(bar)

        tools = QHBoxLayout()
        self.prev = button("‹", lambda: self.navigate_period(-1))
        self.month_title = label("", "subhead")
        self.nxt = button("›", lambda: self.navigate_period(1))
        self.current = button("오늘", self.go_today)
        for control, accessible_name in ((self.prev, "이전 달"), (self.nxt, "다음 달")):
            control.setObjectName("monthArrow")
            control.setFixedWidth(30)
            control.setAccessibleName(accessible_name)
            control.setToolTip(accessible_name)
        for control in (self.month_title,self.prev,self.nxt,self.current):
            tools.addWidget(control)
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
        self.search.textChanged.connect(self.refresh)
        self.category = QComboBox()
        self.category.setAccessibleName("업무 구분")
        self.category.setMaximumWidth(200)
        self.category.addItem("전체 구분", "")
        self.category.currentIndexChanged.connect(self.refresh)
        tools.addWidget(self.category)
        tools.addWidget(self.search)
        layout.addLayout(tools)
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
        self.entries.itemActivated.connect(self.open_row)
        self.day_notice = button("오늘이 바뀌었습니다 · 오늘로 이동", self.go_today)
        self.day_notice.setObjectName("daily.todayChanged")
        self.day_notice.setAccessibleName("오늘이 바뀌었습니다. 오늘로 이동")
        self.day_notice.hide()
        layout.addWidget(self.day_notice)
        layout.addWidget(self.entries,1)
        self.empty_note = label("", "muted")
        self.empty_note.setObjectName("entries.empty")
        self.empty_note.hide()
        layout.addWidget(self.empty_note)
        for sequence, step in (("Alt+Left", -1), ("Alt+Right", 1)):
            QShortcut(QKeySequence(sequence), self, activated=lambda step=step: self._step_day(step))
        self._day_escape = QShortcut(QKeySequence("Esc"), self, activated=lambda: self.navigate("달력"))
        self._day_escape.setEnabled(False)
        from .qt_review_actions import ReviewActions
        self.review_actions = ReviewActions(store)
        self.review_actions.finished.connect(self._review_action_done)
        self.entries.currentItemChanged.connect(lambda *_: self._sync_review_actions())
        self._review_fallback_row = None
        layout.addWidget(self.review_actions)
        from .qt_inbox import MaterialsInbox
        self.inbox = MaterialsInbox(store, self.process_inbox_source, lambda: self.refresh())
        layout.addWidget(self.inbox, 1)
        from .planning_ui import PlanningPanel
        from .qt_ai_settings import AiSettings
        from .qt_preferences import PreferencesPanel
        self.plan_panel = PlanningPanel(store, self.refresh)
        self.plan_panel.open_review = lambda: self.navigate("확인함")
        layout.addWidget(self.plan_panel, 1)
        self.settings_area = SettingsArea()
        self.settings_area.setObjectName("settingsArea")
        area = QVBoxLayout(self.settings_area)
        area.setContentsMargins(0, 0, 0, 0)
        area.setSpacing(6)
        # Return buttons stay above the category list so they show whichever category is open.
        self.input_return = button("입력하던 일정으로 돌아가기", self._resume_input)
        self.input_return.setObjectName("settings.inputReturn")
        self.input_return.hide()
        area.addWidget(self.input_return, alignment=Qt.AlignmentFlag.AlignLeft)
        self.chat_return = button("작성하던 대화로 돌아가기", self._resume_chat)
        self.chat_return.setObjectName("settings.chatReturn")
        self.chat_return.hide()
        area.addWidget(self.chat_return, alignment=Qt.AlignmentFlag.AlignLeft)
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
        general = QScrollArea()
        general.setObjectName("preferencesScroll")
        general.setWidgetResizable(True)
        options = QWidget()
        settings_layout = QVBoxLayout(options)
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
        general.setWidget(options)
        general_layout.addWidget(general, 1)
        general_layout.addWidget(notice)
        add_page("general", general_page, lambda: self.preferences_panel.reset_defaults())
        from .qt_workspace_metadata import WorkspaceMetadataPanel
        self.metadata_settings = WorkspaceMetadataPanel(store, self.refresh)
        add_page("categories", scrolled(self.metadata_settings.categories_section), lambda: self.metadata_settings.reset_category_defaults())
        add_page("habits", scrolled(self.metadata_settings.habits_section), lambda: self.metadata_settings.reset_habit_defaults())
        self.ai_settings = AiSettings(store, self.refresh, inline_troubleshooting=False, log=self.settings_log)
        self.ai_settings.engine_changed.connect(self.refresh_input_engine)
        self.ai_settings.status_changed.connect(self._refresh_settings_status)
        self.ai_settings.troubleshoot_requested.connect(lambda: self.show_settings_category("troubleshoot"))
        self.ai_settings.connection_requested.connect(lambda: self.show_settings_category("ai"))
        ai_options = QWidget()
        ai_layout = QVBoxLayout(ai_options)
        ai_layout.addWidget(self.ai_settings)
        ai_layout.addStretch()
        self.ai_page = add_page("ai", scrolled(ai_options), lambda: self.ai_settings.reset_transmission_default())
        from .qt_backup_settings import BackupSettings
        self.backup_settings = BackupSettings(store, self.backup_guard, self.refresh, adopt_restored=adopt_restored,
                                              log=self.settings_log)
        self.backup_settings.status_changed.connect(self._refresh_settings_status)
        add_page("backup", scrolled(self.backup_settings), lambda: self.backup_settings.reset_defaults())
        # 문제 해결: 진단 · 다시 시작 · 위험 영역. AiSettings owns the engine-dependent diagnostic
        # controls and keeps deciding their visibility (refresh_engine), whichever page they sit on.
        trouble = QWidget()
        trouble_layout = QVBoxLayout(trouble)
        diagnostics = QGroupBox("진단")
        diagnostics.setObjectName("settingsCard")
        diagnostics_layout = QVBoxLayout(diagnostics)
        diagnostics_layout.addWidget(self.ai_settings.troubleshooting)
        if self.preferences_panel.diagnose_button is not None:
            holder = QHBoxLayout()
            holder.addWidget(self.preferences_panel.diagnose_button)
            holder.addStretch()
            diagnostics_layout.addLayout(holder)
            from .qt_ai_settings import troubleshoot_hint
            diagnostics_layout.addWidget(troubleshoot_hint(
                "앱 버전, 저장소 위치와 무결성, 최근 자동 백업을 보여 줍니다. 이 PC에서만 확인하며 자료를 보내지 않습니다."))
        trouble_layout.addWidget(diagnostics)
        for card in (self.preferences_panel.restart_card, self.preferences_panel.danger_card):
            if card is not None:
                trouble_layout.addWidget(card)
        trouble_layout.addStretch()
        add_page("troubleshoot", scrolled(trouble))
        self.settings_bar.category_changed.connect(self._show_settings_page)
        layout.addWidget(self.settings_area, 1)
        self.chat_layout = root
        self.entries.itemClicked.connect(lambda item: self.select_task(item.data(Qt.UserRole)) if self.section in ("일자별 업무","브리핑") else None)
        self.refresh()
        self.clock = QTimer(self, interval=30000)
        self.clock.timeout.connect(self.refresh)
        self.clock.start()

    def select_task(self, ident):
        if not isinstance(ident, int):
            return
        self.task_selection = ident
        if self.chat and self._chat_return_state is None:
            self.chat.set_task(ident)

    def _ensure_chat(self):
        if self.chat is None:
            from .qt_chat import TaskChat
            self.chat = TaskChat(self.store, self, register=self._register_from_chat, open_connection=self._configure_chat,
                                 reset_workspace=self.request_workspace_reset)
            self.chat.setFixedWidth(315)
            self.chat.updated.connect(self.refresh)
            self.chat.set_task(self.task_selection)
            self.chat.hide()
            self.chat.installEventFilter(self)
            self._update_chat_settings_link()
        return self.chat

    def eventFilter(self, watched, event):
        if watched is self.chat and event.type() in (QEvent.Type.Show, QEvent.Type.Hide):
            QTimer.singleShot(0, self._sync_chat_toggle)
        return super().eventFilter(watched, event)

    def _sync_chat_toggle(self):
        """The masthead toggle's text shows whether the dashboard chat panel is open; its accessible name does not change."""
        opened = bool(self.chat is not None and self.chat_layout.indexOf(self.chat) >= 0 and not self.chat.isHidden())
        self.chat_toggle.setText("AI 대화 ◂" if opened else "AI 대화 ▸")
        self.chat_toggle.setToolTip("AI 대화 닫기" if opened else "AI 대화 열기")

    def toggle_chat(self):
        if self._workspace_reset_active:
            return
        if self._chat_return_state is not None:
            self._resume_chat()
            return
        self._ensure_chat()
        if self.chat_layout.indexOf(self.chat) < 0:
            self.chat_layout.addWidget(self.chat)
            self.chat.show()
        else:
            self.chat.setVisible(not self.chat.isVisible())

    def _register_from_chat(self, text, action=None):
        if self.dialog and self.dialog.isVisible():
            # A new request must never append to an unrelated document under review.
            if self.dialog.source_id or self.dialog.typed.text().strip():
                if self.dialog.attempt is not None:
                    self.chat.notice.setText("진행 중인 분석이 끝나면 일정을 등록할 수 있습니다.")
                    return False
                self.dialog.reject()
                if self.dialog.isVisible():
                    return False
        if text:
            from sqlite3 import DatabaseError
            try:
                source = self.store.create_source(text)
            except (DatabaseError, ValueError) as error:
                self.chat.notice.setText(str(error))
                return False
            if self.dialog and self.dialog.isVisible():
                self.dialog.reject()
            self.open_input(source)
        else:
            self.open_input()
        if action == "paste":
            self.dialog.paste()
        elif action == "attach":
            self.dialog.attach()
        return True

    def _chat_in_quick_input(self):
        if self.dialog and self.dialog.isVisible():
            chat = self._ensure_chat()
            if self.dialog.workspace.indexOf(chat) < 0:
                self.dialog.restore_dashboard_chat = self.chat_layout.indexOf(chat) >= 0 and not chat.isHidden()
            self.dialog.dock_chat(chat)
            self._update_chat_settings_link()

    def _restore_chat_from_input(self, owner):
        if self.chat and owner.workspace.indexOf(self.chat) >= 0:
            self.chat_layout.addWidget(self.chat)
            self.chat.setVisible(owner.restore_dashboard_chat)
            self._update_chat_settings_link()

    def _show_settings_page(self, key):
        self.settings_page.setCurrentWidget(self.settings_pages[key])
        self._update_chat_settings_link()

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
            ("categories", f"구분 {len(self.store.categories())}개"),
            ("habits", f"습관 {enabled}개"),
            ("ai", self.ai_settings.status_summary()),
            ("backup", self.backup_settings.status_summary()),
            ("troubleshoot", "원본 사본 정리 대기" if cleanup_waiting else ""),
        ):
            self.settings_bar.set_status(key, text)

    def _update_chat_settings_link(self, *_):
        if self.chat is not None:
            in_popup = self.dialog is not None and self.dialog.workspace.indexOf(self.chat) >= 0
            in_settings = self.section == "설정" and self.settings_bar.current == "ai"
            self.chat.connection_button.setVisible(in_popup or not in_settings)

    def _configure_chat(self):
        if self._chat_return_state is not None:
            return
        owner = self.dialog if self.dialog and self.dialog.workspace.indexOf(self.chat) >= 0 else None
        self._chat_return_state = (self.section, self.task_selection, owner)
        (owner or self.chat).hide()
        self.chat_return.show()
        self._show_ai_settings(check_codex=True)

    def _resume_chat(self):
        section, task, owner = self._chat_return_state
        self._chat_return_state = None
        self.chat_return.hide()
        self.task_selection = task
        self.navigate(section)
        if owner:
            owner.refresh_analysis_engine()
            owner.show()
            owner.raise_()
            owner.activateWindow()
            owner.dock_chat(self.chat)
        else:
            self.chat.show()
            self.open_dashboard()
            self.chat.question.setFocus()

    def open_setup(self, reopened=False):
        from .onboarding import SetupWizard
        wizard = SetupWizard(self, reopened=bool(reopened))
        wizard.exec()
        self.preferences_panel.refresh_saved_settings()
        self.refresh_input_engine()
        wizard.deleteLater()

    def request_workspace_reset(self, question=None):
        from .command_store import CommandService

        if self._workspace_reset_active:
            return False
        if self.analyses.running():
            QMessageBox.information(self, "업무 데이터 초기화", self._workspace_reset_blocker())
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
        if self.analyses.running():
            return "백그라운드에서 분석 중인 자료가 있습니다. 분석이 끝나면 결과 알림을 확인한 뒤 다시 시도하세요."
        quick = self.dialog
        if quick and (quick.isVisible() or quick.attempt is not None or quick.attachment_job is not None):
            return "빠른 입력의 분석·첨부를 마친 뒤 창을 닫고 다시 확인하세요."
        if getattr(getattr(self, "voice", None), "session", None) is not None:
            return "음성 입력을 마친 뒤 다시 확인하세요."
        if self.chat and self.chat.job is not None:
            return "AI 대화를 마치거나 취소한 뒤 다시 확인하세요."
        if self.backup_guard.busy:
            return "진행 중인 백업 또는 복원을 마친 뒤 다시 확인하세요."
        if getattr(self.plan_panel, "_history_read_job", None) is not None or self.plan_panel.search_selection is not None:
            return "가져오기 또는 AI 검색을 마친 뒤 다시 확인하세요."
        probe = getattr(self.ai_settings, "_subscription_probe", None)
        if (not self.ai_settings.claude_check.isEnabled() or not self.ai_settings.codex_check.isEnabled()
                or getattr(probe, "_event", None) is not None):
            return "AI 연결 확인 또는 등록 시험을 마친 뒤 다시 확인하세요."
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
        running = len(self.analyses.running())
        analysing = f" · 분석 중 {running}" if running else ""
        return f"업무 비서{analysing} · 확인함 {review_count} · 미처리 {pending_count}"

    def _analysis_state_changed(self):
        running = len(self.analyses.running())
        self.analysis_status.setText(f"분석 중 {running}건" if running else "")
        self.analysis_status.setVisible(bool(running))
        self.analysis_status.setAccessibleName(f"백그라운드 분석 중 {running}건" if running else "")
        if self.tray is not None:
            self.tray.setToolTip(self.tray_tooltip())
        if self.overlay is not None:
            self.overlay.set_analysis_count(running)
        self.refresh_inbox()

    def _analysis_finished(self, outcome):
        """A background analysis ended: refresh the boards and tell the user what happened."""
        self.refresh()
        quick = self.dialog
        if quick is not None and quick.isVisible() and quick.source_id == outcome.source_id:
            return  # the open window shows this result itself
        from .background_analysis import describe_outcome
        from .operations import auto_summary
        from .display_text import current_day, schedule_from_iso

        lines = ()
        if outcome.kind == "registered":
            lines = [" · ".join(part for part in (task["title"],
                     schedule_from_iso(task["due"][:10], current_day()) if task.get("due") else "기한 없음") if part)
                     for task in auto_summary(self.store, outcome.source_id)]
        notice = describe_outcome(outcome, undo=lambda: self.undo_background(outcome.source_id),
                                  review=lambda: self.open_queue("확인함"),
                                  retry=lambda: self.open_queue("미처리 자료함"), lines=lines,
                                  connect=self._show_ai_settings, diagnostics=self._copy_diagnostics)
        if notice is not None:
            self.show_result_notice(notice)

    def _copy_diagnostics(self):
        from .ai_diagnostics import format_report

        QApplication.clipboard().setText(format_report(self.store))

    def show_result_notice(self, notice):
        self.result_notices.append(notice)
        if self.overlay is not None:
            self.overlay.show_result_notice(notice.title, notice.detail, notice.actions, persistent=notice.kind == "failed")
        elif self.tray is not None:
            self.tray.showMessage(notice.title, notice.detail)

    def undo_background(self, source_id):
        from .operations import auto_summary, undo_auto
        from .task_semantics import inferred_label
        from .display_text import current_day, schedule_from_iso

        lines = [" · ".join(part for part in (task["title"],
                 schedule_from_iso(task["due"][:10], current_day()) if task.get("due") else "기한 없음",
                 inferred_label(task)) if part) for task in auto_summary(self.store, source_id)]
        question = "방금 자동으로 등록된 업무를 취소하고 확인함으로 돌려보낼까요?"
        if lines:
            question = "자동으로 등록된 다음 업무를 취소하고 확인함으로 돌려보낼까요?\n" + "\n".join(lines)
        if QMessageBox.question(self, "자동 등록 취소", question) != QMessageBox.Yes:
            return
        try:
            undo_auto(self.store, source_id)
        except ValueError as error:
            self.show_result_notice(_notice("failed", "되돌리지 못했습니다", str(error), source_id))
            return
        self.refresh()
        self.show_result_notice(_notice("undone", f"자동 등록 {len(lines)}건을 취소했습니다",
                                        "업무 제안은 확인함에 남아 있습니다.", source_id,
                                        [("확인함에서 보기", lambda: self.open_queue("확인함"))]))

    def running_work(self):
        """Names of long-running jobs that quitting would interrupt (AI analysis, attachments, backup, search, login check)."""
        running = []
        quick = self.dialog
        if self.analyses.running() or (quick is not None and quick.attempt is not None):
            running.append("빠른 입력 AI 분석")
        if quick is not None and quick.attachment_job is not None:
            running.append("첨부 파일 읽기")
        if getattr(getattr(self, "voice", None), "session", None) is not None:
            running.append("음성 입력")
        if self.chat is not None and self.chat.job is not None:
            running.append("AI 대화 응답")
        if self.backup_guard.busy:
            running.append("백업 또는 복원")
        if getattr(self.plan_panel, "_history_read_job", None) is not None or self.plan_panel.search_selection is not None:
            running.append("업무일지 읽기 또는 AI 검색")
        if self.ai_settings._connection_mask is not None:
            running.append("AI 연결 확인")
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
                summary += f"\n복구 사본 폴더 · {backup_folder}"
            import json as _json

            counts = (_json.loads(row["targets"]).get("_reset") or {}).get("counts")
            prompt = WorkspaceResetDialog(self, summary, str(self.store.path), backup_folder, counts)
            if prompt.exec() != QDialog.DialogCode.Accepted:
                commands.dismiss(identifier)
                return
            skip_copy = prompt.skip_backup.isChecked()
            if skip_copy:
                answer = QMessageBox(QMessageBox.Icon.Warning, "복구 사본 없이 초기화",
                                     "복구 사본 없이 초기화하면 지운 업무와 원본을 앱에서 되살릴 수 없습니다.\n"
                                     "정말 복구 사본을 만들지 않고 초기화할까요?",
                                     QMessageBox.StandardButton.NoButton, self)
                go = answer.addButton("복구 사본 없이 초기화", QMessageBox.ButtonRole.DestructiveRole)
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
        # Closing Quick Input normally commits its text and memo. Discard that editor on reset.
        if self.dialog:
            self.dialog.hide()
            self.dialog.deleteLater()
            self.dialog = None
        if self.chat:
            self.chat.hide()
            self.chat.deleteLater()
            self.chat = None
        self._input_source = self._chat_return_state = None
        self._input_return_pending = False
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
        if section == "연간 업무·기록":
            section = "연간 업무"
        if section in ("연간 업무", "업무 기록"):
            self.plan_panel.select_section(section)
        self.section = section
        self._update_chat_settings_link()
        self.refresh()

    def change_calendar_period(self):
        if self.calendar_period.currentIndex() == 1:
            if self.selected_day and self.selected_day.replace(day=1) == self.view_month:
                self.week_anchor = self.selected_day
            elif self.week_anchor.replace(day=1) != self.view_month:
                self.week_anchor = self.view_month
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        handle = self.windowHandle()
        if handle and not self._screen_tracking:
            handle.screenChanged.connect(self._on_screen_changed)
            self._screen_tracking = True

    def _on_screen_changed(self, screen):
        if screen and not self.isMaximized() and not self.isFullScreen():
            fit_window_to_screen(self, screen)

    def _step_day(self, amount):
        if self.section == "일자별 업무":
            self.selected_day = (self.selected_day or today()) + timedelta(days=amount)
            self._day_auto, self._day_picked_on = False, today()
            self.refresh()

    def calendar_request(self, action, day, amount=0):
        """A calendar key that leaves the drawn cells: go to another day/month and keep the focus there."""
        if action == "month":
            month = day.year * 12 + day.month - 1 + amount
            year, number = divmod(month, 12)
            from calendar import monthrange
            target = date(year, number + 1, min(day.day, monthrange(year, number + 1)[1]))
        else:
            target = today() if action == "today" else day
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

    def navigate_period(self, amount):
        if self.section == "일자별 업무":
            self._step_day(amount)
            return
        if self.section == "달력" and self.calendar_period.currentIndex() == 1:
            self.week_anchor += timedelta(weeks=amount)
            self.view_month = self.week_anchor.replace(day=1)
            self.refresh()
            return
        month = self.view_month.year*12 + self.view_month.month-1 + amount
        self.view_month = date(month//12,month%12+1,1)
        self.refresh()

    def diagnose(self):
        from PySide6 import __version__ as qt_version
        from . import __version__
        from .ai_selection import engine_label, selected_engine
        from .capture_ocr import installed_languages
        from .qt_diagnosis import DiagnosisDialog, UPDATE_NOTE, ocr_line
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
            f"자동 백업  {self.planning.backup_directory}\n최근 자동 백업  {latest}\n추가 백업 폴더  {extra_text}\n백업 상태  {failures}",
            f"사용할 AI  {engine_label(selected_engine(self.store))} · {self.ai_settings.status_summary()}",
            f"캡처 OCR  {ocr_line(installed_languages())}",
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

    def refresh(self, *_):
        if self.store.closed or self._workspace_reset_active:
            return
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
        from .operations import calendar_entries
        span = self._visible_span()
        dates = calendar_entries(self.store, self.planning, self.view_month.year, tasks, today(), span=span)
        visible_ids = {task["id"] for task in visible}
        self.dates = {day: [entry for entry in entries if entry[2] is None or entry[2] in visible_ids]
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
            summary = "  ·  ".join(f'<span style="color:#8795A5">{text}</span>' if not count else text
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
        self.reference_settings.setVisible(self.section in ("브리핑","달력"))
        self._sync_chat_toggle()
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
                self.tray.showMessage("업무 비서", message)
        self.month_title.setText(f"{self.view_month.year}년 {self.view_month.month}월")
        show_cal = self.section in ("달력","통합 현황")
        weekly = self.section == "달력" and self.calendar_period.currentIndex() == 1
        self.calendar_period.setVisible(self.section == "달력")
        daily = self.section == "일자별 업무"
        for control, name in ((self.prev, "이전 날" if daily else "이전 주" if weekly else "이전 달"),
                              (self.nxt, "다음 날" if daily else "다음 주" if weekly else "다음 달")):
            control.setAccessibleName(name)
            control.setToolTip(name)
        if weekly:
            monday = self.week_anchor - timedelta(days=self.week_anchor.weekday())
            self.month_title.setText(f"{day_label(monday, today())} – {day_label(monday + timedelta(days=6), today())}")
        show_board = self.section in ("업무 진행판","통합 현황")
        self.cal.setVisible(show_cal)
        self.board.setVisible(show_board)
        self.board_title.setVisible(show_board and self.section == "통합 현황")
        self.category.setVisible(show_cal or show_board or self.section == "일자별 업무")
        show_plan = self.section in ("연간 업무", "업무 기록")
        self.plan_panel.setVisible(show_plan)
        self.settings_area.setVisible(self.section == "설정")
        self.search.setVisible(self.section in ("일자별 업무","업무 진행판","통합 현황","달력","브리핑"))
        if show_plan:
            self.plan_panel.refresh()
        self.entries.setVisible(self.section in ("일자별 업무","브리핑","확인함"))
        self.inbox.setVisible(show_inbox)
        if show_inbox:
            self.refresh_inbox(sources)
        for w in (self.prev,self.nxt,self.current):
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
                for kind, caption, ident in self.dates.get(self.selected_day.isoformat(), ()):
                    action = "tab/repeat" if kind == "반복 예정" else "tab/annual"
                    task = by_id.get(ident)
                    note = kind
                    if kind == "마감" and task:
                        if task["completed_utc"] or task["status"] in ("완료", "끝남"):
                            note = "끝남 · 마감 " + schedule_date(task["due"], today(), task.get("due_time"))
                        else:
                            note = deadline_note(task, today(), overdue.get(ident, ""))
                            note = note if note.startswith("마감 초과") else "마감 " + note
                    self.add_row(self.entries, caption+"\n"+note, ident if ident is not None else action)
                self.empty_note.setText("이 날 할 일이 없습니다")
            elif self.section == "브리핑":
                from .briefing import briefing_groups

                academic_today = [row[0] for row in self.store._connection.execute(
                    "SELECT name FROM academic_events WHERE day=? ORDER BY name", (today().isoformat(),))]
                for heading, rows in briefing_groups(active, {k: v for k, v in overdue.items() if k in {t["id"] for t in active}},
                                                     today(), academic_today, term=term):
                    self.add_heading(self.entries, f"{heading} {len(rows)}건")
                    for ident, title, note in rows:
                        self.add_row(self.entries, title+"\n"+note, ident)
                self.empty_note.setText("오늘 확인할 일이 없습니다")
            else:
                if self.section == "확인함":
                    for idx, row in enumerate(self.review_items):
                        caption = "  ·  ".join(filter(None, (row["caption"], row["category"])))
                        title = (row["title"] or row["caption"]).splitlines()[0]
                        self.add_row(self.entries, title + "\n" + caption, f"review/{idx}")
            self.entries.blockSignals(False)
            self._restore_review_selection(kept)
        self.empty_note.setVisible(self.section in ("일자별 업무", "브리핑") and not self.entries.count())
        self.day_notice.setVisible(daily and not self._day_auto and self._day_picked_on is not None
                                   and self._day_picked_on != today() and self.selected_day != today())
        if self.section != "확인함":
            self.review_actions.show_item(None)
        if self.overlay:
            self.overlay.set_queue_counts(review_count, pending_count)
            self.overlay.today_source = today
            self.overlay.update([dict(task, recommended_start=task.get("recommended_start") or starts.get(task["id"]))
                                 for task in panel_tasks])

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
    def add_heading(widget, text):
        from .qt_work_list import HEADING_ROLE

        item = QListWidgetItem(text)
        item.setData(HEADING_ROLE, True)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        widget.addItem(item)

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
        cells = fill_calendar(self.grid, self.view_month, today(), self.selected_day, calendar_dates, overdue, self.day,
                              week_anchor=self.week_anchor if self.section == "달력" and self.calendar_period.currentIndex() == 1 else None,
                              closed=closed, request=self.calendar_request, stop=focused_day, categories=categories,
                              holidays=holiday_labels(read_workday_calendar(self.store), *self._visible_span()))
        if focused_day in cells:
            cell = cells[focused_day]
            cell.show()
            cell.setFocus()

    def day(self,day):
        self.selected_day = day
        self._day_auto, self._day_picked_on = False, today()
        self.navigate("일자별 업무")

    def draw_board(self, tasks, overdue):
        from .qt_board import make_lane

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
                                   wait=self.wait_task)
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
        if isinstance(ident,str) and ident.startswith("review/"):
            review = self.review_items[int(ident.split("/")[1])]
            kind = review["kind"]
            if kind == "source":
                self.open_input(review["target"])
                if self.dialog.source_id == review["target"]:
                    for idx in range(self.dialog.results.count()):
                        if self.dialog.results.item(idx).data(Qt.UserRole)[0] == review["position"]:
                            self.dialog.results.setCurrentRow(idx)
                            break
            elif kind == "chat":
                self.select_task(review["target"])
                if not self.chat or not self.chat.isVisible():
                    self.toggle_chat()
                self.chat.show_review(review["position"])
            elif kind == "workspace_reset":
                self._review_workspace_reset(review["target"])
            elif kind == "command":
                if not self.chat or not self.chat.isVisible():
                    self.toggle_chat()
                self.chat.show_command_review(review["target"])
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
        elif isinstance(ident,str) and ident.startswith("chat/"):
            self.select_task(int(ident.split("/")[1]))
            if not self.chat or not self.chat.isVisible():
                self.toggle_chat()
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
        from .qt_input import manual_fields
        fields = manual_fields(self)
        if fields:
            self.store.add_manual(*fields[:2], **getattr(fields, "extra", {}))
            self.refresh()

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
        self.quick_hint.setToolTip(tip if failed else "")
        if self.tray_quick_action is not None:
            self.tray_quick_action.setText(f"빠른 입력\t{key}")
            self.tray_quick_action.setToolTip(tip if failed else "")
        panel = getattr(self, "preferences_panel", None)
        if panel is not None:
            panel.refresh_saved_settings()

    def _configure_input(self):
        if (not self.dialog or not self.dialog.isVisible() or self.dialog.attempt is not None
                or not self.dialog.commit_typed()):
            return
        self.dialog.save_memo()
        self._input_source = self.dialog.source_id
        self._input_return_pending = True
        self.dialog.reject()
        self.input_return.show()
        self._show_ai_settings(check_codex=True)

    def _show_ai_settings(self, *, check_codex=False):
        from .ai_selection import CODEX, selected_engine

        start_codex_check = check_codex and selected_engine(self.store) == CODEX
        self.navigate("설정")
        self.show_settings_category("ai")
        self.open_dashboard()
        if start_codex_check:
            self.ai_settings.diagnose(CODEX)

    def _resume_input(self):
        if self._show_input(self._input_source):
            self._clear_input_return()

    def _clear_input_return(self):
        self._input_return_pending = False
        self._input_source = None
        self.input_return.hide()

    def refresh_input_engine(self):
        if self.dialog and self.dialog.isVisible():
            self.dialog.refresh_analysis_engine()
        if self.chat:
            self.chat.refresh_analysis_engine()

    def open_input(self, ident=None):
        if self._workspace_reset_active:
            return
        if isinstance(ident, bool):  # a signal's checked flag, not a source
            ident = None
        if self._chat_return_state is not None and self._chat_return_state[2] is not None:
            self._resume_chat()
            return
        if ident is None and self._input_return_pending:
            self._resume_input()
            return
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
        self.dialog = QuickInput(self.store,self,ident,voice=getattr(self,"voice",None),open_chat=self._chat_in_quick_input,
                                 analyses=self.analyses)
        if closed is not None and closed is not self.dialog and not closed.isVisible():
            # A closed Quick Input would otherwise stay a hidden child of this window for the whole resident session.
            closed.deleteLater()
        owner = self.dialog
        owner.finished.connect(lambda _: self._restore_chat_from_input(owner))
        owner.finished.connect(lambda _: self.refresh_inbox())
        self.dialog.connection_requested.connect(self._configure_input)
        self.dialog.updated.connect(self.refresh)
        self.dialog.analysis_changed.connect(self.refresh_inbox)
        self.dialog.show()
        self.dialog.activateWindow()
        return True

    def refresh_inbox(self, records=None):
        if self.section != "미처리 자료함":
            return
        if records is None:
            records = self.store.sources(include_dismissed=True)
        running = self.analyses.running()
        self.inbox.refresh(records, running[0].source_id if running else None)

    def process_inbox_source(self, ident):
        record = self.store.source(ident)
        if not record or record["state"] != "pending":
            self.refresh()
            return
        if self.dialog and self.dialog.isVisible() and self.dialog.source_id != ident:
            if self.dialog.attempt is not None:
                return
            self.dialog.reject()
            if self.dialog.isVisible():
                return
        self.open_input(ident)

    def wait_task(self, ident):
        from . import planning_ui
        from .waiting import auto_return_enabled, parse_recheck
        current = next((task for task in self.store.tasks() if task["id"] == ident), None)
        waiting = current is not None and current["status"] == "기다리는 중" and current["recheck_date"]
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
        from .command_store import CommandService
        from .operations import task_plan
        from .qt_details import confirm_completion
        if confirm_completion(self, task_plan(self.store, ident).get("completion_check")):
            commands = CommandService(self.store)
            prior = commands.recent_task_change(ident)
            if self.store.set_status(ident,"끝남"):
                change = commands.recent_task_change(ident)
                if change and (not prior or prior["transaction"] != change["transaction"]):
                    self.offer_task_undo(change["transaction"])
                self.refresh()

    def offer_task_undo(self, transaction):
        from .command_store import CommandService

        bar = self.statusBar()
        previous = getattr(self, "task_undo_button", None)
        if previous is not None:
            bar.removeWidget(previous)
            previous.deleteLater()
        action = QPushButton("변경 취소")
        self.task_undo_button = action
        bar.addPermanentWidget(action)
        bar.showMessage("업무 변경을 저장했습니다.")
        bar.show()

        def hide():
            if getattr(self, "task_undo_button", None) is action:
                self.task_undo_button = None
                bar.removeWidget(action)
                action.deleteLater()
                bar.hide()

        def undo():
            hide()
            try:
                CommandService(self.store).restore_transaction(transaction)
                self.refresh()
            except (OSError, ValueError, DatabaseError) as error:
                QMessageBox.warning(self, "업무 변경 복구", str(error))

        action.clicked.connect(undo)
        QTimer.singleShot(5000, bar, hide)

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
        if self.overlay is not None and self.overlay.handle_tray_click():
            return
        self.open_reference_notice()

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
        overlay.quick_hotkey_changed.connect(self._refresh_quick_hint)
        self._refresh_quick_hint()
        overlay.set_workspace(self)
        overlay.set_placement_committer(self.preferences_panel.commit_placement)
        overlay.recovery_available_changed.connect(self.recovery_button.setVisible)
        self.recovery_button.setVisible(overlay.recovery_available)

    def open_reminder_recovery(self):
        if self.overlay:
            self.overlay.open_recovery(parent=self if self.isVisible() else None)


def default_path():
    from .working_database import default_database_path

    return default_database_path()


def legacy_default_path():
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ScheduleHelperSample" / "tasks.sqlite3"


@contextmanager
def _open_workspace_database(explicit, snapshot):
    from .operations import resume_analyses
    from .workspace_recovery import RELEASES, startup_recovery_details

    default, legacy = default_path(), legacy_default_path()
    attempted = None
    with ExitStack() as opened:
        try:
            selected = opened.enter_context(working_database(default, explicit, legacy=legacy))
            attempted = selected.path
            if not selected.create:
                validate_existing_workspace(selected.path)
            store = opened.enter_context(DesktopStore(selected.path, product_profile=not snapshot,
                                                       require_existing=not selected.create))
            if selected.remember_opened is not None:
                selected.remember_opened()
            resume_analyses(store)
        except (OSError, ValueError, RuntimeError, DatabaseError) as error:
            if snapshot:
                raise
            opened.close()
            notice = QMessageBox(QMessageBox.Warning, "업무 저장소 열기 실패",
                                 "업무 저장소를 열지 못해 시작을 중단했습니다.\n"
                                 "세부 정보에서 DB 경로, 백업 후보, 복구에 사용할 버전을 확인할 수 있습니다.")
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
    window.tray_quick_action = menu.addAction("빠른 입력", lambda: window.open_input())  # not the checked flag as ident
    window._refresh_quick_hint()
    menu.addAction("상시 패널 표시 / 숨김",window.overlay._toggle_visible)
    window.overlay.add_tray_position_menu(menu)
    recovery_action = menu.addAction("복구 요약…", window.open_reminder_recovery)
    recovery_action.setVisible(window.overlay.recovery_available)
    window.overlay.recovery_available_changed.connect(recovery_action.setVisible)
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
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path)
    parser.add_argument("--dashboard",action="store_true")
    parser.add_argument("--snapshot",choices=("dashboard","overlay","review","capture","settings","advanced","planning","chat","inbox","reminder","connection","subscription","duplicate","materials","unverified","omitted","history","setup","records","deletion","backup","troubleshoot","review-actions","compact"))
    parser.add_argument("--output",type=Path)
    args = parser.parse_args(argv)
    if args.snapshot and (not args.output or args.db is None or args.db.resolve() == default_path().resolve()):
        parser.error("--snapshot requires an explicit fixture --db and --output")
    app = QApplication(sys.argv[:1])
    app.setApplicationName("ScheduleHelper")
    instance = None
    if not args.snapshot:
        from .single_instance import instance_name, notify_existing

        instance = instance_name(args.db, default_path())
        if notify_existing(instance):
            return 0  # this profile is already running (maybe only in the tray): its window comes to the front
    app.setWindowIcon(QIcon(str(Path(__file__).parent / "assets" / "calendar.ico")))
    if args.snapshot == "advanced":
        from ._advanced_snapshot import check_advanced, open_advanced, seed_dark_host

        seed_dark_host(app)
    apply_theme(app)
    from .qt_overlay import OverlayController
    with _open_workspace_database(args.db, args.snapshot) as opened:
        if opened is None:
            return 2
        selected, store = opened
        window = Workspace(store, adopt_restored=selected.adopt)
        window.workspace_reset_completed.connect(app.quit)
        from .qt_voice import VoiceInputController
        window.voice = VoiceInputController(window.open_input,window)
        window.attach_overlay(OverlayController(window.open_dashboard, window.open_input, window.complete, settings=store,
            open_review=lambda: window.open_queue("확인함"), open_pending=lambda: window.open_queue("미처리 자료함"),
            open_task=window.detail, wait_task=window.wait_task))
        from .desktop_timing import ReminderRuntime
        window.runtime = ReminderRuntime(store,window.overlay)
        window.overlay.set_resume_callback(window.runtime.resume)
        window.refresh()
        window.overlay.show()
        tray = install_tray(window, app)
        app.setQuitOnLastWindowClosed(False)
        if instance is not None:
            from .single_instance import InstanceServer

            window.instance_server = InstanceServer(instance, window.open_dashboard, window, refresh=window.refresh)
            app.aboutToQuit.connect(window.instance_server.close)  # a quitting app must not accept (and swallow) a new launch
            if selected.notice:
                QTimer.singleShot(0, lambda: QMessageBox.information(window if window.isVisible() else None,
                                                                    "복원 결과", selected.notice))
        if args.dashboard or not tray.isSystemTrayAvailable():
            window.show()
        if args.snapshot:
            window.show()
            target = window
            if args.snapshot in ("review", "capture", "duplicate", "unverified", "omitted"):
                sources = store.sources()
                if args.snapshot == "capture":
                    source = next(s for s in sources if s["state"] == "pending" and s["image_count"])
                else:
                    def review_kind(record):
                        proposals = store.source(record["id"])["proposals"]
                        if any(p.get("deadline_omitted") for p in proposals):
                            return "omitted"
                        if any(p.get("date_grounded") is False for p in proposals):
                            return "unverified"
                        return "review"
                    kind = "review" if args.snapshot == "duplicate" else args.snapshot
                    source = next(s for s in sources if s["state"] == "ready" and review_kind(s) == kind)
                window.open_input(source["id"])
                target = window.dialog
            elif args.snapshot == "records":
                window.navigate("업무 기록")
                window.plan_panel.record_kind.setCurrentText("업무 기록")
            elif args.snapshot == "setup":
                from .onboarding import SetupWizard
                target = SetupWizard(window)
                target.setStartId(target.pageIds()[-1])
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
            elif args.snapshot in ("connection", "subscription"):
                window.navigate("설정")
                window.show_settings_category("ai")
                if args.snapshot == "subscription":
                    from .qt_ai_settings import AiSettings
                    target = window.settings_page.findChild(AiSettings).open_subscription_probe()
            elif args.snapshot in ("inbox", "materials"):
                window.navigate("확인함" if args.snapshot == "inbox" else "미처리 자료함")
            elif args.snapshot == "reminder":
                task = next(t for t in store.tasks() if t["status"] == "하는 중")
                window.overlay.show_reminder(task["title"], "마감 10분 전 · 확인서를 모두 취합했나요?",
                    mode="persistent", task_id=task["id"], snooze=lambda: window.runtime.snooze(task["id"]))
                target = window.overlay._alert
            elif args.snapshot == "deletion":
                window.navigate("확인함")
                window.toggle_chat()
                request = next(row for row in window.chat.commands.pending() if row["permanent"])
                window.chat.show_command_review(request["id"])
            elif args.snapshot == "chat":
                window.select_task(next(task["id"] for task in store.tasks() if task["status"] == "하는 중"))
                window.toggle_chat()
                if pending := next((row for row in window.chat.commands.pending() if not row["permanent"]), None):
                    window.chat.show_command_review(pending["id"])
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
                        composed.fill(QColor("#f4f6f2"))
                        painter = QPainter(composed)
                        painter.drawPixmap(0,0,image)
                        painter.drawPixmap(0,image.height(),body)
                        painter.end()
                        image = composed
                    elif args.snapshot in ("duplicate", "deletion"):
                        prompt = QApplication.activeModalWidget()
                        title = "업무 영구 삭제 확인" if args.snapshot == "deletion" else "공문 중복 후보 확인"
                        if not prompt or prompt.windowTitle() != title:
                            app.exit(2)
                            return
                        if args.snapshot == "deletion" and prompt.defaultButton() != prompt.button(QMessageBox.No):
                            app.exit(2)
                            return
                        image = prompt.grab()
                        prompt.reject()
                    else:
                        image = target.grab()
                    app.exit(0 if image.save(str(args.output)) else 2)
                except Exception:
                    import traceback
                    traceback.print_exc()
                    app.exit(2)
            if args.snapshot == "subscription":
                def checked(report):
                    if report.get("text", {}).get("valid_receipts") == 20 and report.get("image", {}).get("valid_receipts") == 5:
                        QTimer.singleShot(100, capture)
                    else:
                        app.exit(2)
                target._finished.connect(checked, Qt.QueuedConnection)
                QTimer.singleShot(0, target.offline.click)
                QTimer.singleShot(15000, lambda: app.exit(2))
            elif args.snapshot == "deletion":
                QTimer.singleShot(0, window.chat.confirm)
                QTimer.singleShot(700, capture)
            elif args.snapshot == "duplicate":
                target.results.item(0).setCheckState(Qt.Checked)
                QTimer.singleShot(0, target.approve)
                QTimer.singleShot(700, capture)
            else:
                QTimer.singleShot(700,capture)
        if not args.snapshot and args.db is None:
            from .onboarding import setup_needed
            if setup_needed(store):
                QTimer.singleShot(0, window.open_setup)
        result = app.exec()
        if getattr(window,"voice",None):
            window.voice.close()
        if window.overlay:
            window.overlay.close()
        tray.hide()
        return result


if __name__=="__main__":
    raise SystemExit(main())
