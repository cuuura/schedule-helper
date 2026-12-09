"""Small widgets and dialogs shared by several native screens."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
                               QWidget)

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


class _PasteSwitch(QObject):
    """Ctrl+V of a capture, a file or a long / multi-line text in the quick entry hands over to the paste window."""

    def __init__(self, owner, name, switch):
        super().__init__(owner)
        self._name, self._switch = name, switch

    def wants(self, watched):
        from .qt_input import QuickInput

        mime = QApplication.clipboard().mimeData()
        if mime is None:
            return False
        what, value = QuickInput._clip(mime)
        if what in ("files", "image"):
            return True
        if what != "text" or watched is not self._name:
            return False
        return QuickInput._multiline(value) or len(self._name.text()) + len(value.strip()) > self._name.maxLength()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress and event.matches(QKeySequence.StandardKey.Paste) and self.wants(watched):
            self._switch()
            return True
        return False


def manual_fields(parent, title="", due="", source_text=""):
    """The modal 직접 등록 form (``manual_form`` run to completion); None when cancelled."""
    dialog = manual_form(parent, title, due, source_text)
    return dialog.fields() if dialog.exec() == QDialog.Accepted else None


def manual_form(parent, title="", due="", source_text="", *, quick=False, register=None, switch_to_paste=None):
    """The 직접 등록 form as an unshown dialog; after ``accept`` ``dialog.fields()`` has the entered values.

    Fields the user's habits can fill (업무 구분, 알림 시작일, 기본 알림 시각) are pre-filled from the title and
    ``source_text`` with a note ``습관 '<글자>' 적용``; a field the user touched is never overwritten.

    ``quick=True`` is the compact 빠른 입력 popup: date chips (오늘 · 내일 · 이번 주 금 · 다음 주 월), an optional memo, Enter
    registers, the habit reminder defaults stay out of sight (summarised in one line) and a link switches to the
    original/capture window through ``switch_to_paste(title, memo, clipboard)``.  ``register(fields)`` (quick mode) stores the
    task before the dialog closes; a ``ValueError`` it raises is shown in the form and keeps it open."""
    from PySide6.QtCore import QDate
    from PySide6.QtWidgets import (QCalendarWidget, QComboBox, QDialogButtonBox, QMenu, QSpinBox, QToolButton,
                                   QWidgetAction)
    from .relative_dates import parse_typed_date
    from .task_semantics import IMPORTANCE_LABELS
    store = getattr(parent, "store", None)
    dialog = QDialog(parent)
    dialog.setWindowTitle("직접 등록")
    form = QFormLayout(dialog)
    if quick:
        from .qt_input import _SourceLineEdit as Line  # Enter commits a Hangul composition first and never presses a button

        dialog.setObjectName("manualEntry")
        dialog.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        dialog.setMinimumWidth(480)
    else:
        Line = QLineEdit
    name = Line()
    name.setText(title)
    name.setMinimumWidth(320)
    name.setMaxLength(200)
    name.setObjectName("manual.name")
    name.setAccessibleName("업무명")
    deadline = Line()
    deadline.setText(due or "")
    deadline.setObjectName("manual.due")
    deadline.setPlaceholderText("1/5 · 2027-01-05 · 기한 없으면 비움" if quick else
                                "2027-01-05 · 1/5 · 2027년 1월 5일 · 기한이 없으면 비워 두세요")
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
    form.addRow("마감 날짜" if quick else "실제 마감", date_row)
    if quick:
        from datetime import timedelta

        chips = QWidget()
        chips_layout = QHBoxLayout(chips)
        chips_layout.setContentsMargins(0, 0, 0, 0)
        first = current_day()
        for caption, day in (("오늘", first), ("내일", first + timedelta(days=1)),
                             ("이번 주 금", first + timedelta(days=(4 - first.weekday()) % 7)),  # the next Friday once past
                             ("다음 주 월", first + timedelta(days=7 - first.weekday()))):
            chip = QPushButton(caption)
            chip.setObjectName("manual.chip")
            chip.setAccessibleName(f"마감 {caption}")
            chip.setToolTip(f"{day.month}월 {day.day}일 ({'월화수목금토일'[day.weekday()]})")
            chip.setAutoDefault(False)
            chip.clicked.connect(lambda _=False, chosen_day=day: deadline.setText(chosen_day.isoformat()))
            chips_layout.addWidget(chip)
        chips_layout.addStretch()
        form.addRow("", chips)
    clock_row = QWidget()  # inside a holder, so the form's own direct children stay the title and date fields
    clock_layout = QHBoxLayout(clock_row)
    clock_layout.setContentsMargins(0, 0, 0, 0)
    clock = Line()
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

    def follow_settings():
        """ES-08/09: the 업무 구분 list or the habits changed while this form is open: reload them (small hook, RC62)."""
        wanted = category.currentData()
        busy.append(1)
        try:
            category.clear()
            category.addItem("미분류", "")
            for row in store.categories() if store is not None else ():
                category.addItem(row["name"], row["name"])
            index = category.findData(wanted)
            category.setCurrentIndex(max(index, 0))
        finally:
            busy.pop()
        gone = bool(wanted) and index < 0
        if gone:
            touched.discard("category")
        fill_from_habits()
        if gone and not category.currentData():
            category_note.setText(f"‘{wanted}’ 구분이 설정에서 보관·삭제되어 미분류로 돌렸습니다.")

    from .metadata_bus import follow

    follow(dialog, follow_settings)
    importance = QComboBox()
    importance.setObjectName("manual.importance")
    importance.setAccessibleName("중요도")
    importance.addItems(IMPORTANCE_LABELS)
    form.addRow("중요도", importance)
    memo = habit_summary = None
    if quick:
        from PySide6.QtWidgets import QToolButton as Toggle, QVBoxLayout
        from .desktop_store import MAX_MEMO

        memo_holder = QWidget()
        memo_layout = QVBoxLayout(memo_holder)
        memo_layout.setContentsMargins(0, 0, 0, 0)
        memo_toggle = Toggle()
        memo_toggle.setObjectName("manual.memoToggle")
        memo_toggle.setText("메모 추가")
        memo_toggle.setAccessibleName("메모 추가")
        memo_toggle.setCheckable(True)
        memo = Line()
        memo.setObjectName("manual.memo")
        memo.setAccessibleName("메모")
        memo.setMaxLength(MAX_MEMO)
        memo.setPlaceholderText("업무에 덧붙일 메모 (선택)")
        memo.hide()

        def show_memo(on):
            memo.setVisible(on)
            memo_toggle.setText("메모 접기" if on else "메모 추가")
            memo_toggle.setAccessibleName("메모 접기" if on else "메모 추가")
            if on:
                memo.setFocus()
            dialog.adjustSize()

        memo_toggle.toggled.connect(show_memo)
        memo_layout.addWidget(memo_toggle, alignment=Qt.AlignmentFlag.AlignLeft)
        memo_layout.addWidget(memo)
        form.addRow("메모", memo_holder)
        # The reminder defaults the habits fill stay out of the compact popup: one line says what will be applied.
        form.setRowVisible(start_row, False)
        form.setRowVisible(habit_clock_row, False)
        habit_summary = QLabel()
        habit_summary.setObjectName("manual.habitSummary")
        habit_summary.setTextFormat(Qt.TextFormat.PlainText)
        habit_summary.setWordWrap(True)
        habit_summary.setStyleSheet("color:#54667b;font-size:9pt;")
        habit_summary.hide()
        form.addRow("", habit_summary)

        def summarize(*_):
            parts = []
            if start_days.value() >= 0 and due_text_ok():
                parts.append(f"마감 {start_days.value()}일 전부터 알림")
            if habit_clock.text().strip() and due_text_ok():
                parts.append(f"{habit_clock.text().strip()}에 알림")
            habit_summary.setText("습관 적용 · " + " · ".join(parts) if parts else "")
            habit_summary.setVisible(bool(parts))

        def due_text_ok():
            return bool(deadline.text().strip())  # reminder defaults need a deadline

        name.textChanged.connect(summarize)
        deadline.textChanged.connect(summarize)
        start_days.valueChanged.connect(summarize)
        habit_clock.textChanged.connect(summarize)
    actions = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
    actions.button(QDialogButtonBox.Save).setText("등록")
    actions.button(QDialogButtonBox.Cancel).setText("취소")
    error = QLabel()
    error.setWordWrap(True)
    form.addRow(error)
    fill_from_habits()
    if quick:
        summarize()
    chosen = {}

    def build():
        result = ManualFields((name.text().strip(), chosen["due"]))
        result.extra = {"due_time": clock.text().strip() or None, "category": category.currentData() or None,
                        "importance": importance.currentIndex()}
        if memo is not None and memo.text().strip():
            result.extra["memo"] = memo.text().strip()
        if chosen["due"] and (start_days.value() >= 0 or habit_clock.text().strip()):  # reminder defaults need a deadline
            result.extra.update(habit_start_days=start_days.value() if start_days.value() >= 0 else None,
                                habit_clock=habit_clock.text().strip() or None)
        return result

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
        if register is not None:
            from sqlite3 import DatabaseError
            try:
                register(build())
            except (ValueError, OSError, DatabaseError) as problem:
                error.setText(str(problem) if not isinstance(problem, DatabaseError) else
                              "업무를 저장하지 못했습니다. 데이터베이스 상태를 확인하세요.")
                return
        error.setText("")
        dialog.accept()
    actions.accepted.connect(submit)
    actions.rejected.connect(dialog.reject)
    if quick:
        actions.button(QDialogButtonBox.Save).setDefault(True)
        for edit_field in (name, deadline, clock, memo):
            edit_field.returnPressed.connect(submit)  # the field accepts Enter itself, so no button is pressed twice
        if switch_to_paste is not None:
            def switch(clipboard):
                owner_text = (name.text().strip(), memo.text().strip())
                dialog.reject()
                switch_to_paste(*owner_text, clipboard)

            paste_link = QPushButton("원문·캡처 붙여넣기(입력함)")
            paste_link.setObjectName("quick.pasteLink")
            paste_link.setAccessibleName("원문·캡처 붙여넣기(입력함)")
            paste_link.setToolTip("긴 글·캡처·파일은 입력함에 보관해 AI 앱이나 나중에 직접 등록합니다.")
            paste_link.setFlat(True)
            paste_link.setCursor(Qt.CursorShape.PointingHandCursor)
            paste_link.setAutoDefault(False)
            paste_link.setStyleSheet("QPushButton{color:#1f5fa8;text-decoration:underline;border:0;padding:2px 0;"
                                     "text-align:left;background:transparent;}")
            paste_link.clicked.connect(lambda: switch(False))
            filter_ = _PasteSwitch(dialog, name, lambda: switch(True))
            for edit_field in (name, memo):
                edit_field.installEventFilter(filter_)
            shortcut = QShortcut(QKeySequence.StandardKey.Paste, dialog)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda: switch(True) if filter_.wants(None) else None)
            footer = QHBoxLayout()
            footer.addWidget(paste_link)
            footer.addStretch()
            footer.addWidget(actions)
            form.addRow(footer)
        else:
            form.addRow(actions)
        name.setFocus()
    else:
        form.addRow(actions)
    dialog.fields = lambda: build() if "due" in chosen else None
    return dialog


def place_compact_popup(window, owner=None):
    """Centre a small popup on the screen the pointer is on (or on the visible main window) and keep it inside the work area."""
    from PySide6.QtGui import QCursor, QGuiApplication

    screen = QGuiApplication.screenAt(QCursor.pos())
    if owner is not None and owner.isVisible() and (screen is None or owner.screen() is screen):
        screen = owner.screen()
        area = owner.frameGeometry()
    else:
        screen = screen or window.screen() or QGuiApplication.primaryScreen()
        area = screen.availableGeometry() if screen is not None else None
    if area is not None:
        window.adjustSize()
        window.move(area.center().x() - window.width() // 2, area.center().y() - window.height() // 2)
    fit_window_to_screen(window, screen)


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
