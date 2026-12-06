"""Native planning, archive and records views for the desktop dashboard."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from sqlite3 import Error as DatabaseError
from threading import Thread

from PySide6.QtCore import QDate, QDateTime, QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDateTimeEdit, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
    QSpinBox, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .planning import PlanningStore, parse_annual_tsv, today
from .qt_recurrence import RepeatOccurrenceDialog, RepeatRuleDialog
from .recurrence_schedule import FREQUENCIES, RecurrenceRule
from .waiting import recheck_text


def _button(title, action):
    button = QPushButton(title)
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


def _table(headers, name):
    list_view = QTableWidget(0, len(headers))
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


def _selected(table):
    item = table.item(table.currentRow(), 0)
    return item.data(Qt.ItemDataRole.UserRole) if item else None


class PlanningPanel(QWidget):
    search_finished = Signal(object, str)
    def __init__(self, store, changed, parent=None, *, adopt_restored=None):
        super().__init__(parent)
        self.store = store
        self.planning = PlanningStore(store)
        self.changed = changed
        self.adopt_restored = adopt_restored
        self.search_selection = None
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
        self._waiting_page()
        self._repeat_page()
        self._archive_page()
        self._records_page()
        self._annual_tab = self.tab_page("annual")
        self._record_tab = self.tab_page("records")
        self._record_pages = (self.tab_page("archive"), self.tab_page("records"))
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
        for i in range(self.tabs.count()):
            self.tabs.setTabVisible(i, (self.tabs.widget(i) in self._record_pages) == records)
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
        for label, basis in (("달력 연도", "calendar"), ("학사 연도", "academic"), ("회계 연도", "fiscal")):
            self.year_basis.addItem(label, basis)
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
        layout.addLayout(_row(_button("업무일지 가져오기", lambda: self._import(False)),
                              _button("학사일정 가져오기", lambda: self._import(True)),
                              _button("TSV 양식 저장", self._annual_template),
                              _button("문서에서 일지 검토…", self._import_mixed),
                              _button("저장한 초안…", self._open_drafts)))
        self.annual = _table(["예상 업무", "분류", "관측 근거", "착수 후보", "상태"], "연간 업무 후보")
        self.annual.setColumnWidth(2, 150)
        self.annual.setColumnWidth(3, 152)
        layout.addWidget(self.annual, 3)
        self.annual_evidence = QLabel()
        self.annual_evidence.setObjectName("muted")
        self.annual_evidence.setAccessibleName("선택한 연간 업무의 예측 근거")
        self.annual_evidence.setTextFormat(Qt.TextFormat.PlainText)
        self.annual_evidence.setWordWrap(True)
        self.annual_evidence.hide()
        self.annual.itemSelectionChanged.connect(self._show_annual_evidence)
        layout.addWidget(self.annual_evidence)
        layout.addLayout(_row(*(_button(choice, lambda _, action=choice: self._annual_decision(action))
                               for choice in ("올해도 진행", "아직 모름", "올해 해당 없음")),
                              _button("전환한 업무 취소…", self._cancel_annual)))
        self.cancellations = _table(["취소한 업무", "계획 연도", "확인 요청 시각"], "연간 업무 취소 확인")
        layout.addWidget(self.cancellations, 1)
        layout.addLayout(_row(_button("올해는 더 없음", lambda: self._answer_cancel(False)),
                              _button("다시 올 수 있음", lambda: self._answer_cancel(True))))

    def _waiting_page(self):
        layout = self._page("대기 재확인", "waiting")
        self.waiting = _table(["업무", "재확인 (한국 시각)", "이전 상태"], "재확인할 대기 업무")
        self.waiting.setColumnWidth(1, 180)
        layout.addWidget(self.waiting, 1)
        self.next_recheck = _day_input(today() + timedelta(days=1))
        self.next_recheck_clock = _clock_input()
        layout.addLayout(_row(QLabel("다음 재확인"), self.next_recheck, self.next_recheck_clock))
        layout.addLayout(_row(_button("계속 대기", lambda: self._resolve_waiting("계속 대기")),
                              _button("이전 상태 복귀", lambda: self._resolve_waiting("이전 상태 복귀")),
                              _button("완료", lambda: self._resolve_waiting("완료")),
                              _button("업무를 대기로 전환…", self._set_waiting)))

    def _repeat_page(self):
        layout = self._page("반복·습관", "repeat")
        layout.addWidget(QLabel("반복 업무"))
        self.repeats = _table(["업무", "시작일", "반복", "상태"], "반복 규칙")
        layout.addWidget(self.repeats, 1)
        layout.addLayout(_row(_button("반복 규칙 추가…", self._add_repeat),
                              _button("규칙 수정…", self._edit_repeat),
                              _button("예정 회차…", self._edit_occurrence),
                              _button("선택 반복 중단", self._stop_repeat)))
        layout.addLayout(_row(_button("학사 기준 일정 변경…", self._edit_academic_event)))
        layout.addWidget(QLabel("완료 기록에서 찾은 준비 알림"))
        self.habits = _table(["업무", "완료 근거", "반복", "상태", "첫 알림"], "습관 제안")
        layout.addWidget(self.habits, 1)
        layout.addLayout(_row(_button("완료 기록 다시 확인", lambda: self._run(self.planning.refresh_habits)),
                              _button("선택 제안 확인…", self._approve_habit),
                              _button("제안 제외", self._dismiss_habit),
                              _button("알림 중단", self._stop_habit)))

    def _archive_page(self):
        layout = self._page("보관·백업", "archive")
        self.archive = _table(["업무", "보관 시각", "처리"], "보관 업무")
        layout.addWidget(self.archive, 1)
        layout.addLayout(_row(_button("업무 보관…", self._choose_archive),
                              _button("선택 업무 보관 해제", self._restore_task),
                              _button("연결 원본 삭제…", self._delete_archive_sources),
                              _button("백업 저장…", self._backup), _button("새 파일로 복원…", self._restore_db)))
        self.retention = QComboBox()
        self.retention.addItem("원본 복사 보관", "all")
        self.retention.addItem("원본 파일 경로 연결", "path")
        self.retention.addItem("추출 결과만", "extracted")
        self.retention.setCurrentIndex(max(0, self.retention.findData(self.store.get_setting("source_retention"))))
        self.retention.currentIndexChanged.connect(
            lambda *_: self._run(lambda: self.store.set_setting("source_retention", self.retention.currentData()),
                                 "선택한 방식은 다음에 접수하는 원본부터 적용합니다.")
        )
        self.automatic = QComboBox()
        self.automatic.addItem("자동 백업 사용", "on")
        self.automatic.addItem("자동 백업 중단", "off")
        self.automatic.setCurrentIndex(1 if self.store.get_setting("automatic_backup") == "off" else 0)
        self.automatic.currentIndexChanged.connect(
            lambda *_: self._run(lambda: self.store.set_setting("automatic_backup", self.automatic.currentData()))
        )
        layout.addLayout(_row(QLabel("새 자료 보관"), self.retention, self.automatic,
                              _button("오늘 자동 백업", lambda: self._backup_job(
                                  lambda planning: planning.daily_backup(), "오늘 자동 백업을 확인했습니다."))))
        self.extra_backup_label = QLabel()
        self.extra_backup_label.setTextFormat(Qt.PlainText)
        self.extra_backup_label.setWordWrap(True)
        self.extra_backup_label.setText(self.store.get_setting("additional_backup_root") or "추가 자동 백업 폴더 없음")
        layout.addWidget(self.extra_backup_label)
        layout.addLayout(_row(_button("추가 자동 백업 폴더…", self._choose_extra_backup),
                              _button("추가 대상 해제", lambda: self._save_extra_backup(None))))
        notice = QLabel("자동 백업은 기본 30일입니다. 장치가 분리되거나 백업이 실패하면 정리가 지연될 수 있습니다.")
        notice.setWordWrap(True)
        notice.setObjectName("muted")
        layout.addWidget(notice)

    def _records_page(self):
        from .search_filters import DATE_FIELDS, STATUS_CHOICES

        layout = self._page("검색·기록·보고", "records")
        self.record_kind = QComboBox()
        self.record_kind.addItems(["업무 기록", "변경 이력", "업무 자료 검색", "기간 보고"])
        self.record_kind.currentTextChanged.connect(self.refresh)
        self.term = QLineEdit()
        self.term.setPlaceholderText("제목 · 구분 · 원본 · 업무 기록")
        self.term.setMaxLength(200)
        self.term.returnPressed.connect(self.refresh)
        self.earliest = _day_input(today() - timedelta(days=29))
        self.latest = _day_input(today())
        self.natural_search = _button("AI 자연어 검색…", self._start_natural_search)
        self.search_finished.connect(self._show_natural_search)
        layout.addLayout(_row(self.record_kind, self.term, _button("조회", self.refresh), self.natural_search))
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
        layout.addLayout(_row(self.search_period, self.search_range, self.earliest, self.latest,
                              _button("내보내기…", self._export)))
        self.records = _table(["종류", "제목", "내용", "시각"], "업무 기록 검색과 보고")
        self.records.cellDoubleClicked.connect(self._open_record)
        layout.addWidget(self.records, 1)

    def refresh(self, *_):
        try:
            mode = self.current_tab_key()
            if mode == "annual":
                selected = _selected(self.annual)
                basis = self.year_basis.currentData()
                start, end = self.planning.annual_period(self.year.value(), basis)
                self.year_period.setText(f"{start:%Y-%m-%d} – {end - timedelta(days=1):%Y-%m-%d}")
                annual = self.planning.annual_period_candidates(self.year.value(), basis)
                _fill(self.annual, annual, ("title", "category", lambda r: f"{r['observed']} · {r['evidence_years']}년",
                                           self._projected_date, "state"))
                if selected:
                    self._select_annual(selected)
                _fill(self.cancellations, self.planning.annual_cancellations(), ("title", "year", "requested_utc"))
            elif mode == "waiting":
                _fill(self.waiting, self.planning.waiting_reviews(), (
                    "title", lambda r: recheck_text(r["recheck_date"], r["recheck_time"]), "waiting_prior_state"))
            elif mode == "repeat":
                selected = _selected(self.repeats)
                _fill(self.repeats, self.planning.recurrences(),
                      ("title", "first_date", lambda r: FREQUENCIES[r["frequency"]],
                       lambda r: "기준일 확인 필요" if r.get("pending") else "사용 중" if r["is_active"] else "중단"))
                if selected:
                    for row in range(self.repeats.rowCount()):
                        if self.repeats.item(row, 0).data(Qt.UserRole)["id"] == selected["id"]:
                            self.repeats.selectRow(row)
                            break
                statuses = {"pending": "확인 대기", "active": "알림 사용 중", "dismissed": "제외", "stopped": "중단"}
                _fill(self.habits, self.planning.list_habits(), ("title", lambda r: " · ".join(r["evidence"]),
                      lambda r: "매일" if r["interval_days"] == 1 else "매주",
                      lambda r: statuses[r["state"]], "first_local"))
            elif mode == "archive":
                _fill(self.archive, self.planning.archived(), ("title", "archived_utc",
                      "status"))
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

    def _import(self, academic):
        filename, _ = QFileDialog.getOpenFileName(self, "표준 CSV·TSV 가져오기", "", "표준 구분 파일 (*.csv *.tsv *.txt)")
        if not filename:
            return
        path = Path(filename)
        delimiter = "," if path.suffix.lower() == ".csv" else "\t"
        try:
            if path.stat().st_size > 4 * 1024 * 1024:
                raise ValueError("탭 구분 파일은 최대 4MB입니다.")
            text = path.read_text(encoding="utf-8-sig")
            rows = parse_annual_tsv(text, academic, delimiter=delimiter)
            if not rows:
                raise ValueError("가져올 행이 없습니다.")
            dialog = QDialog(self)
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
                self._run(lambda: self.planning.import_annual(text, academic, delimiter=delimiter), f"{len(rows)}개 행을 가져왔습니다.")
        except (ValueError, OSError) as exc:
            self.feedback.setText(str(exc))
            if path.suffix.lower() == ".csv":
                from .documents import read_document

                try:
                    original = self.store.create_source(documents=[read_document(path)])
                    self.store.mark_analysis_failed(original)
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
    def _projected_date(item):
        offset = item["anchor_offset"]
        day = item["preparation"]
        return day if offset is None else f"{day} · D{offset:+d}"

    def _show_annual_evidence(self):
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
        item = _selected(self.annual)
        if item:
            if action == "올해도 진행" and not self._confirm("연간 업무 전환", f"{item['title']}을 업무로 전환할까요?"):
                return
            self._run(lambda: self.planning.decide_annual(item, action))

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

    def _resolve_waiting(self, action):
        item = _selected(self.waiting)
        if item:
            if action == "완료" and not self._confirm("업무 완료", f"{item['title']}을 끝냄으로 표시할까요?"):
                return
            next_day = self.next_recheck.date().toPython() if action == "계속 대기" else None
            self._run(lambda: self.planning.resolve_waiting(
                item, action, next_day, recheck_time=self.next_recheck_clock.text().strip()))

    def _choose_task(self, title):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        layout = QFormLayout(dialog)
        select = QComboBox()
        for task in self.store.tasks():
            if title == "업무 보관" or task["status"] != "끝남":
                select.addItem(f"{task['title']} (#{task['id']})", task["id"])
        layout.addRow("업무", select)
        day = _day_input(today() + timedelta(days=1))
        clock = _clock_input()
        kind = QComboBox()
        kind.addItems(["회신·결재 대기 (재확인)", "지정 시각까지 대기 (자동 복귀)"])
        if title != "업무 보관":
            layout.addRow("대기 방식", kind)
            layout.addRow("재확인 또는 복귀 날짜", day)
            layout.addRow("재확인 시각 (한국 시각)", clock)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        return (select.currentData(), day.date().toPython(), clock.text().strip(), kind.currentIndex() == 1) if (
            select.count() and dialog.exec()) else (None, None, None, False)

    def _set_waiting(self):
        task, day, clock, auto_return = self._choose_task("업무를 대기로 전환")
        if task is not None:
            self._run(lambda: self.planning.set_waiting(task, day, recheck_time=clock, auto_return=auto_return))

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

    def _approve_habit(self):
        item = _selected(self.habits)
        if not item or item["state"] != "pending":
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("준비 알림 승인")
        layout = QFormLayout(dialog)
        layout.addRow("업무", QLabel(item["title"]))
        layout.addRow("완료 근거", QLabel(" · ".join(item["evidence"])))
        schedule = QDateTimeEdit(QDateTime.currentDateTime().addDays(1))
        schedule.setDisplayFormat("yyyy-MM-dd HH:mm")
        schedule.setCalendarPopup(True)
        layout.addRow("첫 알림 (한국 시각)", schedule)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        if dialog.exec():
            first = datetime.fromisoformat(schedule.dateTime().toString("yyyy-MM-ddTHH:mm"))
            self._run(lambda: self.planning.resolve_habit(item["id"], first))

    def _dismiss_habit(self):
        item = _selected(self.habits)
        if item:
            self._run(lambda: self.planning.resolve_habit(item["id"], None))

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
        if item:
            self._run(lambda: self.planning.restore_task(item["id"]))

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

    def _backup(self):
        path, _ = QFileDialog.getSaveFileName(self, "새 백업 파일 저장", "schedule-backup.sqlite3", "SQLite (*.sqlite3)")
        if path:
            self._backup_job(lambda planning: planning.backup(path), f"백업 파일을 저장했습니다. {path}")

    def _choose_extra_backup(self):
        root = self.store.get_setting("additional_backup_root") or ""
        path = QFileDialog.getExistingDirectory(self, "추가 자동 백업 폴더 선택", root)
        if path:
            self._save_extra_backup(path)

    def _save_extra_backup(self, path):
        self._run(lambda: self.planning.set_additional_backup(path))
        self.extra_backup_label.setText(self.store.get_setting("additional_backup_root") or "추가 자동 백업 폴더 없음")

    def _backup_job(self, action, message, *, success=None):
        from .qt_backups import BackupJob

        if getattr(self, "_snapshot_job", None) is not None:
            self.feedback.setText("진행 중인 백업 또는 복원이 있습니다.")
            return
        job = self._snapshot_job = BackupJob(self)
        self.feedback.setText("백업 파일을 검사하고 있습니다.")

        def finished(value, error):
            self._snapshot_job = None
            job.deleteLater()
            if self.store.closed:
                return
            if error:
                self.feedback.setText(error)
            elif success is not None:
                success(value)
            else:
                self.feedback.setText(message)

        job.completed.connect(finished, Qt.QueuedConnection)
        job.start(self.store.path, action)

    def _restore_db(self):
        path, _ = QFileDialog.getOpenFileName(self, "SQLite 백업 선택", "", "SQLite (*.sqlite3 *.db)")
        if not path:
            return
        destination, _ = QFileDialog.getSaveFileName(self, "새 복원 파일 선택", "schedule-restored.sqlite3", "SQLite (*.sqlite3)")
        if not destination:
            return
        if not Path(destination).suffix:
            destination += ".sqlite3"
        self._backup_job(lambda planning: planning.copy_database(path, destination), "",
                         success=self._adopt_restore_result)

    def _adopt_restore_result(self, restored):
        if self.adopt_restored is None:
            self.feedback.setText(f"복원 파일을 저장했습니다. {restored}")
            return
        adopt = self._confirm(
            "다음에 사용할 업무 DB 선택",
            "검증을 마친 복원 파일로 다음 일반 실행부터 업무를 열까요?\n"
            "지금 화면에서는 현재 업무를 계속 사용할 수 있습니다.\n\n"
            f"{restored}",
        )
        if not adopt:
            self.feedback.setText(f"복원 사본을 저장했습니다. {restored}")
            return
        try:
            self.adopt_restored(restored)
            self.feedback.setText(f"다음 일반 실행부터 복원 파일을 사용합니다. {restored}")
        except (ValueError, OSError, DatabaseError) as error:
            self.feedback.setText(f"복원 사본을 저장했습니다. 업무 DB 선택을 저장하지 못했습니다. {error}")

    def _refresh_records(self):
        kind = self.record_kind.currentText()
        searching = kind == "업무 자료 검색"
        report = kind == "기간 보고"
        self.term.setVisible(not report)
        for control in (self.search_category, self.search_status, self.search_priority, self.search_field,
                        self.search_period, self.search_range, self.natural_search):
            control.setVisible(searching)
        self.earliest.setVisible(report or searching)
        self.latest.setVisible(report or searching)
        if searching:
            self._refresh_search_categories()
        header = self.records.horizontalHeader()
        header.setStretchLastSection(False)
        for column in range(4):
            expand = kind == "기간 보고" or column in (1, 2)
            header.setSectionResizeMode(column, QHeaderView.Stretch if expand else QHeaderView.ResizeToContents)
        if kind == "기간 보고":
            self.records.setHorizontalHeaderLabels(["분류", "등록", "완료", "보관"])
            _fill(self.records, self.planning.report(self.earliest.date().toPython(), self.latest.date().toPython()),
                  ("분류", "등록", "완료", "보관"))
        elif kind == "변경 이력":
            from .command_store import CommandService

            self.records.setHorizontalHeaderLabels(["시각", "업무", "변경 전후", "복구"])
            changes = CommandService(self.store).task_change_history(self.term.text())
            _fill(self.records, changes, ("at_utc", "title", "event", lambda row: "처리됨" if row["closed"] else "복구…"))
        elif kind == "업무 기록":
            self.records.setHorizontalHeaderLabels(["한국 시각", "업무", "기록", "업무 번호"])
            _fill(self.records, self.planning.history(self.term.text()), (lambda row: self.planning._display_timestamp(row["at_utc"]), "title", "event", "task_id"))
        else:
            self.records.setHorizontalHeaderLabels(["종류", "제목", "내용", "시각"])
            first = last = None
            if self.search_period.isChecked():
                limit = self.search_range.currentData()
                first = self.earliest.date().toPython().isoformat() if limit != "last" else None
                last = self.latest.date().toPython().isoformat() if limit != "first" else None
            rows = self.planning.search(self.term.text(), category=self.search_category.currentData(),
                                        status=self.search_status.currentData(), priority=self.search_priority.currentData(),
                                        first=first, last=last, date_field=self.search_field.currentData())
            _fill(self.records, rows, ("kind", "title", "detail", "at"))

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

    def _start_natural_search(self):
        from .ai_selection import CLAUDE, engine_label, engine_problem, selection_snapshot
        from .search_filters import propose_filters
        from .transmission import TransmissionError, authorize

        if self.search_selection is not None:
            return
        selection = selection_snapshot(self.store)
        if problem := engine_problem(selection[0]):
            self.feedback.setText(problem + " 로컬 검색을 사용할 수 있습니다.")
            return
        question, accepted = QInputDialog.getText(self, "AI 자연어 검색",
            f"업무 검색 조건을 입력하세요. 질문과 구분 이름을 {engine_label(selection[0])}에 전송합니다.")
        if not accepted or not question.strip():
            return
        if len(question) > 200:
            self.feedback.setText("검색 질문을 200자 이내로 입력하세요.")
            return
        names = self._refresh_search_categories()[:32]
        try:
            data, _, guard = authorize(self.store, self, {"question": question, "categories": names},
                                       scope="검색 질문과 구분 이름", include_guard=True, expected_engine=CLAUDE,
                                       still_current=lambda: selection_snapshot(self.store) == selection)
        except TransmissionError as error:
            self.feedback.setText(str(error))
            return
        names = [name for name, sent in zip(names, data["categories"]) if name == sent]
        self.natural_search.setEnabled(False)
        self.search_selection = selection
        self.feedback.setText("AI 검색 조건을 확인하고 있습니다. 로컬 검색은 계속 사용할 수 있습니다.")

        def run():
            try:
                filters = propose_filters(data["question"], names, transmission_guard=guard)
                notice = ""
            except (ValueError, OSError, RuntimeError) as error:
                filters, notice = None, str(error)
            try:
                self.search_finished.emit(filters, notice)
            except RuntimeError:
                pass

        Thread(target=run, name="ScheduleHelper local search filters", daemon=True).start()

    def _show_natural_search(self, filters, notice):
        from .ai_selection import SELECTION_CHANGED, selection_snapshot

        selection, self.search_selection = self.search_selection, None
        if selection is None:
            return
        self.natural_search.setEnabled(True)
        if selection_snapshot(self.store) != selection:
            self.feedback.setText(SELECTION_CHANGED)
            return
        if filters is None or filters["clarification"]:
            self.feedback.setText(notice if filters is None else filters["clarification"])
            return
        self.record_kind.setCurrentText("업무 자료 검색")
        self.term.setText(filters["query"])
        for field, key in ((self.search_category, "category"), (self.search_status, "status"),
                           (self.search_priority, "priority"), (self.search_field, "date_field")):
            field.setCurrentIndex(max(0, field.findData(filters[key])))
        first, last = filters["first"], filters["last"]
        for field, value in ((self.earliest, first), (self.latest, last)):
            if value:
                field.setDate(QDate.fromString(value, Qt.ISODate))
        self.search_period.setChecked(bool(first or last))
        limit = "both" if first and last else "first" if first else "last"
        self.search_range.setCurrentIndex(self.search_range.findData(limit))
        self.refresh()
        self.feedback.setText("AI가 제안한 검색 조건을 적용했습니다. 화면에서 조건을 수정할 수 있습니다.")

    def _open_record(self, *_):
        item = _selected(self.records)
        if not item:
            return
        if "transaction" in item:
            from .command_store import CommandService

            if not item["closed"] and self._confirm("업무 변경 복구", f"{item['title']}\n{item['event']}\n\n이 변경을 되돌릴까요?"):
                self._run(lambda: CommandService(self.store).restore_transaction(item["transaction"]), "업무 변경을 복구했습니다.")
            return
        if item.get("kind") in ("업무", "기록"):
            from .qt_details import show_task

            task = next((row for row in self.store.tasks() if row["id"] == item["id"]), None)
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

        layout.addWidget(source_view(source))
        layout.addWidget(_button("닫기", dialog.accept))
        dialog.exec()

    def _export(self):
        destination, selected_filter = QFileDialog.getSaveFileName(
            self, "업무 내보내기", "ScheduleHelper-업무.xlsx", "Excel 통합 문서 (*.xlsx);;CSV UTF-8 (*.csv)"
        )
        if not destination:
            return
        if not Path(destination).suffix:
            destination += ".csv" if "CSV" in selected_filter else ".xlsx"
        dates = (self.earliest.date().toPython(), self.latest.date().toPython()) if self.record_kind.currentText() == "기간 보고" else ()
        self._run(lambda: self.planning.export_tasks(destination, *dates), f"업무 파일을 저장했습니다. {destination}")

    def _confirm(self, title, message):
        return QMessageBox.question(self, title, message, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes
