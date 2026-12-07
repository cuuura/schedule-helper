"""Calendar days and task cards for the native dashboard."""

from calendar import Calendar
from datetime import date, datetime, timedelta
from html import escape

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
    QSizePolicy, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget,
)

from .display_text import (
    OVERDUE_FILL, OVERDUE_INK, SOON_FILL, SOON_INK, deadline_tone, relative_day, schedule_date,
    schedule_from_iso, schedule_with_relative, split_overdue,
)

_TEXT = "#24374C"
_MUTED = "#526478"
_ACCENT = "#14685D"
_WEEKDAYS = "월화수목금토일"
_EVENT_STYLES = {
    "마감": ("#E5EDFB", "#244D82", "마감"),
    "내부 취합": ("#E5F1F7", "#205972", "취합"),
    "재확인": ("#F8EFDB", "#694C1B", "재확인"),
    "권장 착수": ("#E3F3EA", "#1B6248", "착수"),
    "권장 완료": ("#E3F3EA", "#1B6248", "처리"),
    "습관 착수": ("#E3F3EA", "#1B6248", "습관"),
    "학사": ("#EDEFF3", "#475668", ""),
    "예상": ("#FFFFFF", "#495D73", "예상"),
    "추정 기한": ("#F2EFFB", "#544273", "추정"),
    "일정": ("#F2EFFB", "#544273", "일정"),
    "기간 시작": ("#F2EFFB", "#544273", "기간 시작"),
    "기간 끝": ("#F2EFFB", "#544273", "기간 끝"),
    "반복 예정": ("#F1EBFC", "#543376", "반복"),
}
_LANE_COLORS = ("#91623A", "#237861", "#94701C", "#677B72")
_CARD_DATA_ROLE = Qt.ItemDataRole.UserRole + 1


def _font(basis, size, bold=False):
    font = QFont(basis)
    font.setPixelSize(size)
    font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    return font


def _draw_text(painter, rect, text, color, font, align=Qt.AlignmentFlag.AlignLeft):
    if rect.width() <= 0:
        return
    painter.setFont(font)
    painter.setPen(QColor(color))
    painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter | align,
                     QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, rect.width()))


def _rounded(painter, rect, color, border=None, *, dashed=False, radius=5):
    painter.setBrush(QColor(color))
    pen = QPen(QColor(border)) if border else QPen(Qt.PenStyle.NoPen)
    if dashed:
        pen.setStyle(Qt.PenStyle.DashLine)
    painter.setPen(pen)
    painter.drawRoundedRect(rect, radius, radius)


def _tooltip(lines):
    return "<div>" + "<br>".join(escape(line) for line in lines) + "</div>"


