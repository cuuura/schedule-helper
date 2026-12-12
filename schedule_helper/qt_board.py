"""Calendar days and task cards for the native dashboard."""

import json
from calendar import Calendar
from datetime import date, datetime, timedelta
from html import escape

from PySide6.QtCore import QMimeData, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QDrag, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
    QSizePolicy, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget,
)

from . import theme
from .academic_calendar import BAND_LANES, short_kind, week_bands
from .qt_common import EmptyState
from .qt_task_menu import can_move
from .qt_work_list import HEADING_ROLE
from .display_text import (
    overdue_colors, soon_colors, readable_ink, deadline_tone, is_far, relative_day, schedule_date,
    schedule_from_iso, schedule_with_relative, split_overdue,
)

# Colors here are token names (or (token, token, amount) blends) resolved when painting, so a theme switch only needs a
# repaint. Category and academic colors chosen by the user are data and stay literal (see _chip_colors).
_TEXT = "ink"
_MUTED = "ink_muted"
_VIOLET = theme.SPARKLE[3]  # the schedule / period / repeat chips are violet in every theme (no token for that hue)


def _c(spec):
    """Hex of a color spec: a QColor, a #hex (user data), a token name or a (token, token, amount) blend."""
    if isinstance(spec, QColor):
        return spec.name()
    if isinstance(spec, tuple):
        return theme.mix(*spec)
    return spec if spec.startswith("#") else theme.hex_(spec)


class _Specs(dict):
    """A dict of color specs whose lookups hand out resolved (fill, ink, ...) hex values for the current theme."""

    def __getitem__(self, key):
        return self._resolve(super().__getitem__(key))

    def get(self, key, default=None):
        return self[key] if key in self else default

    @staticmethod
    def _resolve(value):
        return tuple(_c(item) if index < 2 else item for index, item in enumerate(value))


TODAY_BORDER = 3  # px of the frame around today's calendar cell
_WEEKDAYS = "월화수목금토일"
_EVENT_STYLES = _Specs({
    "마감": ("info_bg", "info_ink", "마감"),
    "내부 취합": (("info_bg", "success_bg", 0.35), ("info_ink", "success_ink", 0.4), "취합"),
    "재확인": (("chip_bg", "info_line", 0.1), "chip_ink", "◎ 재확인"),  # blue-grey: orange stays for imminent, red for overdue
    "권장 착수": ("success_bg", "success_ink", "착수"),
    "권장 완료": ("success_bg", "success_ink", "처리"),
    "습관 착수": ("success_bg", "success_ink", "습관"),
    "학사": ("surface_header", "ink_muted", ""),
    "예상": ("surface", "ink_muted", "예상"),
    "추정 기한": (("surface", _VIOLET, 0.12), ("ink_strong", _VIOLET, 0.3), "추정"),
    "일정": (("surface", _VIOLET, 0.12), ("ink_strong", _VIOLET, 0.3), "일정"),
    "기간 시작": (("surface", _VIOLET, 0.12), ("ink_strong", _VIOLET, 0.3), "기간 시작"),
    "기간 끝": (("surface", _VIOLET, 0.12), ("ink_strong", _VIOLET, 0.3), "기간 끝"),
    "기간 중": (("surface", _VIOLET, 0.07), ("ink_muted", _VIOLET, 0.3), "기간"),
    "반복 예정": (("surface", _VIOLET, 0.16), ("ink_strong", _VIOLET, 0.35), "반복"),
})


class _Lanes(tuple):
    def __getitem__(self, index):
        return _c(super().__getitem__(index))


_LANE_COLORS = _Lanes((("warning_line", "warning_ink", 0.4), "success_line", "info_line", ("ink_muted", "success_line", 0.3)))


def _ring() -> str:
    """Selection / focus outline of a calendar cell and a board card (the today green, lifted in dark mode)."""
    return theme.hex_("today_pill") if theme.current_mode() == "light" else theme.mix("today_pill", "success_ink", 0.6)


def __getattr__(name):  # _ACCENT: the today green, read at use time (tests and callers compare pixels with it)
    if name == "_ACCENT":
        return theme.hex_("today_pill")
    raise AttributeError(name)


_LANE_EMPTY = {"할 일": "할 일이 없습니다", "하는 중": "하는 중인 업무가 없습니다", "기다리는 중": "기다리는 업무가 없습니다",
               "끝남": "최근 7일간 완료한 업무가 없습니다"}
_CARD_DATA_ROLE = Qt.ItemDataRole.UserRole + 1
LINK_ROLE = Qt.ItemDataRole.UserRole + 2  # True: the task has links (a 🔗 after the card title)
LINK_MARK = "\U0001F517"
TASK_MIME = "application/x-schedulehelper-task"  # what a dragged board card carries: {"id": task id, "state": lane}


def _font(basis, size, bold=False):
    font = QFont(basis)
    font.setPixelSize(size)
    font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    return font


def _chip_colors(color):
    """Pale fill and dark ink derived from a category colour (neutral grey when the category has none)."""
    base = QColor(color) if color and QColor(color).isValid() else QColor(theme.hex_("ink_muted"))
    if theme.current_mode() == "dark":  # a deep tint of the colour on the dark surface, the colour lifted until it reads
        fill = QColor(theme.mix("surface", base.name(), 0.22))
        ink = QColor(base)
        while ink.lightness() < 170 and ink.lightness() < 255:
            ink = ink.lighter(115)
        return fill, ink
    surface = theme.color("surface")
    fill = QColor(*(round(c * 0.16 + w * 0.84) for c, w in zip(base.getRgb()[:3], surface.getRgb()[:3])))
    ink = QColor(base)
    while ink.lightness() > 70 and ink.lightness() > 0:
        ink = ink.darker(115)
    return fill, ink


def _draw_text(painter, rect, text, color, font, align=Qt.AlignmentFlag.AlignLeft):
    if rect.width() <= 0:
        return
    painter.setFont(font)
    painter.setPen(QColor(_c(color)))
    painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter | align,
                     QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, rect.width()))


def _rounded(painter, rect, color, border=None, *, dashed=False, radius=5):
    painter.setBrush(QColor(_c(color)))
    pen = QPen(QColor(_c(border))) if border else QPen(Qt.PenStyle.NoPen)
    if dashed:
        pen.setStyle(Qt.PenStyle.DashLine)
    painter.setPen(pen)
    painter.drawRoundedRect(rect, radius, radius)


def _tooltip(lines):
    return "<div>" + "<br>".join(escape(line) for line in lines) + "</div>"


# Chips of these kinds do not carry a task id, so the category colour never applies to them.
_NO_CATEGORY_KINDS = frozenset({"학사", "예상", "반복 예정"})
_MEMO_TIP_LINES = 4
_MEMO_TIP_CHARS = 160


def category_legend(categories):
    """Tooltip for a category chooser: what the calendar chip's left stripe means, with each colour."""
    lines = ["달력 칩 왼쪽 줄의 색이 업무 구분 색입니다. 구분이 없으면 줄이 없습니다."]
    lines += [f"■ {row['name']}  {row['color']}" for row in categories if row.get("color")]
    return "\n".join(lines)


def memo_tooltip_lines(task):
    """The first lines of a task's memo for a card tooltip (cut with an ellipsis), or []."""
    memo = (task.get("memo") or "").strip()
    if not memo:
        return []
    lines = [line.strip() for line in memo.splitlines() if line.strip()]
    shown = [line if len(line) <= _MEMO_TIP_CHARS else line[:_MEMO_TIP_CHARS - 1] + "…" for line in lines[:_MEMO_TIP_LINES]]
    if len(lines) > _MEMO_TIP_LINES:
        shown[-1] += " …"
    return ["메모", *shown]


