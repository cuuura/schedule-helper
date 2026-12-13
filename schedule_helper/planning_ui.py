"""Native planning, archive and records views for the desktop dashboard."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from sqlite3 import Error as DatabaseError

from PySide6.QtCore import QDate, QDateTime, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QMenu, QComboBox, QDateEdit, QDateTimeEdit, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
    QSpinBox, QTabWidget, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

from . import theme
from .desktop_timing import KST
from .display_text import korean_error
from .planning import PlanningStore, parse_annual_tsv, today
from .qt_common import EmptyState
from .qt_recurrence import RepeatOccurrenceDialog, RepeatRuleDialog
from .recurrence_schedule import FREQUENCIES, RecurrenceRule
from .display_text import current_day, day_label, format_change_summary, localize_dates, record_time, schedule_date, schedule_from_iso, schedule_with_relative
from .waiting import recheck_text


ARCHIVED_VIEW = "보관된 업무"

# One wording for the yearly-forecast answers, shared by the 연간 업무 tab and the 확인함 action area.
ANNUAL_HINTS = {
    "올해도 진행": "실제 업무로 전환합니다. 마감일은 공문이 오면 정해집니다.",
    "날짜 바꿔 등록": "착수일(필수)과 마감일(선택)을 직접 정해 업무로 전환합니다.",
    "아직 모름": "지금은 정하지 않습니다. 예상 시기 2주 전(이미 지났으면 7일 뒤)에 확인함에 다시 나옵니다.",
    "올해 해당 없음": "올해는 하지 않습니다. 다시 알리지 않고, 내년 예상 근거로만 씁니다.",
}
ANNUAL_PAST_NOTE = "착수일이 이미 지나 시작 알림은 보내지 않습니다."


def _button(title, action, name=None):
    button = QPushButton(title)
    if name:
        button.setObjectName(name)
    button.clicked.connect(action)
    return button


def _row(*controls):
    layout = QHBoxLayout()
    for control in controls:
        layout.addWidget(control)
    layout.addStretch()
    return layout


def _day_input(value):
    entry = QDateEdit(QDate(value.year, value.month, value.day))
    entry.setCalendarPopup(True)
    entry.setDisplayFormat("yyyy-MM-dd")
    return entry


def _clock_input():
    entry = QLineEdit()
    entry.setAccessibleName("재확인 시각 (한국 시각)")
    entry.setPlaceholderText("HH:MM · 선택")
    entry.setMaximumWidth(130)
    return entry


class ContentTable(QTableWidget):
    """A table that asks for the height of its rows (one at least, ``HINT_ROWS`` at most) instead of the 192px default.

    The planning pages stack several tables; the default hint made them overflow into an outer scroll bar while the
    tables were nearly empty. Spare room is still handed to the tables by the layout stretch.
    """

    HINT_ROWS = 6
    MIN_ROWS = 1

    def _height_for(self, rows):
        header = self.horizontalHeader().height() if self.horizontalHeader().isVisible() else self.horizontalHeader().sizeHint().height()
        return header + self.verticalHeader().defaultSectionSize() * rows + 2 * self.frameWidth() + 2

    def sizeHint(self):
        rows = min(max(self.rowCount(), self.MIN_ROWS), self.HINT_ROWS)
        return QSize(super().sizeHint().width(), self._height_for(rows))

    def minimumSizeHint(self):
        return QSize(super().minimumSizeHint().width(), self._height_for(1))


def _table(headers, name, empty=None):
    list_view = ContentTable(0, len(headers))
    if empty:
        list_view.empty_state = EmptyState(list_view, empty)
    list_view.setAccessibleName(name)
    list_view.setHorizontalHeaderLabels(headers)
    list_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    list_view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    list_view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    list_view.setShowGrid(False)
    list_view.verticalHeader().setDefaultSectionSize(max(32, list_view.fontMetrics().height() + 14))
    list_view.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    list_view.verticalHeader().hide()
    list_view.horizontalHeader().setStretchLastSection(True)
    list_view.setAlternatingRowColors(True)
    return list_view


def _today():
    from . import planning

    return planning.today()


def kst_minutes(value):
    """An ISO UTC stamp as Korean local time "YYYY-MM-DD HH:MM"; anything unparsable is shown as stored."""
    return record_time(value)


def _fill(table, rows, columns):
    table.setRowCount(0)
    for index, row in enumerate(rows):
        table.insertRow(index)
        for column, label in enumerate(columns):
            value = label(row) if callable(label) else row.get(label)
            text = "" if value is None else str(value)
            item = QTableWidgetItem(text)
            item.setToolTip(text)
            if column == 0:
                item.setData(Qt.ItemDataRole.UserRole, row)
            table.setItem(index, column, item)
    if rows:
        table.resizeColumnToContents(0)
        table.setColumnWidth(0, min(max(table.columnWidth(0), 125), 420))
    state = getattr(table, "empty_state", None)
    if state is not None:
        state.sync(not rows)
    table.updateGeometry()


def _selected(table):
    item = table.item(table.currentRow(), 0)
    return item.data(Qt.ItemDataRole.UserRole) if item else None


def annual_registered_message(start, today_value=None):
    """Feedback after converting a forecast whose start day was already past (no start reminder is scheduled for it)."""
    today_value = today_value or _today()
    return f"저장했습니다. {ANNUAL_PAST_NOTE}" if start is not None and start < today_value else "저장했습니다."


def ask_annual_dates(parent, candidate):
    """The 날짜 바꿔 등록 dialog: (start day, due day or None), or None when cancelled."""
    from .planning import annual_start_choices

    default = date.fromisoformat(candidate["preparation"])
    dialog = QDialog(parent)
    dialog.setObjectName("annual.dates")
    dialog.setWindowTitle("날짜 바꿔 등록")
    layout = QVBoxLayout(dialog)
    form = QFormLayout()
    name = QLabel(candidate["title"] + (f" · {candidate['category']}" if candidate["category"] else ""))
    name.setWordWrap(True)
    name.setAccessibleName("업무 이름")
    form.addRow("업무", name)
    start = _day_input(default)
    start.setAccessibleName("착수일 (필수)")
    start.setObjectName("annual.dates.start")
    form.addRow("착수일 (필수)", start)
    layout.addLayout(form)
    quick = QHBoxLayout()
    quick.addWidget(QLabel("빠른 선택"))
    for label, day in annual_start_choices(candidate):
        button = QPushButton(f"{label} · {schedule_date(day.isoformat(), _today())}")
        button.setObjectName("annual.dates.quick")
        button.clicked.connect(lambda _=False, day=day: start.setDate(QDate(day.year, day.month, day.day)))
        quick.addWidget(button)
    quick.addStretch()
    layout.addLayout(quick)
    due_on = QCheckBox("마감일도 정하기 (선택)")
    due_on.setObjectName("annual.dates.dueOn")
    due = _day_input(default)
    due.setAccessibleName("마감일 (선택)")
    due.setObjectName("annual.dates.due")
    due.setEnabled(False)
    due_on.toggled.connect(due.setEnabled)
    layout.addLayout(_row(due_on, due))
    layout.addWidget(QLabel("마감일을 비워 두면 공문이 올 때 정해집니다."))
    note = QLabel()
    note.setObjectName("muted")
    note.setWordWrap(True)
    note.setAccessibleName("날짜 안내")
    layout.addWidget(note)

    def current():
        value = start.date()
        return date(value.year(), value.month(), value.day())

    def explain(*_):
        day, lines = current(), []
        if day < _today():
            lines.append("이미 지난 날입니다. 등록하면 오늘부터 시작으로 바꿀지 묻습니다.")
        elif day.weekday() >= 5:
            lines.append("휴일(주말)이면 달력에는 직전 근무일로 표시됩니다.")
        if candidate["anchor"] and day != default:
            lines.append(f"학사 기준({candidate['anchor']})에서 벗어난 날짜입니다.")
        note.setText("\n".join(lines))
        note.setVisible(bool(lines))

    start.dateChanged.connect(explain)
    explain()
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("등록")
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("취소")
    layout.addWidget(buttons)
    buttons.rejected.connect(dialog.reject)
    result = {}

    def accept():
        first = current()
        if first < _today():
            if QMessageBox.question(dialog, "지난 날짜", "이미 지난 날입니다. 오늘부터 시작으로 등록할까요?",
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.Yes) != QMessageBox.StandardButton.Yes:
                return
            first = _today()
        last = None
        if due_on.isChecked():
            picked = due.date()
            last = date(picked.year(), picked.month(), picked.day())
            if last < first:
                note.setText("마감일은 착수일보다 빠를 수 없습니다.")
                note.show()
                return
        result["value"] = (first, last)
        dialog.accept()

    buttons.accepted.connect(accept)
    return result["value"] if dialog.exec() == QDialog.DialogCode.Accepted else None


def ask_first_reminder(parent, title, evidence):
    """The first-reminder-time dialog of a preparation-reminder proposal; the local datetime or None on cancel."""
    dialog = QDialog(parent)
    dialog.setWindowTitle("준비 알림 승인")
    layout = QFormLayout(dialog)
    layout.addRow("업무", QLabel(title))
    layout.addRow("완료 근거", QLabel(" · ".join(evidence)))
    schedule = QDateTimeEdit(QDateTime.currentDateTime().addDays(1))
    schedule.setDisplayFormat("yyyy-MM-dd HH:mm")
    schedule.setCalendarPopup(True)
    layout.addRow("첫 알림 (한국 시각)", schedule)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addRow(buttons)
    if dialog.exec():
        return datetime.fromisoformat(schedule.dateTime().toString("yyyy-MM-ddTHH:mm"))
    return None


def ask_wait_settings(parent, default_text, *, clock="", auto_return=False):
    """Recheck "date[ time]" text and whether the task returns by itself at that time; None on cancel.

    The date and clock are checked inside the dialog, which stays open with the problem shown under the field.
    """
    from .waiting import WAIT_MODES, parse_recheck

    dialog = QDialog(parent)
    dialog.setWindowTitle("대기 재확인")
    layout = QFormLayout(dialog)
    day = QLineEdit(default_text)
    day.setAccessibleName("재확인 날짜")
    day.setPlaceholderText("YYYY-MM-DD")
    time_text = QLineEdit(clock or "")
    time_text.setAccessibleName("재확인 시각")
    time_text.setPlaceholderText("HH:MM · 선택")
    kind = QComboBox()
    kind.setAccessibleName("대기 방식")
    kind.addItems(WAIT_MODES)
    kind.setCurrentIndex(1 if auto_return else 0)
    problem = QLabel()
    problem.setObjectName("wait.error")
    problem.setAccessibleName("대기 재확인 오류")
    theme.styled(problem, "color:@danger_line@")
    problem.setWordWrap(True)
    problem.hide()
    layout.addRow("대기 방식", kind)
    layout.addRow("재확인 날짜 (YYYY-MM-DD)", day)
    layout.addRow("재확인 시각 (HH:MM, 한국 시각 · 선택)", time_text)
    layout.addRow(problem)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)

    def accept():
        try:
            parse_recheck(day.text(), time_text.text())
        except ValueError as error:
            problem.setText(str(error))
            problem.show()
            (time_text if "시각" in str(error) else day).setFocus()
            return
        dialog.accept()

    buttons.accepted.connect(accept)
    buttons.rejected.connect(dialog.reject)
    layout.addRow(buttons)
    return (" ".join(filter(None, (day.text().strip(), time_text.text().strip()))), kind.currentIndex() == 1) if dialog.exec() else None


class PlanningPanel(QWidget):
    open_review = None  # set by the workspace: shows the 확인함 queue
    open_academic = None  # set by the workspace: shows the 학사 일정 tab

    def __init__(self, store, changed, parent=None):
        super().__init__(parent)
        self.store = store
        self.planning = PlanningStore(store)
        self.changed = changed
        base = QVBoxLayout(self)
        base.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget()
        self._pages = {}
        base.addWidget(self.tabs)
        self.feedback = QLabel()
        self.feedback.setObjectName("muted")
        self.feedback.setWordWrap(True)
        base.addWidget(self.feedback)
        self._annual_page()
        self._repeat_page()
        self._records_page()
        self._annual_tab = self.tab_page("annual")
        self._record_tab = self.tab_page("records")
        self._record_pages = (self.tab_page("records"),)
        self._active_section = None
        self.tabs.currentChanged.connect(self.refresh)
        self.refresh()

    def select_section(self, section):
        if self._active_section == section:
            return
        current = self.tabs.currentWidget()
        if self._active_section == "업무 기록":
            self._record_tab = current
        elif self._active_section == "연간 업무" or current not in self._record_pages:
            self._annual_tab = current
        records = section == "업무 기록"
        shown = 0
        for i in range(self.tabs.count()):
            visible = (self.tabs.widget(i) in self._record_pages) == records
            self.tabs.setTabVisible(i, visible)
            shown += visible
        self.tabs.tabBar().setVisible(shown > 1)  # 업무 기록 has a single page: no sub-tab bar
        self.tabs.setCurrentWidget(self._record_tab if records else self._annual_tab)
        self._active_section = section

    def tab_page(self, key):
        return self._pages[key]

    def show_tab(self, key):
        self.tabs.setCurrentWidget(self._pages[key])

    def current_tab_key(self):
        page = self.tabs.currentWidget()
        return next((key for key, value in self._pages.items() if value is page), None)

    def _page(self, title, key):
        page = QWidget()
        page.setObjectName(f"planTab.{key}")
        self._pages[key] = page
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 12, 10, 8)
        layout.setSpacing(9)
        self.tabs.addTab(page, title)
        return layout

    def _annual_page(self):
        layout = self._page("연간 업무", "annual")
        period_year, basis = self.planning.current_annual_selection()
        self.year = QSpinBox()
        self.year.setRange(1900, 9998)
        self.year.setValue(period_year)
        self.year.setAccessibleName("계획 연도")
        self.year.valueChanged.connect(self.refresh)
        self.year_basis = QComboBox()
        self.year_basis.setAccessibleName("연도 기준")
        for label, key in (("달력 연도", "calendar"), ("학사 연도", "academic"), ("회계 연도", "fiscal")):
            self.year_basis.addItem(label, key)
        self.year_basis.setCurrentIndex(self.year_basis.findData(basis))
        self.year_start = QSpinBox()
        self.year_start.setRange(1, 12)
        self.year_start.setSuffix("월")
        self.year_start.setAccessibleName("연도 시작월")
        self.year_period = QLabel()
        self.year_period.setObjectName("muted")
        self._load_year_start()
        self.year_basis.currentIndexChanged.connect(self._change_year_basis)
        self.year_start.valueChanged.connect(self._change_start_month)
        layout.addLayout(_row(QLabel("계획 연도"), self.year, self.year_basis, QLabel("시작월"),
                              self.year_start, self.year_period))
        # UA-27: the two most used actions stay visible; the other import / export actions sit under one menu.
        transfer = QToolButton()
        transfer.setObjectName("plan.annual.transfer")
        transfer.setText("가져오기/내보내기 ▾")
        transfer.setAccessibleName("가져오기/내보내기")
        theme.styled(transfer, "QToolButton {background:@surface@;color:@ink_soft@;font-weight:600;border:1px solid @line@;border-radius:7px;padding:5px 14px;}"
                               "QToolButton:hover {background:@surface_hover@;border-color:@line_strong@;}"
                               "QToolButton:pressed {background:@surface_pressed@;}"
                               "QToolButton:focus {background:@surface@;border:1px solid @focus@;}"
                               "QToolButton::menu-indicator {image:none;width:0;}")
        transfer.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        transfer.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        transfer_menu = QMenu(transfer)
        transfer_menu.setObjectName("plan.annual.transferMenu")
        transfer_menu.setToolTipsVisible(True)
        for caption, name, action, tip in (
                ("학사일정 가져오기", "importAcademic", lambda: self._import(True),
                 "학교 학사 일정 표(CSV·TSV: 일정명, 날짜)를 학사 일정으로 가져옵니다."),
                ("문서에서 일지 가져오기(직접 확인하며)…", "reviewDocument", self._import_mixed,
                 "지난 업무일지가 한글·Word·PDF·엑셀 문서로만 있을 때, 원문을 보며 표에 옮겨 적어 가져옵니다."),
                ("TSV 양식 저장", "saveTemplate", self._annual_template,
                 "빈 업무일지 양식 파일을 저장합니다. 엑셀 등에서 채운 뒤 '업무일지 가져오기'로 가져옵니다.")):
            entry = transfer_menu.addAction(caption, action)
            entry.setObjectName("plan.annual." + name)
            entry.setToolTip(tip)
            entry.setStatusTip(tip)
        transfer.setMenu(transfer_menu)
        self.annual_transfer = transfer
        academic_link = _button("학사 일정은 학사 일정 탭에서 관리합니다 ›", lambda: self.open_academic and self.open_academic(),
                                "plan.annual.academicLink")
        academic_link.setFlat(True)
        layout.addLayout(_row(_button("업무일지 가져오기", lambda: self._import(False)),
                              _button("저장한 초안…", self._open_drafts), transfer, academic_link))
        self.annual = _table(["예상 업무", "분류", "관측 근거", "착수 후보", "상태"], "연간 업무 후보", "이 연도에 예상되는 업무가 없습니다. 업무일지를 가져오면 후보가 생깁니다.")
        self.annual.setColumnWidth(2, 150)
        self.annual.setColumnWidth(3, 230)  # "11/30(월) · 9일 지남 · …" must not be cut
        layout.addWidget(self.annual, 3)
        self.annual_evidence = QLabel()
        self.annual_evidence.setObjectName("muted")
        self.annual_evidence.setAccessibleName("선택한 연간 업무의 예측 근거")
        self.annual_evidence.setTextFormat(Qt.TextFormat.PlainText)
        self.annual_evidence.setWordWrap(True)
        self.annual_evidence.hide()
        self.annual.itemSelectionChanged.connect(self._show_annual_evidence)
        layout.addWidget(self.annual_evidence)
        self.annual.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)  # several rows: 올해도 진행 in bulk
        decisions = []
        for caption, choice in (("올해도 진행", "올해도 진행"), ("날짜 바꿔 등록…", "날짜 바꿔 등록"),
                                ("나중에", "아직 모름"), ("올해 해당 없음", "올해 해당 없음")):
            button = _button(caption, lambda _, action=choice: self._annual_decision(action),
                             "plan.annual.dates" if choice == "날짜 바꿔 등록" else None)
            button.setToolTip(ANNUAL_HINTS[choice])
            decisions.append(button)
        self.annual_dates_button = decisions[1]
        layout.addLayout(_row(*decisions, _button("전환한 업무 취소…", self._cancel_annual)))
        self.cancellations = _table(["취소한 업무", "계획 연도", "확인 요청 시각 (한국 시각)"], "연간 업무 취소 확인", "취소한 업무가 없습니다.")
        self.cancellations.MIN_ROWS = 1  # usually empty: one row of room is enough for the message
        layout.addWidget(self.cancellations, 1)
        layout.addLayout(_row(_button("올해는 더 없음", lambda: self._answer_cancel(False)),
                              _button("다시 올 수 있음", lambda: self._answer_cancel(True))))

    def _repeat_page(self):
        layout = self._page("반복 업무", "repeat")
        layout.addWidget(QLabel("반복 규칙"))
        self.repeats = _table(["업무", "시작일", "반복", "상태"], "반복 규칙", "등록한 반복 규칙이 없습니다.")
        layout.addWidget(self.repeats, 1)
        layout.addLayout(_row(_button("반복 규칙 추가…", self._add_repeat),
                              _button("규칙 수정…", self._edit_repeat),
                              _button("예정 회차…", self._edit_occurrence),
                              _button("선택 반복 중단", self._stop_repeat)))
        layout.addLayout(_row(_button("학사 기준 일정 변경…", self._edit_academic_event)))
        link = _button("새 제안은 확인함에서 확인합니다 ›", lambda: self.open_review and self.open_review(),
                       "plan.repeat.reviewLink")
        link.setFlat(True)
        layout.addLayout(_row(QLabel("사용 중인 준비 알림"), link))
        self.habits = _table(["업무", "완료 근거", "반복", "첫 알림 (한국 시각)"], "사용 중인 준비 알림", "사용 중인 준비 알림이 없습니다.")
        layout.addWidget(self.habits, 1)
        layout.addLayout(_row(_button("완료 기록 다시 확인", self._refresh_habits, "plan.repeat.refreshHabits"),
                              _button("알림 중단", self._stop_habit, "plan.repeat.stopHabit")))

    def _records_page(self):
        from .search_filters import DATE_FIELDS, STATUS_CHOICES

        layout = self._page("검색·기록·보고", "records")
        self.record_kind = QComboBox()
        self.record_kind.setObjectName("records.kind")
        self.record_kind.setAccessibleName("업무 기록 보기")
        self.record_kind.addItems(["업무 기록", "변경 이력", "업무 자료 검색", "기간 보고", ARCHIVED_VIEW])
        self.record_kind.currentTextChanged.connect(self.refresh)
        self.term = QLineEdit()
        self.term.setPlaceholderText("제목 · 구분 · 원본 · 업무 기록")
        self.term.setMaxLength(200)
        self.term.returnPressed.connect(self.refresh)
        self.earliest = _day_input(today() - timedelta(days=29))
        self.latest = _day_input(today())
        self.lookup = _button("조회", self.refresh)
        self.export_button = _button("내보내기…", self._export)
        layout.addLayout(_row(self.record_kind, self.term, self.lookup, self.export_button))  # one row, not a lone button below
        self.search_category = QComboBox()
        self.search_status = QComboBox()
        self.search_status.addItem("모든 상태", None)
        for value in STATUS_CHOICES:
            self.search_status.addItem(value, value)
        self.search_priority = QComboBox()
        self.search_priority.addItem("모든 중요도", None)
        for value, label in enumerate(("일반", "중요", "매우 중요", "낮음")):
            self.search_priority.addItem(label, value)
        self.search_field = QComboBox()
        for key, title in DATE_FIELDS.items():
            self.search_field.addItem(title, key)
        self.search_period = QCheckBox("기간 제한")
        self.search_range = QComboBox()
        self.search_range.addItem("시작일과 종료일", "both")
        self.search_range.addItem("시작일 이후", "first")
        self.search_range.addItem("종료일 이전", "last")
        layout.addLayout(_row(self.search_category, self.search_status, self.search_priority, self.search_field))
        layout.addLayout(_row(self.search_period, self.search_range, self.earliest, self.latest))
        self.records_note = QLabel()
        self.records_note.setObjectName("records.note")
        self.records_note.setAccessibleName("검색 결과 안내")
        self.records_note.setWordWrap(True)
        self.records_note.setTextFormat(Qt.PlainText)
        self.records_note.hide()
        self._export_ids = None
        self._export_scope = "전체 업무"
        layout.addWidget(self.records_note)
        self.records = _table(["종류", "제목", "내용", "시각 (한국 시각)"], "업무 기록 검색과 보고", "표시할 기록이 없습니다.")
        self.records.cellDoubleClicked.connect(self._open_record)
        from .qt_task_menu import install as install_task_menu
        install_task_menu(self.records, self._menu_host, self._record_task)
        layout.addWidget(self.records, 1)
        self.archive_view = QWidget()
        self.archive_view.setObjectName("records.archiveView")
        archive_layout = QVBoxLayout(self.archive_view)
        archive_layout.setContentsMargins(0, 0, 0, 0)
        self.archive = _table(["업무", "보관 시각 (한국 시각)", "처리"], "보관 업무", "보관한 업무가 없습니다.")
        self.archive.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.archive.customContextMenuRequested.connect(self._show_archive_menu)
        self.archive.currentCellChanged.connect(self._sync_restore_label)
        archive_layout.addWidget(self.archive, 1)
        self.restore_button = _button("선택 업무 보관 해제", self._restore_task, "records.archiveRestore")
        archive_layout.addLayout(_row(_button("업무 보관…", self._choose_archive, "records.archiveTask"),
                                      self.restore_button,
                                      _button("연결 원본 삭제…", self._delete_archive_sources,
                                              "records.archiveDeleteSources")))
        layout.addWidget(self.archive_view, 1)
        self.archive_view.hide()

    def refresh(self, *_):
        try:
            mode = self.current_tab_key()
            if mode == "annual":
                selected = _selected(self.annual)
                basis = self.year_basis.currentData()
                start, end = self.planning.annual_period(self.year.value(), basis)
                self.year_period.setText(f"{day_label(start, current_day())} – {day_label(end - timedelta(days=1), current_day())}")
                annual = self.planning.annual_period_candidates(self.year.value(), basis)
                _fill(self.annual, annual, ("title", "category", lambda r: f"{r['observed']} · {r['evidence_years']}년",
                                           self._projected_date, self._annual_state))
                if selected:
                    self._select_annual(selected)
                _fill(self.cancellations, self.planning.annual_cancellations(), ("title", "year", lambda row: kst_minutes(row.get("requested_utc"))))
            elif mode == "repeat":
                selected = _selected(self.repeats)
                _fill(self.repeats, self.planning.recurrences(),
                      ("title", lambda r: schedule_date(r["first_date"], _today()), lambda r: FREQUENCIES[r["frequency"]],
                       lambda r: "기준일 확인 필요" if r.get("pending") else "사용 중" if r["is_active"] else "중단"))
                if selected:
                    for row in range(self.repeats.rowCount()):
                        if self.repeats.item(row, 0).data(Qt.UserRole)["id"] == selected["id"]:
                            self.repeats.selectRow(row)
                            break
                _fill(self.habits, [h for h in self.planning.list_habits() if h["state"] == "active"],
                      ("title", lambda r: " · ".join(r["evidence"]),
                       lambda r: "매일" if r["interval_days"] == 1 else "매주",
                       lambda r: schedule_from_iso(r.get("first_local"), _today(), relative=False)))
            elif mode == "records":
                self._refresh_records()
        except (ValueError, OSError, DatabaseError) as exc:
            self.feedback.setText(str(exc))

    def _run(self, action, message="저장했습니다.", *, no_change_if_none=False):
        try:
            value = action()
            if no_change_if_none and value is None:
                return
            self.feedback.setText("이미 처리되었거나 선택 상태가 바뀌었습니다." if value is False else message)
            self.refresh()
            self.changed()
        except (ValueError, OSError, DatabaseError) as exc:
            self.feedback.setText(str(exc))

    def _import(self, academic, path=None, parent=None):
        """표준 CSV·TSV 가져오기 (preview, confirm). ``path`` skips the file dialog and ``parent`` owns the dialogs (the first-run
        window passes both). Returns the number of rows imported, or None when nothing was (cancelled or failed: see ``feedback``)."""
        owner = parent or self
        if path is None:
            path, _ = QFileDialog.getOpenFileName(owner, "표준 CSV·TSV 가져오기", "", "표준 구분 파일 (*.csv *.tsv *.txt)")
        if not path:
            return None
        path = Path(path)
        delimiter = "," if path.suffix.lower() == ".csv" else "\t"
        try:
            if path.stat().st_size > 4 * 1024 * 1024:
                raise ValueError("탭 구분 파일은 최대 4MB입니다.")
            text = path.read_text(encoding="utf-8-sig")
            rows = parse_annual_tsv(text, academic, delimiter=delimiter)
            if not rows:
                raise ValueError("가져올 행이 없습니다.")
            dialog = QDialog(owner)
            dialog.setWindowTitle(f"{len(rows)}개 행을 가져오기 전에 확인")
            dialog.resize(680, 360)
            layout = QVBoxLayout(dialog)
            preview = _table(["일정명", "날짜"] if academic else ["업무명", "관측일", "구분", "기준 일정"], "가져올 행")
            _fill(preview, [dict(enumerate(row)) for row in rows], tuple(range(len(rows[0]))))
            layout.addWidget(preview)
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            buttons.accepted.connect(dialog.accept)
            buttons.rejected.connect(dialog.reject)
            layout.addWidget(buttons)
            if dialog.exec():
                imported = []
                self._run(lambda: imported.append(self.planning.import_annual(text, academic, delimiter=delimiter)),
                          f"{len(rows)}개 행을 가져왔습니다.")
                if self.planning.import_notes:
                    self.feedback.setText(self.feedback.text() + "\n" + "\n".join(self.planning.import_notes))
                return len(rows) if imported else None
        except (ValueError, OSError) as exc:
            self.feedback.setText(str(exc))
            if path.suffix.lower() == ".csv":
                from .documents import read_document

                try:
                    original = self.store.create_source(documents=[read_document(path)])
                    self.changed()
                    self.feedback.setText(f"{exc} 원본을 미처리 자료함에 보관했습니다.")
                except (ValueError, OSError, DatabaseError):
                    pass

    def _annual_template(self):
        academic = QMessageBox.question(self, "가져오기 양식",
                                        "학사일정 양식을 저장할까요? 아니요를 선택하면 업무일지 양식을 저장합니다.",
                                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No |
                                        QMessageBox.StandardButton.Cancel)
        if academic == QMessageBox.StandardButton.Cancel:
            return
        is_academic = academic == QMessageBox.StandardButton.Yes
        filename, _ = QFileDialog.getSaveFileName(self, "새 양식 저장", "학사일정.tsv" if is_academic else "업무일지.tsv",
                                                  "탭 구분 파일 (*.tsv)")
        if filename:
            def write():
                with Path(filename).open("x", encoding="utf-8-sig", newline="") as stream:
                    stream.write("일정명\t날짜\r\n" if is_academic else "업무명\t관측일\t구분\t기준 학사일정\r\n")
            self._run(write, "양식을 저장했습니다.")

    def _import_mixed(self):
        from .documents import DOCUMENT_SUFFIXES
        from .qt_attachment_loader import AttachmentIntake

        if getattr(self, "_history_read_job", None) is not None:
            self.feedback.setText("읽고 있는 업무일지가 있습니다.")
            return
        patterns = " ".join(f"*{suffix}" for suffix in sorted(DOCUMENT_SUFFIXES))
        filename, _ = QFileDialog.getOpenFileName(self, "참고할 업무일지 열기", "", f"업무일지 ({patterns})")
        if not filename:
            return
        self.feedback.setText("선택한 업무일지를 읽고 있습니다.")
        job = self._history_read_job = AttachmentIntake(self, (Path(filename),))
        job.loaded.connect(self._history_loaded, Qt.QueuedConnection)
        job.read_next()

    def _history_loaded(self, filename, kind, material, error):
        job = self._history_read_job
        self._history_read_job = None
        job.deleteLater()
        if self.store.closed:
            return
        try:
            if error or kind != "document":
                raise ValueError(error or "읽을 수 있는 업무일지 문서를 선택하세요.")
            if not material["extracted_text"].strip():
                raise ValueError(material["detail"])
            draft_id = self.planning.start_history_draft(material["extracted_text"], document=material, origin_path=filename)
            self._edit_history_draft(next(item for item in self.planning.history_drafts() if item["id"] == draft_id))
        except (ValueError, OSError, DatabaseError) as exc:
            self.feedback.setText(str(exc))

    def _open_drafts(self):
        drafts = self.planning.history_drafts()
        if not drafts:
            self.feedback.setText("저장한 업무일지 초안이 없습니다.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("저장한 업무일지 초안")
        layout = QFormLayout(dialog)
        choices = QComboBox()
        for item in drafts:
            brief = item["file_name"] or item["original"].splitlines()[0][:55]
            choices.addItem(f"#{item['id']} · {brief}", item)
        layout.addRow("초안", choices)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Open | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        if dialog.exec():
            self._edit_history_draft(choices.currentData())

    def _edit_history_draft(self, item):
        from .qt_log_import import HistoricalDraftDialog

        dialog = HistoricalDraftDialog(self.planning, item, self)
        if dialog.exec():
            self.feedback.setText(dialog.result_message)
            if dialog.imported:
                self.refresh()
                self.changed()

    @staticmethod
    def _annual_state(item):
        if item["state"] == "아직 모름":
            later = item.get("later_until")
            return f"나중에 · {later[5:7].lstrip('0')}/{later[8:].lstrip('0')} 다시 알림" if later else "나중에"
        return item["state"]

    @staticmethod
    def _projected_date(item):
        offset = item["anchor_offset"]
        day = schedule_with_relative(item["preparation"], _today())
        return day if offset is None else f"{day} · D{offset:+d}"

    def _selected_annuals(self):
        rows = sorted({index.row() for index in self.annual.selectionModel().selectedRows()})
        return [self.annual.item(row, 0).data(Qt.ItemDataRole.UserRole) for row in rows]

    def _show_annual_evidence(self):
        picked = self._selected_annuals()
        self.annual_dates_button.setEnabled(len(picked) <= 1)
        if len(picked) > 1:
            self.annual_evidence.setText(f"{len(picked)}건을 선택했습니다. 올해도 진행만 한 번에 처리합니다. "
                                         "날짜를 바꾸려면 한 건씩 선택하세요.")
            self.annual_evidence.show()
            return
        item = _selected(self.annual)
        self.annual_evidence.setVisible(bool(item))
        if not item:
            self.annual_evidence.clear()
            return
        details = [f"최근 관측 {item['observed']} · {item['evidence_years']}개 연도",
                   f"예상 착수 {self._projected_date(item)}"]
        if item["anchor"]:
            details.append(f"기준 일정 {item['anchor']} · 관측 기준일 {item['observed_anchor']} · 계획 기준일 {item['target_anchor']}")
        if item["prior_decision"]:
            details.append(f"직전 연도({item['year'] - 1}) 확인 · {item['prior_decision']}")
        self.annual_evidence.setText("\n".join(details))

    def _select_annual(self, candidate):
        identity = candidate["title"], candidate["category"], candidate["year"]
        for index in range(self.annual.rowCount()):
            row = self.annual.item(index, 0).data(Qt.ItemDataRole.UserRole)
            if (row["title"], row["category"], row["year"]) == identity:
                self.annual.selectRow(index)
                self.annual.scrollToItem(self.annual.item(index, 0))
                return True
        return False

    def select_annual_review(self, review):
        with QSignalBlocker(self.year_basis), QSignalBlocker(self.year):
            self.year_basis.setCurrentIndex(self.year_basis.findData(review["basis"]))
            self.year.setValue(review["period_year"])
        self._load_year_start()
        if self.current_tab_key() != "annual":
            self.show_tab("annual")
        else:
            self.refresh()
        if not self._select_annual(review):
            self.annual.setCurrentItem(None)
            self.annual.clearSelection()

    def _annual_decision(self, action):
        picked = self._selected_annuals()
        if len(picked) > 1:
            return self._annual_bulk(picked, action)
        item = _selected(self.annual)
        if not item:
            return
        if action == "날짜 바꿔 등록":
            dates = ask_annual_dates(self, item)
            if dates is not None:
                self._run(lambda: self.planning.decide_annual(item, "올해도 진행", *dates),
                          annual_registered_message(dates[0]))
            return
        if action == "올해도 진행" and not self._confirm("연간 업무 전환", f"{item['title']}을 업무로 전환할까요?"):
            return
        message = annual_registered_message(date.fromisoformat(item["preparation"])) if action == "올해도 진행" else "저장했습니다."
        self._run(lambda: self.planning.decide_annual(item, action), message)

    def _annual_bulk(self, picked, action):
        if action != "올해도 진행":
            self.feedback.setText("여러 건을 선택했을 때는 올해도 진행만 한 번에 처리합니다. 한 건씩 선택해 주세요.")
            return
        todo = [item for item in picked if item["task_id"] is None and item["state"] != "올해 해당 없음"]
        if not todo:
            self.feedback.setText("선택한 항목은 모두 이미 처리되었습니다.")
            return
        if not self._confirm("연간 업무 전환", f"선택한 {len(todo)}건을 업무로 전환할까요? 날짜는 예상 착수일 그대로입니다."):
            return
        done = 0
        for item in todo:
            try:
                self.planning.decide_annual(item, "올해도 진행")
                done += 1
            except (ValueError, OSError, DatabaseError):
                pass
        skipped = len(picked) - done
        self.feedback.setText(f"{done}건 전환, {skipped}건 건너뜀." if skipped else f"{done}건 전환했습니다.")
        self.refresh()
        self.changed()

    def _load_year_start(self):
        basis = self.year_basis.currentData()
        with QSignalBlocker(self.year_start):
            self.year_start.setEnabled(basis != "calendar")
            self.year_start.setValue(self.planning.annual_start_month(basis))

    def _change_year_basis(self, *_):
        self._load_year_start()
        self._run(lambda: self.store.set_setting("annual_year_basis", self.year_basis.currentData()))

    def _change_start_month(self, *_):
        self._run(lambda: self.planning.set_annual_start_month(self.year_basis.currentData(), self.year_start.value()))

    def _cancel_annual(self):
        item = _selected(self.annual)
        if item and item["task_id"] is not None and self._confirm("전환한 업무 취소", f"{item['title']}을 취소할까요?"):
            self._run(lambda: self.planning.archive_task(item["task_id"], cancel=True), "취소 후 확인함에 보관했습니다.")

    def _answer_cancel(self, returns):
        item = _selected(self.cancellations)
        if item:
            self._run(lambda: self.planning.resolve_annual_cancellation(item["id"], returns))

    def _choose_task(self, title):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        layout = QFormLayout(dialog)
        select = QComboBox()
        for task in self.store.tasks():
            select.addItem(f"{task['title']} (#{task['id']})", task["id"])
        layout.addRow("업무", select)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        return (select.currentData(), None, None, False) if select.count() and dialog.exec() else (None, None, None, False)

    def _add_repeat(self):
        self._open_repeat_rule()

    def _edit_repeat(self):
        item = _selected(self.repeats)
        if item and item["is_active"]:
            self._open_repeat_rule(item)

    def _open_repeat_rule(self, item=None):
        def change():
            initial = None
            if item:
                initial = (RecurrenceRule.decode(item["schedule"]) if item["schedule"]
                           else RecurrenceRule(date.fromisoformat(item["first_date"]), item["frequency"]))
            dialog = RepeatRuleDialog(self, self.planning.repeat_academic_events(),
                                      title=item["title"] if item else "", initial=initial)
            if dialog.exec():
                title, rule, scope = dialog.result_rule
                if item:
                    if not self.planning.update_repeat(item["id"], item["revision"], title, rule, scope=scope):
                        raise ValueError("반복 규칙이 변경되었습니다. 다시 선택하세요.")
                else:
                    self.planning.add_repeat(title, rule)
                return True
        self._run(change, no_change_if_none=True)

    def _edit_occurrence(self):
        def change():
            start = today()
            item = _selected(self.repeats)
            preview = self.planning.preview_recurrences(start, start + timedelta(days=365))
            if item:
                preview = [entry for entry in preview if entry.rule_id == item["id"]]
            if not preview:
                raise ValueError("앞으로 1년 안에 변경할 예정 회차가 없습니다.")
            dialog = RepeatOccurrenceDialog(self, preview)
            if not dialog.exec():
                return
            occurrence, action, title, due = dialog.result_occurrence
            if action == "skip":
                changed = self.planning.skip_repeat_occurrence(occurrence)
            else:
                changed = self.planning.update_repeat_occurrence(occurrence, title, due)
            if not changed:
                raise ValueError("예정 회차가 변경되었습니다. 다시 선택하세요.")
            return True
        self._run(change, no_change_if_none=True)

    def _edit_academic_event(self):
        def change():
            events = self.planning.repeat_academic_events()
            if not events:
                raise ValueError("먼저 학사 일정을 가져오세요.")
            dialog = QDialog(self)
            dialog.setWindowTitle("학사 기준 일정 변경")
            layout = QFormLayout(dialog)
            select = QComboBox()
            for event in events:
                select.addItem(f"{event['day']} · {event['name']}", event)
            old_day = lambda: date.fromisoformat(select.currentData()["day"])
            moved = _day_input(old_day())
            select.currentIndexChanged.connect(lambda *_: moved.setDate(QDate(old_day().year, old_day().month, old_day().day)))
            layout.addRow("학사 일정", select)
            layout.addRow("변경 날짜", moved)
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
            buttons.accepted.connect(dialog.accept)
            buttons.rejected.connect(dialog.reject)
            layout.addRow(buttons)
            if not dialog.exec():
                return
            if not self.planning.move_academic_event(select.currentData()["id"], old_day(), moved.date().toPython()):
                raise ValueError("일정이 변경되었습니다. 다시 선택하세요.")
            return True
        self._run(change, no_change_if_none=True)

    def _stop_repeat(self):
        item = _selected(self.repeats)
        if item and self._confirm("반복 규칙 중단", f"{item['title']}의 다음 회차 생성을 중단할까요?"):
            self._run(lambda: self.planning.stop_recurrence(item["id"]))

    def _refresh_habits(self):
        if not self.planning.completion_learning_enabled():
            self.feedback.setText("완료 기록에서 준비 알림 제안이 꺼져 있습니다. 설정 › 업무 습관에서 켜 주세요.")
            return
        self._run(self.planning.refresh_habits)

    def _stop_habit(self):
        item = _selected(self.habits)
        if item and self._confirm("준비 알림 중단", f"{item['title']}의 준비 알림을 중단할까요?"):
            self._run(lambda: self.planning.stop_habit(item["id"]))

    def _choose_archive(self):
        task, _, _, _ = self._choose_task("업무 보관")
        if task is not None:
            self._run(lambda: self.planning.archive_task(task))

    def _restore_task(self):
        item = _selected(self.archive)
        if item and item.get("annual_cancellation"):
            self.feedback.setText("연간 전환 업무의 취소는 연간 업무의 취소 확인에서 처리합니다.")
        elif item:
            self._run(lambda: self.planning.restore_task(item["id"]))

    @staticmethod
    def _restore_text(item):
        return "선택 업무 취소 해제" if item and item.get("status") == "취소" else "선택 업무 보관 해제"

    def _sync_restore_label(self, *_):
        self.restore_button.setText(self._restore_text(_selected(self.archive)))

    def archive_menu(self, item):
        """The row menu of the archive list: restore, delete linked sources, delete the task for good."""
        menu = QMenu(self.archive)
        menu.addAction(self._restore_text(item), self._restore_task).setObjectName("records.archiveRestoreAction")
        menu.addAction("연결 원본 삭제…", self._delete_archive_sources).setObjectName("records.archiveDeleteSourcesAction")
        menu.addAction("영구 삭제…", self._delete_archived_task).setObjectName("records.archiveDeleteTask")
        return menu

    def _show_archive_menu(self, position):
        row = self.archive.rowAt(position.y())
        if row < 0:
            return
        self.archive.selectRow(row)
        self.archive_menu(_selected(self.archive)).exec(self.archive.viewport().mapToGlobal(position))

    def _delete_archived_task(self):
        from . import task_deletion
        from .desktop_store import _utc_now

        item = _selected(self.archive)
        if not item:
            return
        try:
            review = task_deletion.review_archived(self.store, item["id"])
        except (ValueError, DatabaseError) as exc:
            self.feedback.setText(str(exc))
            return
        box = QMessageBox(QMessageBox.Icon.Warning, "업무 영구 삭제 확인", review["caption"],
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        box.button(QMessageBox.StandardButton.Yes).setText("영구 삭제")
        box.button(QMessageBox.StandardButton.No).setText("취소")
        if box.exec() == QMessageBox.StandardButton.Yes:
            self._run(lambda: task_deletion.delete_archived(self.store, item["id"], review["sources"], _utc_now()) or True,
                      "업무 1건을 영구 삭제했습니다.")

    def _delete_archive_sources(self):
        item = _selected(self.archive)
        if not item:
            return
        try:
            counts = self.planning.archive_source_counts(item["id"])
        except DatabaseError as exc:
            self.feedback.setText(str(exc))
            return
        removable, shared = counts
        if not (removable or shared):
            self.feedback.setText("연결된 원본이 없습니다.")
            return
        message = (f"{item['title']}의 원본 {removable}건을 삭제하고 공유 원본 {shared}건의 연결을 해제할까요?\n"
                   "자동 백업은 기본 30일입니다. 장치 분리나 백업 실패로 정리가 지연될 수 있습니다. "
                   "직접 저장한 백업은 별도로 관리해 주세요.")
        if self._confirm("원본 영구 삭제", message):
            self._run(lambda: self.planning.delete_archive_sources(item["id"], counts), "선택한 원본을 정리했습니다.")

    def _refresh_records(self):
        kind = self.record_kind.currentText()
        searching = kind == "업무 자료 검색"
        report = kind == "기간 보고"
        archived = kind == ARCHIVED_VIEW
        self.archive_view.setVisible(archived)
        self.records.setVisible(not archived)
        self.records_note.hide()
        self._export_ids, self._export_scope = None, "전체 업무"
        self.term.setVisible(not (report or archived))
        self.lookup.setVisible(not archived)
        self.export_button.setVisible(not archived)
        for control in (self.search_category, self.search_status, self.search_priority, self.search_field,
                        self.search_period, self.search_range):
            control.setVisible(searching)
        self.earliest.setVisible(report or searching)
        self.latest.setVisible(report or searching)
        if archived:
            _fill(self.archive, self.planning.archived(), ("title", lambda row: kst_minutes(row.get("archived_utc")), "status"))
            return
        if searching:
            self._refresh_search_categories()
        header = self.records.horizontalHeader()
        header.setStretchLastSection(False)
        self.records.setColumnHidden(3, False)
        for column in range(4):
            expand = kind == "기간 보고" or column in (1, 2)
            header.setSectionResizeMode(column, QHeaderView.Stretch if expand else QHeaderView.ResizeToContents)
        if kind == "기간 보고":
            self.records.setHorizontalHeaderLabels(["분류", "등록", "완료", "보관"])
            _fill(self.records, self.planning.report(self.earliest.date().toPython(), self.latest.date().toPython()),
                  ("분류", "등록", "완료", "보관"))
            self._export_scope = "기간 보고 업무"
        elif kind == "변경 이력":
            from .command_store import CommandService

            self.records.setHorizontalHeaderLabels(["한국 시각", "업무", "변경 전후", "복원"])
            changes = CommandService(self.store).task_change_history(self.term.text())
            _fill(self.records, changes, (lambda row: kst_minutes(row["at_utc"]), "title",
                                   lambda row: format_change_summary(row["event"], _today()), lambda row: "처리됨" if row["closed"] else "복원…" if row["restorable"] else "되돌릴 수 없음"))
            for index, row in enumerate(changes):
                if not row["closed"] and not row["restorable"]:
                    self.records.item(index, 3).setToolTip(row["reason"])
        elif kind == "업무 기록":
            self.records.setHorizontalHeaderLabels(["한국 시각", "업무", "기록", "업무 번호"])
            self.records.setColumnHidden(3, True)  # UA-28: the id means nothing to the user; a double click opens the task
            found = self.planning.history(self.term.text())
            _fill(self.records, found, (lambda row: kst_minutes(row["at_utc"]), "title",
                                        lambda row: localize_dates("끝남" if row["event"] == "완료" else row["event"], _today()), "task_id"))
            self._result_note(found, bool(self.term.text().strip()), "업무 기록")
            if self.term.text().strip():
                self._export_ids, self._export_scope = {row["task_id"] for row in found}, "검색한 업무"
        else:
            self.records.setHorizontalHeaderLabels(["종류", "제목", "내용", "한국 시각"])
            first = last = None
            if self.search_period.isChecked():
                limit = self.search_range.currentData()
                first = self.earliest.date().toPython().isoformat() if limit != "last" else None
                last = self.latest.date().toPython().isoformat() if limit != "first" else None
            rows = self.planning.search(self.term.text(), category=self.search_category.currentData(),
                                        status=self.search_status.currentData(), priority=self.search_priority.currentData(),
                                        first=first, last=last, date_field=self.search_field.currentData())
            _fill(self.records, rows, ("kind", "title", "detail", lambda row: kst_minutes(row.get("at"))))
            conditions = bool(self.term.text().strip()) or any(
                value is not None for value in (self.search_category.currentData(), self.search_status.currentData(),
                                                self.search_priority.currentData())) or first is not None or last is not None
            self._result_note(rows, conditions, "검색")
            if conditions:
                self._export_ids = {row["id"] for row in rows if row["kind"] in ("업무", "기록")}
                self._export_scope = "검색 결과 업무"

    def _result_note(self, rows, conditions, what):
        """Say why a table is empty and when only part of the matches is listed."""
        total = getattr(rows, "total", len(rows))
        term = self.term.text().strip()
        if not rows:
            if conditions:
                text = (f"‘{term}’와 맞는 {what} 결과가 없습니다. 낱말을 줄이거나 띄어쓰기·조사를 바꿔 보세요."
                        if term else f"맞는 {what} 결과가 없습니다. 조건을 바꿔 보세요.")
            elif what == "검색":
                text = "검색어를 입력하거나 구분·상태·기간 조건을 고른 뒤 [조회]를 누르세요."
            else:
                text = ""
        elif total > len(rows):
            text = f"{total}건 중 최근 {len(rows)}건만 표시합니다. 검색어나 조건을 더해 좁혀 보세요."
        else:
            text = ""
        self.records_note.setText(text)
        self.records_note.setVisible(bool(text))

    def _refresh_search_categories(self):
        names = sorted({row[0] for row in self.store._connection.execute(
            "SELECT DISTINCT category FROM task_board WHERE category<>''")})
        if hasattr(self.store, "categories"):
            names = sorted(set(names) | {row["name"] for row in self.store.categories()})
        selected = self.search_category.currentData()
        with QSignalBlocker(self.search_category):
            self.search_category.clear()
            self.search_category.addItem("모든 구분", None)
            for name in names:
                self.search_category.addItem(name, name)
            self.search_category.setCurrentIndex(max(0, self.search_category.findData(selected)))
        return names

    def _menu_host(self):
        window = self.window()
        return window if hasattr(window, "complete") and hasattr(window, "wait_task") else None

    def _record_task(self, index):
        """The task id of a search-result row (task and record rows only; changes and sources have no task menu)."""
        item = self.records.item(index.row(), 0)
        row = item.data(Qt.ItemDataRole.UserRole) if item else None
        if not isinstance(row, dict) or "transaction" in row:
            return None
        if row.get("kind") in ("업무", "기록"):  # 업무 자료 검색
            return row.get("id")
        return row.get("task_id") if "event" in row else None  # 업무 기록

    def _open_record(self, *_):
        item = _selected(self.records)
        if not item:
            return
        if "transaction" in item:
            from .command_store import CommandService

            if not item["closed"] and not item["restorable"]:
                self.feedback.setText(item["reason"])
            elif not item["closed"] and self._confirm("업무 변경 복원", f"{item['title']}\n{item['event']}\n\n이 변경을 되돌릴까요?"):
                self._run(lambda: CommandService(self.store).restore_transaction(item["transaction"]), "업무 변경을 복원했습니다.")
            return
        if item.get("kind") in ("업무", "기록") or ("event" in item and item.get("task_id") is not None):
            from .qt_details import show_task

            ident = item["id"] if "kind" in item else item["task_id"]  # 업무 기록 rows carry task_id
            task = next((row for row in self.store.tasks() if row["id"] == ident), None)
            if task:
                show_task(self, self.store, task)
                self.changed()
            return
        if item.get("kind") != "원본":
            return
        source = self.store.source(item["id"])
        if source is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("저장된 원본 · 자료 #" + str(item["id"]))
        dialog.resize(620, 430)
        layout = QVBoxLayout(dialog)
        from .qt_details import source_view

        layout.addWidget(source_view(source, self.store))
        layout.addWidget(_button("닫기", dialog.accept))
        dialog.exec()

    def _export(self):
        if self._export_ids is not None and not self._export_ids:
            self.feedback.setText("내보낼 검색 결과가 없습니다. 먼저 조건에 맞는 결과를 찾으세요.")
            return
        destination, selected_filter = QFileDialog.getSaveFileName(
            self, "업무 내보내기", "ScheduleHelper-업무.xlsx", "Excel 통합 문서 (*.xlsx);;CSV UTF-8 (*.csv)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if not destination:
            return
        if not Path(destination).suffix:
            destination += ".csv" if "CSV" in selected_filter else ".xlsx"
        replace = False
        if Path(destination).exists():
            if not self._confirm("파일 덮어쓰기", f"{Path(destination).name} 파일이 이미 있습니다. 덮어쓸까요?\n\n{destination}"):
                self.feedback.setText("내보내기를 취소했습니다.")
                return
            replace = True
        dates = (self.earliest.date().toPython(), self.latest.date().toPython()) if self.record_kind.currentText() == "기간 보고" else ()
        try:
            self.planning.export_tasks(destination, *dates, task_ids=self._export_ids, replace=replace)
        except (ValueError, OSError, DatabaseError) as exc:
            self.feedback.setText(korean_error(exc))
            return
        self.feedback.setText(f"{self._export_scope} {self.planning.last_export_count}건을 저장했습니다. {destination}")

    def _confirm(self, title, message):
        return QMessageBox.question(self, title, message, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes
