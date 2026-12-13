"""The 학사 일정 screen (tab of 계획·기록, Ctrl+8), its edit and 업무 만들기 dialogs, the event context menu and the settings page.

Design: docs/design/ACADEMIC-EVENTS.md 3.7 (settings), 3.8 (screen), 5.1 (이 일정으로 업무 만들기), 5.3 (근무일 예외).
Everything that changes data goes through :class:`academic_events.AcademicEvents` with the change-log actor ``app``, so one
``mark`` taken before an action lets 되돌리기 undo the whole action (several events for an import or a multi-delete).
"""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from sqlite3 import Error as DatabaseError

from PySide6.QtCore import QDate, QItemSelectionModel, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame,
    QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox,
    QVBoxLayout, QWidget,
)

from . import academic_events as ae
from . import theme
from .display_text import legible_on, readable_ink
from .academic_calendar import DISPLAY_KEY, PANEL_MODES, SURFACES, display_settings, save_display_settings
from .academic_events import AcademicEvents
from .planning_ui import _button, _day_input, _fill, _table

_WEEKDAYS = "월화수목금토일"
SURFACE_TEXT = {"calendar": "달력", "dashboard": "통합 현황", "briefing": "브리핑", "panel": "패널"}
SKIP_HOLIDAYS_KEY = "academic_import_skip_holidays"
TEMPLATE_HEADER = "일정명\t시작일\t종료일\t종류\t출처\r\n"
_ERROR_STYLE = "color:@danger_ink@;"
_ROW_SELECT = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows


def _weekday(day: date) -> str:
    return f"{day.isoformat()}({_WEEKDAYS[day.weekday()]})"


def _to_date(widget: QWidget) -> date:
    return widget.date().toPython()


def period_label(event: dict) -> str:
    start = date.fromisoformat(event["start"])
    if not event["end"]:
        return _weekday(start)
    return f"{event['start']} ~ {event['end']} ({event['days']}일)"


def _button_box(dialog, ok_text="저장"):
    box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    box.button(QDialogButtonBox.StandardButton.Ok).setText(ok_text)
    box.button(QDialogButtonBox.StandardButton.Cancel).setText("취소")
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    return box


# ------------------------------------------------------------------------------------------------------------- dialogs
class EventDialog(QDialog):
    """Add or edit one event: 제목, 시작일, 종료일(선택), 종류, 출처 링크, 메모. Invalid input keeps the dialog open."""

    def __init__(self, parent, event: dict | None = None, *, day: date | None = None):
        super().__init__(parent)
        self.existing = event
        self.setObjectName("academic.eventDialog")
        self.setWindowTitle("학사 일정 편집" if event else "학사 일정 추가")
        self.setModal(True)
        self.resize(460, 420)
        form = QFormLayout()
        self.title_edit = QLineEdit(event["title"] if event else "")
        self.title_edit.setObjectName("academic.event.title")
        self.title_edit.setAccessibleName("일정 이름")
        self.title_edit.setMaxLength(ae.TITLE_LIMIT)
        form.addRow("일정 이름", self.title_edit)
        first = date.fromisoformat(event["start"]) if event else (day or date.today())
        self.start = _day_input(first)
        self.start.setObjectName("academic.event.start")
        self.start.setAccessibleName("시작일")
        form.addRow("시작일", self.start)
        self.period = QCheckBox("기간 일정(종료일 있음)")
        self.period.setObjectName("academic.event.period")
        self.period.setChecked(bool(event and event["end"]))
        form.addRow("", self.period)
        self.end = _day_input(date.fromisoformat(event["end"]) if event and event["end"] else first)
        self.end.setObjectName("academic.event.end")
        self.end.setAccessibleName("종료일")
        self.end.setEnabled(self.period.isChecked())
        self.period.toggled.connect(self.end.setEnabled)
        form.addRow("종료일", self.end)
        self.kind = QComboBox()
        self.kind.setObjectName("academic.event.kind")
        self.kind.setAccessibleName("종류")
        if event is None:
            self.kind.addItem("자동 분류(제목으로 정함)", None)
        for name in ae.KINDS:
            self.kind.addItem(name, name)
        if event:
            self.kind.setCurrentIndex(max(0, self.kind.findData(event["kind"])))
        form.addRow("종류", self.kind)
        self.url = QLineEdit(event["source_url"] if event else "")
        self.url.setObjectName("academic.event.url")
        self.url.setAccessibleName("출처 링크")
        self.url.setPlaceholderText("https://… (선택)")
        form.addRow("출처 링크", self.url)
        self.memo = QPlainTextEdit(event["memo"] if event else "")
        self.memo.setObjectName("academic.event.memo")
        self.memo.setAccessibleName("메모")
        self.memo.setFixedHeight(90)
        form.addRow("메모", self.memo)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        self.error = QLabel("")
        self.error.setObjectName("academic.event.error")
        self.error.setWordWrap(True)
        theme.styled(self.error, _ERROR_STYLE)
        self.error.setAccessibleName("입력 오류")
        layout.addWidget(self.error)
        layout.addWidget(_button_box(self))
        self.setTabOrder(self.title_edit, self.start)

    def values(self) -> dict:
        return {"title": " ".join(self.title_edit.text().split()), "start": _to_date(self.start),
                "end": _to_date(self.end) if self.period.isChecked() else None, "kind": self.kind.currentData(),
                "source_url": self.url.text().strip(), "memo": self.memo.toPlainText().strip()}

    def problem(self) -> str:
        values = self.values()
        if not values["title"]:
            return "일정 이름을 입력하세요."
        if values["end"] is not None and values["end"] < values["start"]:
            return "종료일이 시작일보다 빠릅니다. 날짜를 확인하세요."
        if values["end"] is not None and (values["end"] - values["start"]).days + 1 > ae.MAX_SPAN_DAYS:
            return f"기간은 최대 {ae.MAX_SPAN_DAYS}일입니다. 기간을 나누어 등록하세요."
        if len(values["source_url"]) > ae.URL_LIMIT:
            return f"출처 링크는 {ae.URL_LIMIT}자까지입니다."
        if len(values["memo"]) > ae.MEMO_LIMIT:
            return f"메모는 {ae.MEMO_LIMIT}자까지입니다."
        return ""

    def accept(self):
        message = self.problem()
        self.error.setText(message)
        if message:
            (self.title_edit if not self.values()["title"] else self.end if self.period.isChecked() else self.title_edit).setFocus()
            return
        super().accept()


