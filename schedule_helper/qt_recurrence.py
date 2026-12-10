"""Native controls for the stored recurrence rule and its per-occurrence changes."""

from PySide6.QtCore import QDate, QTime
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QSpinBox, QTimeEdit,
)

from .recurrence_schedule import FREQUENCIES, HOLIDAYS, SELECTORS, RecurrenceRule
from .planning import today


def _options(items, selected):
    control = QComboBox()
    for key, label in items:
        control.addItem(label, key)
    control.setCurrentIndex(max(0, control.findData(selected)))
    return control


def _date(value):
    edit = QDateEdit(QDate(value.year, value.month, value.day))
    edit.setDateRange(QDate(1, 1, 1), QDate(9999, 12, 31))
    edit.setDate(QDate(value.year, value.month, value.day))
    edit.setDisplayFormat("yyyy-MM-dd")
    edit.setCalendarPopup(True)
    return edit


def _optional(check, edit):
    row = QHBoxLayout()
    row.addWidget(check)
    row.addWidget(edit)
    edit.setEnabled(check.isChecked())
    check.toggled.connect(edit.setEnabled)
    return row


def _actions(dialog, layout, save):
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(save)
    buttons.rejected.connect(dialog.reject)
    layout.addRow(buttons)


def _academic_label(row) -> str:
    """'2026-12-21~2027-02-28 · 동기방학 · 학기·방학' (a one-day event: '2027-03-02 · 개강 · 학기·방학')."""
    keys = row.keys() if hasattr(row, "keys") else row
    end = row["end_day"] if "end_day" in keys else None
    kind = row["kind"] if "kind" in keys else ""
    return " · ".join(part for part in (row["day"] + (f"~{end}" if end and end != row["day"] else ""), row["name"], kind) if part)


