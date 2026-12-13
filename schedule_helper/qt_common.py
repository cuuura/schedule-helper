"""Small widgets and dialogs shared by several native screens."""
from __future__ import annotations

import math
import re
import sys

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPainterPath, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
                               QWidget)

from . import theme
from .display_text import current_day


def set_shown(widget, visible):
    """``setVisible`` for a widget that may not have its parent yet.

    ``setVisible(True)`` on a widget without a parent shows it as its own top-level window, which flashes on screen
    for a moment while the app starts. Before it has a parent, "shown" only clears an earlier explicit hide, so it
    appears together with the parent it is added to later.
    """
    if visible and widget.isWindow() and widget.parentWidget() is None:
        widget.setAttribute(Qt.WidgetAttribute.WA_WState_ExplicitShowHide, False)
        return
    widget.setVisible(visible)


def _painted_icon(size, draw):
    """A QIcon painted at devicePixelRatio 2 so thin strokes stay crisp on high-DPI screens."""
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(2)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    draw(painter)
    painter.end()
    return QIcon(pixmap)


def chevron_icon(direction, color=None, size=14, stroke=1.6):
    """A stroked "<" / ">" chevron (direction "left" or "right"); color defaults to the theme's soft ink at call time."""
    color = color or theme.hex_("ink_soft")

    def draw(painter):
        painter.setPen(QPen(QColor(color), stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        centre, reach = size / 2, size * 0.22
        if direction == "left":
            points = [(centre + reach * 0.6, centre - reach * 1.5), (centre - reach * 0.9, centre), (centre + reach * 0.6, centre + reach * 1.5)]
        else:
            points = [(centre - reach * 0.6, centre - reach * 1.5), (centre + reach * 0.9, centre), (centre - reach * 0.6, centre + reach * 1.5)]
        painter.drawPolyline([QPointF(*point) for point in points])
    return _painted_icon(size, draw)


def magnifier_icon(color=None, size=16):
    """A search magnifier for the leading position of a search box."""
    color = color or theme.hex_("ink_muted")

    def draw(painter):
        painter.setPen(QPen(QColor(color), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawEllipse(QRectF(2.5, 2.5, 8, 8))
        painter.drawLine(QPointF(9.3, 9.3), QPointF(13.2, 13.2))
    return _painted_icon(size, draw)


def funnel_icon(color=None, size=16):
    """A small filter funnel for the leading position of the 구분 / search group (decorative)."""
    color = color or theme.hex_("ink_muted")  # same muted ink as the magnifier

    def draw(painter):
        painter.setPen(QPen(QColor(color), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        path = QPainterPath()
        path.moveTo(2, 3)
        path.lineTo(14, 3)
        path.lineTo(9.3, 8.4)
        path.lineTo(9.3, 12.6)
        path.lineTo(6.7, 11.3)
        path.lineTo(6.7, 8.4)
        path.closeSubpath()
        painter.drawPath(path)
    return _painted_icon(size, draw)


def button(label, action, primary=False):
    widget = QPushButton(label)
    widget.setProperty("primary", primary)
    widget.clicked.connect(action)
    return widget


class SummaryLabel(QLabel):
    """A wrapping one-to-two line label that does not make the page ask for height-for-width.

    A plain word-wrapped ``QLabel`` makes the whole page layout report height-for-width, and a ``QScrollArea`` then forces
    the sum of every child's *preferred* height as the page minimum (689px on the dashboard) instead of the minimum hints.
    This label wraps for its current width but only reports its current wrapped height as its minimum.
    """

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setWordWrap(True)
        self._hint_height = -1

    def hasHeightForWidth(self):
        return False

    def minimumSizeHint(self):
        size = super().minimumSizeHint()
        if self.width() > 0:
            size.setHeight(max(size.height(), QLabel.heightForWidth(self, self.width())))
        return size

    def sizeHint(self):
        size = super().sizeHint()
        size.setHeight(self.minimumSizeHint().height())
        return size

    def resizeEvent(self, event):
        super().resizeEvent(event)
        wanted = QLabel.heightForWidth(self, self.width()) if self.width() > 0 else -1
        if wanted != self._hint_height:
            self._hint_height = wanted
            self.updateGeometry()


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
    theme.styled(note, "color:@ink_muted@;font-size:9pt;")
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

    @staticmethod
    def ignores():
        """Whitespace-only text on the clipboard: pasting it would only put blanks in the field."""
        from .qt_input import QuickInput

        mime = QApplication.clipboard().mimeData()
        if mime is None:
            return False
        what, value = QuickInput._clip(mime)
        return what == "text" and bool(value) and not value.strip()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress and event.matches(QKeySequence.StandardKey.Paste):
            if self.ignores():
                return True
            if self.wants(watched):
                self._switch()
                return True
        return False


_INVISIBLE = dict.fromkeys((0x200B, 0x200E, 0x200F, 0x2060, 0xFEFF, 0x061C, *range(0x202A, 0x202F), *range(0x2066, 0x206A)))  # zero-width, bidi


def normalize_title(text):
    """A pasted title as one clean line: tabs and line breaks become one space, zero-width and bidi control characters go."""
    text = (text or "").translate(_INVISIBLE)
    return re.sub(r"[^\S ]+", " ", text).strip()


class _DropSwitch(QObject):
    """Files dropped on the quick entry popup go to the paste window, like Ctrl+V of a file."""

    def __init__(self, owner, hand_over):
        super().__init__(owner)
        self._hand_over = hand_over

    @staticmethod
    def _files(event):
        mime = event.mimeData()
        return [url.toLocalFile() for url in mime.urls() if url.isLocalFile()] if mime is not None and mime.hasUrls() else []

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind in (QEvent.Type.DragEnter, QEvent.Type.DragMove) and self._files(event):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            return True
        if kind == QEvent.Type.Drop and (files := self._files(event)):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            self._hand_over(files)
            return True
        return False


class _ChipKeys(QObject):
    """Enter on a focused date chip selects it; it must not press the dialog's 등록 default button."""

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            watched.click()
            event.accept()
            return True
        return False


def resolve_due(text, today):
    """The deadline field as ``(state, day, kind)``: ``ok`` (day final), ``ask`` (a year-less day that just passed; ``day`` is
    this year's), or None when the text is not a date. ``kind`` is full / yearless / relative."""
    from .relative_dates import YEARLESS_ASK_DAYS, next_year_of, parse_due_input

    parsed = parse_due_input(text, today)
    if parsed is None:
        return None
    day, kind = parsed
    if kind == "yearless" and day < today:
        later = next_year_of(day)
        if (today - day).days <= YEARLESS_ASK_DAYS or later is None:
            return "ask", day, kind
        return "ok", later, kind
    return "ok", day, kind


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
    from PySide6.QtWidgets import (QCalendarWidget, QComboBox, QDialogButtonBox, QMenu, QSizePolicy, QSpinBox,
                                   QToolButton, QWidgetAction)
    from .relative_dates import TYPED_DATE_FORMS, next_year_of, parse_due_input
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
    name_count = QLabel()
    name_count.setObjectName("manual.nameCount")
    name_count.setWordWrap(True)
    theme.styled(name_count, "color:@warning_ink@;font-size:9pt;")
    name_count.hide()
    name.setObjectName("manual.name")
    name.setAccessibleName("업무명")
    deadline = Line()
    deadline.setText(due or "")
    deadline.setObjectName("manual.due")
    deadline.setPlaceholderText("1/5 · 2027-01-05 · 기한 없으면 비움" if quick else
                                "예: 1/5 · 기한이 없으면 비움")
    form.addRow("업무명", name)
    form.addRow("", name_count)
    date_row = QHBoxLayout()
    date_row.addWidget(deadline)
    due_preview = QLabel()
    due_preview.setObjectName("manual.duePreview")
    theme.styled(due_preview, "color:@ink_muted@;font-size:9pt;")
    due_preview.setTextFormat(Qt.TextFormat.PlainText)
    due_touched = []
    picker = QToolButton()
    picker.setText("달력")
    picker.setAccessibleName("마감일 달력 열기")
    menu = QMenu(picker)
    calendar = QCalendarWidget()
    calendar_action = QWidgetAction(menu)
    calendar_action.setDefaultWidget(calendar)
    menu.addAction(calendar_action)
    def set_day(day):
        due_touched.append(1)
        deadline.setText(day.toString("yyyy-MM-dd"))
        menu.close()
    def show_day():
        parsed = parse_due_input(deadline.text(), current_day())
        selected = QDate(parsed[0].year, parsed[0].month, parsed[0].day) if parsed else QDate()
        calendar.setSelectedDate(selected if selected.isValid() else QDate.currentDate())
    calendar.clicked.connect(set_day)
    calendar.activated.connect(set_day)
    menu.aboutToShow.connect(show_day)
    picker.setMenu(menu)
    picker.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    picker.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)  # keeps its size hint; the field shrinks instead
    date_row.addWidget(picker)
    form.addRow("마감 날짜" if quick else "실제 마감", date_row)
    form.addRow(due_preview)  # the "→ 1/5(월)" echo has its own line under the field, so the row never squeezes the 달력 button
    form.setRowVisible(due_preview, False)
    # The date complaint sits right under the date field in a short sentence; the full list of forms is a tooltip.
    due_error = QLabel()
    due_error.setObjectName("manual.dueError")
    due_error.setAccessibleName("마감 날짜 오류")
    due_error.setTextFormat(Qt.TextFormat.PlainText)
    due_error.setWordWrap(True)
    theme.styled(due_error, "color:@danger_ink@;")
    due_error.setToolTip("쓸 수 있는 날짜 형식: " + TYPED_DATE_FORMS)
    form.addRow(due_error)
    form.setRowVisible(due_error, False)
    theme.styled(deadline, 'QLineEdit[invalid="true"]{border:1px solid @danger_line@;}')
    deadline.setToolTip("1/5, 2027-01-05, 2027년 1월 5일 형식으로 입력할 수 있습니다. 기한이 없으면 비워 두세요.\n"
                        "쓸 수 있는 날짜 형식: " + TYPED_DATE_FORMS)
    if quick:
        from datetime import timedelta

        chips = QWidget()
        chip_keys = _ChipKeys(dialog)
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
            chip.clicked.connect(lambda _=False, chosen_day=day: (due_touched.append(1),
                                                                   deadline.setText(chosen_day.isoformat())))
            chip.installEventFilter(chip_keys)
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
    memo = habit_summary = link_url = link_name = None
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
        link_holder = QWidget()
        link_layout = QVBoxLayout(link_holder)
        link_layout.setContentsMargins(0, 0, 0, 0)
        link_toggle = Toggle()
        link_toggle.setObjectName("manual.linkToggle")
        link_toggle.setText("링크 추가")
        link_toggle.setAccessibleName("링크 추가")
        link_toggle.setCheckable(True)
        link_url = Line()
        link_url.setObjectName("manual.link")
        link_url.setAccessibleName("링크 주소")
        link_url.setMaxLength(2000)
        link_url.setPlaceholderText("https://… 출처·양식 링크 (선택)")
        link_name = Line()
        link_name.setObjectName("manual.linkLabel")
        link_name.setAccessibleName("링크 이름")
        link_name.setMaxLength(100)
        link_name.setPlaceholderText("링크 이름 (선택)")
        link_url.hide()
        link_name.hide()

        def show_link(on):
            link_url.setVisible(on)
            link_name.setVisible(on)
            link_toggle.setText("링크 접기" if on else "링크 추가")
            link_toggle.setAccessibleName("링크 접기" if on else "링크 추가")
            if on:
                link_url.setFocus()
            dialog.adjustSize()

        link_toggle.toggled.connect(show_link)
        link_layout.addWidget(link_toggle, alignment=Qt.AlignmentFlag.AlignLeft)
        link_layout.addWidget(link_url)
        link_layout.addWidget(link_name)
        form.addRow("링크", link_holder)
        # The reminder defaults the habits fill stay out of the compact popup: one line says what will be applied.
        form.setRowVisible(start_row, False)
        form.setRowVisible(habit_clock_row, False)
        habit_summary = QLabel()
        habit_summary.setObjectName("manual.habitSummary")
        habit_summary.setTextFormat(Qt.TextFormat.PlainText)
        habit_summary.setWordWrap(True)
        theme.styled(habit_summary, "color:@ink_muted@;font-size:9pt;")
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
    error.setObjectName("manual.error")
    error.setWordWrap(True)
    form.addRow(error)

    def refit():
        """A complaint adds a line: grow the popup to fit it (never covering a field) and keep it on the screen."""
        if dialog.isVisible():
            dialog.adjustSize()
            fit_window_to_screen(dialog)

    def show_error(text):
        error.setText(text)
        refit()

    def show_due_error(text):
        due_error.setText(text)
        form.setRowVisible(due_error, bool(text))
        form.setRowVisible(due_preview, bool(due_preview.text()) and not text)
        deadline.setProperty("invalid", bool(text))
        deadline.style().unpolish(deadline)
        deadline.style().polish(deadline)
        if text:
            deadline.setFocus()
        refit()
    fill_from_habits()
    if quick:
        summarize()
    chosen = {}

    def refresh_counts(*_):
        length = len(name.text())
        if length >= name.maxLength():
            name_count.setText(f"업무명은 {name.maxLength()}자까지 입력됩니다 ({length}/{name.maxLength()})."
                               + (" 더 긴 글은 '원문·캡처 붙여넣기'로 입력함에 보관하세요." if quick else ""))
        else:
            name_count.setText(f"{length}/{name.maxLength()}자")
        name_count.setVisible(length >= name.maxLength() - 20)

    def refresh_preview(*_):
        text = deadline.text().strip()
        today_ = current_day()
        found = resolve_due(text, today_) if text else None
        if not text:
            due_preview.setText("")
        elif found is None:
            due_preview.setText("날짜 형식 확인")
        else:
            state, day_, _kind = found
            label = (f"{day_.month}/{day_.day}" if day_.year == today_.year else f"{day_.year}-{day_.month:02}-{day_.day:02}")
            due_preview.setText(f"→ {label}({'월화수목금토일'[day_.weekday()]})" + (" 지난 날짜" if state == "ask" else ""))
        form.setRowVisible(due_preview, bool(due_preview.text()) and not due_error.text())  # the red error says it already

    for field_ in (name, deadline, clock, habit_clock):
        field_.textChanged.connect(lambda *_: error.setText(""))  # an old complaint never outlives the edit that fixes it
    deadline.textChanged.connect(lambda *_: due_error.text() and show_due_error(""))
    name.textChanged.connect(refresh_counts)
    deadline.textChanged.connect(refresh_preview)
    refresh_counts()
    refresh_preview()

    def build():
        result = ManualFields((normalize_title(name.text()), chosen["due"]))
        result.extra = {"due_time": clock.text().strip() or None, "category": category.currentData() or None,
                        "importance": importance.currentIndex()}
        if memo is not None and memo.text().strip():
            result.extra["memo"] = memo.text().strip()
        if link_url is not None and link_url.text().strip():
            result.extra["links"] = [{"url": link_url.text().strip(), "label": link_name.text().strip()}]
        if chosen["due"] and (start_days.value() >= 0 or habit_clock.text().strip()):  # reminder defaults need a deadline
            result.extra.update(habit_start_days=start_days.value() if start_days.value() >= 0 else None,
                                habit_clock=habit_clock.text().strip() or None)
        return result

    def submit():
        from .desktop_store import _title
        cleaned = normalize_title(name.text())
        try:
            _title(cleaned)
        except ValueError as problem:
            show_error("업무명에 쓸 수 없는 제어 문자가 있습니다. 해당 문자를 지우세요." if "잘못된 문자" in str(problem) else str(problem))
            return
        if cleaned != name.text():
            name.setText(cleaned)  # tabs, line breaks and invisible characters were tidied
        value = deadline.text().strip()
        today = current_day()
        parsed = resolve_due(value, today) if value else None
        if value and parsed is None:
            show_due_error("날짜를 알아보지 못했습니다. 예) 2027-01-05 · 1/5 · 내일 · 이번 주 금")
            return
        state, day, _kind = parsed if parsed else ("ok", None, None)
        past_confirmed = False
        if state == "ask":  # a year-less day that passed this year: this year (past) or next year?
            later = next_year_of(day)
            answer = QMessageBox.question(
                dialog, "직접 등록",
                f"올해 {day.month}/{day.day}은 지났습니다. {later.year}년 {day.month}/{day.day}로 할까요, 올해(지난 날짜)로 할까요?\n\n"
                f"[예] {later.year}년 {day.month}/{day.day}   [아니오] 올해(지난 날짜)   [취소] 돌아가기",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel, QMessageBox.Yes)
            if answer == QMessageBox.Yes:
                day = later
            elif answer == QMessageBox.No:
                past_confirmed = True
            else:
                return
        if day:
            if not today.year - 1 <= day.year <= today.year + 5:
                show_due_error(f"마감일은 {today.year - 1}년부터 {today.year + 5}년 사이로 입력하세요.")
                return
        time_text = clock.text().strip()
        if time_text:
            from .operations import FieldError, field_clock
            try:
                field_clock(time_text, "cutoff", "마감 시각")
            except FieldError as problem:
                show_error(str(problem))
                return
            if day is None:
                show_due_error("마감 시각과 함께 마감 날짜를 입력하세요.")
                return
        habit_time = habit_clock.text().strip()
        if habit_time:
            from .operations import FieldError, field_clock
            try:
                field_clock(habit_time, "cutoff", "기본 알림 시각")
            except FieldError as problem:
                show_error(str(problem))
                return
        if link_url is not None and link_url.text().strip():
            from .task_links import clean_links
            try:
                clean_links([{"url": link_url.text(), "label": link_name.text()}])
            except ValueError as problem:
                if not link_url.isVisible():
                    link_toggle.setChecked(True)
                show_error(str(problem))
                link_url.setFocus()
                return
        if day and day < today and not past_confirmed:
            if QMessageBox.question(dialog, "직접 등록", "이미 지난 날짜입니다. 이대로 등록할까요?", QMessageBox.Yes | QMessageBox.No,
                                    QMessageBox.No) != QMessageBox.Yes:
                return
        if store is not None and store.find_duplicate_task(cleaned, day.isoformat() if day else None) and \
                QMessageBox.question(dialog, "직접 등록", "같은 업무가 이미 있습니다 · 그래도 등록할까요?",
                                     QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        chosen["due"] = day.isoformat() if day else None
        if register is not None:
            from sqlite3 import DatabaseError
            try:
                register(build())
            except (ValueError, OSError, DatabaseError) as problem:
                show_error(str(problem) if not isinstance(problem, DatabaseError) else
                              "업무를 저장하지 못했습니다. 데이터베이스 상태를 확인하세요.")
                return
        error.setText("")
        dialog.accept()
    actions.accepted.connect(submit)
    actions.rejected.connect(dialog.reject)
    if quick:
        actions.button(QDialogButtonBox.Save).setDefault(True)
        for edit_field in (name, deadline, clock, memo, link_url, link_name):
            edit_field.returnPressed.connect(submit)  # the field accepts Enter itself, so no button is pressed twice
        if switch_to_paste is not None:
            def switch(clipboard, files=()):
                owner_text = (normalize_title(name.text()), memo.text().strip())
                dialog.reject()
                if files:
                    switch_to_paste(*owner_text, clipboard, files=list(files))
                else:
                    switch_to_paste(*owner_text, clipboard)

            paste_link = QPushButton("원문·캡처 붙여넣기(입력함)")
            paste_link.setObjectName("quick.pasteLink")
            paste_link.setAccessibleName("원문·캡처 붙여넣기(입력함)")
            paste_link.setToolTip("긴 글·캡처·파일은 입력함에 보관해 AI 앱이나 나중에 직접 등록합니다.")
            paste_link.setFlat(True)
            paste_link.setCursor(Qt.CursorShape.PointingHandCursor)
            paste_link.setAutoDefault(False)
            theme.styled(paste_link, "QPushButton{color:@nav_active@;text-decoration:underline;border:0;padding:2px 0;"
                                     "text-align:left;background:transparent;}")
            paste_link.clicked.connect(lambda: switch(False))
            filter_ = _PasteSwitch(dialog, name, lambda: switch(True))
            for edit_field in (name, memo, deadline, clock):  # a capture or file pasted anywhere in the form goes to the inbox
                edit_field.installEventFilter(filter_)
            dialog.setAcceptDrops(True)
            drops = _DropSwitch(dialog, lambda files: switch(False, files))
            for target in (dialog, name, memo, deadline, clock):
                target.installEventFilter(drops)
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
    dialog.due_text = deadline.text
    dialog.due_touched = lambda: bool(due_touched)
    dialog.set_due = deadline.setText  # a programmatic fill is not the user's own entry
    # Ctrl+Z is handled once, application-wide, by the main window (desktop._UndoKeyFilter): no popup shortcut here.
    deadline.textEdited.connect(lambda *_: due_touched.append(1))
    return dialog


def _shrink_to(window, area):
    """A popup built for a roomy screen gives up its fixed minimum width when the work area is narrower than that."""
    room = max(240, area.width() - 24)
    if window.minimumWidth() > room:
        window.setMinimumWidth(room)
    field = window.findChild(QLineEdit, "manual.name")
    if field is not None and field.minimumWidth() > room - 140:
        field.setMinimumWidth(max(120, room - 140))
    window.layout().invalidate()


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
        _shrink_to(window, screen.availableGeometry() if screen is not None else area)
        window.adjustSize()
        window.move(area.center().x() - window.width() // 2, area.center().y() - window.height() // 2)
    fit_window_to_screen(window, screen)


def troubleshoot_hint(text):
    """The grey one-line explanation under a 문제 해결 row."""
    from PySide6.QtCore import Qt

    result = QLabel(text)
    result.setWordWrap(True)
    result.setTextFormat(Qt.TextFormat.PlainText)
    theme.styled(result, "color:@ink_muted@;font-size:9pt;")
    return result


def heading(text):
    label = QLabel(text)
    label.setObjectName("heading")
    return label


def animations_enabled():
    """False when Windows has "show animations" turned off (SPI_GETCLIENTAREAANIMATION); True elsewhere or on failure."""
    if sys.platform != "win32":
        return True
    try:
        import ctypes

        flag = ctypes.c_int(1)
        ok = ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(flag), 0)
        return bool(flag.value) if ok else True
    except Exception:
        return True


class SparkleLayer(QWidget):
    """A few small four-point stars that twinkle over a header (Chorong theme only).

    A transparent child that covers its parent and ignores the mouse. One 30 fps timer runs only while the stars are
    visible: it stops when the theme has no sparkle, the window is hidden or minimized; with Windows animations off the
    stars are drawn still.
    """

    SPOTS = ((0.36, 0.34, 7.0, 0.0), (0.50, 0.68, 5.0, 2.1), (0.63, 0.36, 6.5, 4.2))  # x, y (fractions), radius, phase

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self._clock = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        parent.installEventFilter(self)
        theme.bus().changed.connect(self._sync)
        self.setGeometry(parent.rect())
        self._sync()

    def _window_active(self):
        window = self.window()
        return self.isVisible() and window.isVisible() and not window.isMinimized()

    def _sync(self):
        from shiboken6 import isValid

        if not isValid(self):  # a queued call can arrive after the rail (and this layer) was deleted
            return
        on = theme.sparkle_enabled()
        self.setVisible(on)
        self.raise_()
        running = on and self._window_active() and animations_enabled()
        if running and not self._timer.isActive():
            self._timer.start()
        elif not running:
            self._timer.stop()
        self.update()

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is self.parentWidget():
            if kind == QEvent.Type.Resize:
                self.setGeometry(watched.rect())
            elif kind in (QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.WindowStateChange, QEvent.Type.ParentChange):
                QTimer.singleShot(0, self._sync)
        return False

    def showEvent(self, event):
        super().showEvent(event)
        self._sync()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._timer.stop()

    def _tick(self):
        if not self._window_active() or not theme.sparkle_enabled():
            self._sync()
            return
        self._clock += 0.033
        self.update()

    def paintEvent(self, event):
        if not theme.sparkle_enabled():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        moving = self._timer.isActive()
        for index, (fx, fy, radius, phase) in enumerate(self.SPOTS):
            wave = 0.5 + 0.5 * math.sin(self._clock * 2.2 + phase) if moving else 0.8
            fill = QColor(theme.SPARKLE[index % len(theme.SPARKLE)])
            fill.setAlphaF(0.25 + 0.7 * wave)
            size = radius * (0.55 + 0.45 * wave)
            cx, cy = self.width() * fx, self.height() * fy
            star = QPainterPath()
            for step in range(8):  # four long points, four short inner corners
                angle = step * math.pi / 4 - math.pi / 2
                reach = size if step % 2 == 0 else size * 0.28
                point = QPointF(cx + reach * math.cos(angle), cy + reach * math.sin(angle))
                star.moveTo(point) if step == 0 else star.lineTo(point)
            star.closeSubpath()
            painter.setBrush(fill)
            painter.drawPath(star)


def select_theme(theme_key=None, mode=None, sparkle=None, app=None):
    """theme.select that lets 'Windows 따르기' read the real Windows scheme (an earlier forced Light/Dark would hide it)."""
    app = app or QApplication.instance()
    if mode == "system" and app is not None:
        app.styleHints().setColorScheme(Qt.ColorScheme.Unknown)
    if app is None:
        return theme.select(theme_key, mode, sparkle, app=app)
    # Repolishing every open window takes a moment on a full workspace: show a busy cursor instead of a frozen one.
    app.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        return theme.select(theme_key, mode, sparkle, app=app)
    finally:
        app.restoreOverrideCursor()