class PreparationDialog(QDialog):
    """이 일정으로 업무 만들기: 제목, 기준(시작일/종료일), 며칠 전·후(달력일/근무일), 분류, 중요도, 메모, 계산된 마감 미리보기."""

    def __init__(self, parent, store, event: dict):
        super().__init__(parent)
        self.store, self.academic_event = store, event
        self.setObjectName("academic.prepDialog")
        self.setWindowTitle("이 일정으로 업무 만들기")
        self.setModal(True)
        self.resize(480, 430)
        layout = QVBoxLayout(self)
        heading = QLabel(f"{event['title']} · {period_label(event)} · {event['kind']}")
        heading.setObjectName("academic.prep.event")
        heading.setWordWrap(True)
        layout.addWidget(heading)
        form = QFormLayout()
        self.title_edit = QLineEdit(f"{event['title']} 준비")
        self.title_edit.setObjectName("academic.prep.title")
        self.title_edit.setAccessibleName("업무 이름")
        form.addRow("업무 이름", self.title_edit)
        self.edge = QComboBox()
        self.edge.setObjectName("academic.prep.edge")
        self.edge.setAccessibleName("기준 날짜")
        self.edge.addItem("일정 시작일", "start")
        if event["end"]:
            self.edge.addItem("일정 종료일", "end")
        form.addRow("기준", self.edge)
        row = QHBoxLayout()
        self.days = QSpinBox()
        self.days.setObjectName("academic.prep.days")
        self.days.setAccessibleName("며칠")
        self.days.setRange(0, 366)
        self.days.setValue(-ae.DEFAULT_PREPARATION_OFFSET)
        self.units = QComboBox()
        self.units.setObjectName("academic.prep.units")
        self.units.setAccessibleName("날짜 단위")
        self.units.addItem("달력일", "calendar")
        self.units.addItem("근무일", "workday")
        self.direction = QComboBox()
        self.direction.setObjectName("academic.prep.direction")
        self.direction.setAccessibleName("전 또는 후")
        self.direction.addItem("전", "before")
        self.direction.addItem("후", "after")
        for widget in (self.days, self.units, self.direction):
            row.addWidget(widget)
        row.addStretch()
        form.addRow("마감", row)
        self.preview = QLabel("")
        self.preview.setObjectName("academic.prep.preview")
        self.preview.setWordWrap(True)
        self.preview.setAccessibleName("계산된 마감")
        form.addRow("", self.preview)
        self.category = QComboBox()
        self.category.setObjectName("academic.prep.category")
        self.category.setAccessibleName("업무 구분")
        self.category.addItem("미분류", "")
        for item in store.categories():
            self.category.addItem(item["name"], item["name"])
        form.addRow("업무 구분", self.category)
        self.importance = QComboBox()
        self.importance.setObjectName("academic.prep.importance")
        self.importance.setAccessibleName("중요도")
        from .task_semantics import IMPORTANCE_LABELS

        for level, label in enumerate(IMPORTANCE_LABELS):
            self.importance.addItem(label, level)
        form.addRow("중요도", self.importance)
        self.memo = QPlainTextEdit()
        self.memo.setObjectName("academic.prep.memo")
        self.memo.setAccessibleName("메모")
        self.memo.setPlaceholderText("선택 · 일정 이름·기간과 출처 링크는 자동으로 적힙니다")
        self.memo.setFixedHeight(64)
        form.addRow("메모", self.memo)
        layout.addLayout(form)
        self.error = QLabel("")
        self.error.setObjectName("academic.prep.error")
        theme.styled(self.error, _ERROR_STYLE)
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        note = QLabel("한 번 만드는 업무입니다. 일정이 올 때마다 만들려면 연간 업무의 반복에서 ‘학사 일정 기준’ 규칙을 쓰세요. "
                      "일정을 옮기면 권장 착수일은 따라가고, 마감은 확인함에서 옮길지 물어봅니다.")
        note.setWordWrap(True)
        note.setObjectName("muted")
        layout.addWidget(note)
        layout.addWidget(_button_box(self, "업무 만들기"))
        for widget in (self.edge, self.units, self.direction):
            widget.currentIndexChanged.connect(self._update)
        self.days.valueChanged.connect(self._update)
        self._update()

    def options(self) -> dict:
        return {"title": " ".join(self.title_edit.text().split()), "days": self.days.value(),
                "direction": self.direction.currentData(), "units": self.units.currentData(), "edge": self.edge.currentData(),
                "category": self.category.currentData() or None, "importance": self.importance.currentData(),
                "memo": self.memo.toPlainText().strip()}

    def _update(self, *_):
        try:
            plan = ae.preparation_plan(self.store, self.academic_event, days=self.days.value(), direction=self.direction.currentData(),
                                       units=self.units.currentData(), edge=self.edge.currentData())
        except (ValueError, OverflowError) as error:
            self.preview.setText(str(error))
            return
        basis = "종료일" if self.edge.currentData() == "end" and self.academic_event["end"] else "시작일"
        text = f"마감 {_weekday(plan['due'])} · 일정 {basis} {_weekday(plan['base'])} 기준"
        if plan["adjusted"]:
            text = f"계산 {_weekday(plan['plain'])}은 쉬는 날이라 앞 근무일로 당겼습니다 → " + text
        self.preview.setText(text)

    def accept(self):
        if not self.options()["title"]:
            self.error.setText("업무 이름을 입력하세요.")
            self.title_edit.setFocus()
            return
        super().accept()