class CalendarDay(QPushButton):
    """Native button with full event text available to assistive technology."""

    def __init__(self, day, events, *, current, selected, outside, overdue, today=None, closed=frozenset(), holiday="",
                 categories=None, bands=(), lanes=0, academic=None, parent=None):
        super().__init__(str(day.day), parent)
        self.day = day
        self.events = tuple(events)
        self.current = current
        self.selected = selected
        self.outside = outside
        self.overdue = overdue
        self.today = today or (day if current else None)
        self.closed = closed
        self.holiday = holiday
        self.categories = categories or {}  # task id -> (category name, colour) for the chip's left stripe
        self.bands = tuple(bands)  # academic period pieces covering this day (every lane, hidden ones included)
        self.band_lanes = min(lanes, BAND_LANES)  # band rows this week row reserves above the chips
        self.academic = academic or {}  # "academic:<number>" -> (kind, colour) of a one-day academic chip
        self.neighbors = {}
        self.group = {}  # every cell of the grid: one of them is the Tab stop (roving focus)
        self.request = None  # callback(action, day, amount) for moves that leave the grid
        self.last_hit = None  # the (kind, title, id) chip under the mouse release that is being turned into a click
        self.academic_menu = None  # callback(event number, global point) for a right click on an academic band or chip
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setObjectName("calendarDay")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(43)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        theme.bus().changed.connect(self.update)
        weekday = _WEEKDAYS[day.weekday()]
        self.setAccessibleName(f"{day.year}년 {day.month}월 {day.day}일 {weekday}요일")
        states = [name for shown, name in ((current, "오늘"), (selected, "선택됨"), (outside, "다른 달"), (bool(holiday), holiday)) if shown]
        details = [band.description for band in self.bands]
        details += [f"{self._kind_text(kind, ident)} · {title}" + (f" · 구분 {name}" if name else "")
                    for kind, title, ident in self.events for name in [self._category(kind, ident)[0]]]
        self.setAccessibleDescription(". ".join([*states, *(details or ["일정 없음"]), "이 날 업무 목록 열기"]))
        self._tooltip_lines = [self.accessibleName(), *states, *details]
        self._update_tooltip()

    def _thick(self):
        """Band rows are 14px with the name in cells at least 57px tall (the chips' own boundary), else a 4px colour line."""
        return self.height() - 6 >= 57

    def _band_step(self):
        return 16 if self._thick() else 6

    def _layout(self):
        """(chip step, chip height, visible chips) for the current size; paint and tooltip share it. The band rows of
        the week take their height off the room the chips have."""
        height = self.height() - 6
        step = 16 if height < 57 else 19
        room = max(0, (height - 17 - self.band_lanes * self._band_step()) // step)
        return step, step - 2, min(len(self.events), room, 3)

    def _hidden_bands(self):
        return [band for band in self.bands if not band.visible]

    def band_rect(self, lane):
        """Where band row ``lane`` is painted: the whole cell width (so neighbouring cells join), below the date line."""
        content = self.rect().adjusted(5, 3, -5, -3)
        thick = self._thick()
        return QRect(0, content.y() + 18 + lane * self._band_step(), self.width(), 14 if thick else 4)

    def chip_rect(self, index):
        """Where chip ``index`` is painted (paint and click hit-testing share it)."""
        step, chip_height, _visible = self._layout()
        content = self.rect().adjusted(5, 3, -5, -3)
        return QRect(content.x(), content.y() + 18 + self.band_lanes * self._band_step() + index * step, content.width(), chip_height)

    def event_at(self, position):
        """The visible (kind, title, id) chip at ``position``, or None for the empty part of the cell."""
        for index in range(self._layout()[2]):
            if self.chip_rect(index).contains(position):
                return self.events[index]
        return None

    def academic_at(self, position):
        """The academic event number under ``position`` (a period band row or a one-day academic chip), or None."""
        for band in self.bands:
            if band.visible and band.lane < self.band_lanes and self.band_rect(band.lane).contains(position):
                return band.id
        hit = self.event_at(position)
        if hit is not None and isinstance(hit[2], str) and hit[2].startswith("academic:"):
            return int(hit[2].split(":")[1])
        return None

    def contextMenuEvent(self, event):
        number = self.academic_at(event.pos()) if self.academic_menu is not None else None
        if number is None:
            event.ignore()
            return
        self.academic_menu(number, event.globalPos())
        event.accept()

    def mouseReleaseEvent(self, event):
        self.last_hit = self.event_at(event.position().toPoint()) if event.button() == Qt.MouseButton.LeftButton else None
        super().mouseReleaseEvent(event)  # emits clicked(), which reads last_hit
        self.last_hit = None

    def _update_tooltip(self):
        lines = list(self._tooltip_lines)
        hidden = self.events[self._layout()[2]:]
        hidden_bands = self._hidden_bands()
        if hidden or hidden_bands:
            kinds = {"학사 기간": len(hidden_bands)} if hidden_bands else {}
            for kind, _title, _ident in hidden:
                kinds[kind] = kinds.get(kind, 0) + 1
            lines.insert(0, f"숨은 일정 {len(hidden) + len(hidden_bands)}건: " + " · ".join(f"{kind} {count}" for kind, count in kinds.items()))
        self.setToolTip(_tooltip(lines))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_tooltip()

    def showEvent(self, event):
        super().showEvent(event)
        self._update_tooltip()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        for cell in self.group.values():  # roving focus: the focused cell is the only Tab stop
            cell.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def chip(self, kind, title, ident, width):
        """(fill, ink, caption, icon) of one chip. Narrow chips keep the title and mark the state by colour and a dot."""
        fill, ink, prefix = _EVENT_STYLES.get(kind) or (_c("surface_header"), _c(_MUTED), kind)
        if kind == "학사" and ident in self.academic:  # a one-day academic event: its kind's colour and short name
            academic_kind, color = self.academic[ident]
            fill, ink = (value.name() for value in _chip_colors(color))
            prefix = short_kind(academic_kind)
        deadline = kind == "마감"
        marked = kind == "재확인"  # states that keep a colour dot when the prefix is dropped
        if deadline and ident in self.closed:
            fill, ink, prefix, marked = _c("disabled_bg"), _c(("ink_muted", "surface", 0.15)), "끝남", True
        elif deadline and ident in self.overdue:
            (ink, fill), prefix, marked = overdue_colors(), "초과", True
        elif deadline and self.today is not None and deadline_tone(self.day, self.today) == "soon":
            (ink, fill), prefix, marked = soon_colors(), relative_day(self.day, self.today), True
        wide = width >= 112
        caption = f"{prefix} · {title}" if prefix and wide else title
        return fill, ink, caption, marked and not wide

    def _category(self, kind, ident):
        """(name, colour) of the task's category for a chip, or ('', None) when the chip has none."""
        if kind in _NO_CATEGORY_KINDS or ident is None:
            return "", None
        return self.categories.get(ident, ("", None))

    def _kind_text(self, kind, ident):
        if kind == "학사" and ident in self.academic:
            return f"학사 일정({self.academic[ident][0]})"
        if kind != "마감":
            return kind
        if ident in self.closed:
            return "끝남"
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
        key = event.key()
        target = self.neighbors.get(key)
        if target is not None:
            target.setFocus(Qt.FocusReason.TabFocusReason)
            return
        if self.request is not None:
            step = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1, Qt.Key.Key_Up: -7, Qt.Key.Key_Down: 7}.get(key)
            if step is not None:
                self.request("go", self.day + timedelta(days=step), 0)
                return
            if key in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
                self.request("month", self.day, -1 if key == Qt.Key.Key_PageUp else 1)
                return
            if key == Qt.Key.Key_Home:
                self.request("today", self.day, 0)
                return
        super().keyPressEvent(event)

    def _paint_bands(self, painter):
        """The academic period bands of this cell: a name on a 14px bar when the cell is tall enough, else a 4px colour line."""
        thick = self._thick()
        for band in self.bands:
            if not band.visible or band.lane >= self.band_lanes:
                continue
            rect = self.band_rect(band.lane)
            path, body = _band_path(rect, band)
            color = QColor(band.color).darker(112)
            painter.save()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawPath(path)
            if thick:
                if band.left_open or band.right_open:  # the arrowhead says the period goes on beyond this week row
                    painter.setBrush(QColor(readable_ink(color.name())))
                    middle = body.center().y()
                    if band.left_open:
                        painter.drawPolygon([QPoint(body.x() + 2, middle), QPoint(body.x() + 6, middle - 3), QPoint(body.x() + 6, middle + 3)])
                    if band.right_open:
                        edge = body.right() + 1
                        painter.drawPolygon([QPoint(edge - 2, middle), QPoint(edge - 6, middle - 3), QPoint(edge - 6, middle + 3)])
                if band.label and self.width() >= 40:
                    inset = 10 if band.left_open else 6 if band.first else 3
                    text = QRect(body.x() + inset, body.y(), max(0, body.width() - inset - (10 if band.right_open else 4)), body.height())
                    caption = band.title if self.width() < 150 or not band.first else f"{band.title} {band.period}"
                    _draw_text(painter, text, caption, readable_ink(color.name()), _font(self.font(), 10, True))
            painter.restore()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        weekend = self.day.weekday() >= 5
        base = "surface_header" if self.outside else "holiday_bg" if self.holiday else "weekend_bg" if weekend else "surface"
        if self.current:
            base = "today_bg"
        if self.underMouse() or self.isDown():
            base = ("today_bg", "today_pill", 0.06)
        painter.fillRect(self.rect(), QColor(_c(base)))
        grid_line = QColor(_c(("line", "line_soft", 0.5)))
        painter.fillRect(QRect(self.width() - 1, 0, 1, self.height()), grid_line)
        painter.fillRect(QRect(0, self.height() - 1, self.width(), 1), grid_line)
        content = self.rect().adjusted(5, 3, -5, -3)
        number_color = ("ink_disabled" if self.outside else "holiday_ink" if self.holiday
                        else ("holiday_ink", "ink_muted", 0.4) if self.day.weekday() == 6 else _TEXT)
        date_font = _font(self.font(), 13, True)
        date_line = QRect(content.x(), content.y(), content.width(), 17)
        _draw_text(painter, date_line, str(self.day.day), number_color, date_font)
        if self.current and content.width() >= 52:
            label = QRect(content.x() + 21, content.y() + 1, 30, 15)
            _rounded(painter, label, "today_pill", radius=7)
            _draw_text(painter, label, "오늘", "primary_ink", _font(self.font(), 10, True), Qt.AlignmentFlag.AlignHCenter)
        elif self.current:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.color("today_pill"))
            painter.drawEllipse(content.x() + 20, content.y() + 7, 5, 5)
        step, chip_height, visible = self._layout()
        self._paint_bands(painter)
        hidden = len(self.events) - visible + len(self._hidden_bands())
        count_width = 0
        if hidden:
            count = f"+{hidden}"
            count_font = _font(self.font(), 10, True)
            count_width = QFontMetrics(count_font).horizontalAdvance(count) + 8
            overflow = QRect(content.right() - count_width + 1, date_line.y() + 1, count_width, 15)
            _rounded(painter, overflow, "chip_bg", radius=5)
            _draw_text(painter, overflow, count, _MUTED, count_font, Qt.AlignmentFlag.AlignHCenter)
        if self.holiday and content.width() >= 60:
            left = content.x() + (54 if self.current and content.width() >= 52 else 24)
            name = QRect(left, date_line.y() + 1, content.right() - left - count_width, 15)
            _draw_text(painter, name, self.holiday, "holiday_ink", _font(self.font(), 10, True))
        for index, (kind, title, ident) in enumerate(self.events[:visible]):
            fill, ink, caption, icon = self.chip(kind, title, ident, content.width())
            chip = self.chip_rect(index)
            if chip.width() > 10:
                _rounded(painter, chip, fill, ("line_strong", "ink_muted", 0.5) if kind == "예상" else None, dashed=kind == "예상", radius=3)
                text = chip.adjusted(4, 0, -4, 0)
                stripe = self._category(kind, ident)[1]
                if stripe:
                    clip = QPainterPath()
                    clip.addRoundedRect(chip, 3, 3)
                    painter.save()
                    painter.setClipPath(clip)
                    painter.fillRect(QRect(chip.x(), chip.y(), 3, chip.height()), QColor(stripe))
                    painter.restore()
                    text = text.adjusted(3, 0, 0, 0)
                if icon:
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(ink))
                    painter.drawEllipse(text.x(), chip.y() + chip.height() // 2 - 2, 5, 5)
                    text = text.adjusted(9, 0, 0, 0)
                font = _font(self.font(), 11)
                font.setStrikeOut(kind == "마감" and ident in self.closed)
                _draw_text(painter, text, caption, ink, font)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if self.current:  # today's cell is framed edge to edge so it stands out in the month at a glance
            frame, width, height = theme.color("today_pill"), self.width(), self.height()
            for edge in (QRect(0, 0, width, TODAY_BORDER), QRect(0, height - TODAY_BORDER, width, TODAY_BORDER),
                         QRect(0, 0, TODAY_BORDER, height), QRect(width - TODAY_BORDER, 0, TODAY_BORDER, height)):
                painter.fillRect(edge, frame)
        if self.current:  # the frame already marks today when it is selected; keyboard focus is a dotted line on it
            if self.hasFocus():
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
                painter.setPen(QPen(theme.color("primary_ink"), 1, Qt.PenStyle.DotLine))
                painter.drawRect(self.rect().adjusted(1, 1, -2, -2))
        elif self.selected or self.hasFocus():
            painter.setPen(QPen(QColor(_ring()), 2, Qt.PenStyle.DotLine if self.hasFocus() else Qt.PenStyle.SolidLine))
            painter.drawRoundedRect(self.rect().adjusted(2, 2, -2, -2), 4, 4)

def _band_path(rect, band, radius=4):
    """The band's outline: rounded where the event begins or ends in this cell, square (running into the next cell) elsewhere.
    Built corner by corner so a square end leaves no seam where the pieces of neighbouring cells meet."""
    x0 = float(rect.x() + (4 if band.first else 0))
    x1 = float(rect.right() + 1 - (4 if band.last else 0))
    y0, y1 = float(rect.y()), float(rect.y() + rect.height())
    r = float(min(radius, rect.height() / 2))
    left, right = (r if band.first else 0.0), (r if band.last else 0.0)
    path = QPainterPath()
    path.moveTo(x0, y0 + left)
    if left:
        path.arcTo(x0, y0, 2 * r, 2 * r, 180, -90)
    path.lineTo(x1 - right, y0)
    if right:
        path.arcTo(x1 - 2 * r, y0, 2 * r, 2 * r, 90, -90)
    path.lineTo(x1, y1 - right)
    if right:
        path.arcTo(x1 - 2 * r, y1 - 2 * r, 2 * r, 2 * r, 0, -90)
    path.lineTo(x0 + left, y1)
    if left:
        path.arcTo(x0, y1 - 2 * r, 2 * r, 2 * r, 270, -90)
    path.closeSubpath()
    return path, QRect(int(x0), rect.y(), int(x1 - x0), rect.height())


def _cell_clicked(cell, day, activate, open_task):
    hit = cell.last_hit
    cell.last_hit = None
    if hit is not None and hit[2] is not None and open_task is not None:
        open_task(day, hit[2])
    else:
        activate(day)


def fill_calendar(grid, month, current, selected, events, overdue, activate, *, week_anchor=None, closed=frozenset(),
                  holidays=None, request=None, stop=None, categories=None, open_task=None, periods=(), academic=None,
                  colors=None, academic_menu=None):
    """``activate(day)`` runs for a click on the empty part of a cell (or Enter); ``open_task(day, id)`` for a click on a
    task's chip. ``periods`` are the academic events with an end day (drawn as bands across the week row), ``academic``
    maps a one-day academic chip's id to (kind, colour), ``colors`` is the colour per academic kind."""
    cells = {}
    for column, text in enumerate(_WEEKDAYS):
        head = QLabel(text)
        head.setObjectName("calendarWeekday")
        head.setAlignment(Qt.AlignmentFlag.AlignCenter)
        head.setFixedHeight(24)
        color = "@holiday_ink~ink_muted~40@" if column == 6 else "@ink_muted@"
        theme.styled(head, f"QLabel#calendarWeekday {{ background:@surface_header@;color:{color};font-weight:600; }}")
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
        bands, lanes = week_bands(periods, week, colors) if periods else ({}, 0)
        for column, day in enumerate(week):
            entries = sorted(events.get(day.isoformat(), ()), key=lambda entry: priority.get(entry[0], len(priority)))
            cell = CalendarDay(day, entries, current=day == current, selected=day == selected,
                               outside=week_anchor is None and day.month != month.month, overdue=overdue, today=current, closed=closed,
                               holiday=(holidays or {}).get(day.isoformat(), ""), categories=categories,
                               bands=bands.get(day.isoformat(), ()), lanes=lanes, academic=academic)
            cell.group = cells
            cell.request = request
            cell.academic_menu = academic_menu
            cell.clicked.connect(lambda _checked, value=day, cell=cell: _cell_clicked(cell, value, activate, open_task))
            grid.addWidget(cell, row, column)
            cells[day] = cell
    tab_stop = next((cells[day] for day in (stop, selected, current) if day in cells), None)
    tab_stop = tab_stop or next(cell for cell in cells.values() if not cell.outside)
    tab_stop.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    for day, cell in cells.items():
        for key, delta in ((Qt.Key.Key_Left, -1), (Qt.Key.Key_Right, 1), (Qt.Key.Key_Up, -7), (Qt.Key.Key_Down, 7)):
            target = cells.get(day + timedelta(days=delta))
            if target is not None:
                cell.neighbors[key] = target
    return cells


class BoardCards(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(0, 26 if index.data(HEADING_ROLE) else 51)

    def paint(self, painter, option, index):
        if index.data(HEADING_ROLE):  # a group heading such as the day popup's 학사 일정 (not a card)
            painter.save()
            _draw_text(painter, option.rect.adjusted(4, 4, -4, -2), index.data(), _MUTED, _font(option.font, 12, True))
            painter.restore()
            return
        title, subtitle, accent, status, ink, category, category_color = index.data(_CARD_DATA_ROLE)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        mouseover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        focus = bool(option.state & QStyle.StateFlag.State_HasFocus)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = option.rect.adjusted(1, 1, -1, -4)
        fill = "selection_bg" if selected else "surface_hover" if mouseover else "surface"
        _rounded(painter, rect, fill, _ring() if selected or focus else ("line", "line_strong", 0.2))
        _rounded(painter, QRect(rect.x() + 2, rect.y() + 6, 3, rect.height() - 12), accent, radius=1)
        text = rect.adjusted(11, 4, -7, -5)
        title_color = _MUTED if status == "끝남" else _TEXT
        title_width = text.width()
        if category:  # the 업무 구분 is its own chip on the title line, so a long subtitle can never push it out of view
            chip_font = _font(option.font, 10, True)
            chip_text = QFontMetrics(chip_font).elidedText(category, Qt.TextElideMode.ElideRight,
                                                            max(40, min(96, text.width() // 3)))
            chip_width = QFontMetrics(chip_font).horizontalAdvance(chip_text) + 12
            chip = QRect(text.right() - chip_width + 1, text.y() + 2, chip_width, 15)
            fill, ink_color = _chip_colors(category_color)
            _rounded(painter, chip, fill, ink_color.name(), radius=7)
            _draw_text(painter, chip, chip_text, ink_color.name(), chip_font, Qt.AlignmentFlag.AlignHCenter)
            title_width = max(0, chip.x() - 6 - text.x())
        if index.data(LINK_ROLE):
            title += " " + LINK_MARK
        _draw_text(painter, QRect(text.x(), text.y(), title_width, 19), title, title_color, _font(option.font, 13, True))
        _draw_text(painter, QRect(text.x(), text.y() + 19, text.width(), 15), subtitle,
                   ink or _c(_MUTED), _font(option.font, 11))
        painter.restore()


_DRAGS_RUNNING = [0]


def drag_active() -> bool:
    """True while a card drag runs its own event loop (QDrag.exec): the cards must not be rebuilt under it (CH-01)."""
    return _DRAGS_RUNNING[0] > 0


class BoardRows(QListWidget):
    """One lane's cards. A card can be dragged to another lane (BoardLane takes the drop)."""
    openItem = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.state = ""
        self._press = None
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)  # the lane, not the list, accepts the drop
        self.setDefaultDropAction(Qt.DropAction.MoveAction)

    def mousePressEvent(self, event):
        self._press = event.position().toPoint()
        super().mousePressEvent(event)

    def drag_pixmap(self, item):
        card = self.viewport().grab(self.visualItemRect(item))
        faded = QPixmap(card.size())
        faded.setDevicePixelRatio(card.devicePixelRatio())
        faded.fill(Qt.GlobalColor.transparent)
        painter = QPainter(faded)
        painter.setOpacity(0.85)
        painter.drawPixmap(0, 0, card)
        painter.end()
        return faded

    def startDrag(self, _actions):
        item = next(iter(self.selectedItems()), None) or self.currentItem()
        ident = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if ident is None:
            return
        mime = QMimeData()
        mime.setData(TASK_MIME, json.dumps({"id": ident, "state": self.state}).encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(self.drag_pixmap(item))
        origin = self.visualItemRect(item).topLeft()
        size = self.visualItemRect(item).size()
        hot = (self._press - origin) if self._press is not None else QPoint(12, 12)
        drag.setHotSpot(QPoint(max(0, min(hot.x(), size.width() - 1)), max(0, min(hot.y(), size.height() - 1))))
        _DRAGS_RUNNING[0] += 1
        try:
            drag.exec(Qt.DropAction.MoveAction)
        finally:
            _DRAGS_RUNNING[0] -= 1

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.currentItem():
            self.openItem.emit(self.currentItem())
            return
        super().keyPressEvent(event)


class BoardLane(QFrame):
    """A lane that takes a dragged card: ``allow(from lane, this lane)`` decides (a refused drop shows the forbidden
    cursor) and ``moved(task id, this lane)`` runs after the drop, from the event loop and not from inside the drag."""

    def __init__(self, state):
        super().__init__()
        self.state = state
        self.allow = can_move
        self.moved = None
        self.drop_target = False
        self.recolor = None  # set by make_lane: redo the cards' resolved colors after a theme switch
        self.setAcceptDrops(True)

    def _theme_changed(self):
        if self.recolor is not None:
            self.recolor()

    @staticmethod
    def payload(event):
        mime = event.mimeData()
        if not mime.hasFormat(TASK_MIME):
            return None
        try:
            data = json.loads(bytes(mime.data(TASK_MIME)).decode("utf-8"))
            return data if isinstance(data.get("id"), int) and isinstance(data.get("state"), str) else None
        except (ValueError, AttributeError):
            return None

    def _mark(self, on):
        if self.drop_target != on:
            self.drop_target = on
            self.setProperty("dropTarget", on)
            self.style().unpolish(self)
            self.style().polish(self)

    def _accepts(self, event):
        data = self.payload(event)
        return data is not None and self.moved is not None and bool(self.allow(data["state"], self.state))

    def dragEnterEvent(self, event):
        self.dragMoveEvent(event)

    def dragMoveEvent(self, event):
        if self._accepts(event):
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()
            self._mark(True)
        else:
            event.ignore()
            self._mark(False)

    def dragLeaveEvent(self, event):
        self._mark(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self._mark(False)
        if not self._accepts(event):
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()
        ident = self.payload(event)["id"]
        QTimer.singleShot(0, self, lambda: self.moved(ident, self.state))  # context: a deleted lane drops the call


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
                head, schedule_date(due, current, explicit_time), "" if is_far(due, current) else relative_day(due, current), reason)))
            accent = ink = overdue_colors()[0]
        else:
            deadline = "마감 " + schedule_with_relative(due, current, explicit_time)
            if deadline_tone(due, current) == "soon":
                accent, ink = _c(("warning_line", "warning_ink", 0.25)), soon_colors()[0]
        details.append(deadline)
        from .task_semantics import inferred_label

        origin = inferred_label(task) or (DEADLINE_LABELS.get(task.get("deadline_source"))
                                          if task.get("deadline_source") != "user" else None)
        if origin and origin != DEADLINE_LABELS["document"]:  # the usual sources (own or document date) stay in the detail view
            details.append(origin)
    if task.get("estimated_due") and task["estimated_due"] != task["due"]:
        details.append("추정 " + schedule_with_relative(task["estimated_due"], current))
    from .task_recommendations import schedule_labels

    details.extend(schedule_labels(task, current))
    if importance := task.get("importance"):
        details.append(IMPORTANCE_LABELS[importance])
    if group:
        details.append(group)
    return " · ".join(details) or "기한 미정", accent, ink


LANE_MIN_WIDTH = 150


FIRST_TASK_HINT = "첫 업무를 등록해 보세요 · 위쪽 ‘빠른 입력’ 또는 Ctrl+Space"


def make_lane(state, tasks, current, zone, selected_task, select, activate, *, overdue, wait=None, context=None,
              move=None, first_task=False):
    """``activate(id)`` opens the detail on a click or Enter; ``move(id, state)`` takes a card dropped on this lane."""
    lane = BoardLane(state)
    lane.moved = move
    lane.setObjectName("boardLane")
    lane.setAccessibleName(state)
    theme.styled(lane, "QFrame#boardLane{background:@surface_header@;border:1px solid @line_soft@;border-radius:9px;}"
                       "QFrame#boardLane[dropTarget=\"true\"]{background:@today_bg~today_pill~10@;border:1px solid @today_pill@;}")
    lane.setMinimumWidth(LANE_MIN_WIDTH)  # narrower windows scroll sideways instead of cutting titles to a letter
    layout = QVBoxLayout(lane)
    layout.setContentsMargins(7, 5, 7, 5)
    layout.setSpacing(4)
    header = QWidget()
    header.setObjectName("boardLaneHeader")
    bar = QHBoxLayout(header)
    bar.setContentsMargins(3, 0, 3, 0)
    title = QLabel(state)
    theme.styled(title, "font-weight:700;color:@ink_soft@;")
    if state == "끝남":
        header.setToolTip("최근 7일간 완료한 업무")
    count = QLabel(str(len(tasks)))
    count.setAccessibleName(f"{state} 업무 {len(tasks)}건")
    count.setAlignment(Qt.AlignmentFlag.AlignCenter)
    count.setMinimumWidth(23)
    theme.styled(count, "background:@chip_bg@;color:@chip_ink@;border-radius:8px;padding:1px 5px;font-weight:600;")
    bar.addWidget(title)
    bar.addStretch()
    bar.addWidget(count)
    layout.addWidget(header)

    rows = BoardRows()
    rows.state = state
    rows.setObjectName("boardRows")
    rows.setAccessibleName(f"{state} 업무" + (" · 최근 7일" if state == "끝남" else ""))
    theme.styled(rows, """
        QListWidget#boardRows {background:transparent;border:0;padding:0;outline:0;}
        QScrollBar:vertical {background:@chip_bg@;width:7px;margin:0;border:0;border-radius:3px;}
        QScrollBar::handle:vertical {background:@line_strong~ink_muted~35@;min-height:22px;border-radius:3px;}
        QScrollBar::handle:vertical:hover {background:@ink_muted@;}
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
    empty = EmptyState(rows, FIRST_TASK_HINT if first_task and state == "할 일" else _LANE_EMPTY.get(state, "업무가 없습니다"),
                       "boardLane.empty")
    empty.sync(not tasks)
    items = []

    def recolor():  # a theme switch: the stored accent and ink are resolved colors, so ask again
        for item, task in items:
            subtitle, accent, ink = _task_caption(task, state, current, zone, overdue.get(task["id"]))
            item.setData(_CARD_DATA_ROLE, (task["title"], subtitle, accent, state, ink, task.get("category") or "",
                                           task.get("category_color")))
        rows.viewport().update()

    lane.recolor = recolor
    theme.bus().changed.connect(lane._theme_changed)
    for task in tasks:
        subtitle, accent, ink = _task_caption(task, state, current, zone, overdue.get(task["id"]))
        item = QListWidgetItem(f"{task['title']}\n{subtitle}")
        item.setData(Qt.ItemDataRole.UserRole, task["id"])
        category = task.get("category") or ""
        item.setData(_CARD_DATA_ROLE, (task["title"], subtitle, accent, state, ink, category, task.get("category_color")))
        items.append((item, task))
        item.setData(Qt.ItemDataRole.AccessibleTextRole, task["title"])
        item.setData(LINK_ROLE, bool(task.get("links")))
        item.setData(Qt.ItemDataRole.AccessibleDescriptionRole,
                     f"{state}. {subtitle}. " + ("링크 있음. " if task.get("links") else "") + (f"업무 구분 {category}. " if category else "") + "업무 상세 열기.")
        item.setToolTip(_tooltip([task["title"], state, *([f"업무 구분 {category}"] if category else []),
                                  *subtitle.split(" · "),
                                  *([task["group_title"]] if task.get("group_title") else []),
                                  *memo_tooltip_lines(task),
                                  *([schedule_from_iso(task["due"], current)] if task["due"] else [])]))
        rows.addItem(item)
        if task["id"] == selected_task:
            rows.setCurrentItem(item)
    rows.currentItemChanged.connect(lambda item, _previous: select(item.data(Qt.UserRole)) if item else None)
    rows.itemClicked.connect(lambda item: (select(item.data(Qt.UserRole)), activate(item.data(Qt.UserRole))))
    rows.openItem.connect(lambda item: activate(item.data(Qt.UserRole)))
    rows.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
    if context is not None:
        context(rows)  # the shared task menu (qt_task_menu)
    elif wait is not None and state != "끝남":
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