class CalendarDay(QPushButton):
    """Native button with full event text available to assistive technology."""

    def __init__(self, day, events, *, current, selected, outside, overdue, today=None, closed=frozenset(), parent=None):
        super().__init__(str(day.day), parent)
        self.day = day
        self.events = tuple(events)
        self.current = current
        self.selected = selected
        self.outside = outside
        self.overdue = overdue
        self.today = today or (day if current else None)
        self.closed = closed
        self.neighbors = {}
        self.setObjectName("calendarDay")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(43)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        weekday = _WEEKDAYS[day.weekday()]
        self.setAccessibleName(f"{day.year}년 {day.month}월 {day.day}일 {weekday}요일")
        states = [name for shown, name in ((current, "오늘"), (selected, "선택됨"), (outside, "다른 달")) if shown]
        details = [f"{self._kind_text(kind, ident)} · {title}" for kind, title, ident in self.events]
        self.setAccessibleDescription(". ".join([*states, *(details or ["일정 없음"]), "일자별 업무 열기"]))
        self.setToolTip(_tooltip([self.accessibleName(), *states, *details]))

    def _kind_text(self, kind, ident):
        if kind != "마감":
            return kind
        if ident in self.closed:
            return kind
        if ident in self.overdue:
            return self.overdue[ident]
        if self.today is not None and deadline_tone(self.day, self.today) == "soon":
            return f"마감 {relative_day(self.day, self.today)}"
        return kind

    def sizeHint(self):
        return QSize(90, 55)

    def minimumSizeHint(self):
        return QSize(0, 43)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            return
        target = self.neighbors.get(event.key())
        if target is not None:
            target.setFocus(Qt.FocusReason.TabFocusReason)
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        weekend = self.day.weekday() >= 5
        base = "#F0F3F6" if self.outside else "#F7F9FC" if weekend else "#FFFFFF"
        if self.current:
            base = "#EAF5F0"
        if self.underMouse() or self.isDown():
            base = "#DEF0E7"
        painter.fillRect(self.rect(), QColor(base))
        painter.fillRect(QRect(self.width() - 1, 0, 1, self.height()), QColor("#DBE3EB"))
        painter.fillRect(QRect(0, self.height() - 1, self.width(), 1), QColor("#DBE3EB"))
        content = self.rect().adjusted(5, 3, -5, -3)
        number_color = "#60716A" if self.outside else "#8A4A4A" if self.day.weekday() == 6 else _TEXT
        date_font = _font(self.font(), 13, True)
        date_line = QRect(content.x(), content.y(), content.width(), 17)
        _draw_text(painter, date_line, str(self.day.day), number_color, date_font)
        if self.current and content.width() >= 52:
            label = QRect(content.x() + 21, content.y() + 1, 30, 15)
            _rounded(painter, label, _ACCENT, radius=7)
            _draw_text(painter, label, "오늘", "#FFFFFF", _font(self.font(), 10, True), Qt.AlignmentFlag.AlignHCenter)
        elif self.current:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(_ACCENT))
            painter.drawEllipse(content.x() + 20, content.y() + 7, 5, 5)
        step = 16 if content.height() < 57 else 19
        chip_height = step - 2
        visible = min(len(self.events), max(0, (content.height() - 17) // step), 3)
        hidden = len(self.events) - visible
        if hidden:
            count = f"+{hidden}"
            count_font = _font(self.font(), 10, True)
            count_width = QFontMetrics(count_font).horizontalAdvance(count) + 8
            overflow = QRect(content.right() - count_width + 1, date_line.y() + 1, count_width, 15)
            _rounded(painter, overflow, "#E7EDF2", radius=5)
            _draw_text(painter, overflow, count, _MUTED, count_font, Qt.AlignmentFlag.AlignHCenter)
        for index, (kind, title, ident) in enumerate(self.events[:visible]):
            fill, ink, prefix = _EVENT_STYLES.get(kind, ("#EDF0F3", _MUTED, kind))
            late = kind == "마감" and ident in self.overdue and ident not in self.closed
            soon = kind == "마감" and not late and ident not in self.closed and self.today is not None and deadline_tone(self.day, self.today) == "soon"
            if late:
                fill, ink, prefix = OVERDUE_FILL, OVERDUE_INK, "초과"
            elif soon:
                fill, ink, prefix = SOON_FILL, SOON_INK, relative_day(self.day, self.today)
            caption = f"{prefix} · {title}" if late or soon or (prefix and content.width() >= 112) else title
            y = content.y() + 18 + index * step
            chip = QRect(content.x(), y, content.width(), chip_height)
            if chip.width() > 10:
                _rounded(painter, chip, fill, "#8092A6" if kind == "예상" else None, dashed=kind == "예상", radius=3)
                _draw_text(painter, chip.adjusted(4, 0, -4, 0), caption, ink, _font(self.font(), 11))
        if self.selected or self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(_ACCENT), 2, Qt.PenStyle.DotLine if self.hasFocus() else Qt.PenStyle.SolidLine))
            painter.drawRoundedRect(self.rect().adjusted(2, 2, -2, -2), 4, 4)