class RecentChangesDialog(QDialog):
    """최근 변경: the latest logged changes of academic events (who, when, what), each undoable while nothing newer touched it."""

    def __init__(self, parent, service: AcademicEvents):
        super().__init__(parent)
        self.service = service
        self.setObjectName("academic.recentDialog")
        self.setWindowTitle("학사 일정 최근 변경")
        self.setModal(True)
        self.resize(560, 360)
        layout = QVBoxLayout(self)
        self.table = _table(["시각", "변경한 쪽", "일정", "내용", "상태"], "학사 일정 최근 변경", "최근 변경이 없습니다")
        self.table.setObjectName("academic.recent.table")
        layout.addWidget(self.table, 1)
        self.message = QLabel("")
        self.message.setObjectName("academic.recent.message")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        row = QHBoxLayout()
        self.undo = _button("선택한 변경 되돌리기", self._undo, "academic.recent.undo")
        close = _button("닫기", self.accept, "academic.recent.close")
        row.addWidget(self.undo)
        row.addStretch()
        row.addWidget(close)
        layout.addLayout(row)
        self.load()

    def load(self):
        from .display_text import record_time

        actors = {"agent": "AI 앱", "app": "이 앱", "undo": "되돌림"}
        self.rows = self.service.recent_changes()
        _fill(self.table, self.rows, (lambda r: record_time(r["at_utc"]), lambda r: actors.get(r["actor"], r["actor"]),
                                      "title", "change", lambda r: "되돌림" if r["closed"] else ""))

    def _undo(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self.rows):
            self.message.setText("되돌릴 변경을 고르세요.")
            return
        item = self.rows[row]
        if item["closed"]:
            self.message.setText("이미 되돌린 변경입니다.")
            return
        try:
            restored = self.service.undo_transaction(item["transaction"])
        except (OSError, ValueError, DatabaseError) as error:
            self.message.setText(str(error))
            return
        self.message.setText("되돌렸습니다." if restored else "되돌릴 수 있는 기록이 없습니다.")
        self.load()
        self.table.selectRow(row)


# ------------------------------------------------------------------------------------------------------------- actions
def _warn(host, title, error):
    QMessageBox.warning(host, title, str(error))


def _event(host, event_id):
    return AcademicEvents(host.store).get(event_id, _today(host))


def _today(host):
    from . import desktop

    return desktop.today()


def add_event(host, day: date | None = None):
    """학사 일정 추가…: the dialog, then one add (undoable)."""
    dialog = EventDialog(host, day=day or _today(host))
    accepted = dialog.exec()
    values = dialog.values() if accepted else None
    dialog.deleteLater()
    if not values:
        return
    service = AcademicEvents(host.store)
    mark = service.mark()
    item = {**values, "start": values["start"].isoformat(), "end": values["end"].isoformat() if values["end"] else None}
    try:
        report = service.add_many([item], origin="manual", actor="app", skip_holidays=False, report_conflicts=False)
    except (ValueError, OSError, DatabaseError) as error:
        _warn(host, "학사 일정 추가", error)
        return
    if report["added"]:
        host.academic_changed(f"학사 일정 ‘{values['title']}’을(를) 추가했습니다.", mark)
    else:
        host.academic_changed(f"같은 이름·시작일의 학사 일정 ‘{values['title']}’이(가) 이미 있어 추가하지 않았습니다.", None)


def edit_event(host, event_id: int):
    """편집…: the same dialog filled in; a moved start day goes through the 영향 검토 like the 연간 업무 change."""
    event = _event(host, event_id)
    if event is None:
        host.refresh()
        return
    dialog = EventDialog(host, event)
    accepted = dialog.exec()
    values = dialog.values() if accepted else None
    dialog.deleteLater()
    if not values:
        return
    service = AcademicEvents(host.store)
    mark = service.mark()
    try:
        result = service.update(event_id, title=values["title"], start=values["start"].isoformat(),
                                end=values["end"].isoformat() if values["end"] else "",
                                kind=values["kind"] or ae.classify(values["title"]), source_url=values["source_url"],
                                memo=values["memo"], actor="app")
    except (ValueError, OSError, DatabaseError) as error:
        _warn(host, "학사 일정 편집", error)
        return
    if not result["changed"]:
        host.academic_changed("바뀐 내용이 없습니다.", None)
        return
    text = f"학사 일정 ‘{values['title']}’을(를) 고쳤습니다."
    if result["impact_reviews"]:
        text += f" 이 일정에 묶인 업무 {result['impact_reviews']}건은 확인함에서 마감을 옮길지 물어봅니다."
    host.academic_changed(text, mark)


def delete_events(host, event_ids, *, confirm=True):
    """삭제: events with tasks or repeat rules tied to them stay (and are listed); the rest go in one undoable step."""
    ids = list(dict.fromkeys(event_ids))
    if not ids:
        return
    service = AcademicEvents(host.store)
    names = [event["title"] for event in (service.get(item) for item in ids) if event]
    if confirm and QMessageBox.question(
            host, "학사 일정 삭제", f"학사 일정 {len(ids)}건을 삭제할까요?\n" + "\n".join(names[:5]) + ("\n…" if len(names) > 5 else "")
            + "\n\n업무나 반복 규칙이 묶인 일정은 삭제하지 않습니다. 삭제한 뒤에도 되돌릴 수 있습니다.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No
    ) != QMessageBox.StandardButton.Yes:
        return
    mark = service.mark()
    try:
        report = service.delete(ids, actor="app")
    except (ValueError, OSError, DatabaseError) as error:
        _warn(host, "학사 일정 삭제", error)
        return
    text = f"학사 일정 {len(report['deleted'])}건을 삭제했습니다."
    if report["blocked"]:
        text += f" {len(report['blocked'])}건은 삭제하지 않았습니다: " + "; ".join(
            f"{item['title']}({item['reason']})" for item in report["blocked"][:3])
    host.academic_changed(text, mark if report["deleted"] else None)


def make_task(host, event_id: int):
    """이 일정으로 업무 만들기…: the dialog, then the task through the app's own registration (with 변경 취소)."""
    from .command_store import CommandService

    event = _event(host, event_id)
    if event is None:
        host.refresh()
        return None
    dialog = PreparationDialog(host, host.store, event)
    accepted = dialog.exec()
    options = dialog.options() if accepted else None
    dialog.deleteLater()
    if not options:
        return None
    try:
        task_id = ae.create_preparation_task(host.store, event_id, actor="manual", **options)
    except (ValueError, OSError, DatabaseError) as error:
        _warn(host, "업무 만들기", error)
        return None
    host.refresh()
    change = CommandService(host.store).recent_task_change(task_id)
    if change:
        host.offer_task_undo(change["transaction"])
    host.academic_changed(f"업무 ‘{options['title']}’을(를) 만들고 학사 일정 ‘{event['title']}’에 묶었습니다.", None, refresh=False)
    return task_id