class RepeatRuleDialog(QDialog):
    def __init__(self, parent, academic_events, *, title="", initial=None):
        super().__init__(parent)
        self.setWindowTitle("반복 규칙 수정" if initial is not None else "반복 규칙 추가")
        rule = initial or RecurrenceRule(today(), "monthly")
        form = QFormLayout(self)
        self.result_rule = None
        name = QLineEdit(title)
        name.setMaxLength(200)
        starts = _date(rule.first)
        frequency = _options(FREQUENCIES.items(), rule.frequency)
        selector = QComboBox()
        weekday = _options(enumerate("월화수목금토일"), rule.weekday)
        ordinal = _options(((value, f"{value}번째") for value in range(1, 6)), rule.ordinal)
        ordinal.addItem("마지막", -1)
        ordinal.setCurrentIndex(ordinal.findData(rule.ordinal))
        holiday = _options(HOLIDAYS.items(), rule.holiday)
        units = _options((("calendar", "달력일"), ("workday", "근무일")), rule.units)
        lead = QSpinBox()
        lead.setRange(0, 366)
        lead.setValue(rule.lead_days)
        has_end = QCheckBox("종료일 지정")
        has_end.setChecked(rule.end is not None)
        ends = _date(rule.end or rule.first)
        has_reminder = QCheckBox("준비일에 알림")
        has_reminder.setChecked(rule.reminder_clock is not None)
        alert = QTimeEdit(QTime.fromString(rule.reminder_clock or "09:00", "HH:mm"))
        alert.setDisplayFormat("HH:mm")
        academic = _options([(None, "기준일 미정"), *[
            (row["id"], _academic_label(row)) for row in academic_events
        ]], rule.academic_event)
        anchor = _options((("start", "일정 시작일"), ("end", "일정 종료일")), rule.academic_anchor)
        anchor.setObjectName("repeat.academicAnchor")
        anchor.setAccessibleName("학사 일정의 기준 날짜")
        offset = QSpinBox()
        offset.setRange(-366, 366)
        offset.setValue(rule.academic_offset)
        error = QLabel()
        error.setWordWrap(True)
        error.setObjectName("muted")

        def update_options(*_):
            mode = frequency.currentData()
            former = selector.currentData()
            selector.clear()
            supported = ["date"]
            if mode == "weekly":
                supported.append("weekday")
            elif mode in {"monthly", "quarterly", "semester", "yearly"}:
                supported.extend(("first_workday", "last_workday", "nth_weekday"))
            for key in supported:
                selector.addItem(SELECTORS[key], key)
            selector.setCurrentIndex(max(0, selector.findData(former or rule.selector)))
            academic.setEnabled(mode == "academic")
            anchor.setEnabled(mode == "academic")
            offset.setEnabled(mode == "academic")
            selector.setEnabled(len(supported) > 1)
            update_selector()

        def update_selector(*_):
            value = selector.currentData()
            weekday.setEnabled(value in {"weekday", "nth_weekday"})
            ordinal.setEnabled(value == "nth_weekday")

        for label, control in (("업무명", name), ("첫 날짜", starts), ("주기", frequency), ("날짜 선택", selector),
                               ("요일", weekday), ("월 안 순서", ordinal), ("휴일이면", holiday),
                               ("날짜 단위", units), ("준비 일수", lead), ("학사 기준", academic),
                               ("학사 기준 날짜", anchor), ("학사 기준 앞뒤 일수", offset)):
            form.addRow(label, control)
        form.addRow("마지막 날짜", _optional(has_end, ends))
        form.addRow("준비 알림 시각 (한국 시각)", _optional(has_reminder, alert))
        scope = _options((("future", "이후 회차"), ("whole", "전체 규칙의 패턴")), "future")
        if initial is not None:
            form.addRow("적용 범위", scope)
            preserved = QLabel("이미 생성된 업무와 지난 회차는 그대로 두고, 지난 회차는 새로 만들지 않습니다. 전체 규칙을 바꾸면 오늘 이후 모든 회차가 새 패턴을 따릅니다.")
            preserved.setWordWrap(True)
            form.addRow(preserved)
        help_text = QLabel("없는 날짜는 월말로 맞춥니다. 선택한 N번째 요일이 없으면 해당 회차를 건너뜁니다.")
        help_text.setWordWrap(True)
        form.addRow(help_text)
        form.addRow(error)
        frequency.currentIndexChanged.connect(update_options)
        selector.currentIndexChanged.connect(update_selector)
        update_options()

        def save():
            if not name.text().strip():
                error.setText("업무명을 입력하세요.")
                return
            mode = frequency.currentData()
            try:
                value = RecurrenceRule(
                    starts.date().toPython(), mode, ends.date().toPython() if has_end.isChecked() else None,
                    selector.currentData(), weekday.currentData(), ordinal.currentData(), holiday.currentData(),
                    lead.value(), units.currentData(), alert.time().toString("HH:mm") if has_reminder.isChecked() else None,
                    academic.currentData() if mode == "academic" else None, offset.value() if mode == "academic" else 0,
                    anchor.currentData() if mode == "academic" else "start",
                )
            except ValueError as exc:
                error.setText(str(exc))
                return
            self.result_rule = (name.text(), value, scope.currentData())
            self.accept()

        _actions(self, form, save)


class RepeatOccurrenceDialog(QDialog):
    def __init__(self, parent, occurrences):
        super().__init__(parent)
        self.setWindowTitle("예정 회차 확인")
        self.result_occurrence = None
        layout = QFormLayout(self)
        choice = _options(((item, f"{item.due} · {item.title}") for item in occurrences), None)
        action = _options((("edit", "이 회차 제목·날짜 변경"), ("skip", "이 회차 건너뛰기")), "edit")
        name = QLineEdit()
        name.setMaxLength(200)
        due = _date(today())
        notice = QLabel()
        notice.setWordWrap(True)

        def refresh(*_):
            if item := choice.currentData():
                name.setText(item.title)
                due.setDate(QDate(item.due.year, item.due.month, item.due.day))

        def select_action(*_):
            enabled = action.currentData() == "edit"
            name.setEnabled(enabled)
            due.setEnabled(enabled)

        def save():
            item = choice.currentData()
            if item is None:
                return
            if action.currentData() == "edit" and not name.text().strip():
                notice.setText("업무명을 입력하세요.")
                return
            self.result_occurrence = (item, action.currentData(), name.text(), due.date().toPython())
            self.accept()

        layout.addRow("회차", choice)
        layout.addRow("처리", action)
        layout.addRow("업무명", name)
        layout.addRow("마감 날짜", due)
        layout.addRow(notice)
        choice.currentIndexChanged.connect(refresh)
        action.currentIndexChanged.connect(select_action)
        refresh()
        _actions(self, layout, save)