def fill_calendar(grid, month, current, selected, events, overdue, activate, *, week_anchor=None, closed=frozenset()):
    cells = {}
    for column, text in enumerate(_WEEKDAYS):
        head = QLabel(text)
        head.setObjectName("calendarWeekday")
        head.setAlignment(Qt.AlignmentFlag.AlignCenter)
        head.setFixedHeight(24)
        color = "#8A4A4A" if column == 6 else _MUTED
        head.setStyleSheet(f"background:#EFF3F7;color:{color};font-weight:600;")
        grid.addWidget(head, 0, column)
        grid.setColumnStretch(column, 1)
    priority = {kind: index for index, kind in enumerate(_EVENT_STYLES)}
    if week_anchor is None:
        weeks = Calendar().monthdatescalendar(month.year, month.month)
    else:
        monday = week_anchor - timedelta(days=week_anchor.weekday())
        weeks = [[monday + timedelta(days=index) for index in range(7)]]
    for row in range(1, 7):
        grid.setRowStretch(row, int(row <= len(weeks)))
    for row, week in enumerate(weeks, 1):
        for column, day in enumerate(week):
            entries = sorted(events.get(day.isoformat(), ()), key=lambda entry: priority.get(entry[0], len(priority)))
            cell = CalendarDay(day, entries, current=day == current, selected=day == selected,
                               outside=week_anchor is None and day.month != month.month, overdue=overdue, today=current, closed=closed)
            cell.clicked.connect(lambda _checked, value=day: activate(value))
            grid.addWidget(cell, row, column)
            cells[day] = cell
    for day, cell in cells.items():
        for key, delta in ((Qt.Key.Key_Left, -1), (Qt.Key.Key_Right, 1), (Qt.Key.Key_Up, -7), (Qt.Key.Key_Down, 7)):
            target = cells.get(day + timedelta(days=delta))
            if target is not None:
                cell.neighbors[key] = target
    return cells