def toggle_exception(host, event_id: int, *, confirm=True):
    """근무일 예외로 적용 / 해제: only for 공휴일·휴업 events and only when the user asks (방학은 근무일을 바꾸지 않는다)."""
    event = _event(host, event_id)
    if event is None:
        host.refresh()
        return
    applied = ae.workday_exception(host.store, event_id)
    if applied:
        if confirm and QMessageBox.question(host, "근무일 예외 해제", f"‘{event['title']}’ 때문에 쉬는 날로 바꾼 {len(applied)}일을 "
                                            "다시 근무일로 돌릴까요?") != QMessageBox.StandardButton.Yes:
            return
        count = ae.clear_workday_exception(host.store, event_id)
        host.academic_changed(f"근무일 예외 {count}일을 해제했습니다.", None)
        return
    if problem := ae.exception_problem(event):
        _warn(host, "근무일 예외", problem)
        return
    from .desktop_timing import read_workday_calendar

    days = ae.exception_days(event, read_workday_calendar(host.store))
    if confirm and QMessageBox.question(
            host, "근무일 예외로 적용", f"‘{event['title']}’의 근무일 {len(days)}일을 쉬는 날로 바꿉니다.\n"
            "준비 업무 날짜 계산과 알림이 그 날을 건너뜁니다. 언제든 같은 메뉴에서 해제할 수 있습니다.\n계속할까요?"
    ) != QMessageBox.StandardButton.Yes:
        return
    try:
        result = ae.apply_workday_exception(host.store, event_id)
    except (ValueError, OSError, DatabaseError) as error:
        _warn(host, "근무일 예외", error)
        return
    host.academic_changed(f"근무일 예외 {len(result['days'])}일을 적용했습니다." + (
        f" 이미 직접 지정한 {result['skipped']}일은 그대로 뒀습니다." if result["skipped"] else ""), None)


def reclassify(host, event_ids, *, confirm=True):
    """종류 자동 분류: kinds from the keyword dictionary for the selected rows (all 기타 rows when nothing is selected)."""
    service = AcademicEvents(host.store)
    explicit = bool(event_ids)
    ids = list(event_ids) if explicit else [event["id"] for event in service.events() if event["kind"] == ae.DEFAULT_KIND]
    pending = [(event, ae.classify(event["title"])) for event in map(service.get, ids) if event]
    pending = [(event, kind) for event, kind in pending if kind != event["kind"]]
    if not pending:
        host.academic_changed("종류를 바꿀 일정이 없습니다.", None)
        return
    if confirm and QMessageBox.question(
            host, "종류 자동 분류", f"제목의 낱말로 {len(pending)}건의 종류를 다시 정합니다.\n" + "\n".join(
                f"{event['title']}: {event['kind']} → {kind}" for event, kind in pending[:6]) + ("\n…" if len(pending) > 6 else "")
    ) != QMessageBox.StandardButton.Yes:
        return
    mark = service.mark()
    try:
        result = service.reclassify([event["id"] for event, _ in pending], only_other=False)
    except (ValueError, OSError, DatabaseError) as error:
        _warn(host, "종류 자동 분류", error)
        return
    host.academic_changed(f"{len(result['changed'])}건의 종류를 바꿨습니다.", mark if result["changed"] else None)


def import_file(host, path=None, parent=None):
    """파일에서 가져오기…: a 2-column or 5-column CSV/TSV, a preview of what it would do, then one undoable import.
    ``parent`` is the window the file and confirmation dialogs belong to (the setup wizard, when it asks)."""
    owner = parent or host
    if path is None:
        filename, _ = QFileDialog.getOpenFileName(owner, "학사 일정 CSV·TSV 가져오기", "", "표준 구분 파일 (*.csv *.tsv *.txt)")
        if not filename:
            return None
        path = filename
    path = Path(path)
    service = AcademicEvents(host.store)
    skip = host.store.get_setting(SKIP_HOLIDAYS_KEY) != "0"
    try:
        if path.stat().st_size > 4 * 1024 * 1024:
            raise ValueError("파일은 최대 4MB입니다.")
        items = ae.parse_import(path.read_text(encoding="utf-8-sig"), "," if path.suffix.lower() == ".csv" else "\t")
        if not items:
            raise ValueError("가져올 행이 없습니다.")
        preview = _import_chunks(service, items, skip, dry_run=True)
    except (ValueError, OSError, UnicodeDecodeError, DatabaseError) as error:
        host.academic_changed(f"가져오기 실패: {error}", None)
        return None
    summary = import_summary(preview)
    box = QMessageBox(QMessageBox.Icon.Question, "학사 일정 가져오기", f"{path.name}\n{summary}\n\n가져올까요?",
                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, owner)
    box.setObjectName("academic.importConfirm")
    box.setDefaultButton(QMessageBox.StandardButton.No)
    details = [f"건너뜀 · {row['title']} {row['start']} · {row['reason']}" for row in preview["skipped"]]
    details += [f"충돌 · {row['title']} {row['start']} · 같은 이름의 다른 날짜 {', '.join(row['existing_starts'])}" for row in preview["conflicts"]]
    details += [f"덮어쓰지 않음 · {row['title']} {row['start']}" for row in preview["kept_user_edit"]]
    if details:
        box.setDetailedText("\n".join(details))
    answer = box.exec()
    box.deleteLater()
    if answer != QMessageBox.StandardButton.Yes:
        return None
    mark = service.mark()
    try:
        report = _import_chunks(service, items, skip, dry_run=False)
    except (ValueError, OSError, DatabaseError) as error:
        _warn(owner, "학사 일정 가져오기", error)
        return None
    host.academic_changed("가져왔습니다. " + import_summary(report), mark if report["added"] or report["updated"] else None)
    return report


