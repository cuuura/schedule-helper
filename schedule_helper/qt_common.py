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


def manual_fields(parent, title="", due=""):
    from PySide6.QtCore import QDate
    from PySide6.QtWidgets import (QCalendarWidget, QComboBox, QDialogButtonBox, QMenu, QToolButton,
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
    form.addRow("업무 구분", category)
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
