"""Small widgets and dialogs shared by several native screens."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QWidget

from .display_text import current_day


def button(label, action, primary=False):
    widget = QPushButton(label)
    widget.setProperty("primary", primary)
    widget.clicked.connect(action)
    return widget


class EmptyState(QLabel):
    """The one empty-list message: centred inside the list's own viewport instead of a label below or beside it.

    ``view`` is any ``QAbstractScrollArea`` (list, table). Call ``sync(empty, text)`` after every refill; the message is
    visible only while ``empty`` is true and follows the viewport when the window is resized.
    """

    def __init__(self, view, text="", name="emptyState"):
        super().__init__(text, view.viewport())
        self.setObjectName(name)
        self.setProperty("emptyState", True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setMargin(4)
        self._watcher = _ViewportWatcher(self)
        view.viewport().installEventFilter(self._watcher)
        self._place()
        self.hide()

    def _place(self):
        self.setGeometry(self.parentWidget().rect())

    def sync(self, empty, text=None):
        if text is not None:
            self.setText(text)
            self.setAccessibleName(text)
        self._place()
        self.setVisible(bool(empty))
        if empty:
            self.raise_()


class _ViewportWatcher(QObject):
    def __init__(self, state):
        super().__init__(state)
        self._state = state

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            self._state._place()
        return False


def fit_window_to_screen(window, screen=None):
    screen = screen or window.screen()
    if screen is None:
        return
    area = screen.availableGeometry()
    # Platform frame/title bar measurements can still be empty on first show.
    chrome = window.frameGeometry().size() - window.size()
    width = max(1, area.width() - max(14, chrome.width()))
    height = max(1, area.height() - max(40, chrome.height()))
    window.resize(min(window.width(), width), min(window.height(), height))
    frame = window.frameGeometry()
    window.move(max(area.left(), min(frame.left(), area.right() - frame.width() + 1)),
              max(area.top(), min(frame.top(), area.bottom() - frame.height() + 1)))


class ManualFields(tuple):
    """``(title, due)`` of the manual registration form; ``extra`` holds the optional fields (due_time, category, importance)."""
    extra: dict


def _habit_note():
    note = QLabel()
    note.setTextFormat(Qt.TextFormat.PlainText)
    note.setStyleSheet("color:#54667b;font-size:9pt;")
    return note


def manual_fields(parent, title="", due="", source_text=""):
    """The 직접 등록 form.  Fields the user's habits can fill (업무 구분, 알림 시작일, 기본 알림 시각) are pre-filled from the
    title and ``source_text`` with a note ``습관 '<글자>' 적용``; a field the user touched is never overwritten."""
    from PySide6.QtCore import QDate
    from PySide6.QtWidgets import (QCalendarWidget, QComboBox, QDialogButtonBox, QMenu, QSpinBox, QToolButton,
                                   QWidgetAction)
    from .relative_dates import parse_typed_date
    from .task_semantics import IMPORTANCE_LABELS
    store = getattr(parent, "store", None)
    dialog = QDialog(parent)
    dialog.setWindowTitle("직접 등록")
    form = QFormLayout(dialog)
    name = QLineEdit(title)
    name.setMinimumWidth(320)
    name.setMaxLength(200)
    deadline = QLineEdit(due or "")
    deadline.setObjectName("manual.due")
    deadline.setPlaceholderText("2027-01-05 · 1/5 · 2027년 1월 5일 · 기한이 없으면 비워 두세요")
    form.addRow("업무명", name)
    date_row = QHBoxLayout()
    date_row.addWidget(deadline)
    picker = QToolButton()
    picker.setText("달력")
    picker.setAccessibleName("마감일 달력 열기")
    menu = QMenu(picker)
    calendar = QCalendarWidget()
    calendar_action = QWidgetAction(menu)
    calendar_action.setDefaultWidget(calendar)
    menu.addAction(calendar_action)
    def set_day(day):
        deadline.setText(day.toString("yyyy-MM-dd"))
        menu.close()
    def show_day():
        parsed = parse_typed_date(deadline.text(), current_day())
        selected = QDate(parsed[0].year, parsed[0].month, parsed[0].day) if parsed else QDate()
        calendar.setSelectedDate(selected if selected.isValid() else QDate.currentDate())
    calendar.clicked.connect(set_day)
    calendar.activated.connect(set_day)
    menu.aboutToShow.connect(show_day)
    picker.setMenu(menu)
    picker.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    date_row.addWidget(picker)
    form.addRow("실제 마감", date_row)
    clock_row = QWidget()  # inside a holder, so the form's own direct children stay the title and date fields
    clock_layout = QHBoxLayout(clock_row)
    clock_layout.setContentsMargins(0, 0, 0, 0)
    clock = QLineEdit()
    clock.setObjectName("manual.dueTime")
    clock.setAccessibleName("마감 시각")
    clock.setPlaceholderText("HH:MM · 선택")
    clock.setMaximumWidth(120)
    clock_layout.addWidget(clock)
    clock_layout.addStretch()
    form.addRow("마감 시각", clock_row)
    category = QComboBox()
    category.setObjectName("manual.category")
    category.setAccessibleName("업무 구분")
    category.addItem("미분류", "")
    for row in store.categories() if store is not None else ():
        category.addItem(row["name"], row["name"])
    category_row = QWidget()
    category_layout = QHBoxLayout(category_row)
    category_layout.setContentsMargins(0, 0, 0, 0)
    category_note = _habit_note()
    category_note.setObjectName("manual.categoryNote")
    category_layout.addWidget(category, 1)
    category_layout.addWidget(category_note)
    form.addRow("업무 구분", category_row)
    start_row = QWidget()
    start_layout = QHBoxLayout(start_row)
    start_layout.setContentsMargins(0, 0, 0, 0)
    start_days = QSpinBox()
    start_days.setObjectName("manual.habitStartDays")
    start_days.setAccessibleName("알림 시작일 (마감 며칠 전)")
    start_days.setRange(-1, 366)
    start_days.setSpecialValueText("설정 없음")
    start_days.setSuffix("일 전")
    start_days.setValue(-1)
    start_note = _habit_note()
    start_note.setObjectName("manual.habitStartNote")
    start_layout.addWidget(start_days)
    start_layout.addWidget(start_note, 1)
    form.addRow("알림 시작일", start_row)
    habit_clock_row = QWidget()
    habit_clock_layout = QHBoxLayout(habit_clock_row)
    habit_clock_layout.setContentsMargins(0, 0, 0, 0)
    habit_clock = QLineEdit()
    habit_clock.setObjectName("manual.habitClock")
    habit_clock.setAccessibleName("기본 알림 시각")
    habit_clock.setPlaceholderText("HH:MM · 선택")
    habit_clock.setMaximumWidth(120)
    habit_clock_note = _habit_note()
    habit_clock_note.setObjectName("manual.habitClockNote")
    habit_clock_layout.addWidget(habit_clock)
    habit_clock_layout.addWidget(habit_clock_note, 1)
    form.addRow("기본 알림 시각", habit_clock_row)
    touched, busy = set(), []

    def fill_from_habits():
        """Re-read the habits whenever the title changes; only fields the user has not edited follow them."""
        plan = {}
        if store is not None and hasattr(store, "habit_plan"):
            try:
                plan = store.habit_plan("\n".join(part for part in (name.text(), source_text) if part))
            except Exception:  # habits are a convenience: never block the form
                plan = {}
        busy.append(1)
        try:
            if "category" not in touched:
                found = plan.get("category")
                index = category.findData(found["value"]) if found else -1
                category.setCurrentIndex(index if index >= 0 else 0)
                category_note.setText(f"습관 '{found['pattern']}' 적용" if index >= 0 else "")
            if "days" not in touched:
                found = plan.get("reminder_start")
                start_days.setValue(found["value"] if found else -1)
                start_note.setText(f"습관 '{found['pattern']}' 적용" if found else "")
            if "clock" not in touched:
                found = plan.get("default_clock")
                habit_clock.setText(found["value"] if found else "")
                habit_clock_note.setText(f"습관 '{found['pattern']}' 적용" if found else "")
        finally:
            busy.pop()

    def edited(key, note):
        def handler(*_):
            if not busy:
                touched.add(key)
                note.setText("")  # the user's own choice now: the habit note no longer describes the value
        return handler

    category.activated.connect(edited("category", category_note))
    start_days.valueChanged.connect(edited("days", start_note))
    habit_clock.textEdited.connect(edited("clock", habit_clock_note))
    name.textChanged.connect(fill_from_habits)
    importance = QComboBox()
    importance.setObjectName("manual.importance")
    importance.setAccessibleName("중요도")
    importance.addItems(IMPORTANCE_LABELS)
    form.addRow("중요도", importance)
    actions = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
    actions.button(QDialogButtonBox.Save).setText("등록")
    actions.button(QDialogButtonBox.Cancel).setText("취소")
    error = QLabel()
    form.addRow(error)
    fill_from_habits()
    chosen = {}
    def submit():
        from .desktop_store import _title
        try:
            _title(name.text())
        except ValueError as problem:
            error.setText(str(problem))
            return
        value = deadline.text().strip()
        today = current_day()
        parsed = parse_typed_date(value, today) if value else None
        if value and parsed is None:
            error.setText("마감일을 YYYY-MM-DD 형식으로 입력하세요. (2027년 1월 5일, 2027/1/5, 1/5도 됩니다)")
            return
        day, assumed_year = parsed if parsed else (None, False)
        if day:
            if not today.year - 1 <= day.year <= today.year + 5:
                error.setText(f"마감일은 {today.year - 1}년부터 {today.year + 5}년 사이로 입력하세요.")
                return
        time_text = clock.text().strip()
        if time_text:
            from .operations import FieldError, field_clock
            try:
                field_clock(time_text, "cutoff", "마감 시각")
            except FieldError as problem:
                error.setText(str(problem))
                return
            if day is None:
                error.setText("마감 시각과 함께 마감 날짜를 입력하세요.")
                return
        habit_time = habit_clock.text().strip()
        if habit_time:
            from .operations import FieldError, field_clock
            try:
                field_clock(habit_time, "cutoff", "기본 알림 시각")
            except FieldError as problem:
                error.setText(str(problem))
                return
        if day and day < today:
            asked = (f"{day.month}월 {day.day}일을 올해({day.year}년)로 읽었는데 이미 지난 날짜입니다. 이대로 등록할까요?"
                     if assumed_year else "이미 지난 날짜입니다. 이대로 등록할까요?")
            if QMessageBox.question(dialog, "직접 등록", asked, QMessageBox.Yes | QMessageBox.No,
                                    QMessageBox.No) != QMessageBox.Yes:
                return
        if store is not None and store.find_duplicate_task(name.text(), day.isoformat() if day else None) and \
                QMessageBox.question(dialog, "직접 등록", "같은 업무가 이미 있습니다 · 그래도 등록할까요?",
                                     QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        chosen["due"] = day.isoformat() if day else None
        error.setText("")
        dialog.accept()
    actions.accepted.connect(submit)
    actions.rejected.connect(dialog.reject)
    form.addRow(actions)
    if dialog.exec() == QDialog.Accepted:
        result = ManualFields((name.text().strip(), chosen["due"]))
        result.extra = {"due_time": clock.text().strip() or None, "category": category.currentData() or None,
                        "importance": importance.currentIndex()}
        if chosen["due"] and (start_days.value() >= 0 or habit_clock.text().strip()):  # reminder defaults need a deadline
            result.extra.update(habit_start_days=start_days.value() if start_days.value() >= 0 else None,
                                habit_clock=habit_clock.text().strip() or None)
        return result
    return None


def troubleshoot_hint(text):
    """The grey one-line explanation under a 문제 해결 row."""
    from PySide6.QtCore import Qt

    result = QLabel(text)
    result.setWordWrap(True)
    result.setTextFormat(Qt.TextFormat.PlainText)
    result.setStyleSheet("color:#54667b;font-size:9pt;")
    return result


def heading(text):
    label = QLabel(text)
    label.setObjectName("heading")
    return label