def _import_chunks(service, items, skip_holidays, *, dry_run):
    total = {"dry_run": dry_run, "added": [], "updated": [], "unchanged": [], "kept_user_edit": [], "skipped": [], "conflicts": []}
    for first in range(0, len(items), ae.MAX_BATCH):
        part = service.add_many(items[first:first + ae.MAX_BATCH], origin="file", actor="app", dry_run=dry_run,
                                skip_holidays=skip_holidays)
        for key in total:
            if key != "dry_run":
                total[key].extend(part[key])
    return total


def import_summary(report) -> str:
    names = (("added", "추가"), ("updated", "갱신"), ("unchanged", "변화 없음"), ("kept_user_edit", "직접 고친 일정이라 유지"),
             ("skipped", "건너뜀"), ("conflicts", "충돌"))
    return " · ".join(f"{label} {len(report[key])}건" for key, label in names if report[key]) or "바뀌는 것이 없습니다"


def export_file(host, events, path=None):
    """내보내기…: what the list shows, in the 6-column file the import reads back."""
    if path is None:
        filename, _ = QFileDialog.getSaveFileName(host, "학사 일정 내보내기", "학사일정.tsv", "탭 구분 파일 (*.tsv);;쉼표 구분 파일 (*.csv)")
        if not filename:
            return None
        path = filename
    path = Path(path)
    try:
        path.write_text(ae.export_text(events, "," if path.suffix.lower() == ".csv" else "\t"), encoding="utf-8-sig", newline="")
    except OSError as error:
        host.academic_changed(f"내보내지 못했습니다: {error}", None)
        return None
    host.academic_changed(f"{len(events)}건을 {path.name}에 내보냈습니다.", None)
    return path


def save_template(host, path=None):
    if path is None:
        filename, _ = QFileDialog.getSaveFileName(host, "새 양식 저장", "학사일정.tsv", "탭 구분 파일 (*.tsv)")
        if not filename:
            return None
        path = filename
    try:
        with Path(path).open("x", encoding="utf-8-sig", newline="") as stream:
            stream.write(TEMPLATE_HEADER)
    except OSError as error:
        host.academic_changed(f"양식을 저장하지 못했습니다: {error}", None)
        return None
    host.academic_changed("양식을 저장했습니다. 열은 일정명, 시작일, 종료일, 종류, 출처이며 종류는 비워 두면 자동으로 정합니다.", None)
    return Path(path)


def show_recent(host):
    dialog = RecentChangesDialog(host, AcademicEvents(host.store))
    dialog.exec()
    dialog.deleteLater()
    host.refresh()


# ------------------------------------------------------------------------------------------------------------- menu
def event_menu(host, event_id: int, parent=None):
    """The right-click menu of one event (day popup, calendar band or chip, the list): 편집…, 업무 만들기…, 근무일 예외, 삭제…."""
    event = _event(host, event_id)
    if event is None:
        return None
    menu = QMenu(parent or host)
    menu.setObjectName("academic.menu")
    menu.setAccessibleName("학사 일정 메뉴 · " + event["title"])
    opener = menu.addAction("편집…", lambda: edit_event(host, event_id))
    opener.setObjectName("academic.menu.edit")
    menu.setDefaultAction(opener)
    menu.addAction("이 일정으로 업무 만들기…", lambda: make_task(host, event_id)).setObjectName("academic.menu.task")
    if event["kind"] == ae.HOLIDAY_KIND:
        on = bool(ae.workday_exception(host.store, event_id))
        menu.addAction("근무일 예외 해제" if on else "근무일 예외로 적용…", lambda: toggle_exception(host, event_id)).setObjectName(
            "academic.menu.exception")
    menu.addSeparator()
    menu.addAction("삭제…", lambda: delete_events(host, [event_id])).setObjectName("academic.menu.delete")
    return menu


def resolve_row(index):
    """Day-popup rows: a task number, or ``academic:<number>`` for an event."""
    value = index.data(Qt.ItemDataRole.UserRole)
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return value if isinstance(value, str) and value.startswith("academic:") else None


def build_row_menu(host, ident, parent=None):
    if isinstance(ident, str):
        return event_menu(host, int(ident.split(":")[1]), parent)
    from .qt_task_menu import build_menu

    return build_menu(host, ident, parent)