class BoardCards(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(0, 51)

    def paint(self, painter, option, index):
        title, subtitle, accent, status, ink = index.data(_CARD_DATA_ROLE)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        mouseover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        focus = bool(option.state & QStyle.StateFlag.State_HasFocus)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = option.rect.adjusted(1, 1, -1, -4)
        fill = "#E7F0F9" if selected else "#F1F6FD" if mouseover else "#FFFFFF"
        _rounded(painter, rect, fill, _ACCENT if selected or focus else "#D3DDE8")
        _rounded(painter, QRect(rect.x() + 2, rect.y() + 6, 3, rect.height() - 12), accent, radius=1)
        text = rect.adjusted(11, 4, -7, -5)
        title_color = _MUTED if status == "끝남" else _TEXT
        _draw_text(painter, QRect(text.x(), text.y(), text.width(), 19), title, title_color, _font(option.font, 13, True))
        _draw_text(painter, QRect(text.x(), text.y() + 19, text.width(), 15), subtitle,
                   ink or _MUTED, _font(option.font, 11))
        painter.restore()


class BoardRows(QListWidget):
    openItem = Signal(object)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.currentItem():
            self.openItem.emit(self.currentItem())
            return
        super().keyPressEvent(event)


def _task_caption(task, state, current, zone, overdue):
    from .task_semantics import DEADLINE_LABELS, IMPORTANCE_LABELS

    due = date.fromisoformat(task["due"]) if task["due"] else None
    accent = task.get("category_color") or _LANE_COLORS[("할 일", "하는 중", "기다리는 중", "끝남").index(state)]
    progress = task.get("group_progress")
    group = ""
    if progress:
        done, total, cancelled = progress
        group = f"묶음 {done}/{total}" if total else "묶음 취소"
        if cancelled:
            group += f" · 취소 {cancelled}건"
        if task.get("group_archived"):
            group += f" · 보관 {task['group_archived']}건"
    ink = None
    if state == "끝남":
        done = datetime.fromisoformat(task["completed_utc"]).astimezone(zone).date()
        return " · ".join(filter(None, (f"{schedule_date(done, current)} 완료", group))), accent, ink
    details = []
    if state == "기다리는 중" and task.get("recheck_date"):
        details.append("재확인 " + schedule_with_relative(task["recheck_date"], current, task.get("recheck_time")))
    if due:
        explicit_time = task.get("due_time")
        if overdue:
            head, reason = split_overdue(overdue)
            deadline = " · ".join(filter(None, (
                head, schedule_date(due, current, explicit_time), relative_day(due, current), reason)))
            accent, ink = OVERDUE_INK, OVERDUE_INK
        else:
            deadline = "마감 " + schedule_with_relative(due, current, explicit_time)
            if deadline_tone(due, current) == "soon":
                accent, ink = "#B87122", SOON_INK
        details.append(deadline)
        from .task_semantics import inferred_label

        if origin := inferred_label(task) or DEADLINE_LABELS.get(task.get("deadline_source")):
            details.append(origin)
    if task.get("estimated_due") and task["estimated_due"] != task["due"]:
        details.append("추정 " + schedule_with_relative(task["estimated_due"], current))
    from .task_recommendations import schedule_labels

    details.extend(schedule_labels(task, current))
    if importance := task.get("importance"):
        details.append(IMPORTANCE_LABELS[importance])
    if task.get("category"):
        details.append(task["category"])
    if group:
        details.append(group)
    return " · ".join(details) or "기한 미정", accent, ink


def make_lane(state, tasks, current, zone, selected_task, select, activate, *, overdue, wait=None):
    lane = QFrame()
    lane.setObjectName("boardLane")
    lane.setAccessibleName(state)
    lane.setStyleSheet("QFrame#boardLane{background:#F1F4F8;border:1px solid #E0E6EF;border-radius:9px;}")
    lane.setMinimumWidth(0)
    layout = QVBoxLayout(lane)
    layout.setContentsMargins(7, 5, 7, 5)
    layout.setSpacing(4)
    header = QWidget()
    header.setObjectName("boardLaneHeader")
    bar = QHBoxLayout(header)
    bar.setContentsMargins(3, 0, 3, 0)
    title = QLabel(state)
    title.setStyleSheet("font-weight:700;color:#334A63;")
    if state == "끝남":
        header.setToolTip("최근 7일간 완료한 업무")
    count = QLabel(str(len(tasks)))
    count.setAccessibleName(f"{state} 업무 {len(tasks)}건")
    count.setAlignment(Qt.AlignmentFlag.AlignCenter)
    count.setMinimumWidth(23)
    count.setStyleSheet("background:#E3EBF4;color:#334A63;border-radius:8px;padding:1px 5px;font-weight:600;")
    bar.addWidget(title)
    bar.addStretch()
    bar.addWidget(count)
    layout.addWidget(header)

    rows = BoardRows()
    rows.setObjectName("boardRows")
    rows.setAccessibleName(f"{state} 업무" + (" · 최근 7일" if state == "끝남" else ""))
    rows.setStyleSheet("""
        QListWidget#boardRows {background:transparent;border:0;padding:0;outline:0;}
        QScrollBar:vertical {background:#E3EBF4;width:7px;margin:0;border:0;border-radius:3px;}
        QScrollBar::handle:vertical {background:#8DA3BA;min-height:22px;border-radius:3px;}
        QScrollBar::handle:vertical:hover {background:#587795;}
        QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
        QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:transparent;}
    """)
    rows.setMinimumWidth(0)
    rows.setMinimumHeight(51)
    rows.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    rows.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
    rows.setUniformItemSizes(True)
    rows.setMouseTracking(True)
    rows.setItemDelegate(BoardCards(rows))
    for task in tasks:
        subtitle, accent, ink = _task_caption(task, state, current, zone, overdue.get(task["id"]))
        item = QListWidgetItem(f"{task['title']}\n{subtitle}")
        item.setData(Qt.ItemDataRole.UserRole, task["id"])
        item.setData(_CARD_DATA_ROLE, (task["title"], subtitle, accent, state, ink))
        item.setData(Qt.ItemDataRole.AccessibleTextRole, task["title"])
        item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, f"{state}. {subtitle}. 업무 상세 열기.")
        item.setToolTip(_tooltip([task["title"], state, subtitle,
                                  *([task["group_title"]] if task.get("group_title") else []),
                                  *([schedule_from_iso(task["due"], current)] if task["due"] else [])]))
        rows.addItem(item)
        if task["id"] == selected_task:
            rows.setCurrentItem(item)
    rows.currentItemChanged.connect(lambda item, _previous: select(item.data(Qt.UserRole)) if item else None)
    rows.itemClicked.connect(lambda item: select(item.data(Qt.UserRole)))
    rows.itemDoubleClicked.connect(lambda item: activate(item.data(Qt.UserRole)))
    rows.openItem.connect(lambda item: activate(item.data(Qt.UserRole)))
    rows.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
    if wait is not None and state != "끝남":
        from PySide6.QtWidgets import QMenu

        def menu(position):
            item = rows.itemAt(position)
            if item is not None:
                popup = QMenu(rows)
                popup.setObjectName("board.cardMenu")
                popup.addAction("대기 재확인 다시 설정…" if state == "기다리는 중" else "대기로 전환…",
                                lambda: wait(item.data(Qt.ItemDataRole.UserRole)))
                popup.exec(rows.viewport().mapToGlobal(position))

        rows.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        rows.customContextMenuRequested.connect(menu)
    layout.addWidget(rows, 1)
    return lane, rows
