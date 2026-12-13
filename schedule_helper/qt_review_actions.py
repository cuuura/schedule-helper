"""Action area below the 확인함 list: waiting rechecks and preparation-reminder proposals are handled in place."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from sqlite3 import Error as DatabaseError

from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtWidgets import (
    QDateEdit, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from . import planning_ui
from .planning import KST, PlanningStore, annual_open, today
from .display_text import record_time, schedule_from_iso
from .waiting import recheck_text

STALE = "이미 처리되었거나 바뀐 항목입니다."
HANDLED = ("waiting", "habit", "annual")


def _button(title, name, action):
    button = QPushButton(title)
    button.setObjectName(name)
    button.clicked.connect(lambda _=False: action())
    return button


def _label(name):
    label = QLabel()
    label.setObjectName(name)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def _row(*controls):
    row = QHBoxLayout()
    for control in controls:
        row.addWidget(control)
    row.addStretch()
    return row


class ReviewActions(QFrame):
    """Actions of the selected 확인함 row. ``finished(message)`` asks the window to refresh its lists."""

    finished = Signal(str)
    open_requested = Signal()  # "연간 업무 탭에서 보기": the window opens the selected row like a double click

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.setObjectName("review.actions")
        self.planning = PlanningStore(store)
        self.key = None
        self._expected = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)
        self.body = QWidget()
        self.body.setObjectName("review.actions.body")
        body = QVBoxLayout(self.body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(6)
        self.heading = _label("review.actions.title")
        self.heading.setStyleSheet("font-weight:700;")
        self.detail = _label("review.actions.detail")
        body.addWidget(self.heading)
        body.addWidget(self.detail)
        self.waiting_box = QWidget()
        waiting = QVBoxLayout(self.waiting_box)
        waiting.setContentsMargins(0, 0, 0, 0)
        self.next_date = QDateEdit()
        self.next_date.setObjectName("review.waiting.nextDate")
        self.next_date.setCalendarPopup(True)
        self.next_date.setDisplayFormat("yyyy-MM-dd")
        self.next_date.setAccessibleName("다음 재확인 날짜")
        self.next_time = QLineEdit()
        self.next_time.setObjectName("review.waiting.nextTime")
        self.next_time.setAccessibleName("다음 재확인 시각 (한국 시각)")
        self.next_time.setPlaceholderText("HH:MM · 선택")
        self.next_time.setMaximumWidth(130)
        waiting.addLayout(_row(QLabel("다음 재확인"), self.next_date, self.next_time))
        waiting.addLayout(_row(_button("계속 대기", "review.waiting.keep", lambda: self._resolve_waiting("계속 대기")),
                               _button("이전 상태 복귀", "review.waiting.restore",
                                       lambda: self._resolve_waiting("이전 상태 복귀")),
                               _button("완료", "review.waiting.complete", lambda: self._resolve_waiting("완료"))))
        body.addWidget(self.waiting_box)
        self.habit_box = QWidget()
        habit = QVBoxLayout(self.habit_box)
        habit.setContentsMargins(0, 0, 0, 0)
        habit.addLayout(_row(_button("확인…", "review.habit.confirm", self._confirm_habit),
                             _button("제외", "review.habit.dismiss", self._dismiss_habit)))
        body.addWidget(self.habit_box)
        self.annual_box = QWidget()
        annual = QVBoxLayout(self.annual_box)
        annual.setContentsMargins(0, 0, 0, 0)
        self.annual_buttons = []
        for caption, name, choice in (("올해도 진행", "proceed", "올해도 진행"), ("날짜 바꿔 등록…", "dates", "날짜 바꿔 등록"),
                                      ("나중에", "later", "아직 모름"), ("올해 해당 없음", "skip", "올해 해당 없음")):
            button = _button(caption, "review.annual." + name, lambda choice=choice: self._decide_annual(choice))
            button.setToolTip(planning_ui.ANNUAL_HINTS[choice])
            self.annual_buttons.append(button)
        link = _button("연간 업무 탭에서 보기 ›", "review.annual.open", self.open_requested.emit)
        link.setFlat(True)
        annual.addLayout(_row(*self.annual_buttons, link))
        body.addWidget(self.annual_box)
        layout.addWidget(self.body)
        self.status = _label("review.actions.status")
        layout.addWidget(self.status)
        self.body.hide()
        self.status.hide()
        self.hide()

    # -- showing --------------------------------------------------------------------------------------------------
    def set_status(self, text):
        self.status.setText(text)
        self.status.setVisible(bool(text))
        self.setVisible(bool(text) or not self.body.isHidden())

    def show_item(self, review, *, force=False):
        """Open the actions of a review row; False (area closed) for kinds handled elsewhere."""
        if review is None or review["kind"] not in HANDLED:
            self.key = self._expected = None
            self.body.hide()
            self.set_status("")
            return False
        key = (review["kind"], review["target"])
        if review["kind"] == "annual":
            key += (review["title"], review["category"], review["year"])
        if key == self.key and not force:
            return True
        self.key = key
        self.set_status("")
        if review["kind"] == "waiting":
            self._show_waiting(review["target"])
        elif review["kind"] == "annual":
            self._show_annual(review)
        else:
            self._show_habit(review["target"])
        self.body.show()
        self.show()
        return True

    def _missing(self, box):
        self._expected = None
        box.setEnabled(False)
        self.heading.setText("")
        self.detail.setText(STALE)

    def _show_annual(self, review):
        """Re-read the forecast when the area opens: the row only carries its identity, not the evidence."""
        self.waiting_box.hide()
        self.habit_box.hide()
        self.annual_box.show()
        item = next((c for c in self.planning.annual_candidates(review["year"])
                     if (c["title"], c["category"]) == (review["title"], review["category"])), None)
        if item is None or not annual_open(item, today()):
            return self._missing(self.annual_box)
        self._expected = item
        self.annual_box.setEnabled(True)
        lines = [f"최근 관측 {item['observed']} · {item['evidence_years']}개 연도",
                 f"예상 착수 {schedule_from_iso(item['preparation'], today())}"
                 + ("" if item["anchor_offset"] is None else f" · D{item['anchor_offset']:+d}")]
        if item["anchor"]:
            lines.append(f"기준 일정 {item['anchor']} · 관측 기준일 {item['observed_anchor']} · 계획 기준일 {item['target_anchor']}")
        if item["prior_decision"]:
            lines.append(f"직전 연도({item['year'] - 1}) 확인 · {item['prior_decision']}")
        self.heading.setText(f"연간 업무 · {item['title']}")
        self.detail.setText("\n".join(lines))

    def _show_waiting(self, target):
        self.waiting_box.show()
        self.habit_box.hide()
        self.annual_box.hide()
        row = next((item for item in self.planning.waiting_reviews() if item["id"] == target), None)
        if row is None:
            return self._missing(self.waiting_box)
        self._expected = row
        self.waiting_box.setEnabled(True)
        since = next(iter(self.planning.rows(
            "SELECT at_utc FROM task_history WHERE task_id=? AND event LIKE '대기 재확인 설정%' ORDER BY id DESC LIMIT 1",
            (target,))), None)
        lines = [f"이전 상태  {row['waiting_prior_state'] or '할 일'}",
                 f"현재 재확인  {schedule_from_iso(recheck_text(row['recheck_date'], row['recheck_time']), today())} (한국 시각)"]
        if since:
            lines.insert(0, f"대기 시작  {record_time(since['at_utc'])}")
        self.heading.setText(f"대기 재확인 · {row['title']}")
        self.detail.setText("\n".join(lines))
        tomorrow = today() + timedelta(days=1)
        self.next_date.setDate(QDate(tomorrow.year, tomorrow.month, tomorrow.day))
        self.next_time.clear()

    def _show_habit(self, target):
        self.waiting_box.hide()
        self.annual_box.hide()
        self.habit_box.show()
        row = next((item for item in self.planning.list_habits() if item["id"] == target and item["state"] == "pending"),
                   None)
        if row is None:
            return self._missing(self.habit_box)
        self._expected = row
        self.habit_box.setEnabled(True)
        period = "매일" if row["interval_days"] == 1 else "매주"
        self.heading.setText(f"학습 제안 · 준비 알림 · {row['title']}")
        self.detail.setText(f"완료 근거  {' · '.join(row['evidence'])}\n{period} 반복해서 완료한 업무입니다. "
                            "확인하면 첫 준비 알림 시각을 정합니다.")

    # -- acting ---------------------------------------------------------------------------------------------------
    def _attempt(self, action):
        try:
            changed = action()
        except (ValueError, OSError, DatabaseError) as error:
            self.set_status(str(error))
            return
        self.finished.emit("처리했습니다." if changed else STALE)

    def _decide_annual(self, choice):
        item = self._expected
        if item is None or "preparation" not in item:
            return self.finished.emit(STALE)
        start = due = None
        if choice == "날짜 바꿔 등록":
            dates = planning_ui.ask_annual_dates(self, item)
            if dates is None:
                return
            (start, due), choice = dates, "올해도 진행"
        elif choice == "올해도 진행" and QMessageBox.question(
                self, "연간 업무 전환", f"{item['title']}을 업무로 전환할까요?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.planning.decide_annual(item, choice, start, due)
        except (ValueError, OSError, DatabaseError) as error:
            self.set_status(str(error))
            return
        first = start or date.fromisoformat(item["preparation"])
        past = " " + planning_ui.ANNUAL_PAST_NOTE if choice == "올해도 진행" and first < today() else ""
        self.finished.emit("처리했습니다." + past)

    def _resolve_waiting(self, action):
        item = self._expected
        if item is None:
            return self.finished.emit(STALE)
        if action == "완료" and QMessageBox.question(
                self, "업무 완료", f"{item['title']}을 끝냄으로 표시할까요?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        next_day = self.next_date.date().toPython() if action == "계속 대기" else None
        self._attempt(lambda: self.planning.resolve_waiting(item, action, next_day,
                                                            recheck_time=self.next_time.text().strip()))

    def _confirm_habit(self):
        item = self._expected
        if item is None:
            return self.finished.emit(STALE)
        first = planning_ui.ask_first_reminder(self, item["title"], item["evidence"])
        if first is not None:
            self._attempt(lambda: self.planning.resolve_habit(item["id"], first))

    def _dismiss_habit(self):
        item = self._expected
        if item is None:
            return self.finished.emit(STALE)
        self._attempt(lambda: self.planning.resolve_habit(item["id"], None))