# ------------------------------------------------------------------------------------------------------------- the tab
class AcademicPanel(QWidget):
    """The 학사 일정 tab: filters (연도, 종류, 검색), the event table and the buttons that change it."""

    def __init__(self, host):
        super().__init__()
        self.host = host
        self.setObjectName("academicPanel")
        self.events: list[dict] = []
        self.links: dict[int, int] = {}
        self.reminders: set[tuple[str, str]] = set()
        self.day_filter: date | None = None
        self._signature = None
        self._undo_mark: int | None = None
        theme.bus().changed.connect(self._redraw)  # kind colors are painted as text: redo them for the new surface
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        filters = QHBoxLayout()
        self.year = QComboBox()
        self.year.setObjectName("academic.year")
        self.year.setAccessibleName("연도")
        self.kind = QComboBox()
        self.kind.setObjectName("academic.kind")
        self.kind.setAccessibleName("종류")
        self.kind.addItem("모든 종류", "")
        for name in ae.KINDS:
            self.kind.addItem(name, name)
        self.search = QLineEdit()
        self.search.setObjectName("academic.search")
        self.search.setAccessibleName("학사 일정 검색")
        self.search.setPlaceholderText("이름·메모 검색")
        self.search.setClearButtonEnabled(True)
        self.day_chip = QPushButton("")
        self.day_chip.setObjectName("academic.dayFilter")
        self.day_chip.setFlat(True)
        theme.styled(self.day_chip, "QPushButton {text-align:left;background:@surface@;border:1px solid @selection_line@;border-radius:10px;padding:2px 10px;color:@link@;}"
                                    "QPushButton:hover {background:@surface_hover@;border-color:@line_strong@;}"
                                    "QPushButton:pressed {background:@surface_pressed@;}"
                                    "QPushButton:focus {background:@surface@;border:1px solid @focus@;}")
        self.day_chip.clicked.connect(lambda: self.focus_day(None))
        self.day_chip.hide()
        self.count = QLabel("")
        self.count.setObjectName("academic.count")
        self.count.setAccessibleName("목록 건수")
        for widget in (self.year, self.kind):
            widget.currentIndexChanged.connect(self._redraw)
            filters.addWidget(widget)
        self.search.textChanged.connect(self._redraw)
        filters.addWidget(self.search, 1)
        filters.addWidget(self.day_chip)
        filters.addWidget(self.count)
        layout.addLayout(filters)
        self.table = _table(["기간", "일정", "종류", "출처", "알림", "묶인 업무"], "학사 일정 목록", "등록된 학사 일정이 없습니다")
        self.table.setObjectName("academic.table")
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.itemDoubleClicked.connect(lambda _item: self.edit())
        self.table.itemSelectionChanged.connect(self._sync_buttons)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        layout.addWidget(self.table, 1)
        self.feedback = QLabel("")
        self.feedback.setObjectName("academic.feedback")
        self.feedback.setWordWrap(True)
        self.feedback.setAccessibleName("학사 일정 처리 결과")
        layout.addWidget(self.feedback)
        top = QHBoxLayout()
        self.add_button = _button("추가…", lambda: add_event(self.host, self.day_filter), "academic.add")
        self.edit_button = _button("편집…", self.edit, "academic.edit")
        self.delete_button = _button("삭제", self.delete, "academic.delete")
        self.task_button = _button("이 일정으로 업무 만들기…", self.make_task, "academic.task")
        self.exception_button = _button("근무일 예외로 적용…", self.exception, "academic.exception")
        self.calendar_button = _button("달력에서 보기", self.show_in_calendar, "academic.calendar")
        for button in (self.add_button, self.edit_button, self.delete_button, self.task_button, self.exception_button,
                       self.calendar_button):
            top.addWidget(button)
        top.addStretch()
        layout.addLayout(top)
        bottom = QHBoxLayout()
        self.import_button = _button("파일에서 가져오기…", lambda: import_file(self.host), "academic.import")
        self.export_button = _button("내보내기…", self.export, "academic.export")
        self.template_button = _button("양식 저장…", lambda: save_template(self.host), "academic.template")
        self.classify_button = _button("종류 자동 분류", self.classify, "academic.classify")
        self.recent_button = _button("최근 변경…", lambda: show_recent(self.host), "academic.recent")
        self.undo_button = _button("되돌리기", self.undo, "academic.undo")
        for button in (self.import_button, self.export_button, self.template_button, self.classify_button, self.recent_button,
                       self.undo_button):
            bottom.addWidget(button)
        bottom.addStretch()
        layout.addLayout(bottom)
        self._sync_buttons()

    # -- data ------------------------------------------------------------------------------------------------------
    def refresh(self, events):
        """Called by every window refresh with the current events: rebuilds only when something the list shows changed."""
        db = self.host.store._connection
        self.links = {}
        self.reminders = set()
        try:
            self.links = {event_id: count for event_id, count in db.execute(
                "SELECT event_id,COUNT(*) FROM task_academic_anchors GROUP BY event_id")}
            self.reminders = {(title, day) for title, day in db.execute("SELECT title,day FROM reference_reminders WHERE kind='학사'")}
        except DatabaseError:
            pass
        self.events = list(events)
        self._rebuild_years()
        self._redraw()

    def _rebuild_years(self):
        years = sorted({int(event["start"][:4]) for event in self.events} | {int(event["end"][:4]) for event in self.events if event["end"]},
                       reverse=True)
        current = self.year.currentData()
        first = self.year.count() == 0
        if [self.year.itemData(i) for i in range(1, self.year.count())] == years and not first:
            return
        self.year.blockSignals(True)
        self.year.clear()
        self.year.addItem("모든 연도", 0)
        for item in years:
            self.year.addItem(f"{item}년", item)
        today_year = _today(self.host).year
        wanted = current if current in years else (today_year if first and today_year in years else 0)
        self.year.setCurrentIndex(max(0, self.year.findData(wanted)))
        self.year.blockSignals(False)

    def visible_events(self) -> list[dict]:
        year, kind = self.year.currentData() or 0, self.kind.currentData() or ""
        needle = "".join(self.search.text().split()).casefold()
        result = []
        for event in self.events:
            last = (event["end"] or event["start"])
            if self.day_filter is not None and not event["start"] <= self.day_filter.isoformat() <= last:
                continue
            if year and not int(event["start"][:4]) <= year <= int(last[:4]):
                continue
            if kind and event["kind"] != kind:
                continue
            if needle and needle not in "".join((event["title"] + event["memo"]).split()).casefold():
                continue
            result.append(event)
        return result

    def _redraw(self, *_):
        shown = self.visible_events()
        signature = (tuple((e["id"], e["title"], e["start"], e["end"], e["kind"], e["source_url"], e["memo"],
                            self.links.get(e["id"], 0), (e["title"], e["start"]) in self.reminders) for e in shown),
                     self.day_filter, tuple(self.host._academic_display["colors"].items()), theme.current_key(), theme.current_mode())
        total = len(self.events)
        self.count.setText(f"{len(shown)}건" + (f" / 전체 {total}건" if len(shown) != total else ""))
        self.count.setAccessibleName(self.count.text())
        if self.day_filter is not None:
            self.day_chip.setText(f"{self.day_filter.month}/{self.day_filter.day}({_WEEKDAYS[self.day_filter.weekday()]}) 일정만 보는 중 · 모두 보기")
            self.day_chip.setAccessibleName(f"{self.day_filter.isoformat()} 일정만 보는 중, 누르면 모두 봅니다")
        self.day_chip.setVisible(self.day_filter is not None)
        if signature == self._signature:
            return
        self._signature = signature
        kept = set(self.selected_ids())
        colors = self.host._academic_display["colors"]
        self.table.setUpdatesEnabled(False)
        _fill(self.table, shown, (period_label, "title", "kind", lambda e: "링크" if e["source_url"] else "",
                                  lambda e: "알림" if (e["title"], e["start"]) in self.reminders else "",
                                  lambda e: f"{self.links[e['id']]}건" if self.links.get(e["id"]) else ""))
        for row, event in enumerate(shown):
            item = self.table.item(row, 2)
            kind_color = QColor(colors.get(event["kind"], ae.KIND_COLORS["기타"])).darker(115 if theme.current_mode() == "light" else 100)
            item.setForeground(QColor(legible_on(kind_color.name(), theme.hex_("surface"))))  # user colors stay readable in dark
            if event["memo"]:
                self.table.item(row, 1).setToolTip(f"{event['title']}\n{event['memo']}")
            if event["source_url"]:
                self.table.item(row, 3).setToolTip(event["source_url"])
            if event["id"] in kept:
                self.table.selectionModel().select(self.table.model().index(row, 0), _ROW_SELECT)
        self.table.setUpdatesEnabled(True)
        self.table.setColumnWidth(0, 250)
        self.table.setColumnWidth(1, 300)
        self._sync_buttons()

    def selected_ids(self) -> list[int]:
        rows = sorted({index.row() for index in self.table.selectedIndexes()})
        return [self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)["id"] for row in rows if self.table.item(row, 0)]

    def selected_events(self) -> list[dict]:
        rows = sorted({index.row() for index in self.table.selectedIndexes()})
        return [self.table.item(row, 0).data(Qt.ItemDataRole.UserRole) for row in rows if self.table.item(row, 0)]

    def focus_day(self, day: date | None):
        """Show only the events that cover ``day`` (None: all again). Clears the other filters so nothing hides what was asked for."""
        self.day_filter = day
        if day is not None:
            self.search.blockSignals(True)
            self.search.clear()
            self.search.blockSignals(False)
            for box in (self.kind, self.year):
                box.blockSignals(True)
                box.setCurrentIndex(0)
                box.blockSignals(False)
        self._signature = None
        self._redraw()

    def select_event(self, event_id: int):
        for row in range(self.table.rowCount()):
            if self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)["id"] == event_id:
                self.table.selectRow(row)
                self.table.scrollToItem(self.table.item(row, 0))
                return True
        return False

    # -- actions ---------------------------------------------------------------------------------------------------
    def _sync_buttons(self):
        selected = self.selected_events()
        one = len(selected) == 1
        self.edit_button.setEnabled(one)
        self.delete_button.setEnabled(bool(selected))
        self.task_button.setEnabled(one)
        self.calendar_button.setEnabled(one)
        holiday = one and selected[0]["kind"] == ae.HOLIDAY_KIND
        self.exception_button.setEnabled(holiday)
        on = holiday and bool(ae.workday_exception(self.host.store, selected[0]["id"]))
        self.exception_button.setText("근무일 예외 해제" if on else "근무일 예외로 적용…")
        self.classify_button.setText("종류 자동 분류" if not selected else f"선택 {len(selected)}건 종류 자동 분류")
        self.undo_button.setEnabled(self._undo_mark is not None)
        self.export_button.setEnabled(bool(self.events))

    def _one(self):
        ids = self.selected_ids()
        return ids[0] if len(ids) == 1 else None

    def edit(self):
        if (event_id := self._one()) is not None:
            edit_event(self.host, event_id)

    def delete(self):
        delete_events(self.host, self.selected_ids())

    def make_task(self):
        if (event_id := self._one()) is not None:
            make_task(self.host, event_id)

    def exception(self):
        if (event_id := self._one()) is not None:
            toggle_exception(self.host, event_id)

    def classify(self):
        reclassify(self.host, self.selected_ids())

    def export(self):
        export_file(self.host, self.visible_events())

    def show_in_calendar(self):
        if (event_id := self._one()) is not None:
            event = next(item for item in self.events if item["id"] == event_id)
            self.host.show_calendar_day(date.fromisoformat(event["start"]))

    def _menu(self, position):
        from .qt_task_menu import _run

        index = self.table.indexAt(position)
        if not index.isValid():
            return
        if index.row() not in {i.row() for i in self.table.selectedIndexes()}:
            self.table.selectRow(index.row())
        ids = self.selected_ids()
        if len(ids) == 1:
            menu = event_menu(self.host, ids[0], self.table)
        else:
            menu = QMenu(self.table)
            menu.setObjectName("academic.menu")
            menu.addAction(f"선택한 {len(ids)}건 삭제…", lambda: delete_events(self.host, ids)).setObjectName("academic.menu.delete")
            menu.addAction("선택한 일정 종류 자동 분류", lambda: reclassify(self.host, ids)).setObjectName("academic.menu.classify")
        if menu is not None:
            _run(menu, self.table.viewport().mapToGlobal(position))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Delete and self.table.hasFocus() and self.selected_ids():
            self.delete()
            return
        super().keyPressEvent(event)

    def set_result(self, text: str, mark):
        """What the last action did, and whether 되돌리기 can take it back (``mark`` is the change-log position before it)."""
        self.feedback.setText(text)
        self.feedback.setAccessibleName(text)
        self._undo_mark = mark
        self._signature = None
        self._sync_buttons()

    def undo(self):
        if self._undo_mark is None:
            return
        try:
            restored = AcademicEvents(self.host.store).undo_since(self._undo_mark)
        except (OSError, ValueError, DatabaseError) as error:
            self.feedback.setText(f"되돌리지 못했습니다: {error}")
            return
        self._undo_mark = None
        self.feedback.setText(f"학사 일정 {restored}건의 변경을 되돌렸습니다." if restored else "되돌릴 변경이 없습니다.")
        self._signature = None
        self.host.refresh()
        self._sync_buttons()


# ------------------------------------------------------------------------------------------------------------- settings
class AcademicSettings(QWidget):
    """Settings › 학사 일정: kind colours, where events show (달력 / 통합 현황 / 브리핑 / 패널), the panel line and import defaults."""

    def __init__(self, store, changed, log=None, notices=None):
        super().__init__()
        self.store, self.changed, self.log, self.notices = store, changed, log, notices
        self.setObjectName("academicSettings")
        self._loading = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        card = QGroupBox("종류별 색과 표시 위치")
        card.setObjectName("settingsCard")
        grid = QGridLayout(card)
        grid.addWidget(QLabel("종류"), 0, 0)
        grid.addWidget(QLabel("색"), 0, 1)
        self.colors: dict[str, QPushButton] = {}
        self.surface_boxes: dict[tuple[str, str], QCheckBox] = {}
        for column, surface in enumerate(SURFACES, 2):
            heading = QLabel(SURFACE_TEXT[surface])
            heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
            grid.addWidget(heading, 0, column)
        for row, kind in enumerate(ae.KINDS, 1):
            grid.addWidget(QLabel(kind), row, 0)
            swatch = QPushButton("")
            swatch.setObjectName(f"academic.color.{row - 1}")
            swatch.setAccessibleName(f"{kind} 색 고르기")
            swatch.setFixedWidth(110)
            swatch.clicked.connect(lambda _checked=False, name=kind: self._pick(name))
            self.colors[kind] = swatch
            grid.addWidget(swatch, row, 1)
            for column, surface in enumerate(SURFACES, 2):
                box = QCheckBox()
                box.setObjectName(f"academic.show.{surface}.{row - 1}")
                box.setAccessibleName(f"{kind}을(를) {SURFACE_TEXT[surface]}에 표시")
                box.toggled.connect(self._commit_surfaces)
                self.surface_boxes[kind, surface] = box
                grid.addWidget(box, row, column, Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(card)
        panel = QGroupBox("상시 패널의 학사 일정 줄")
        panel.setObjectName("settingsCard")
        panel_layout = QVBoxLayout(panel)
        self.panel_mode = QComboBox()
        self.panel_mode.setObjectName("academic.panelMode")
        self.panel_mode.setAccessibleName("패널 줄 내용")
        for key, text in PANEL_MODES.items():
            self.panel_mode.addItem(text, key)
        self.panel_mode.currentIndexChanged.connect(self._commit_mode)
        panel_layout.addWidget(self.panel_mode)
        hint = QLabel("패널 맨 위에 ‘오늘: 동기방학 (12/21~2/28) 외 1건’처럼 한 줄만 보입니다. 패널에 표시할 종류는 위 표의 ‘패널’ 칸에서 고릅니다. "
                      "공휴일·휴업과 기타는 달력에 이미 보이므로 처음에는 꺼져 있습니다.")
        hint.setWordWrap(True)
        hint.setObjectName("muted")
        panel_layout.addWidget(hint)
        layout.addWidget(panel)
        imports = QGroupBox("가져오기")
        imports.setObjectName("settingsCard")
        imports_layout = QVBoxLayout(imports)
        self.skip_holidays = QCheckBox("법정 공휴일과 겹치는 휴업은 가져올 때 건너뛰기")
        self.skip_holidays.setObjectName("academic.skipHolidays")
        self.skip_holidays.toggled.connect(self._commit_skip)
        imports_layout.addWidget(self.skip_holidays)
        layout.addWidget(imports)
        alert = QGroupBox("알림")
        alert.setObjectName("settingsCard")
        alert_layout = QHBoxLayout(alert)
        self.notice_button = _button("브리핑·학사 알림…", lambda: self.notices() if self.notices else None, "academic.notices")
        alert_layout.addWidget(self.notice_button)
        alert_layout.addStretch()
        layout.addWidget(alert)
        layout.addStretch()
        self.load()

    # -- reading and writing ---------------------------------------------------------------------------------------
    def current(self) -> dict:
        return display_settings(self.store)

    def load(self):
        self._loading = True
        display = self.current()
        for kind, swatch in self.colors.items():
            color = display["colors"][kind]
            swatch.setText(color.upper())
            theme.styled(swatch, f"background:{color};color:{readable_ink(color)};"
                                 "border:1px solid @line_strong~ink_muted~50@;border-radius:4px;padding:3px;")
        for (kind, surface), box in self.surface_boxes.items():
            box.setChecked(kind in display["surfaces"][surface])
        self.panel_mode.setCurrentIndex(max(0, self.panel_mode.findData(display["panel_mode"])))
        self.skip_holidays.setChecked(self.store.get_setting(SKIP_HOLIDAYS_KEY) != "0")
        self._loading = False

    def summary(self) -> str:
        return "패널 줄 " + PANEL_MODES[self.current()["panel_mode"]]

    def _save(self, display: dict, label: str):
        old = self.store.get_setting(DISPLAY_KEY)
        save_display_settings(self.store, display)
        new = self.store.get_setting(DISPLAY_KEY)
        if self.log is not None and old != new:
            self.log.record("academic", DISPLAY_KEY, label, old, new, read=lambda: self.store.get_setting(DISPLAY_KEY),
                            write=self._write_display)
        self.load()
        self.changed()

    def _write_display(self, value):
        self.store.set_setting(DISPLAY_KEY, value)
        self.load()
        self.changed()

    def _pick(self, kind: str):
        display = self.current()
        chosen = QColorDialog.getColor(QColor(display["colors"][kind]), self, f"{kind} 색")
        if chosen.isValid() and chosen.name().lower() != display["colors"][kind].lower():
            display["colors"][kind] = chosen.name().upper()
            self._save(display, f"{kind} 색")

    def _commit_surfaces(self, _checked=False):
        if self._loading:
            return
        display = self.current()
        for surface in SURFACES:
            display["surfaces"][surface] = [kind for kind in ae.KINDS if self.surface_boxes[kind, surface].isChecked()]
        self._save(display, "학사 일정 표시 위치")

    def _commit_mode(self, _index=0):
        if self._loading:
            return
        display = self.current()
        display["panel_mode"] = self.panel_mode.currentData()
        self._save(display, "패널 학사 일정 줄")

    def _commit_skip(self, checked):
        if self._loading:
            return
        old = self.store.get_setting(SKIP_HOLIDAYS_KEY)
        self.store.set_setting(SKIP_HOLIDAYS_KEY, None if checked else "0")
        if self.log is not None:
            self.log.record("academic", SKIP_HOLIDAYS_KEY, "공휴일 겹침 건너뛰기", old, self.store.get_setting(SKIP_HOLIDAYS_KEY),
                            read=lambda: self.store.get_setting(SKIP_HOLIDAYS_KEY),
                            write=lambda value: (self.store.set_setting(SKIP_HOLIDAYS_KEY, value), self.load()))
        self.changed()

    def reset_defaults(self):
        self.store.set_setting(DISPLAY_KEY, None)
        self.store.set_setting(SKIP_HOLIDAYS_KEY, None)
        self.load()
        self.changed()
