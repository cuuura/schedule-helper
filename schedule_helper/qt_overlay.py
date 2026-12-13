"""The always-on desktop panel and its Windows input boundary."""

from __future__ import annotations

import ctypes
import json
import math
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from ctypes import wintypes
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from PySide6.QtCore import QAbstractNativeEventFilter, QEvent, QObject, QPoint, QPointF, QRect, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import (QAction, QActionGroup, QColor, QCursor, QIcon, QKeySequence, QPainter, QPen, QPixmap,
                           QPainterPath, QPolygonF, QShortcut)
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QFrame,
    QHBoxLayout,
    QCheckBox,
    QLabel,
    QLayout,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from .overlay_placement import (ANCHORS, ANCHOR_LABELS, DEFAULT_HOTKEY, DEFAULT_OFFSET, PANEL_BODY_HEIGHT, clamp_size, custom_size_values,
                                PANEL_HEADER_HEIGHT, PANEL_WIDTH, POSITION_KEYS, WIDTH_PX, MonitorRef, OverlaySettings,
                                ScreenInfo, WindowsAppBar, anchor_values, find_monitor, hotkey_native, hotkey_text,
                                panel_size, place_panel, placement_summary, resolve_screen, screen_at, screen_label,
                                screen_number, screen_values, select_tasks)
from . import theme
from .display_text import (soon_colors, current_day, is_overdue_label, schedule_date, schedule_from_iso,
                           split_overdue, unit_wrap)
from .waiting import recheck_text
from .qt_common import set_shown

_PANEL_WIDTH = PANEL_WIDTH
_PANEL_HEIGHT = PANEL_BODY_HEIGHT
_HEADER_HEIGHT = PANEL_HEADER_HEIGHT
_QT_MAX_WIDGET_SIZE = 16777215
_DRAG_THRESHOLD = 6  # logical px a header press must move before it is a drag instead of a click
_EDGE_UNFOLD_MARGIN = 24  # logical px around the expanded panel inside which a hidden panel stays hidden (and a pin holds)
_EDGE_UNFOLD_DELAY = 0.35  # seconds the pointer must stay outside that area before the hidden panel expands again
_EDGE_HANDLE_HOVER_DELAY = 0.25  # seconds the pointer must rest on the arrow handle before the hidden panel expands (pinned)
_EDGE_HANDLE_SIZE = (20, 72)  # logical px: width (across the edge), height of the arrow handle
_ADJUST_HINT = "방향키로 이동 · Enter 확정 · Esc 취소"
_ADJUST_STEP, _ADJUST_FINE_STEP, _ADJUST_EDGE_MARGIN = 10, 1, DEFAULT_OFFSET[0]
_SNAP_DISTANCE = 12  # logical px from a work-area edge inside which a dragged panel sticks to it
_WAKE_DELAY = 0.4  # seconds the pointer must rest on one card before it wakes (input is accepted over that card only)
_HIDDEN_KEY = "panel.hiddenTasks"  # {task id: first day the task is shown again (ISO date)}
_DRAG_HINT = "헤더를 끌어 패널을 옮길 수 있습니다. 키보드는 ≡ 메뉴의 패널 위치를 사용하세요."
# Status labels the "마감 … · 오늘/내일" date line already says.
_DATE_LINE_STATUSES = {"할 일", "마감 초과", "알림 도달", "24시간 이내", "기다리는 중", "오늘 마감", "내일 마감"}
_GROUPS = ("마감 초과", "알림 도달", "24시간 이내", "미리 챙길 일", "기다리는 중", "마감일 없음")
_TOOL_FLAGS = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint

_STYLE = """
QWidget#overlayHeader { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 @rail@, stop:1 @rail_end@); color: @rail_ink@; border: 1px solid @rail@;
    border-top-left-radius: 9px; border-top-right-radius: 9px; }
QWidget#overlayHeader[editing="true"] { background: @accent@; border-color: @accent@; }
QWidget#overlayBody { background: @bg@; border: 1px solid @line~line_strong~15@;
    border-bottom-left-radius: 9px; border-bottom-right-radius: 9px; }
QWidget#overlayBody[editing="true"] { border: 2px solid @accent@; }
QWidget#overlayHeader[urgent="true"], QWidget#overlayBody[urgent="true"] { border: 2px solid @warning_line@; }
QLabel#countChip { background: @rail~rail_ink~14@; color: @rail_ink@; border-radius: 9px; padding: 4px 8px; font-size: 11px; font-weight: 700; }
QLabel#countChip[urgent="true"] { background: @warning_border@; color: @warning_ink@; }
QPushButton { min-height: 0; }
QPushButton#headerAction { background: transparent; color: @rail_ink@; border: 1px solid transparent; border-radius: 6px;
    padding: 3px 5px; text-align: left; font-size: 14px; font-weight: 700; }
QPushButton#dashboard { background: @rail~rail_ink~14@; color: @rail_ink@; border: 1px solid @rail~rail_ink~26@; border-radius: 6px; font-size: 15px; padding: 0; }
QPushButton#panel\\.collapse { background: @rail~rail_ink~14@; color: @rail_ink@; border: 1px solid @rail~rail_ink~26@; border-radius: 6px; font-size: 18px; font-weight: 700; padding: 0 0 2px 0; }
QPushButton#panel\\.collapse:hover { background: @rail~rail_ink~22@; }
QPushButton#panel\\.collapse:pressed { background: @rail~rail_ink~10@; }
QPushButton#panel\\.collapse:disabled { color: @rail_sub~rail~40@; }
QPushButton#dashboard:hover, QPushButton#headerAction:hover { background: @rail~rail_ink~22@; }
QPushButton#dashboard:pressed, QPushButton#headerAction:pressed { background: @rail~rail_ink~10@; }
QPushButton#dashboard:focus, QPushButton#headerAction:focus { border: 1px solid @rail_sub@; }
QWidget#taskList, QScrollArea#taskScroll { background: transparent; border: none; }
QScrollArea#taskScroll QScrollBar:vertical { width: 7px; background: @surface_header@; border: none; border-radius: 3px; }
QScrollArea#taskScroll QScrollBar::handle:vertical { background: @line_strong@; min-height: 24px; border-radius: 3px; }
QScrollArea#taskScroll QScrollBar::add-line:vertical, QScrollArea#taskScroll QScrollBar::sub-line:vertical { height: 0; }
QScrollArea#taskScroll QScrollBar::add-page:vertical, QScrollArea#taskScroll QScrollBar::sub-page:vertical { background: transparent; }
QLabel#groupTitle { color: @ink_soft~ink_muted~35@; font-size: 11px; font-weight: 700; padding: 1px 0; }
QLabel#groupTitle[tone="late"] { color: @danger_ink@; }
QLabel#groupTitle[tone="soon"] { color: @warning_ink@; }
QLabel#groupCount { color: @ink_muted~ink_soft~30@; background: @chip_bg@; border-radius: 7px; padding: 1px 6px; font-size: 11px; }
QFrame#taskCard { background: @surface@; border: 1px solid @line~line_soft~50@; border-left: 3px solid @info_line~surface~30@; border-radius: 6px; }
QFrame#taskCard[tone="late"] { background: @danger_bg~surface~60@; border-color: @danger_bg~danger_line~12@; border-left: 3px solid @danger_line@; }
QFrame#taskCard[tone="soon"] { background: @warning_bg~surface~50@; border-color: @warning_border~surface~30@; border-left: 3px solid @warning_line~warning_ink~25@; }
QFrame#taskCard[tone="waiting"] { border-left-color: @ink_muted~surface~35@; }
QFrame#taskCard[awake="true"] { background: @selection_bg@; border: 2px solid @accent@; border-left: 4px solid @accent@; }
QWidget#overlayWake { background: transparent; }
QLabel#taskTitle { color: @ink_strong@; font-size: 13px; font-weight: 700; }
QLabel#taskMeta { color: @link@; font-size: 11px; font-weight: 650; }
QLabel#taskMeta[tone="late"] { color: @danger_ink@; }
QLabel#taskMeta[tone="soon"] { color: @warning_ink@; }
QLabel#workflowStatus, QLabel#recommendedStart, QLabel#recommendedFinish, QLabel#empty { color: @ink_muted@; font-size: 11px; }
QLabel#priorityMark { color: @chip_ink@; background: @chip_bg~surface~40@; border-radius: 7px; padding: 1px 5px; font-size: 10px; font-weight: 700; }
QLabel#priorityMark[tone="late"] { color: @danger_ink@; background: @danger_bg@; }
QWidget#overlayFooter { background: @surface_header@; border: 1px solid @line~line_soft~40@; border-radius: 6px; }
QLabel#waitingChip { color: @chip_ink@; font-size: 11px; font-weight: 700; }
QPushButton#footerAction, QPushButton#completeAction { color: @ink_soft@; background: @surface@; border: 1px solid @line@;
    border-radius: 6px; padding: 4px 8px; font-size: 11px; font-weight: 600; }
QPushButton#footerAction:hover, QPushButton#completeAction:hover { background: @surface_hover@; border-color: @line_strong@; }
QPushButton#footerAction:pressed, QPushButton#completeAction:pressed { background: @surface_pressed@; }
QPushButton#footerAction:focus, QPushButton#completeAction:focus { background: @surface@; border: 1px solid @focus@; }
QPushButton#footerAction:disabled, QPushButton#completeAction:disabled { background: @disabled_bg@; border-color: @line_soft@; color: @ink_disabled@; }
QPushButton#academicLine, QPushButton#academicLine:disabled { text-align: left; color: @link@; background: @surface_header@; border: 1px solid @line@;
    border-radius: 6px; padding: 3px 8px; font-size: 11px; font-weight: 600; }
QPushButton#academicLine:hover:enabled { background: @surface_header~surface_pressed~50@; }
QPushButton#academicLine:pressed:enabled { background: @surface_pressed~line~30@; }
QPushButton#academicLine:focus { background: @surface_header@; border: 1px solid @focus@; }
QFrame#doneRow { background: @success_bg~surface~40@; border: 1px solid @success_bg~success_line~25@; border-left: 3px solid @success_line~success_bg~15@; border-radius: 6px; }
QLabel#doneText { color: @success_ink@; font-size: 12px; font-weight: 650; }
QWidget#overlayAlert { background: @surface@; border: 1px solid @line~line_strong~15@; border-radius: 9px; }
QWidget#overlayAlert[tone="persistent"] { border: 2px solid @danger_line@; }
QLabel#alertBand { color: @info_ink@; background: @info_bg@; border-radius: 5px; font-size: 11px; font-weight: 700; padding: 5px 8px; }
QLabel#alertBand[tone="persistent"] { background: @danger_ink@; color: @danger_bg@; }
QLabel#alertTitle { color: @ink_strong@; font-size: 16px; font-weight: 700; }
QLabel#alertDeadline { color: @warning_ink@; background: @warning_bg@; border-radius: 4px; font-size: 11px; font-weight: 700; padding: 4px 7px; }
QLabel#alertDetail { color: @ink_muted~ink_soft~30@; font-size: 12px; }
QWidget#overlayAlert QPushButton#completeAction { background: @primary@; color: @primary_ink@; border: 1px solid @primary@; font-weight: 700; }
QWidget#overlayAlert QPushButton#completeAction:hover { background: @primary_hover@; border-color: @primary_hover@; }
QWidget#overlayAlert QPushButton#completeAction:pressed { background: @primary_pressed@; border-color: @primary_pressed@; }
QWidget#overlayAlert QPushButton#completeAction:focus { background: @primary@; border: 1px solid @primary_pressed@; }
QWidget#overlayAlert QPushButton#completeAction:disabled { background: @disabled_bg~line~40@; color: @ink_disabled@; border-color: @line_soft@; }
"""


def _text(value: str, name: str = "", *, wrap: bool = False) -> QLabel:
    label = QLabel(value)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setObjectName(name)
    label.setWordWrap(wrap)
    return label


def _button(text: str, name: str, action: Callable[[], Any]) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    button.setAccessibleName(text)
    button.clicked.connect(action)
    return button


class _ElidedButton(QPushButton):
    """A one-line button whose text is cut with an ellipsis to the width it has (the full text stays in the tooltip)."""

    def __init__(self, name: str, action: Callable[[], Any]) -> None:
        super().__init__("")
        self.setObjectName(name)
        self.full_text = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.clicked.connect(action)

    def set_full_text(self, text: str) -> None:
        self.full_text = text
        self._elide()

    def _elide(self) -> None:
        self.setText(self.fontMetrics().elidedText(self.full_text, Qt.TextElideMode.ElideRight, max(20, self.width() - 18)))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._elide()


class _CompleteCheck(QCheckBox):
    """The 완료 box at the right edge of a task card: a 22 px target that draws an 18 px box (Space toggles it)."""

    def __init__(self, title: str) -> None:
        super().__init__()
        self.setObjectName("completeCheck")
        self.setAccessibleName(f"{title} 완료")
        self.setToolTip("완료로 표시")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedSize(22, 22)
        theme.bus().changed.connect(self.update)

    def hitButton(self, pos: QPoint) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        checked, hot = self.isChecked(), self.underMouse() or self.hasFocus()
        accent = QColor(grip_rest())
        painter.setPen(QPen(accent if hot or checked else QColor(theme.mix("line_strong", "ink_muted", 0.5)), 2))
        painter.setBrush(accent if checked else theme.color("selection_bg") if hot else theme.color("surface"))
        painter.drawRoundedRect(QRectF(2, 2, 18, 18), 5, 5)
        if checked:
            painter.setPen(QPen(theme.color("primary_ink"), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPolyline(QPolygonF([QPointF(6.5, 11.5), QPointF(9.5, 14.5), QPointF(15.5, 7.5)]))


class _WakeWindow(QWidget):
    """The awake panel card: a small window over exactly one card. The panel body stays click-through; only this
    window takes the mouse, and it never takes the keyboard (no activation, no focus). Hiding it is the whole of
    "back to click-through"."""

    left = Signal()
    clicked = Signal()
    double_clicked = Signal()
    menu_requested = Signal(QPoint)

    def __init__(self, card: QFrame, task_id: Any) -> None:
        super().__init__(None, _TOOL_FLAGS | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.task_id = task_id
        self.setObjectName("overlayWake")
        self.setAccessibleName("업무 카드 · 조작 가능")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        theme.styled(self, _STYLE)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(card)
        self._click = QTimer(self)  # a single click waits out the double-click interval
        self._click.setSingleShot(True)
        self._click.timeout.connect(self.clicked.emit)
        self._second = False  # the release that ends a double click is not a click

    def mousePressEvent(self, event) -> None:
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._second:
            self._second = False
            return
        self._click.start(QApplication.doubleClickInterval())

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._click.stop()
            self._second = True
            self.double_clicked.emit()

    def contextMenuEvent(self, event) -> None:
        self._click.stop()
        self.menu_requested.emit(event.globalPos())
        event.accept()

    def leaveEvent(self, event) -> None:
        self.left.emit()


def _sparkle_star(x: float, y: float, size: float) -> QPainterPath:
    path = QPainterPath(QPointF(x, y - size))
    for dx, dy in ((0.28, -0.28), (1, 0), (0.28, 0.28), (0, 1), (-0.28, 0.28), (-1, 0), (-0.28, -0.28), (0, -1)):
        path.lineTo(QPointF(x + dx * size, y + dy * size))
    path.closeSubpath()
    return path


class _PanelHeader(QWidget):
    """The panel header. In the Chorong theme (sparkle on) it paints two small twinkling stars on its gradient; one
    cheap timer runs only while the header is visible and sparkles are on."""

    STARS = ((0.46, 0.30, 4.5, 0, 0.0), (0.60, 0.70, 3.2, 2, 1.3))  # x, y (fractions), radius, SPARKLE index, phase

    def __init__(self, flags) -> None:
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._clock = time.monotonic
        self._twinkle = QTimer(self)
        self._twinkle.setInterval(140)
        self._twinkle.timeout.connect(self.update)
        theme.bus().changed.connect(self._sync_sparkle)

    def _sync_sparkle(self) -> None:
        run = self.isVisible() and theme.sparkle_enabled()
        if run != self._twinkle.isActive():
            self._twinkle.start() if run else self._twinkle.stop()
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_sparkle()

    def hideEvent(self, event) -> None:
        self._twinkle.stop()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not theme.sparkle_enabled():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        now = self._clock()
        for fx, fy, radius, index, phase in self.STARS:
            wave = (1 - math.cos(now * 2.6 + phase)) / 2
            colour = QColor(theme.SPARKLE[index])
            colour.setAlphaF(0.35 + 0.65 * wave)
            painter.setBrush(colour)
            painter.drawPath(_sparkle_star(self.width() * fx, self.height() * fy, radius * (0.7 + 0.3 * wave)))


def _visual_state(widget: QWidget, name: str, value: bool) -> None:
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def _period_text(period: str, day: date) -> str:
    start, _, end = period.partition(" ~ ")
    return f"{schedule_date(start, day)} ~ {schedule_date(end, day)}" if end else period


def qt_screen_infos(app: QApplication | None = None) -> list[ScreenInfo]:
    """The monitors Qt reports, as the placement math sees them."""
    app = app or QApplication.instance()
    primary = app.primaryScreen()
    result = []
    for screen in app.screens():
        geometry, area = screen.geometry(), screen.availableGeometry()
        result.append(ScreenInfo(screen.name(), (geometry.x(), geometry.y(), geometry.width(), geometry.height()),
                                 (area.x(), area.y(), area.width(), area.height()), screen.devicePixelRatio(),
                                 screen == primary, screen))
    return result


# A scale or resolution change reaches Qt in steps (QScreen first, each window's own native DPI later), so the panel is
# placed once now and again after short settle delays; a placement that still drifts is corrected a few times.
_SETTLE_MS = (0, 150, 600)
_FIX_BUDGET = 4


class _AdjustKeys(QWidget):
    """Takes the keyboard while 직접 조정 runs; the controller decides what each key does."""

    def __init__(self, parent: QWidget, handler: Callable[[Any], bool]) -> None:
        super().__init__(parent)
        self._handler = handler
        self.setObjectName("overlayAdjustKeys")
        self.setAccessibleName("패널 위치 직접 조정")
        self.setAccessibleDescription("방향키 10px, Shift+방향키 1px, Ctrl+방향키 가장자리, Shift+Alt+방향키 크기, PgUp·PgDn 다른 화면, Enter 확정, Esc 취소")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setGeometry(0, 0, 1, 1)

    def focusNextPrevChild(self, _next: bool) -> bool:
        return True  # Tab stays here

    def keyPressEvent(self, event) -> None:
        if self._handler(event):
            event.accept()
        else:
            super().keyPressEvent(event)


# DI-12: grip stripes on a pill of the surface colour. The constants are the Standard-light values (reference for tests).
_LOOK = theme.TABLES["standard"]["light"]
GRIP_BACKING, GRIP_REST, GRIP_HOVER = _LOOK["surface"], _LOOK["accent"], theme._mix(_LOOK["accent"], _LOOK["shadow"], 0.55)


def grip_backing() -> str:
    return theme.hex_("surface")


def grip_rest() -> str:
    return theme.hex_("accent" if theme.current_mode() == "light" else "focus")


def grip_hover() -> str:
    return theme.mix("accent", "shadow", 0.55) if theme.current_mode() == "light" else theme.mix("focus", "primary_ink", 0.45)


def contrast_ratio(foreground: str, background: str) -> float:
    """WCAG relative-luminance contrast of two #rrggbb colours."""
    def luminance(value: str) -> float:
        channels = [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    high, low = sorted((luminance(foreground), luminance(background)), reverse=True)
    return (high + 0.05) / (low + 0.05)


class _EdgeHandle(QWidget):
    """가장자리로 비키기: the small arrow left at the work-area edge while the panel is hidden. It takes the mouse
    (hover colour, click) but never the activation or the keyboard focus; the controller marks its HWND passive."""

    clicked = Signal()

    def __init__(self) -> None:
        super().__init__(None, _TOOL_FLAGS | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setObjectName("panel.edgeHandle")
        self.setWindowTitle("업무 비서 · 패널 펼치기")
        self.setAccessibleName("패널 펼치기")
        self.setToolTip("패널 펼치기")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)  # the outer half of the corners is not painted
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(*_EDGE_HANDLE_SIZE)
        self.glyph, self._on_right, self._hot = "‹", True, False
        self.badge = 0  # 임박·초과 tasks waiting in the hidden panel (0: no badge, plain arrow)
        theme.bus().changed.connect(self.update)

    def set_badge(self, count: int) -> None:
        """The handle turns amber and shows the count ("9+" over 9) while imminent or overdue tasks wait."""
        self.badge = max(0, int(count))
        text = "패널 펼치기" + (f" · 임박 {self.badge}건" if self.badge else "")
        self.setAccessibleName(text)
        self.setToolTip(text)
        self.update()

    def badge_text(self) -> str:
        return "" if self.badge <= 0 else str(self.badge) if self.badge <= 9 else "9+"

    def set_side(self, right: bool) -> None:
        """The panel's side: the arrow points inward ("‹" on the right edge, "›" on the left)."""
        self.glyph, self._on_right = ("‹" if right else "›"), right
        self.update()

    def enterEvent(self, event) -> None:
        self._hot = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hot = False
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width, height, radius = self.width(), self.height(), 8.0
        # A rounded rectangle that reaches past the outer edge: only the inner corners come out rounded.
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(-radius if not self._on_right else 0, 0, width + radius, height), radius, radius)
        amber = self.badge > 0
        soon_ink, soon_fill = soon_colors()
        colour = QColor(soon_ink if amber else grip_hover() if self._hot else grip_rest())
        painter.setClipRect(self.rect())
        painter.setPen(QPen(colour.darker(130) if amber and self._hot else colour, 1.5))
        fill = QColor(soon_fill).darker(108 if self._hot else 100) if amber else QColor(grip_backing())
        painter.setBrush(fill)
        painter.drawPath(shape)
        font = painter.font()
        font.setBold(True)
        painter.setPen(colour)
        if amber:
            font.setPixelSize(12)
            painter.setFont(font)
            painter.drawText(QRectF(0, 6, width, 18), Qt.AlignmentFlag.AlignCenter, self.badge_text())
            font.setPixelSize(24)
            painter.setFont(font)
            painter.drawText(QRectF(0, 24, width, height - 28), Qt.AlignmentFlag.AlignCenter, self.glyph)
            return
        font.setPixelSize(24)
        painter.setFont(font)
        painter.drawText(QRectF(0, 0, width, height - 2), Qt.AlignmentFlag.AlignCenter, self.glyph)


class _ResizeHandle(QWidget):
    """An edge or corner strip that resizes the panel while 조작 모드 is on (PANEL-RESIZE.md RS-01, RS-02).

    ``dx`` and ``dy`` say which way the panel grows when the pointer moves right or down: -1 for a left or top edge.
    The press is grabbed by Qt, so the move events keep coming while the pointer is outside the strip.
    """

    THICKNESS, CORNER = 7, 14

    def __init__(self, parent: QWidget, controller: Any, name: str) -> None:
        super().__init__(parent)
        self._controller = controller
        self._press: QPoint | None = None
        self._hover = False
        self.dx = self.dy = 0
        theme.bus().changed.connect(self.update)
        self.setObjectName("overlayResizeHandle")
        self.setAccessibleName(name)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, False)
        self.hide()

    def aim(self, dx: int, dy: int, rect: QRect) -> None:
        self.dx, self.dy = dx, dy
        self.setCursor(Qt.CursorShape.SizeHorCursor if not dy else Qt.CursorShape.SizeVerCursor if not dx else
                       Qt.CursorShape.SizeFDiagCursor if dx * dy > 0 else Qt.CursorShape.SizeBDiagCursor)
        self.setGeometry(rect)
        self.raise_()

    def enterEvent(self, event) -> None:
        self._set_hover(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._set_hover(False)
        super().leaveEvent(event)

    def hideEvent(self, event) -> None:
        self._hover = False
        super().hideEvent(event)

    def _set_hover(self, hover: bool) -> None:
        if self._hover != hover:
            self._hover = hover
            self.update()

    def grip_color(self) -> str:
        return grip_hover() if self._hover else grip_rest()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        corner = bool(self.dx and self.dy)
        # A faint strip shows the hit area; the grip sits on a surface-coloured pill so it reads on the dark header and the pale body.
        painter.fillRect(self.rect(), theme.color("focus", 80 if self._hover else 38))
        w, h = self.width(), self.height()
        if corner:
            size = min(w, h, 12)
            x0 = w - size if self.dx > 0 else 0
            y0 = h - size if self.dy > 0 else 0
            pill = QRect(x0, y0, size, size)
        elif self.dy:  # top or bottom edge: a wide, short pill
            pill = QRect((w - 24) // 2, (h - 5) // 2, 24, 5)
        else:
            pill = QRect((w - 5) // 2, (h - 24) // 2, 5, 24)
        painter.setPen(QColor(grip_rest()))
        painter.setBrush(QColor(grip_backing()))
        painter.drawRect(pill.adjusted(0, 0, -1, -1))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self.grip_color()))
        if corner:
            # Triangle of 2x2 dots pointing at the outer corner: rows of 3, 2 and 1.
            for row in range(3):
                for col in range(3 - row):
                    x = pill.right() - 3 - col * 3 if self.dx > 0 else pill.left() + 1 + col * 3
                    y = pill.bottom() - 3 - row * 3 if self.dy > 0 else pill.top() + 1 + row * 3
                    painter.drawRect(x, y, 2, 2)
        elif self.dy:
            for i in (-1, 0, 1):
                painter.drawRect(pill.center().x() + i * 5 - 1, pill.top() + 1, 2, 3)
        else:
            for i in (-1, 0, 1):
                painter.drawRect(pill.left() + 1, pill.center().y() + i * 5 - 1, 3, 2)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._controller._resize_begin(self.dx, self.dy):
            self._press = event.globalPosition().toPoint()
            event.accept()
        else:
            event.ignore()

    def mouseMoveEvent(self, event) -> None:
        if self._press is not None:
            self._controller._resize_to(event.globalPosition().toPoint() - self._press)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if self._press is not None and event.button() == Qt.MouseButton.LeftButton:
            delta, self._press = event.globalPosition().toPoint() - self._press, None
            self._controller._resize_to(delta)
            self._controller._resize_end(commit=True)
            event.accept()


class _WindowsInput:
    """Only the HWND styles, activation and global shortcuts use Win32."""

    _EX_STYLE = -20
    _TRANSPARENT = 0x00000020
    _TOOL = 0x00000080
    _APP_WINDOW = 0x00040000
    _LAYERED = 0x00080000
    _NO_ACTIVATE = 0x08000000
    _FRAME_WITHOUT_ACTIVATION = 0x0037

    def __init__(self) -> None:
        win = self.win = ctypes.WinDLL("user32", use_last_error=True)
        hwnd = wintypes.HWND
        signatures = (
            ("GetWindowLongW", (hwnd, ctypes.c_int), wintypes.LONG),
            ("SetWindowLongW", (hwnd, ctypes.c_int, wintypes.LONG), wintypes.LONG),
            ("SetWindowPos", (hwnd, hwnd, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT), wintypes.BOOL),
            ("ShowWindow", (hwnd, ctypes.c_int), wintypes.BOOL),
            ("GetForegroundWindow", (), hwnd),
            ("GetAncestor", (hwnd, wintypes.UINT), hwnd),
            ("SetForegroundWindow", (hwnd,), wintypes.BOOL),
            ("IsWindowVisible", (hwnd,), wintypes.BOOL),
            ("GetWindowThreadProcessId", (hwnd, ctypes.POINTER(wintypes.DWORD)), wintypes.DWORD),
            ("RegisterHotKey", (hwnd, ctypes.c_int, wintypes.UINT, wintypes.UINT), wintypes.BOOL),
            ("UnregisterHotKey", (hwnd, ctypes.c_int), wintypes.BOOL),
            ("GetAsyncKeyState", (ctypes.c_int,), ctypes.c_short),
            ("GetCapture", (), hwnd),
            ("SetCapture", (hwnd,), hwnd),
            ("ReleaseCapture", (), wintypes.BOOL),
            ("BeginDeferWindowPos", (ctypes.c_int,), ctypes.c_void_p),
            ("DeferWindowPos", (ctypes.c_void_p, hwnd, hwnd, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                wintypes.UINT), ctypes.c_void_p),
            ("EndDeferWindowPos", (ctypes.c_void_p,), wintypes.BOOL),
        )
        for name, argtypes, restype in signatures:
            member = getattr(win, name)
            member.argtypes = argtypes
            member.restype = restype

    def style(self, hwnd: int, *, passive: bool, transparent: bool = False) -> None:
        old = self.win.GetWindowLongW(hwnd, self._EX_STYLE)
        value = (old | self._TOOL) & ~(self._APP_WINDOW | self._TRANSPARENT | self._NO_ACTIVATE)
        if passive:
            value |= self._NO_ACTIVATE
        if transparent:
            value |= self._LAYERED | self._TRANSPARENT
        if value != old:
            self.win.SetWindowLongW(hwnd, self._EX_STYLE, value)
            self.win.SetWindowPos(hwnd, None, 0, 0, 0, 0, self._FRAME_WITHOUT_ACTIVATION)

    def foreground(self) -> int:
        return int(self.win.GetForegroundWindow() or 0)

    def foreground_widget(self) -> QWidget | None:
        foreground = self.foreground()
        if not foreground:
            return None
        widget = QWidget.find(foreground)
        if widget is not None:
            return widget.window()
        owner = int(self.win.GetAncestor(foreground, 3) or 0)  # GA_ROOTOWNER
        return QWidget.find(owner) if owner else None

    def identity(self, hwnd: int) -> tuple[int, int]:
        process = wintypes.DWORD()
        thread = self.win.GetWindowThreadProcessId(hwnd, ctypes.byref(process))
        return int(thread), int(process.value)

    def restore(self, hwnd: int, identity: tuple[int, int] | None = None) -> None:
        if hwnd and self.win.IsWindowVisible(hwnd) and (identity is None or identity == self.identity(hwnd)):
            self.win.SetForegroundWindow(hwnd)

    def move_together(self, parts: Sequence[tuple[int, int, int, int, int]]) -> bool:
        """Move and size several top-level windows (hwnd, x, y, width, height in native pixels) in one batch.

        SWP_NOACTIVATE | SWP_NOZORDER: the windows neither take the foreground nor change their stacking.
        """
        batch = self.win.BeginDeferWindowPos(len(parts))
        if not batch:
            return False
        for hwnd, x, y, width, height in parts:
            batch = self.win.DeferWindowPos(batch, hwnd, None, x, y, width, height, 0x0014)
            if not batch:  # the failed call already released the batch
                return False
        return bool(self.win.EndDeferWindowPos(batch))

    def key_down(self, virtual_key: int) -> bool:
        return bool(self.win.GetAsyncKeyState(virtual_key) & 0x8000)


class _WindowsEvents(QAbstractNativeEventFilter):
    def __init__(self, controller: OverlayController) -> None:
        super().__init__()
        self.controller = controller

    def nativeEventFilter(self, event_type: bytes, message: Any) -> tuple[bool, int]:
        if event_type not in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            return False, 0
        event = wintypes.MSG.from_address(int(message))
        if event.hWnd != self.controller._hotkey_window and event.message == 0x0312:
            return False, 0
        if event.message == 0x0312:
            callback = self.controller._hotkeys.get(int(event.wParam))
            if callback is not None:
                QTimer.singleShot(0, callback)
                return True, 0
        if event.message == 0x0218 and event.hWnd == self.controller._hotkey_window and event.wParam == 0x0012:
            callback = self.controller._after_resume
            if callback is not None:
                QTimer.singleShot(0, callback)
        hwnd = int(event.hWnd or 0)
        appbar = self.controller._appbar
        if appbar is not None and hwnd == self.controller._hotkey_window:
            if appbar.callback and event.message == appbar.callback and event.wParam == 1:
                self.controller._queue_placement()
            if appbar.taskbar_created and event.message == appbar.taskbar_created:
                appbar.forget()
                self.controller._queue_placement()
        if hwnd and self.controller._passive_window(hwnd):
            if event.message == 0x0021:
                return True, 3  # MA_NOACTIVATE; do not consume the button click.
            if event.message == 0x0006 and event.wParam & 0xFFFF:
                prior = int(event.lParam) or self.controller._showing_from
                QTimer.singleShot(0, lambda: self.controller._restore_if_taken(prior))
        return False, 0


class OverlayController(QObject):
    """Own two top-level windows. complete_task receives the original task ID."""

    inbox_changed = Signal(int, bool)  # new alerts, a recovery summary is waiting
    quick_hotkey_changed = Signal()

    def __init__(self, open_dashboard: Callable[[], Any], open_quick: Callable[[], Any],
                 complete_task: Callable[[Any], Any], *, settings: Any = None,
                 open_review: Callable[[], Any] | None = None, open_pending: Callable[[], Any] | None = None,
                 open_task: Callable[[int], Any] | None = None, wait_task: Callable[[int], Any] | None = None,
                 screens: Callable[[], Sequence[ScreenInfo]] | None = None,
                 undo_task: Callable[[Any], Any] | None = None,
                 open_task_day: Callable[[int], Any] | None = None, open_overview: Callable[[], Any] | None = None,
                 snooze_task: Callable[[int, str], Any] | None = None,
                 open_academic: Callable[[], Any] | None = None) -> None:
        app = QApplication.instance()
        if app is None:
            raise RuntimeError("Create a QApplication before the overlay.")
        super().__init__(app)
        self._app = app
        from .qt_gc import install as install_safe_gc
        install_safe_gc(app)  # CH-03
        self._open_dashboard = open_dashboard
        self._open_quick = open_quick
        self._complete_task = complete_task
        self._open_task = open_task
        self._wait_task = wait_task
        self._undo_task = undo_task
        self._open_task_day = open_task_day  # double click on an awake card: 일자별 업무 of the task's day
        self._open_overview = open_overview  # 미완료 chip: 통합 현황
        self._open_academic = open_academic  # the 학사 일정 line: the 학사 일정 tab filtered to today
        self._snooze_task = snooze_task  # panel menu 알림 미루기: (task id, "hour" | "morning")
        self._wake: _WakeWindow | None = None  # the awake card (None: the whole panel is click-through)
        self._wake_hwnd = 0
        self._wake_candidate: tuple[Any, float] | None = None  # (task id, when the pointer came onto its card)
        self._cards_by_id: dict[Any, QFrame] = {}
        self._card_args: dict[Any, tuple] = {}
        self._menu_open = False  # a panel card menu is running its own event loop
        self._redraw_waiting = False
        self._hidden_memory: dict[str, str] = {}
        self._hidden_count = 0
        self._last_tasks: list[Mapping[str, Any]] = []
        self._chip_down = False
        self._done_rows: list[dict[str, Any]] = []  # 완료함 rows with 되돌리기, shown for a few seconds
        self._windows = _WindowsInput() if sys.platform == "win32" else None
        self._appbar = WindowsAppBar(self._windows.win) if self._windows else None
        self._settings_store = settings
        self._preferences = OverlaySettings.read(settings)
        self._actual_placement = 0
        self._queued_placement = False
        self._placing = False
        self._replace_pending = False  # a DPI / resolution change still has to be applied to the panel
        self._settle_serial = 0
        self._fix_budget = _FIX_BUDGET
        self._expected_rects: tuple[tuple[int, int, int, int], tuple[int, int, int, int]] | None = None
        self._watched_screens: list[Any] = []
        self._watched_windows: list[Any] = []
        self._screens_source = screens or self._qt_screens
        self.cursor_pos: Callable[[], QPoint] = QCursor.pos
        self._target: ScreenInfo | None = None
        self._screen_key: tuple = ()
        self._reserved_for: tuple | None = None
        self._committer: Callable[..., bool] | None = None
        self.settle_seconds = 2.0  # a changed monitor layout must stay unchanged this long before it is remembered
        self.clock: Callable[[], float] = time.monotonic
        self._shape: tuple = ()
        self._shape_since = 0.0
        self._hide_fallback = None
        self._quick_fallback = None
        self._quick_global = True  # False once the quick-input key could not be registered system-wide
        self._hide_failed = ""  # the key that was wanted when the hide key could not be registered (replaced by a default)
        self._events = _WindowsEvents(self) if self._windows else None
        self._installed = False
        self._hotkey_window = 0
        self._body_hwnd = 0
        self._alert_hwnd = 0
        self._hotkeys: dict[int, Callable[[], Any]] = {}
        self._fallbacks: list[QShortcut] = []
        self._editing = False
        self._visible = False
        self._workspace: QWidget | None = None
        self._workspace_poll_pending = False
        self._hovered = False
        self._edge_hidden = False  # 가장자리로 비키기: header and body are both hidden (only the arrow handle stays)
        self._edge_pinned = False  # expanded on purpose: stays open under the pointer until it leaves _edge_rect + margin
        self._edge_rect = QRect()  # the expanded panel, remembered while hidden
        self._edge_left_at: float | None = None  # when the pointer left _edge_rect + margin (auto-expand delay)
        self._edge_rest_at: float | None = None  # when the pointer came onto the arrow handle (rest-to-expand delay)
        self._edge_entered = False  # 숨겨 두기: the pointer has been on the opened panel (only then does leaving close it)
        self._edge_mouse_down = False  # 숨겨 두기: left button state of the last tick (rising edge = a press)
        self._imminent_count = 0  # 임박·초과 tasks in the panel data (the arrow handle's badge)
        self._edge_handle: _EdgeHandle | None = None
        self._edge_handle_rect = QRect()  # where the handle is, in logical px
        self._handle_hwnd = 0
        self._live_size: tuple[int, int] | None = None  # (width, body height) while a resize is in progress
        self._resize: dict[str, Any] | None = None  # pointer resize in progress
        self._showing_from = 0
        self._previous = (0, None)
        self.today_source: Callable[[], date] = lambda: current_day()
        self._drawn_day: date | None = None
        self._snapshot: tuple[tuple[Any, str, str, str, int, str, str, str, str, str], ...] = ()
        self._memos: dict[Any, str] = {}  # task id -> memo, shown only as the card tooltip
        self._linked: set[Any] = set()  # ids of tasks that have links (a 🔗 after the card title)
        self._urgent_count = 0
        self._complete_buttons: list[QCheckBox] = []
        self._alert: QWidget | None = None
        self._alert_subject: tuple[Any, str] | None = None
        self._tray: QSystemTrayIcon | None = None  # own icon, only when no application tray was attached
        self._shared_tray: Any = None  # the application's tray icon: reminder messages go out through it
        self._tray_click: Callable[[], Any] | None = None  # what a click on the message that is showing does
        self._tray_token = 0
        self.tray_message_at = -1e9  # monotonic time of the last reminder balloon sent through the shared tray
        self._shown = 0  # task cards drawn (the rest are hidden by the filter or the maximum)
        self._tray_unconfirmed: Callable[[], Any] | None = None
        self._after_resume: Callable[[], Any] | None = None
        self._screen = None  # the QScreen of _target (None for injected test screens)
        self._missed_items: tuple[tuple[Any, str, datetime, int], ...] = ()  # (task id, title, last alert time, alerts)
        self._recovery: tuple[int, int, int, int] = (0, 0, 0, 0)
        self._recovery_overdue = 0
        self._inactive_interval: tuple[datetime, datetime] | None = None
        self._inbox_unread = 0
        self._inbox_panel = None
        self._acknowledge: Callable[[], Any] | None = None
        self._press: tuple[QPoint, bool] | None = None  # header press: global point, on the 업무 비서 button
        self._drag: dict[str, Any] | None = None
        self._ghost: QWidget | None = None  # the AppBar drop outline
        self._adjust: dict[str, Any] | None = None  # keyboard 직접 조정 in progress
        self._adjust_seen_active = False
        self._capture_lost_at: float | None = None
        # Signals that end a drag without a mouse release: returns "esc" or "capture" (see _native_drag_signal).
        self.drag_signal: Callable[[], str | None] = self._native_drag_signal
        self._native_drag = bool(self._windows) and app.platformName() == "windows"
        self._escape_armed = False  # Esc must be seen released once before a press cancels (it may be held at the start)
        self._drag_timer = QTimer(self)
        self._drag_timer.setInterval(15)
        self._drag_timer.timeout.connect(self._poll_drag)

        self.header = self._window("업무 비서 · 오버레이 헤더", "overlayHeader")
        self.header.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus, True)
        head = QHBoxLayout(self.header)
        head.setContentsMargins(8, 5, 8, 5)
        head.setSpacing(5)
        self._heading = _button("업무 비서", "headerAction", self._toggle_edit)
        self._heading.setAccessibleDescription("패널 조작 모드 전환. " + _DRAG_HINT)
        self._heading.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._heading.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        head.addWidget(self._heading, 1)
        self._count = _text("미완료 0", "countChip")
        self._count.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)  # presses reach the header
        self._count.setToolTip("미완료 업무 · 누르면 통합 현황을 엽니다")
        head.addWidget(self._count)
        self._collapse = _button("›", "panel.collapse", self._collapse_panel)
        self._collapse.setAccessibleName("패널 숨기기")
        self._collapse.setToolTip("패널 숨기기")
        self._collapse.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._collapse.setFixedSize(29, 27)
        self._collapse.hide()  # only in 가장자리로 비키기 with 평소 상태 · 숨겨 두기
        head.addWidget(self._collapse)
        self.header.setAccessibleDescription(_DRAG_HINT)
        self.header.installEventFilter(self)
        self._heading.installEventFilter(self)
        dashboard = _button("≡", "dashboard", self._open_menu)
        dashboard.setAccessibleName("패널 메뉴")
        dashboard.setAccessibleDescription("대시보드 열기와 패널 위치")
        dashboard.setToolTip("패널 메뉴 · 대시보드 열기, 패널 위치")
        dashboard.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        dashboard.setFixedSize(29, 27)
        head.addWidget(dashboard)

        self.body = self._window("업무 비서 · 오버레이 본문", "overlayBody")
        layout = QVBoxLayout(self.body)
        layout.setContentsMargins(11, 10, 11, 10)
        layout.setSpacing(9)
        scroll = QScrollArea()
        scroll.setAccessibleName("오버레이 업무")
        scroll.setObjectName("taskScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._cards = QWidget()
        self._cards.setObjectName("taskList")
        self._card_layout = QVBoxLayout(self._cards)
        self._card_layout.setContentsMargins(0, 0, 2, 1)
        self._card_layout.setSpacing(5)
        self._card_layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        scroll.setWidget(self._cards)
        self._scroll = scroll
        self._academic_line = _ElidedButton("academicLine", self._visit_academic)
        self._academic_line.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._academic_line.setEnabled(False)  # the passive panel is click-through, like the footer buttons: 조작 모드 only
        self._academic_line.hide()
        layout.addWidget(self._academic_line)
        layout.addWidget(scroll, 1)
        footer = QWidget()
        footer.setObjectName("overlayFooter")
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(7, 6, 7, 6)
        footer_layout.setSpacing(5)
        actions = QHBoxLayout()
        actions.setSpacing(5)
        self._waiting = _text("대기 0", "waitingChip")
        actions.addWidget(self._waiting)
        self._result_card = None
        actions.addStretch()
        self._quick_button = _button("빠른 입력…", "footerAction", self._visit_quick)
        actions.addWidget(self._quick_button)
        self._inbox_button = _button("알림", "footerAction", lambda: self.open_inbox(anchor=self._inbox_button))
        self._inbox_button.setObjectName("panel.inbox")
        self._inbox_button.setAccessibleName("알림함 열기")
        actions.addWidget(self._inbox_button)
        footer_layout.addLayout(actions)
        self._hidden_button = _button("숨긴 업무 0건 · 다시 보기", "footerAction", self.show_hidden)
        self._hidden_button.setAccessibleName("숨긴 업무 다시 보기")
        self._hidden_button.hide()
        footer_layout.addWidget(self._hidden_button)
        queues = QHBoxLayout()
        queues.setSpacing(5)
        self._queue_buttons = {}
        for name, action in (("확인함", open_review), ("미처리 자료함", open_pending)):
            if action is not None:
                control = _button(f"{name} 0", "footerAction", lambda _checked=False, callback=action: self._visit(callback))
                control.setAccessibleName(name)
                queues.addWidget(control, 1)
                self._queue_buttons[name] = control
        if self._queue_buttons:
            footer_layout.addLayout(queues)
        layout.addWidget(footer)
        self._adjust_keys = _AdjustKeys(self.body, self._adjust_key)
        self.body.installEventFilter(self)
        self._handles = {
            key: _ResizeHandle(parent, self, f"패널 {label} 크기 조절")
            for key, parent, label in (("hw", self.header, "너비"), ("hh", self.header, "높이"), ("hc", self.header, "너비·높이"),
                                       ("bw", self.body, "너비"), ("bh", self.body, "높이"), ("bc", self.body, "너비·높이"))}

        escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self.body)
        escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        escape.activated.connect(lambda: self._leave_edit(True))
        self._timer = QTimer(self)
        self._timer.setInterval(90)
        self._timer.timeout.connect(self._poll_pointer)
        self._app.aboutToQuit.connect(self.close)
        self._app.screenRemoved.connect(lambda *_: self._queue_placement())
        self._app.screenAdded.connect(lambda *_: self._queue_placement())
        self._app.primaryScreenChanged.connect(lambda *_: self._queue_placement())
        self._app.screenAdded.connect(self._watch_screen)
        for screen in self._app.screens():
            self._watch_screen(screen)
        self._draw_tasks()

    @staticmethod
    def _window(accessible_name: str, object_name: str) -> QWidget:
        window = _PanelHeader(_TOOL_FLAGS) if object_name == "overlayHeader" else QWidget(None, _TOOL_FLAGS)
        window.setObjectName(object_name)
        window.setWindowTitle(accessible_name)
        window.setAccessibleName(accessible_name)
        window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        theme.styled(window, _STYLE)
        return window

    def show(self) -> None:
        if self._visible:
            return
        if not self._installed:
            self._install_shortcuts()
        self._target = None  # a fresh show may pick the screen under the pointer again
        self._track_layout(tuple(self._screens_source()))
        self._place(point=self.cursor_pos())
        self._reset_edge_state()
        self._visible = True
        self._timer.start()
        self._poll_pointer()
        self._watch_windows()

    def _show_panel(self, body_visible: bool) -> None:
        self._showing_from = self._windows.foreground() if self._windows else 0
        try:
            self._set_input(False)
            self.header.show()
            if body_visible:
                self.body.show()
            if self._windows:
                self._set_input(False)
                if body_visible:
                    self._windows.win.ShowWindow(self._body_hwnd, 4)
                self._windows.win.ShowWindow(self._hotkey_window, 4)
                self._restore_if_taken(self._showing_from)
        finally:
            self._showing_from = 0

    def set_workspace(self, workspace: QWidget) -> None:
        if self._workspace is None:
            self._app.installEventFilter(self)
        self._workspace = workspace
        self._poll_pointer()

    def _workspace_windows(self, widget: QWidget | None) -> tuple[QWidget, ...]:
        if self._workspace is None:
            return ()
        windows = []
        while widget is not None:
            if widget.isWindow():
                windows.append(widget)
            if widget is self._workspace:
                return tuple(windows)
            widget = widget.parentWidget()
        return ()

    def eventFilter(self, watched, event):
        if (not self._placing and self._visible and (watched is self.header or watched is self.body)
                and event.type() in (QEvent.Type.DevicePixelRatioChange, QEvent.Type.ScreenChangeInternal)):
            self.request_replace()
        if event.type() == QEvent.Type.Resize and self._editing and (watched is self.header or watched is self.body):
            self._layout_handles()
        if (watched is self.header or watched is self._heading) and self._header_mouse(watched, event):
            return True
        if self._adjust is not None and watched is self.body:
            if event.type() == QEvent.Type.WindowActivate:
                self._adjust_seen_active = True
            elif event.type() == QEvent.Type.WindowDeactivate and self._adjust_seen_active:
                QTimer.singleShot(0, lambda: self._leave_edit(False))  # focus went elsewhere: cancel, nothing saved
        if (self._visible and not self._workspace_poll_pending and isinstance(watched, QWidget)
                and watched.isWindow() and event.type() in (
                    QEvent.Type.WindowActivate, QEvent.Type.WindowDeactivate, QEvent.Type.Move, QEvent.Type.Resize,
                    QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.WindowStateChange,
                ) and self._workspace_windows(watched)):
            self._workspace_poll_pending = True
            QTimer.singleShot(0, self._poll_workspace)
        return False

    def _poll_workspace(self) -> None:
        self._workspace_poll_pending = False
        self._poll_pointer()

    def _overlaps_workspace(self, body_visible: bool) -> bool:
        if self._workspace is None or self._actual_placement == 2:
            return False
        active = self._windows.foreground_widget() if self._windows else self._app.activeWindow()
        # Hidden: the header's frame is stale, so the place the expanded panel would take decides (yield stays the same).
        frames = ((self._edge_rect,) if self._edge_hidden and not self._edge_rect.isNull()
                  else (self.header.frameGeometry(), self.body.frameGeometry()) if body_visible
                  else (self.header.frameGeometry(),))
        return any(window.isVisible() and not window.isMinimized()
                   and any(frame.intersects(window.frameGeometry()) for frame in frames)
                   for window in self._workspace_windows(active))

    def hide(self) -> None:
        self._sleep_card()
        self._end_drag(commit=False)
        self._leave_edit(True)
        if self._appbar:
            self._appbar.remove()
        self._timer.stop()
        self._settle_serial += 1
        self._replace_pending = False
        self.header.hide()
        self.body.hide()
        self._set_edge_hidden(False)
        self._hide_edge_handle()
        self._visible = False

    def close(self) -> None:
        self.hide()
        if self._workspace is not None:
            self._app.removeEventFilter(self)
            self._workspace = None
        for hotkey in self._hotkeys:
            if self._windows:
                self._windows.win.UnregisterHotKey(self._hotkey_window, hotkey)
        self._hotkeys.clear()
        self._hotkey_window = 0
        self._body_hwnd = 0
        self._alert_hwnd = 0
        if self._result_card is not None:
            self._result_card.close()
        for shortcut in self._fallbacks:
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        self._fallbacks.clear()
        self._hide_fallback = None
        self._quick_fallback = None
        if self._installed and self._events is not None:
            self._app.removeNativeEventFilter(self._events)
        self._installed = False
        self.header.close()
        self.body.close()
        if self._edge_handle is not None:
            self._edge_handle.close()
            self._edge_handle.deleteLater()
            self._edge_handle, self._handle_hwnd = None, 0
        if self._ghost is not None:
            self._ghost.close()
            self._ghost = None
        self._release_tray()
        self._tray_click = None
        self._shared_tray = None
        self._close_reminder_card()

    def _install_shortcuts(self) -> None:
        if self._events is not None:
            self._hotkey_window = int(self.header.winId())
            self._body_hwnd = int(self.body.winId())
            self._app.installNativeEventFilter(self._events)
        self._restore_quick(self._preferences.quick_hotkey)
        self._hide_failed = ""
        if not self._register_hide(self._preferences.hotkey):
            self._hide_failed = hotkey_text(self._preferences.hotkey)
            if not self._register_hide(DEFAULT_HOTKEY):
                self._make_hide_fallback(self._preferences.hotkey)
            self._heading.setAccessibleDescription("지정한 전역 숨김 단축키를 등록하지 못했습니다.")
        self._installed = True

    @property
    def quick_hotkey_text(self) -> str:
        return hotkey_text(self._preferences.quick_hotkey)

    @property
    def quick_hotkey_failed(self) -> bool:
        return not self._quick_global

    @property
    def hide_hotkey_failed(self) -> str:
        """The wanted hide key when Windows refused it ("" when it is registered); the default key stands in."""
        return self._hide_failed

    @property
    def hide_hotkey_active(self) -> str:
        return hotkey_text(DEFAULT_HOTKEY if self._hide_failed and 0x246 in self._hotkeys else self._preferences.hotkey)

    def _make_quick_fallback(self, encoded: int) -> None:
        sequence = hotkey_text(encoded)
        if sequence:
            shortcut = QShortcut(QKeySequence(sequence), self.header)
            shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
            shortcut.activated.connect(self._visit_quick)
            self._fallbacks.append(shortcut)
            self._quick_fallback = shortcut

    def _remove_quick_shortcut(self) -> None:
        if 0x245 in self._hotkeys:
            self._windows.win.UnregisterHotKey(self._hotkey_window, 0x245)
            self._hotkeys.pop(0x245)
        if self._quick_fallback is not None:
            self._quick_fallback.setEnabled(False)
            self._fallbacks.remove(self._quick_fallback)
            self._quick_fallback.deleteLater()
            self._quick_fallback = None

    def _register_quick(self, encoded: int) -> bool:
        """System-wide when Windows allows it; the key keeps working inside the app when it does not."""
        ok = True
        if self._windows:
            modifiers, key = hotkey_native(encoded)
            ok = bool(self._windows.win.RegisterHotKey(self._hotkey_window, 0x245, modifiers, key))
            if ok:
                self._hotkeys[0x245] = self._visit_quick
        if not ok or not self._windows:
            self._make_quick_fallback(encoded)
        self._quick_global = ok
        return ok

    def _restore_quick(self, encoded: int) -> None:
        self._remove_quick_shortcut()
        self._register_quick(encoded)
        self.quick_hotkey_changed.emit()

    def _make_hide_fallback(self, encoded: int) -> None:
        sequence = hotkey_text(encoded)
        if sequence:
            shortcut = QShortcut(QKeySequence(sequence), self.header)
            shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
            shortcut.activated.connect(self._toggle_visible)
            self._fallbacks.append(shortcut)
            self._hide_fallback = shortcut

    def _remove_hide_shortcut(self) -> None:
        if 0x246 in self._hotkeys:
            self._windows.win.UnregisterHotKey(self._hotkey_window, 0x246)
            self._hotkeys.pop(0x246)
        if self._hide_fallback is not None:
            self._hide_fallback.setEnabled(False)
            self._fallbacks.remove(self._hide_fallback)
            self._hide_fallback.deleteLater()
            self._hide_fallback = None

    def _register_hide(self, encoded: int) -> bool:
        if self._windows:
            modifiers, key = hotkey_native(encoded)
            if not self._windows.win.RegisterHotKey(self._hotkey_window, 0x246, modifiers, key):
                return False
            self._hotkeys[0x246] = self._toggle_visible
        else:
            self._make_hide_fallback(encoded)
        return True

    def configure(self, requested: OverlaySettings) -> None:
        before = self._preferences
        if requested.hotkey == requested.quick_hotkey:
            raise ValueError("두 단축키는 서로 다른 키여야 합니다.")
        hotkey_changed = before.hotkey != requested.hotkey and self._installed
        quick_changed = before.quick_hotkey != requested.quick_hotkey and self._installed

        def restore_keys() -> None:
            if hotkey_changed:
                self._remove_hide_shortcut()
                if not self._register_hide(before.hotkey):
                    self._make_hide_fallback(before.hotkey)
            if quick_changed:
                self._restore_quick(before.quick_hotkey)

        if quick_changed:
            self._remove_quick_shortcut()
            if not self._register_quick(requested.quick_hotkey):
                self._restore_quick(before.quick_hotkey)
                raise ValueError("다른 프로그램이 사용 중인 단축키입니다.")
        if hotkey_changed:
            self._remove_hide_shortcut()
            if not self._register_hide(requested.hotkey):
                if not self._register_hide(before.hotkey):
                    self._make_hide_fallback(before.hotkey)
                if quick_changed:
                    self._restore_quick(before.quick_hotkey)
                raise ValueError("다른 프로그램이 사용 중인 단축키입니다.")
        self._preferences = requested
        if self._visible and (before.placement != requested.placement or before.edge_rest != requested.edge_rest):
            self._reset_edge_state()  # not part of position_key: no re-placement, the state follows in _poll_pointer
        if hotkey_changed:
            self._hide_failed = ""
        if quick_changed:
            self.quick_hotkey_changed.emit()
        if self._visible and before.position_key != requested.position_key:
            previous_target = self._target
            if not self._place():
                self._preferences = before
                self._target = previous_target  # nothing remembered: the old screen, not the one that was refused
                restore_keys()
                self._place()
                raise ValueError("Windows 작업 영역을 확보하지 못했습니다.")
            self._poll_pointer()
        if before.hover_transparency != requested.hover_transparency and self._hovered:
            self._set_body_opacity(True)
        if before.content != requested.content or before.preparation_limit != requested.preparation_limit:
            self._draw_tasks()

    def _toggle_visible(self) -> None:
        if self._visible and self._rest_hidden() and self._actual_placement == 1:
            # 숨겨 두기: the panel hotkey opens and closes the panel (the handle stays), it does not hide the whole thing.
            if self._editing or self._adjust is not None:
                self._leave_edit(True, refresh=False)
                self._set_edge_hidden(True)
            else:
                self._set_edge_hidden(not self._edge_hidden, pinned=True)
            self._poll_pointer()
            return
        self.hide() if self._visible else self.show()

    def set_resume_callback(self, callback: Callable[[], Any]) -> None:
        self._after_resume = callback

    def _queue_placement(self) -> None:
        if self._queued_placement or self._placing or not self._visible:
            return
        self._queued_placement = True
        def apply():
            self._queued_placement = False
            if self._visible:
                self.refresh_screens()
                if self._preferences.placement == 2:  # TaskbarCreated / AppBar notifications: reserve again
                    self._place()
        QTimer.singleShot(0, apply)

    # -- live scale / resolution changes -----------------------------------------------------------------------------
    def _watch_screen(self, screen: Any) -> None:
        """Every screen (also one added later) reports DPI, size and work-area changes to a settled re-placement."""
        if screen is None or any(screen is known for known in self._watched_screens):
            return
        self._watched_screens.append(screen)
        for signal in (screen.logicalDotsPerInchChanged, screen.physicalDotsPerInchChanged, screen.geometryChanged):
            signal.connect(lambda *_: self.request_replace())
        # An AppBar changes the work area itself; reacting to that would re-reserve in a loop.
        screen.availableGeometryChanged.connect(lambda *_: self._actual_placement != 2 and self.request_replace())
        screen.destroyed.connect(lambda *_, known=screen: self._forget_screen(known))

    def _forget_screen(self, screen: Any) -> None:
        self._watched_screens = [known for known in self._watched_screens if known is not screen]

    def _watch_windows(self) -> None:
        for part in (self.header, self.body):
            handle = part.windowHandle()
            if handle is not None and not any(handle is known for known in self._watched_windows):
                self._watched_windows.append(handle)
                handle.screenChanged.connect(lambda *_: self.request_replace())

    def request_replace(self) -> None:
        """Place the panel again for the new scale: now, and after Qt has updated each window's device pixel ratio."""
        if not self._visible:
            return  # show() places from scratch
        self._replace_pending = True
        self._fix_budget = _FIX_BUDGET
        self._settle_serial += 1
        serial = self._settle_serial
        for delay in _SETTLE_MS:
            QTimer.singleShot(delay, self, lambda serial=serial: self._settled_replace(serial))

    def _replace_busy(self) -> bool:
        # A drag, a direct adjustment or a menu owns the panel: the placement waits, the poll tick runs it afterwards.
        return (self._drag is not None or self._adjust is not None or self._resize is not None or self._menu_open
                or QApplication.activePopupWidget() is not None)

    def _settled_replace(self, serial: int) -> None:
        if serial == self._settle_serial:
            self._run_pending_replace()

    def _run_pending_replace(self) -> None:
        if not self._visible:
            self._replace_pending = False
            return
        if self._replace_busy():
            self._replace_pending = True
            return
        self._replace_pending = False
        self._place()
        self._poll_pointer()

    def _placement_drifted(self) -> bool:
        """The windows are not where the last placement put them (a stale device pixel ratio scaled them)."""
        expected = self._expected_rects
        if (expected is None or self._actual_placement == 2 or self._edge_hidden or self._live_size is not None
                or not self.header.isVisible() or not self.body.isVisible()):
            return False
        for part, rect in zip((self.header, self.body), expected):
            geometry = part.geometry()
            if any(abs(a - b) > 1 for a, b in zip((geometry.x(), geometry.y(), geometry.width(), geometry.height()), rect)):
                return True
        return False

    def _place(self, *, point: QPoint | None = None) -> bool:
        if self._placing or self._drag is not None or self._adjust is not None:
            return True
        self._placing = True
        try:
            infos = tuple(self._screens_source())
            if not infos:
                return True  # no monitor right now (e.g. while the session is locked): keep the last place
            self._resolve_target(infos, point)
            return self._apply_placement()
        finally:
            self._placing = False
            if self._actual_placement != 1:  # no arrow handle outside 가장자리로 비키기 (also an AppBar fallback)
                self._set_edge_hidden(False)
                self._hide_edge_handle()
            self._layout_handles()

    # -- screens ---------------------------------------------------------------------------------------------
    def _qt_screens(self) -> list[ScreenInfo]:
        return qt_screen_infos(self._app)

    def _layout_changed(self, infos: Sequence[ScreenInfo]) -> bool:
        if self._actual_placement != 2:
            return tuple(infos) != self._screen_key
        # An AppBar changes the monitor's work area itself; reacting to that would re-reserve in a loop.
        def shape(items):
            return tuple((info.name, info.geometry, info.ratio, info.primary) for info in items)
        return shape(infos) != shape(self._screen_key)

    def _resolve_target(self, infos: Sequence[ScreenInfo], point: QPoint | None = None) -> None:
        settings = self._preferences
        self._target = resolve_screen(infos, settings.screen_rule, settings.monitor, current=self._target,
                                      point=(point.x(), point.y()) if point is not None else None)
        self._screen = self._target.handle
        self._screen_key = tuple(infos)

    def _track_layout(self, infos: Sequence[ScreenInfo]) -> None:
        shape = tuple((info.name, info.geometry, info.primary) for info in infos)
        if shape != self._shape:
            self._shape, self._shape_since = shape, self.clock()

    def _adopt_substitute(self, infos: Sequence[ScreenInfo]) -> None:
        """Return-to-original is off: once the layout has been stable, the substitute screen becomes the remembered one.

        Never while the screen list is empty or inside the settle window, so a transient disconnect (sleep, remote
        session, dock) cannot overwrite the user's monitor. Placement itself has already moved to stay visible.
        """
        settings, target = self._preferences, self._target
        if (not infos or target is None or settings.screen_rule != "last" or settings.monitor is None
                or settings.return_original or find_monitor(infos, settings.monitor) is not None
                or self.clock() - self._shape_since < self.settle_seconds):
            return
        self._commit_placement({"overlay_monitor": MonitorRef.of(target).encode()}, logged=False)

    def refresh_screens(self) -> None:
        """Re-place the panel after monitors were added or removed or a work area changed."""
        if self._visible:
            self._poll_pointer()

    def screens(self) -> tuple[ScreenInfo, ...]:
        return tuple(self._screens_source())

    def target_screen(self) -> ScreenInfo | None:
        """The screen the panel is on, as the current screen list knows it."""
        target = self._target
        if target is None:
            return None
        return next((info for info in self.screens() if info.name == target.name and info.geometry == target.geometry), None)

    def placement_summary(self) -> str:
        return placement_summary(self.screens(), self.target_screen(), self._preferences.anchor)

    # -- placement menus and their changes -------------------------------------------------------------------
    def set_placement_committer(self, committer: Callable[..., bool] | None) -> None:
        """``committer(label, values, logged=True)`` applies setting values like the settings page does."""
        self._committer = committer

    def _commit_placement(self, values: dict[str, str | None], *, logged: bool = True, label: str = "패널 위치") -> bool:
        if self._committer is not None:
            return self._committer(label, values, logged=logged)
        store = self._settings_store  # standalone panel: same order as the settings page (live first, then store)
        before = self._preferences

        class _View:
            def get_setting(_, key, default=None):
                if key in values:
                    return default if values[key] is None else values[key]
                return store.get_setting(key, default) if store is not None else default
        try:
            self.configure(OverlaySettings.read(_View()))
            if store is not None:
                for key, value in values.items():
                    store.set_setting(key, value)
        except Exception:
            self.configure(before)
            return False
        return True

    def _current_monitor_value(self) -> dict[str, str | None]:
        # Only the "last used" rule follows the screen the panel is on; other rules keep their own choice.
        if self._preferences.screen_rule == "last" and self._target is not None:
            return {"overlay_monitor": MonitorRef.of(self._target).encode()}
        return {}

    def choose_screen(self, screen: ScreenInfo) -> bool:
        return self._commit_placement(screen_values(self._preferences, screen))

    def choose_corner(self, anchor: str) -> bool:
        return self._commit_placement({**anchor_values(anchor), "overlay_offset": None,
                                       **self._current_monitor_value()})

    def choose_edge_rest(self, hidden: bool) -> bool:
        """가장자리로 비키기 · 평소 상태 from the ≡ and tray menus (same commit path, so undo and the log work)."""
        if hidden == (self._preferences.edge_rest == "hidden"):
            return True
        return self._commit_placement({"overlay_edge_rest": "hidden" if hidden else "open"}, label="평소 상태")

    @staticmethod
    def _default_position_values() -> dict[str, str | None]:
        values = dict.fromkeys(POSITION_KEYS)
        values.pop("overlay_return_original")  # a preference, not a position
        return values

    def reset_position(self) -> bool:
        """Default corner and gaps; the panel stays on the screen it is on."""
        return self._commit_placement(self._default_position_values())

    def reset_position_to_primary(self) -> bool:
        """Tray reset: primary screen, default corner and gaps, and the panel is shown."""
        infos = self.screens()
        values = self._default_position_values()
        if infos:
            primary = next((info for info in infos if info.primary), infos[0])
            values["overlay_monitor"] = MonitorRef.of(primary).encode()
        self._target = None
        ok = self._commit_placement(values)
        if not self._visible:
            self.show()
        else:
            self.refresh_screens()
        return ok

    def fill_position_menu(self, menu: QMenu, prefix: str = "overlay.menu") -> None:
        """(Re)build the entries of the 패널 위치 submenu: screens, corners, default position."""
        menu.clear()
        infos = self.screens()
        current = self._target
        screens = menu.addMenu("다른 화면으로")
        screens.setObjectName(f"{prefix}.screens")
        group = QActionGroup(screens)
        for info in infos:
            action = screens.addAction(screen_label(infos, info))
            action.setObjectName(f"{prefix}.screen.{screen_number(infos, info)}")
            action.setCheckable(True)
            action.setActionGroup(group)
            action.setChecked(current is not None and info.name == current.name and info.geometry == current.geometry)
            action.triggered.connect(lambda _checked=False, chosen=info: self.choose_screen(chosen))
        menu.addSeparator()
        corners = QActionGroup(menu)
        for anchor in ANCHORS:
            action = menu.addAction(ANCHOR_LABELS[anchor])
            action.setObjectName(f"{prefix}.corner.{anchor}")
            action.setCheckable(True)
            action.setActionGroup(corners)
            action.setChecked(anchor == self._preferences.anchor)
            action.triggered.connect(lambda _checked=False, chosen=anchor: self.choose_corner(chosen))
        menu.addSeparator()
        adjust = menu.addAction("직접 조정…")
        adjust.setObjectName(f"{prefix}.adjust")
        adjust.setEnabled(self._preferences.placement == 0)  # floating mode only, like dragging
        adjust.setToolTip("방향키로 패널을 옮깁니다. Enter 확정, Esc 취소")
        adjust.triggered.connect(lambda _checked=False: QTimer.singleShot(0, self.begin_adjust))
        rest = menu.addAction("평소에 숨겨 두기")
        rest.setObjectName(f"{prefix}.edgeRest")
        rest.setCheckable(True)
        rest.setChecked(self._preferences.edge_rest == "hidden")
        rest.setEnabled(self._preferences.placement == 1)  # 가장자리로 비키기 only
        rest.setToolTip("평소에는 화면 밖에 숨겨 두고, 가장자리의 화살표를 눌러야 펼칩니다")
        rest.triggered.connect(lambda checked=False: self.choose_edge_rest(bool(checked)))
        default = menu.addAction("기본 위치로 되돌리기")
        default.setObjectName(f"{prefix}.position.reset" if prefix == "overlay.menu" else f"{prefix}.default")
        default.triggered.connect(lambda _checked=False: self.reset_position())

    def build_menu(self) -> QMenu:
        menu = QMenu(self.header)
        menu.setObjectName("overlay.menu")
        menu.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        dashboard = menu.addAction("대시보드 열기")
        dashboard.setObjectName("overlay.menu.dashboard")
        dashboard.triggered.connect(lambda _checked=False: self._visit_dashboard())
        if self._hidden_count:
            shown = menu.addAction(f"숨긴 업무 {self._hidden_count}건 · 다시 보기")
            shown.setObjectName("overlay.menu.showHidden")
            shown.triggered.connect(lambda _checked=False: self.show_hidden())
        position = menu.addMenu("패널 위치")
        position.setObjectName("overlay.menu.position")
        self.fill_position_menu(position)
        return menu

    def _open_menu(self) -> None:
        menu = self.build_menu()
        menu.aboutToHide.connect(menu.deleteLater)
        button = self.header.findChild(QPushButton, "dashboard")
        menu.popup(button.mapToGlobal(QPoint(button.width() - menu.sizeHint().width(), button.height())))

    def add_tray_position_menu(self, menu: QMenu) -> tuple[QMenu, QAction]:
        """Add 패널 위치 and 패널 위치 초기화 to the tray menu; the submenu follows monitor changes."""
        submenu = menu.addMenu("패널 위치")
        submenu.setObjectName("tray.position")
        submenu.aboutToShow.connect(lambda: self.fill_position_menu(submenu, "tray.position"))
        self.fill_position_menu(submenu, "tray.position")
        reset = menu.addAction("패널 위치 초기화")
        reset.setObjectName("tray.position.reset")
        reset.triggered.connect(lambda _checked=False: self.reset_position_to_primary())
        return submenu, reset

    def _apply_placement(self) -> bool:
        requested = self._preferences.placement
        if self._appbar and requested != 2:
            self._appbar.remove()
        if requested == 2 and self._appbar:
            reserved_for = (self._target.name, self._target.geometry, self._preferences.side)
            if self._appbar.registered and self._reserved_for != reserved_for:
                self._appbar.remove()  # another monitor or edge: give the old strip back first
            if not self._appbar.registered:
                self._place_floating(0)
            else:
                self._appbar.home(self._hotkey_window)  # a dragged preview may stand on another monitor
            self._reserved_for = reserved_for
            scale = self._target.ratio
            reserved = self._appbar.reserve(self._hotkey_window, self._preferences.side,
                                            round(self._strip_width(self._target) * scale))
            if reserved:
                x, y, width, height = reserved
                head = min(round(_HEADER_HEIGHT * scale), max(1, height - 1))
                for part in (self.header, self.body):
                    part.setMinimumWidth(0)
                    part.setMaximumWidth(_QT_MAX_WIDGET_SIZE)
                if self._appbar.place(self._hotkey_window, x, y, width, head) and self._appbar.place(
                        self._body_hwnd, x, y + head, width, max(1, height - head)):
                    self._actual_placement = 2
                    self._expected_rects = None
                    self._heading.setAccessibleDescription("Windows 작업 영역을 확보한 패널")
                    return True
            self._appbar.remove()
        if requested == 2:
            self._heading.setAccessibleDescription("작업 영역 확보를 사용할 수 없어 오버레이로 표시했습니다.")
        self._actual_placement = requested if requested != 2 else 0
        self._place_floating(self._actual_placement)
        return requested != 2

    def _panel_size(self, area: tuple[int, int, int, int], screen: ScreenInfo | None = None) -> tuple[int, int, int]:
        """(width, header height, body height) in logical pixels for a screen's work area, the size steps and the
        size dragged on that monitor (``screen`` defaults to the panel's own)."""
        screen = screen or self._target
        sizes = panel_size(area, self._preferences, screen.name if screen is not None else None)
        if self._live_size is not None:  # a resize in progress (pointer or keyboard)
            width, body = clamp_size(area, *self._live_size)
            return width, sizes[1], body
        return sizes

    def _strip_width(self, screen: ScreenInfo, live: int | None = None) -> int:
        """Logical width of the reserved strip (자리 확보). The work area shrinks by it, so the whole monitor limits it."""
        custom = self._preferences.custom_size(screen.name)
        if live is None and custom is None:
            return WIDTH_PX[self._preferences.width_step]
        width = live if live is not None else custom[0]
        return clamp_size((0, 0, screen.geometry[2], screen.geometry[3]), width, 0)[0]

    def _place_floating(self, mode: int) -> None:
        area = self._target.available
        width, header_height, body_height = self._panel_size(area)
        settings = self._preferences
        if mode == 1:  # 가장자리로 비키기: flush with the chosen side; top or bottom anchor and the vertical gap are stored
            anchor, offset = settings.anchor, (0, settings.offset[1])
        else:
            anchor, offset = settings.anchor, settings.offset
        # The clamp inside place_panel keeps header and body in the work area; stored offsets are never changed.
        x, y = place_panel(area, (width, header_height + body_height), anchor, offset)
        self._edge_rect = QRect(x, y, width, header_height + body_height) if mode == 1 else QRect()
        # Both floating windows share one width. Platform fonts and style changes
        # may otherwise make the header layout resize its top-level window.
        for part in (self.header, self.body):
            part.setFixedWidth(width)
        self.header.setGeometry(x, y, width, header_height)
        self.body.setGeometry(x, y + header_height, width, body_height)
        self._expected_rects = ((x, y, width, header_height), (x, y + header_height, width, body_height))

    def _passive_window(self, hwnd: int) -> bool:
        # winId() can create a window and synchronously dispatch another native
        # event. Only compare cached handles inside the application-wide filter.
        return bool(hwnd) and (hwnd == self._hotkey_window or hwnd == self._alert_hwnd or hwnd == self._wake_hwnd
                               or hwnd == self._handle_hwnd or (not self._editing and hwnd == self._body_hwnd))

    def _restore_if_taken(self, prior: int) -> None:
        if self._windows is not None and not self._passive_window(prior) and self._passive_window(self._windows.foreground()):
            self._windows.restore(prior)

    def _set_body_opacity(self, hovered: bool) -> None:
        normal = 0.99 if self._windows else 1.0
        dim = hovered and self._actual_placement != 2  # 자리 확보: nothing lies under the panel, so it is never dimmed
        self.body.setWindowOpacity(min(normal, 1 - self._preferences.hover_transparency / 100) if dim else normal)

    def _set_input(self, editing: bool) -> None:
        if editing:
            self._sleep_card()  # in 조작 모드 every card is live already
        for widget in (self.header, self.body):
            _visual_state(widget, "editing", editing)
        self.body.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, not editing)
        self._set_body_opacity(False)
        self._hovered = False
        if self._windows:
            self._windows.style(int(self.header.winId()), passive=True)
            self._windows.style(int(self.body.winId()), passive=not editing, transparent=not editing)
        else:
            geometry, visible = self.body.geometry(), self.body.isVisible()
            self.body.setWindowFlag(Qt.WindowType.WindowTransparentForInput, not editing)
            self.body.setGeometry(geometry)
            if visible:
                self.body.show()
        self._quick_button.setEnabled(editing)
        self._inbox_button.setEnabled(editing)
        self._hidden_button.setEnabled(editing)
        self._academic_line.setEnabled(editing)
        self._layout_handles()

    def _poll_pointer(self) -> None:
        if not self._visible or self._drag is not None:
            return
        infos = tuple(self._screens_source())
        self._track_layout(infos)
        if infos and self._layout_changed(infos):
            if self._appbar and self._screen is not None and self._screen not in self._app.screens():
                self._appbar.remove()
            self._place()
        if self._replace_pending and not self._replace_busy():
            self._run_pending_replace()
        elif self._fix_budget <= 0 and not self._placement_drifted():
            self._fix_budget = _FIX_BUDGET
        elif self._fix_budget > 0 and self._placement_drifted() and self._adjust is None and self._resize is None:
            self._fix_budget -= 1  # bounded: an OS minimum size that cannot be met must not re-place for ever
            self._place()
        self._adopt_substitute(infos)
        cursor = QCursor.pos()
        self._update_edge_hide(cursor)
        if self._overlaps_workspace(not self._edge_hidden):
            self._leave_edit(False, refresh=False)
            self._sleep_card()
            self.header.hide()
            self.body.hide()
            self._hide_edge_handle()
            return
        if self._edge_hidden:
            # 가장자리로 비키기: both windows go (the header HWND stays alive: hotkeys and the message window keep working).
            self._sleep_card()
            if self._hovered:
                self._hovered = False
                self._set_body_opacity(False)
            self.header.hide()
            self.body.hide()
            self._show_edge_handle()
            return
        self._hide_edge_handle()
        if not self.header.isVisible():
            self._show_panel(True)
        if not self.body.isVisible():
            self.body.show()
            if self._windows and not self._editing:
                self._windows.win.ShowWindow(self._body_hwnd, 4)
        hovered = self.body.isVisible() and not self._editing and self.body.frameGeometry().contains(cursor)
        if hovered != self._hovered:
            self._hovered = hovered
            self._set_body_opacity(hovered)
            if self._windows:
                self._windows.style(int(self.body.winId()), passive=True, transparent=True)
        self._update_wake(cursor)

    # -- an awake card: the only part of the passive panel that takes the mouse ------------------------------------
    def _wake_allowed(self) -> bool:
        return (self._visible and not self._editing and self._drag is None and self._resize is None
                and self._adjust is None and self.body.isVisible() and not self._edge_hidden
                and (self._menu_open or (QApplication.activeModalWidget() is None
                                         and QApplication.activePopupWidget() is None)))

    def _card_at(self, cursor: QPoint) -> Any:
        viewport = self._scroll.viewport()
        visible = QRect(viewport.mapToGlobal(QPoint(0, 0)), viewport.size())
        if not visible.contains(cursor):
            return None
        for ident, card in tuple(self._cards_by_id.items()):
            try:
                rect = QRect(card.mapToGlobal(QPoint(0, 0)), card.size())
            except RuntimeError:  # redrawn meanwhile
                continue
            if rect.intersected(visible).contains(cursor):
                return ident
        return None

    def _update_wake(self, cursor: QPoint) -> None:
        """Pointer polling: a card wakes after the pointer has rested on it for _WAKE_DELAY; it sleeps (the window is
        hidden, so the pointer is over click-through glass again) the moment the pointer is off it."""
        if not self._wake_allowed():
            self._sleep_card()
            return
        if self._menu_open:
            return  # the card's menu is open: the card stays until the menu has ended
        if self._wake is not None:
            if self._wake.frameGeometry().contains(cursor):
                return
            self._sleep_card()
        ident = self._card_at(cursor)
        now = self.clock()
        if ident is None:
            self._wake_candidate = None
        elif self._wake_candidate is None or self._wake_candidate[0] != ident:
            self._wake_candidate = (ident, now)
        elif now - self._wake_candidate[1] >= _WAKE_DELAY:
            self._wake_card(ident)

    def _wake_card(self, ident: Any) -> None:
        args, card = self._card_args.get(ident), self._cards_by_id.get(ident)
        if args is None or card is None:
            return
        clone = self._task_card(*args, awake=True)
        for control in clone.findChildren(QAbstractButton):
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the user's own application keeps the keyboard
        window = _WakeWindow(clone, ident)
        width = card.width()
        window.setFixedWidth(width)
        height = max(card.height(), window.layout().totalHeightForWidth(width))
        window.setFixedSize(width, height)
        viewport = self._scroll.viewport()
        top = viewport.mapToGlobal(QPoint(0, 0)).y()
        origin = card.mapToGlobal(QPoint(0, 0))
        y = max(top, min(origin.y(), top + viewport.height() - height))  # the taller awake card stays inside the list
        window.move(origin.x(), y)
        window.left.connect(lambda: self._wake_left(window))
        window.clicked.connect(lambda: self._wake_run(lambda: self._open_task and self._open_task(ident)))
        window.double_clicked.connect(lambda: self._wake_run(lambda: (self._open_task_day or self._open_task or (lambda _i: None))(ident)))
        window.menu_requested.connect(self._wake_menu)
        self._wake, self._wake_candidate = window, None
        window.show()
        if self._windows:
            self._wake_hwnd = int(window.winId())
            self._windows.style(self._wake_hwnd, passive=True)  # WS_EX_NOACTIVATE: a click never takes the foreground

    def _wake_left(self, window: _WakeWindow) -> None:
        if window is self._wake and not self._menu_open and not window.frameGeometry().contains(QCursor.pos()):
            self._sleep_card()

    def _sleep_card(self) -> None:
        window, self._wake = self._wake, None
        self._wake_hwnd, self._wake_candidate = 0, None
        if window is not None:
            window.hide()
            window.deleteLater()

    def _wake_run(self, action: Callable[[], Any]) -> None:
        """An awake card's click, button or menu item: the card goes back to sleep, then the action runs."""
        self._sleep_card()
        action()

    def _wake_menu(self, point: QPoint) -> None:
        ident = self._wake.task_id if self._wake is not None else None
        host = self._workspace
        if ident is None or host is None or not hasattr(host, "store"):
            return
        from . import qt_task_menu

        menu = qt_task_menu.build_menu(host, ident, self.body)
        if menu is None:
            return
        self._add_panel_items(menu, ident)
        self._menu_open = True
        try:
            qt_task_menu._run(menu, point)
        finally:
            self._menu_open = False
            menu.deleteLater()

    def _add_panel_items(self, menu: QMenu, ident: Any) -> None:
        menu.addSeparator()
        if menu.findChild(QMenu, "panel.menu.snooze") is None:  # the shared task menu already carries 알림 미루기
            snooze = menu.addMenu("알림 미루기")
            snooze.setObjectName("panel.menu.snooze")
            snooze.addAction("1시간 뒤", lambda: self.snooze_task(ident, "hour")).setObjectName("panel.menu.snooze.hour")
            snooze.addAction("내일 아침", lambda: self.snooze_task(ident, "morning")).setObjectName(
                "panel.menu.snooze.morning")
        menu.addAction("오늘은 패널에서 숨기기", lambda: self.hide_for_today(ident)).setObjectName("panel.menu.hideToday")

    def snooze_task(self, ident: Any, when: str) -> None:
        if self._snooze_task is not None:
            self._snooze_task(ident, when)

    # -- 오늘은 패널에서 숨기기: hidden until the next day starts (KST), kept in the settings ----------------------------
    def _hidden_map(self) -> dict[str, str]:
        store = self._settings_store
        raw = store.get_setting(_HIDDEN_KEY) if store is not None and hasattr(store, "get_setting") else None
        try:
            saved = json.loads(raw) if raw else dict(self._hidden_memory)
        except ValueError:
            saved = {}
        today = self.today_source().isoformat()
        return {str(key): str(until) for key, until in saved.items() if str(until) > today}

    def _save_hidden(self, hidden: dict[str, str]) -> None:
        self._hidden_memory = dict(hidden)
        store = self._settings_store
        if store is not None and hasattr(store, "set_setting"):
            store.set_setting(_HIDDEN_KEY, json.dumps(hidden, sort_keys=True) if hidden else None)

    def hide_for_today(self, ident: Any) -> None:
        hidden = self._hidden_map()
        hidden[str(ident)] = (self.today_source() + timedelta(days=1)).isoformat()
        self._save_hidden(hidden)
        self.update(self._last_tasks)

    def hidden_tasks(self) -> tuple[str, ...]:
        return tuple(self._hidden_map())

    def show_hidden(self) -> None:
        self._save_hidden({})
        self.update(self._last_tasks)

    def _set_edge_hidden(self, hidden: bool, *, pinned: bool = False) -> None:
        """Hidden or expanded (``pinned``: expanded on purpose, so the pointer on the panel does not hide it again).
        The windows follow in _poll_pointer."""
        self._edge_hidden, self._edge_pinned = hidden, pinned and not hidden
        self._edge_left_at = self._edge_rest_at = None
        self._edge_entered = False

    def _near_edge_rect(self, point: QPoint) -> bool:
        margin = _EDGE_UNFOLD_MARGIN
        return self._actual_placement == 1 and self._edge_rect.adjusted(-margin, -margin, margin, margin).contains(point)

    def _update_edge_hide(self, cursor: QPoint) -> None:
        """가장자리로 비키기 states: expanded, pinned-expanded, hidden.
        Expanded: the pointer on the header or body hides both. Pinned: stays until the pointer is outside the expanded
        rectangle plus margin (measured on _edge_rect, not on the windows). Hidden: the arrow handle expands (pinned) on a
        click or after the pointer rested on it; outside the rectangle plus margin for a while expands (not pinned)."""
        if self._actual_placement != 1 or self._target is None:
            self._set_edge_hidden(False)
            self._update_collapse_button()
            return
        near = self._near_edge_rect(cursor)
        self._update_collapse_button()
        if self._rest_hidden():
            self._update_edge_rest(cursor, near)
            return
        if self._editing or self._resize is not None or self._adjust is not None:
            self._set_edge_hidden(False, pinned=self._edge_pinned and near)  # never hidden while operating
            return
        if not self._edge_hidden:
            if self._edge_pinned:
                self._edge_pinned = near
            elif ((self.header.isVisible() and self.header.frameGeometry().contains(cursor))
                  or (self.body.isVisible() and self.body.frameGeometry().contains(cursor))):
                self._set_edge_hidden(True)
            return
        now = self.clock()
        if self._edge_handle_rect.contains(cursor):  # on the handle: never an auto-expand, only dwell or click
            self._edge_left_at = None
            if self._edge_rest_at is None:
                self._edge_rest_at = now
            elif now - self._edge_rest_at >= _EDGE_HANDLE_HOVER_DELAY:
                self._set_edge_hidden(False, pinned=True)
            return
        self._edge_rest_at = None
        if near:
            self._edge_left_at = None  # hiding moved the panel from under the pointer: stay hidden near it
            return
        if self._edge_left_at is None:
            self._edge_left_at = now
        if now - self._edge_left_at >= _EDGE_UNFOLD_DELAY:
            self._set_edge_hidden(False)

    # -- 평소 상태 · 숨겨 두기 ------------------------------------------------------------------------------------
    def _rest_hidden(self) -> bool:
        """가장자리로 비키기 with the rest state "hidden": the panel stays off screen until it is opened on purpose."""
        return self._preferences.placement == 1 and self._preferences.edge_rest == "hidden"

    def _reset_edge_state(self) -> None:
        """The state the panel returns to (show, new settings): hidden in 숨겨 두기, else expanded (pinned under the pointer)."""
        if self._rest_hidden():
            self._set_edge_hidden(True)
        else:
            self._set_edge_hidden(False, pinned=self._near_edge_rect(QCursor.pos()))

    def _update_collapse_button(self) -> None:
        shown = self._actual_placement == 1 and self._rest_hidden()
        if self._collapse.isHidden() == shown:
            self._collapse.setVisible(shown)
        glyph = "›" if self._preferences.side == "right" else "‹"  # points toward the edge the panel hides at
        if self._collapse.text() != glyph:
            self._collapse.setText(glyph)
        self._collapse.setEnabled(not self._editing)

    def _collapse_panel(self) -> None:
        if (self._rest_hidden() and self._actual_placement == 1 and not self._editing and self._adjust is None
                and self._drag is None and self._resize is None and not self._edge_hidden):
            self._set_edge_hidden(True)
            self._poll_pointer()

    def _pointer_busy(self) -> bool:
        return (self._menu_open or QApplication.activeModalWidget() is not None
                or QApplication.activePopupWidget() is not None)

    def _update_edge_rest(self, cursor: QPoint, near: bool) -> None:
        """숨겨 두기: hidden until the arrow handle is clicked (or the hotkey, or 조작 모드 asks for the panel). Opened, it
        closes when the pointer stays outside _edge_rect + margin for _EDGE_UNFOLD_DELAY, on a left press outside the
        panel, handle and awake card, or on the header's 숨기기 button; never while operating or while a menu or dialog runs."""
        down = bool(self._windows and self._windows.key_down(0x01))
        pressed, self._edge_mouse_down = down and not self._edge_mouse_down, down
        if self._edge_hidden:
            if self._editing or self._adjust is not None:
                self._set_edge_hidden(False, pinned=True)
            self._edge_left_at = self._edge_rest_at = None  # hover only highlights the handle: no dwell, no auto-expand
            return
        busy = (self._editing or self._resize is not None or self._adjust is not None or self._drag is not None
                or self._pointer_busy())
        if near:
            self._edge_entered = True
        if busy:
            self._edge_left_at = None
            return
        if pressed and not self._edge_rect.contains(cursor) and not self._edge_handle_rect.contains(cursor) and not (
                self._wake is not None and self._wake.frameGeometry().contains(cursor)):
            self._set_edge_hidden(True)
            return
        if near or not self._edge_entered:  # opened by hotkey with the pointer elsewhere: waits for the pointer to come
            self._edge_left_at = None
            return
        now = self.clock()
        if self._edge_left_at is None:
            self._edge_left_at = now
        elif now - self._edge_left_at >= _EDGE_UNFOLD_DELAY:
            self._set_edge_hidden(True)

    def _edge_handle_geometry(self) -> QRect:
        """Flush with the panel's work-area edge, vertically centred on the expanded panel, inside the work area."""
        left, top, width, height = self._target.available
        handle_width, handle_height = _EDGE_HANDLE_SIZE
        handle_height = min(handle_height, height)
        x = left + width - handle_width if self._preferences.side == "right" else left
        rect = self._edge_rect
        y = max(top, min(rect.y() + (rect.height() - handle_height) // 2, top + height - handle_height))
        return QRect(x, y, handle_width, handle_height)

    def _show_edge_handle(self) -> None:
        if self._target is None:
            return
        handle = self._edge_handle
        if handle is None:
            handle = self._edge_handle = _EdgeHandle()
            handle.clicked.connect(self._edge_handle_clicked)
        rect = self._edge_handle_rect = self._edge_handle_geometry()
        handle.set_side(self._preferences.side == "right")
        if handle.badge != self._imminent_count:
            handle.set_badge(self._imminent_count)
        if handle.geometry() != rect:
            handle.setGeometry(rect)  # Qt maps logical px to the monitor's scale, as for the header and body
        if handle.isVisible():
            return
        if self._windows:
            self._handle_hwnd = int(handle.winId())
            self._windows.style(self._handle_hwnd, passive=True)  # WS_EX_NOACTIVATE: a click never takes the foreground
        showing_from = self._windows.foreground() if self._windows else 0
        handle.show()
        if self._windows:
            self._windows.style(self._handle_hwnd, passive=True)
            self._windows.win.ShowWindow(self._handle_hwnd, 4)
            self._restore_if_taken(showing_from)

    def _hide_edge_handle(self) -> None:
        self._edge_handle_rect = QRect()
        if self._edge_handle is not None and self._edge_handle.isVisible():
            self._edge_handle.hide()

    def _edge_handle_clicked(self) -> None:
        if self._edge_hidden and self._visible:
            self._set_edge_hidden(False, pinned=True)
            self._poll_pointer()

    # -- resizing by dragging an edge (조작 모드 only) --------------------------------------------------------
    def _layout_handles(self) -> None:
        """Put the strips on the edges that face the screen's inside; they exist only in 조작 모드."""
        handles = getattr(self, "_handles", None)
        if handles is None:
            return
        if not self._editing or self._actual_placement not in (0, 1, 2):
            for handle in handles.values():
                handle.hide()
            return
        thick, corner = _ResizeHandle.THICKNESS, _ResizeHandle.CORNER
        right_side = self._preferences.side == "right"
        dx = -1 if right_side else 1  # the inner vertical edge: the pointer moving that way grows the panel
        top = self._preferences.anchor.startswith("top")
        dy = 1 if top else -1
        width_only = self._actual_placement == 2  # 자리 확보: the strip height is the work area's
        for window, prefix in ((self.header, "h"), (self.body, "b")):
            w, h = window.width(), window.height()
            edge_x = 0 if right_side else max(0, w - thick)
            handles[prefix + "w"].aim(dx, 0, QRect(edge_x, 0, thick, h))
            handles[prefix + "w"].show()
            owner = (prefix == "b") == top and not width_only  # the outer horizontal edge sits on one of the windows
            if owner:
                edge_y = max(0, h - thick) if top else 0
                handles[prefix + "h"].aim(0, dy, QRect(0, edge_y, w, thick))
                corner_x = 0 if right_side else max(0, w - corner)
                handles[prefix + "c"].aim(dx, dy, QRect(corner_x, max(0, h - corner) if top else 0, corner, corner))
            for suffix in ("h", "c"):
                handles[prefix + suffix].setVisible(owner)

    def _resize_begin(self, dx: int, dy: int) -> bool:
        if not self._editing or self._resize is not None or self._drag is not None or self._target is None:
            return False
        screen = self._target
        width, _head, body = self._panel_size(screen.available, screen)
        self._resize = {"dx": dx, "dy": dy, "start": (width, body), "screen": screen, "size": None}
        return True

    def _resize_to(self, delta: QPoint) -> None:
        resize = self._resize
        if resize is None:
            return
        screen, (width, body) = resize["screen"], resize["start"]
        width, body = width + resize["dx"] * delta.x(), body + resize["dy"] * delta.y()
        if self._actual_placement == 2:
            # The strip's own work area is what the AppBar already took away: limit by the whole monitor.
            size = (self._strip_width(screen, width), resize["start"][1])
            resize["size"] = size
            self._show_ghost(screen, self._preferences.side, size[0])
            return
        resize["size"] = size = clamp_size(screen.available, width, body)
        self._live_size = size
        self._place_floating(self._actual_placement)

    def _resize_end(self, *, commit: bool) -> None:
        resize, self._resize = self._resize, None
        if resize is None:
            return
        self._live_size = None
        self._hide_ghost()
        size = resize["size"]
        if commit and size is not None and size != resize["start"]:
            if self._commit_placement(custom_size_values(self._preferences, resize["screen"].name, size),
                                      label="패널 크기"):
                return
        self._place()  # unchanged, refused or cancelled: the stored size

    # -- dragging the header ---------------------------------------------------------------------------------
    def _drag_allowed(self) -> bool:
        # Every mode drags; AppBar only while it really holds its strip (a fallback to floating is not dragged).
        return (self._visible and not self._editing and self._drag is None and self._target is not None
                and self._actual_placement == self._preferences.placement and self.header.isVisible()
                and not self._edge_hidden)

    def _header_mouse(self, watched: QWidget, event) -> bool:
        """Press, move and release on the header. True when the event was used up by a drag."""
        kind = event.type()
        if kind not in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseMove, QEvent.Type.MouseButtonRelease):
            return False
        point = event.globalPosition().toPoint()
        on_heading = watched is self._heading
        if kind == QEvent.Type.MouseButtonPress:
            self._chip_down = event.button() == Qt.MouseButton.LeftButton and self._on_chip(point)
            if event.button() == Qt.MouseButton.LeftButton and self._drag_allowed():
                self._press = (point, on_heading)
            elif self._drag is not None:
                self._end_drag(commit=False)  # another button during a drag cancels it
                return True
            return False
        if kind == QEvent.Type.MouseMove:
            if self._drag is not None:
                self._drag_to(point)
                return True
            if self._press is not None and self._drag_allowed():
                start = self._press[0]
                if max(abs(point.x() - start.x()), abs(point.y() - start.y())) >= _DRAG_THRESHOLD:
                    self._heading.setDown(False)  # no click will follow this press
                    self._begin_drag(start)
                    self._drag_to(point)
                    return True
            return False
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        press, self._press = self._press, None
        if self._drag is not None:
            self._drag_to(point)
            self._end_drag(commit=True)
            return True
        chip, self._chip_down = self._chip_down, False
        if chip and self._on_chip(point):
            self._visit_overview()  # the 미완료 chip opens 통합 현황
            return True
        if press is not None and not press[1] and self.header.rect().contains(event.position().toPoint()):
            self._toggle_edit()  # the bare header toggles like the 업무 비서 button does
        return False

    def _on_chip(self, point: QPoint) -> bool:
        return self._count.isVisible() and self._count.rect().contains(self._count.mapFromGlobal(point))

    def _visit_overview(self) -> None:
        self._leave_edit(False)
        (self._open_overview or self._open_dashboard)()

    def _begin_drag(self, start: QPoint) -> None:
        self._sleep_card()
        target = self._target
        self._capture_lost_at = None
        self._drag = {"start": start, "origin": self.header.pos(), "screen": target,
                      "mode": self._preferences.placement, "text": self._heading.text(), "rect": None, "drop": None}
        if self._native_drag:
            self._windows.win.SetCapture(self._hotkey_window)  # also taken by Qt's own press; keep it explicit
            self._escape_armed = not self._windows.key_down(0x1B)
        self._drag_timer.start()

    @staticmethod
    def _screen_for(infos: Sequence[ScreenInfo], point: QPoint) -> ScreenInfo:
        found = screen_at(infos, point.x(), point.y())
        if found is not None:
            return found

        def gap(info: ScreenInfo) -> int:
            left, top, width, height = info.geometry
            return (max(left - point.x(), 0, point.x() - (left + width - 1)) ** 2
                    + max(top - point.y(), 0, point.y() - (top + height - 1)) ** 2)
        return min(infos, key=gap)

    @staticmethod
    def _snap(area: tuple[int, int, int, int], x: int, y: int, size: tuple[int, int]) -> tuple[int, int]:
        """Keep the panel inside the work area. Within 12 px of an edge it takes the 16 px margin the menu corners use."""
        left, top, width, height = area
        high_x, high_y = left + width - size[0], top + height - size[1]
        x, y = max(left, min(x, high_x)), max(top, min(y, high_y))
        margin_x, margin_y = DEFAULT_OFFSET
        if x - left <= _SNAP_DISTANCE:
            x = max(left, min(left + margin_x, high_x))
        elif high_x - x <= _SNAP_DISTANCE:
            x = max(left, min(high_x - margin_x, high_x))
        if y - top <= _SNAP_DISTANCE:
            y = max(top, min(top + margin_y, high_y))
        elif high_y - y <= _SNAP_DISTANCE:
            y = max(top, min(high_y - margin_y, high_y))
        return x, y

    @staticmethod
    def _drop_anchor(area: tuple[int, int, int, int], position: tuple[int, int],
                     size: tuple[int, int]) -> tuple[str, tuple[int, int]]:
        """The nearest corner of the work area and the gaps from it (what M1 stores)."""
        left, top, width, height = area
        x, y = position
        right_gap, bottom_gap = left + width - (x + size[0]), top + height - (y + size[1])
        near_left, near_top = x - left <= right_gap, y - top <= bottom_gap
        anchor = f"{'top' if near_top else 'bottom'}-{'left' if near_left else 'right'}"
        return anchor, (max(0, x - left if near_left else right_gap), max(0, y - top if near_top else bottom_gap))

    def _drag_to(self, point: QPoint) -> None:
        drag = self._drag
        infos = tuple(self._screens_source())
        if drag is None or not infos:
            return
        screen = self._screen_for(infos, point)
        sizes = self._panel_size(screen.available, screen)
        width, header_height, body_height = sizes
        size = (width, header_height + body_height)
        x = drag["origin"].x() + point.x() - drag["start"].x()
        y = drag["origin"].y() + point.y() - drag["start"].y()
        mode = drag["mode"]
        area = screen.available
        side = "left" if point.x() < screen.geometry[0] + screen.geometry[2] / 2 else "right"  # nearer side under the cursor
        if mode == 0:
            x, y = self._snap(area, x, y, size)
            anchor, offset = self._drop_anchor(area, (x, y), size)
        elif mode == 1:  # 가장자리로 비키기: flush with that side, the vertical position follows the cursor
            _, y = self._snap(area, x, y, size)
            x = area[0] if side == "left" else area[0] + area[2] - width
            vertical, (_, gap) = self._drop_anchor(area, (x, y), size)
            anchor, offset = f"{vertical.split('-')[0]}-{side}", (0, gap)
        else:  # 자리 확보: the panel is a floating preview, the outline shows the strip a drop would reserve
            x = max(area[0], min(x, area[0] + area[2] - width))
            y = max(area[1], min(y, area[1] + area[3] - size[1]))
            anchor, offset = f"{self._preferences.anchor.split('-')[0]}-{side}", DEFAULT_OFFSET
        previous = drag["rect"]
        resized = previous is None or previous[2:] != sizes or drag["screen"] != screen
        drag["screen"], drag["rect"] = screen, (x, y, *sizes)
        drag["drop"] = (screen, anchor, offset)
        if mode == 2:
            text = f"화면 {screen_number(infos, screen)} · {'왼쪽' if side == 'left' else '오른쪽'} 자리 확보"
            self._show_ghost(screen, side)
        else:
            text = placement_summary(infos, screen, anchor)
        if self._heading.text() != text:
            self._heading.setText(text)
        self._move_panel(x, y, sizes, screen, resized and previous is not None and previous[2:] != sizes)

    def _show_ghost(self, screen: ScreenInfo, side: str, live_width: int | None = None) -> None:
        """Outline of the strip a drop would reserve. It never takes input or the foreground."""
        if self._ghost is None:
            ghost = QWidget(None, _TOOL_FLAGS | Qt.WindowType.WindowDoesNotAcceptFocus
                            | Qt.WindowType.WindowTransparentForInput)
            ghost.setObjectName("overlayDropGhost")
            ghost.setAccessibleName("자리 확보 후보")
            ghost.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            ghost.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            theme.styled(ghost, "#overlayDropGhost { background: @focus%18@; border: 2px solid @focus%86@; }")
            self._ghost = ghost
        left, top, width, height = screen.available
        strip = min(live_width or self._strip_width(screen), width)
        self._ghost.setGeometry(left if side == "left" else left + width - strip, top, strip, height)
        if not self._ghost.isVisible():
            self._ghost.show()
            if self._windows:
                self._windows.style(int(self._ghost.winId()), passive=True, transparent=True)

    def _hide_ghost(self) -> None:
        if self._ghost is not None:
            self._ghost.hide()

    def _move_panel(self, x: int, y: int, sizes: tuple[int, int, int], screen: ScreenInfo, resized: bool) -> None:
        """Header and body move in one native batch (no gap between them); Qt geometry is the fallback."""
        width, header_height, body_height = sizes
        if self._native_drag and not resized and self._body_hwnd:
            ratio = screen.ratio
            left, top = screen.geometry[0], screen.geometry[1]  # Qt keeps a screen's origin in native pixels
            native_x, native_y = left + round((x - left) * ratio), top + round((y - top) * ratio)
            native_width, native_head = round(width * ratio), round(header_height * ratio)
            parts = [(self._hotkey_window, native_x, native_y, native_width, native_head)]
            if self.body.isVisible():
                parts.append((self._body_hwnd, native_x, native_y + native_head, native_width,
                              round(body_height * ratio)))
            if self._windows.move_together(parts):
                self._expected_rects = None  # native pixels: the next placement records the Qt geometry again
                return
        for part in (self.header, self.body):
            if part.width() != width or part.minimumWidth() != width:
                part.setFixedWidth(width)
        self.header.setGeometry(x, y, width, header_height)
        self.body.setGeometry(x, y + header_height, width, body_height)
        self._expected_rects = ((x, y, width, header_height), (x, y + header_height, width, body_height))

    def _native_drag_signal(self) -> str | None:
        if not self._native_drag:
            return None
        # Esc is polled, not hooked: no global keyboard hook runs in this app. The key also reaches the foreground app.
        if not self._windows.key_down(0x1B):
            self._escape_armed = True
        elif self._escape_armed:
            return "esc"
        if self._windows.key_down(0x02):
            return "capture"  # the right button went down: not a drag any more
        if self._windows.win.GetCapture() == self._hotkey_window:
            self._capture_lost_at = None
            return None
        # Capture is gone: another window took it (Alt+Tab, a menu) while the button is held, or the button was just
        # released and its release message is still on its way to the header. Only the first one cancels at once.
        if self._windows.key_down(0x01):
            return "capture"
        now = self.clock()
        self._capture_lost_at = self._capture_lost_at or now
        return "capture" if now - self._capture_lost_at > 0.25 else None

    def _poll_drag(self) -> None:
        if self._drag is None:
            self._drag_timer.stop()
        elif self.drag_signal() is not None:
            self._end_drag(commit=False)

    def _drop_values(self, screen: ScreenInfo, anchor: str, offset: tuple[int, int]) -> dict[str, str | None]:
        """Settings rows for a panel put down on ``screen`` at ``offset`` from ``anchor`` (drag and keyboard)."""
        values: dict[str, str | None] = {**anchor_values(anchor),
                                         "overlay_offset": None if offset == DEFAULT_OFFSET else f"{offset[0]},{offset[1]}"}
        if self._preferences.screen_rule != "primary":
            values["overlay_monitor"] = MonitorRef.of(screen).encode()
        elif not screen.primary:
            values["overlay_monitor"] = MonitorRef.of(screen).encode()
            values["overlay_screen_rule"] = None  # putting it on another screen means "last used" again
        return values

    def _mode_drop_values(self, mode: int, screen: ScreenInfo, anchor: str,
                          offset: tuple[int, int]) -> dict[str, str | None]:
        """Settings rows a drop writes; empty when nothing would change (an AppBar drop on its own screen and side)."""
        values = self._drop_values(screen, anchor, offset)
        if mode == 1:
            values["overlay_offset"] = f"0,{offset[1]}"  # flush with the edge: no horizontal gap
        elif mode == 2:
            values.pop("overlay_offset")  # AppBar leaves the floating gaps alone
            target = self._target
            if (target is not None and screen.name == target.name and screen.geometry == target.geometry
                    and anchor.endswith(self._preferences.side)):
                return {}
        return values

    def _end_drag(self, *, commit: bool) -> None:
        drag, self._drag, self._press = self._drag, None, None
        if drag is None:
            return
        self._drag_timer.stop()
        if self._native_drag and self._windows.win.GetCapture() == self._hotkey_window:
            self._windows.win.ReleaseCapture()
        self._heading.setText(drag["text"])
        self._hide_ghost()
        if drag["mode"] == 1:
            self._set_edge_hidden(False, pinned=True)  # dropped or cancelled: open, even with the pointer on the panel
        if commit and drag["drop"] is not None:
            values = self._mode_drop_values(drag["mode"], *drag["drop"])
            if values:  # a refusal leaves the settings alone; the place below restores
                self._commit_placement(values)
        self._place()  # the spot from the stored settings: the drop, or the original one
        self._poll_pointer()

    def _toggle_edit(self) -> None:
        if self._editing:
            self._leave_edit(True)
            return
        if self._edge_hidden:  # the panel comes back first (the hotkey or the tray asked for 조작 모드)
            self._set_edge_hidden(False, pinned=True)
            self._poll_pointer()
        if self._windows:
            prior = self._windows.foreground()
            if prior and not self._passive_window(prior):
                self._previous = prior, self._windows.identity(prior)
        self._editing = True
        self._set_edge_hidden(False, pinned=True)
        self._heading.setText("조작 중 · Esc 종료")
        self._set_input(True)
        if not self.body.isVisible():
            self.body.show()
        self._draw_tasks()
        self.body.activateWindow()
        if self._windows:
            self._windows.win.SetForegroundWindow(int(self.body.winId()))
        (self._complete_buttons[0] if self._complete_buttons else self._quick_button).setFocus()

    # -- keyboard 직접 조정 ----------------------------------------------------------------------------------
    def begin_adjust(self) -> bool:
        """Move the panel with the keyboard. It takes the keyboard like 조작 모드 does; the window that had it gets it back."""
        if self._preferences.placement != 0 or self._drag is not None or self._adjust is not None:
            return False
        if not self._visible:
            self.show()
        if self._editing:
            self._leave_edit(True)
        if self._target is None or self._actual_placement != 0 or not self.header.isVisible():
            return False
        self._toggle_edit()  # remembers the window that had the keyboard and activates the panel
        self._adjust, self._adjust_seen_active = {"screen": self._target, "pos": (self.header.x(), self.header.y())}, False
        self._count.hide()
        self._heading.setText(_ADJUST_HINT)
        self._describe_adjust()
        self._adjust_keys.setFocus()
        return True

    def _describe_adjust(self) -> None:
        adjust = self._adjust
        infos = tuple(self._screens_source())
        width, header_height, body_height = self._panel_size(adjust["screen"].available, adjust["screen"])
        anchor, _ = self._drop_anchor(adjust["screen"].available, adjust["pos"], (width, header_height + body_height))
        self._heading.setAccessibleDescription(
            f"패널 위치 직접 조정 중. 지금 {placement_summary(infos, adjust['screen'], anchor)}. {_ADJUST_HINT}")

    def _adjust_to(self, screen: ScreenInfo, x: int, y: int) -> None:
        sizes = self._panel_size(screen.available, screen)
        width, header_height, body_height = sizes
        left, top, area_width, area_height = screen.available
        x = max(left, min(x, left + area_width - width))
        y = max(top, min(y, top + area_height - header_height - body_height))
        self._adjust.update(screen=screen, pos=(x, y))
        self._move_panel(x, y, sizes, screen, True)
        self._describe_adjust()

    def _adjust_key(self, event) -> bool:
        adjust = self._adjust
        if adjust is None:
            return False
        key, modifiers = event.key(), event.modifiers()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._finish_adjust()
        elif key == Qt.Key.Key_Escape:
            self._leave_edit(True)
        elif key in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
            self._adjust_screen(-1 if key == Qt.Key.Key_PageUp else 1)
        elif (key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down)
              and modifiers & Qt.KeyboardModifier.ShiftModifier and modifiers & Qt.KeyboardModifier.AltModifier):
            # Shift+Alt+arrows resize: →← wider and narrower, ↓↑ taller and shorter
            self._adjust_resize({Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(key, 0) * _ADJUST_STEP,
                                {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(key, 0) * _ADJUST_STEP)
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
            dx = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(key, 0)
            dy = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(key, 0)
            screen, (x, y) = adjust["screen"], adjust["pos"]
            left, top, area_width, area_height = screen.available
            width, header_height, body_height = self._panel_size(screen.available, screen)
            if modifiers & Qt.KeyboardModifier.ControlModifier:  # to that edge, with the margin snapping uses
                if dx:
                    x = left + _ADJUST_EDGE_MARGIN if dx < 0 else left + area_width - width - _ADJUST_EDGE_MARGIN
                if dy:
                    y = (top + _ADJUST_EDGE_MARGIN if dy < 0
                         else top + area_height - header_height - body_height - _ADJUST_EDGE_MARGIN)
            else:
                step = _ADJUST_FINE_STEP if modifiers & Qt.KeyboardModifier.ShiftModifier else _ADJUST_STEP
                x, y = x + dx * step, y + dy * step
            self._adjust_to(screen, x, y)
        else:
            return False
        return True

    def _adjust_resize(self, delta_width: int, delta_height: int) -> None:
        adjust = self._adjust
        screen = adjust["screen"]
        width, _head, body = self._panel_size(screen.available, screen)
        self._live_size = clamp_size(screen.available, width + delta_width, body + delta_height)
        self._adjust_to(screen, *adjust["pos"])

    def _adjust_screen(self, step: int) -> None:
        """Previous or next screen, at the same corner and gaps."""
        adjust = self._adjust
        infos = tuple(self._screens_source())
        current = adjust["screen"]
        index = next((i for i, info in enumerate(infos) if info.name == current.name and info.geometry == current.geometry), None)
        if index is None or len(infos) < 2:
            return
        width, header_height, body_height = self._panel_size(current.available, current)
        anchor, offset = self._drop_anchor(current.available, adjust["pos"], (width, header_height + body_height))
        screen = infos[(index + step) % len(infos)]
        new_width, new_header, new_body = self._panel_size(screen.available, screen)
        x, y = place_panel(screen.available, (new_width, new_header + new_body), anchor, offset)
        self._adjust_to(screen, x, y)

    def _finish_adjust(self) -> None:
        adjust = self._adjust
        if adjust is None:
            return
        screen, (x, y) = adjust["screen"], adjust["pos"]
        values = None
        if any(info.name == screen.name and info.geometry == screen.geometry for info in self._screens_source()):
            width, header_height, body_height = self._panel_size(screen.available, screen)
            anchor, offset = self._drop_anchor(screen.available, (x, y), (width, header_height + body_height))
            values = self._drop_values(screen, anchor, offset)
            if self._live_size is not None:
                values.update(custom_size_values(self._preferences, screen.name, self._live_size))
        self._live_size = None
        self._adjust = None  # _place may run again: the commit below puts the panel at the new spot
        if values is not None:
            self._commit_placement(values)  # one settings entry; a refusal leaves the settings as they were
        self._adjust = {}  # _leave_edit still sees an adjustment and puts the panel at the stored spot
        self._leave_edit(True)

    def _leave_edit(self, restore_focus: bool, *, refresh: bool = True) -> None:
        if not self._editing:
            return
        adjusting, self._adjust = self._adjust is not None, None
        self._resize_end(commit=False)
        self._live_size = None
        was_foreground = bool(self._windows and self._windows.foreground() == int(self.body.winId()))
        self._editing = False
        self._heading.setText("업무 비서")
        self._set_input(False)
        self._draw_tasks()  # a 되돌리기 row stays for its full time (it is text only until the next 조작 모드)
        if restore_focus and was_foreground and self._windows:
            self._windows.restore(*self._previous)
        self._previous = 0, None
        if self._rest_hidden() and self._actual_placement == 1:  # back to the rest state (stays open under the pointer)
            under = self._edge_rect.contains(QCursor.pos())
            self._set_edge_hidden(not under)
            self._edge_entered = under
        if adjusting:  # cancelled or finished: the panel goes to the stored spot
            self._count.show()
            self._adjust_keys.clearFocus()
            self._place()
        if refresh:
            self._poll_pointer()

    def _visit_dashboard(self) -> None:
        self._visit(self._open_dashboard)

    def _visit_academic(self) -> None:
        self._visit(self._open_academic or self._open_dashboard)

    def sync_academic(self, text: str, lines=()) -> None:
        """The one 학사 일정 line above the cards (e.g. '오늘: 동기방학 (12/21~2/28) 외 1건'); hidden when ``text`` is empty.
        It never touches the task cards or the 미완료 count, and redraws only when the text changed."""
        lines = tuple(lines)
        tip = "\n".join((*lines, "조작 모드에서 누르면 학사 일정을 엽니다")) if text else ""
        line = self._academic_line
        if line.full_text == text and line.toolTip() == tip and line.isVisibleTo(self.body) == bool(text):
            return
        line.set_full_text(text)
        line.setToolTip(tip)
        line.setAccessibleName("학사 일정 · " + text if text else "학사 일정")
        line.setAccessibleDescription("\n".join(lines))
        line.setVisible(bool(text))

    def academic_text(self) -> str:
        return self._academic_line.full_text if not self._academic_line.isHidden() else ""

    def _visit_quick(self) -> None:
        self._visit(self._open_quick)

    def _visit(self, action: Callable[[], Any]) -> None:
        self._leave_edit(False)
        action()

    def set_queue_counts(self, review: int, pending: int) -> None:
        for name, count in (("확인함", review), ("미처리 자료함", pending)):
            control = self._queue_buttons.get(name)
            if control is not None:
                control.setText(f"{name} {count}")
                control.setAccessibleDescription(f"{count}건")

    def show_result_notice(self, title: str, detail: str, actions, *, persistent: bool = False) -> None:
        """A card for what an AI app just registered or changed (보기 · 되돌리기); its own slot, so a reminder card is never replaced."""
        old, self._result_card = self._result_card, None
        if old is not None:
            old.close()
            old.deleteLater()
        card = self._result_card = self._window("AI 앱 변경", "overlayAlert")
        card.setProperty("tone", "persistent" if persistent else "normal")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(7)
        band = _text("업무 비서 · AI 앱", "alertBand", wrap=True)
        band.setProperty("tone", "persistent" if persistent else "normal")
        layout.addWidget(band)
        layout.addWidget(_text(title, "alertTitle", wrap=True))
        for line in detail.splitlines():
            if line:
                layout.addWidget(_text(line, "alertDetail", wrap=True))
        row = QHBoxLayout()
        row.setSpacing(5)
        for index, (label, action) in enumerate(actions):
            def run(_checked=False, action=action) -> None:
                card.hide()
                action()
            control = _button(label, "completeAction" if index == 0 else "footerAction", run)
            row.addWidget(control)
        row.addWidget(_button("닫기", "footerAction", card.hide))
        layout.addLayout(row)
        card.resize(_PANEL_WIDTH, max(115, layout.totalHeightForWidth(_PANEL_WIDTH)))
        screen = self._app.screenAt(QCursor.pos()) or self._app.primaryScreen()
        area = screen.availableGeometry()
        lift = self._alert.height() + 8 if self._alert is not None and self._alert.isVisible() else 0
        card.move(max(area.left(), area.right() - card.width() - 15),
                  max(area.top(), area.bottom() - card.height() - 15 - lift))
        card.show()
        if self._windows:
            hwnd = int(card.winId())
            self._windows.style(hwnd, passive=True)
        if not persistent:
            QTimer.singleShot(20000, card, lambda: card.hide() if card.isVisible() else None)

    def update(self, tasks: Iterable[Mapping[str, Any]]) -> None:
        if self._settings_store is not None:
            current = OverlaySettings.read(self._settings_store)
            if current != self._preferences:
                try:
                    self.configure(current)
                except ValueError as error:
                    self._heading.setAccessibleDescription(str(error))
        self._last_tasks = list(tasks)
        active = [task for task in tasks if task.get("status") not in {"완료", "끝남", "취소", "보관"}]
        hidden_all = self._hidden_map()
        active_ids = {str(task["id"]) for task in active}
        hidden = {key: until for key, until in hidden_all.items() if key in active_ids}
        if hidden != hidden_all:
            self._save_hidden(hidden)  # a finished task's entry goes
        active = [task for task in active if str(task["id"]) not in hidden]
        self._hidden_count = len(hidden)
        self._hidden_button.setText(f"숨긴 업무 {len(hidden)}건 · 다시 보기")
        self._hidden_button.setVisible(bool(hidden))
        self._hidden_button.setEnabled(self._editing)
        snapshot = tuple((task["id"], str(task["title"]), str(task.get("due") or ""), str(task.get("status") or ""),
                          -1 if task.get("importance") == 3 else int(task.get("importance", task.get("priority")) or 0),
                          str(task.get("recommended_start") or ""),
                          recheck_text(task.get("recheck_date"), task.get("recheck_time")), str(task.get("estimated_due") or ""),
                          str(task.get("recommended_finish") or "") if not task.get("due") else "",
                          f"{task['period_start']} ~ {task['period_end']}" if task.get("period_start") else "") for task in active)
        memos = {task["id"]: str(task.get("memo") or "") for task in active if task.get("memo")}
        linked = {task["id"] for task in active if task.get("links")}
        urgent = sum(bool(task.get("urgent_alert")) for task in active)
        if urgent != self._urgent_count:
            self._urgent_count = urgent
            for widget in (self.header, self.body, self._count):
                _visual_state(widget, "urgent", urgent > 0)
        if snapshot != self._snapshot or memos != self._memos or linked != self._linked or self.today_source() != self._drawn_day:
            self._snapshot, self._memos, self._linked = snapshot, memos, linked
            self._draw_tasks()
        self._update_count()

    def _update_count(self) -> None:
        total = len(self._snapshot)
        hidden = total - self._shown
        text = f"미완료 {total}" + (f" · 표시 {self._shown}" if hidden > 0 else "")
        spoken = f"미완료 {total}건 중 {self._shown}건 표시" if hidden > 0 else f"미완료 {total}건"
        if self._urgent_count:
            text, spoken = f"{text} · 임박 {self._urgent_count}", f"{spoken}, 임박 {self._urgent_count}건"
        self._count.setText(text)
        self._count.setAccessibleName(spoken)
        self._imminent_count = sum(self._group(task[2], task[3], task[5] or task[8]) <= 2 for task in self._snapshot)
        if self._edge_handle is not None and self._edge_handle.badge != self._imminent_count:
            self._edge_handle.set_badge(self._imminent_count)

    @staticmethod
    def _group(due: str, status: str, recommended_start: str = "") -> int:
        if is_overdue_label(status):
            return 0
        if "알림 도달" in status:
            return 1
        if any(word in status for word in ("임박", "24시간", "1시간", "사전 경고", "알림 기준 경과", "오늘 마감", "내일 마감")):
            return 2
        if "대기" in status or "기다리는" in status:
            return 4
        return 3 if due or recommended_start else 5

    def _draw_tasks(self) -> None:
        if self._menu_open or QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None:
            # A menu or dialog started from a card runs on top of the cards: rebuilding them there is a use-after-free.
            if not self._redraw_waiting:
                self._redraw_waiting = True
                QTimer.singleShot(300, self, self._redraw_now)
            return
        self._sleep_card()
        self._cards_by_id.clear()
        self._card_args.clear()
        self._drawn_day = self.today_source()
        focused = QApplication.focusWidget()
        selected = focused.property("taskId") if focused in self._complete_buttons else None
        position = self._complete_buttons.index(focused) if focused in self._complete_buttons else 0
        self._complete_buttons.clear()
        while self._card_layout.count():
            item = self._card_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        shown = select_tasks(self._snapshot, self._preferences.content, self._group, self._preferences.preparation_limit)
        self._shown = len(shown)
        groups = [[] for _ in _GROUPS]
        for task in shown:
            groups[self._group(task[2], task[3], task[5] or task[8])].append(task)
        self._waiting.setText(f"대기 {sum('대기' in task[3] or '기다리는' in task[3] for task in self._snapshot)}")
        for entry in self._done_rows:
            self._card_layout.addWidget(self._done_row(entry))
        if not shown:
            empty = _text("표시할 업무가 없습니다." if self._snapshot else "미완료 업무가 없습니다.", "empty", wrap=True)
            empty.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter)
            empty.setMinimumHeight(96)  # centred in the list area, like every other empty list
            self._card_layout.addWidget(empty)
        for number, items in enumerate(groups):
            if not items:
                continue
            tone = "late" if number == 0 else "soon" if number <= 2 else "waiting" if number == 4 else "normal"
            heading_row = QWidget()
            heading = QHBoxLayout(heading_row)
            heading.setContentsMargins(2, 3, 1, 0)
            heading.setSpacing(5)
            group = _text(_GROUPS[number], "groupTitle")
            group.setProperty("tone", tone)
            heading.addWidget(group)
            heading.addWidget(_text(str(len(items)), "groupCount"))
            heading.addStretch()
            self._card_layout.addWidget(heading_row)
            for identifier, title, due, status, priority, recommended_start, recheck, estimate, finish, period in items:
                self._card_layout.addWidget(self._panel_card((identifier, title, due, status, tone, priority,
                                                              recommended_start, recheck, estimate, finish, period)))
        if len(self._snapshot) > self._shown:
            more = _button(f"외 {len(self._snapshot) - self._shown}건 · 대시보드에서 보기", "footerAction", self._visit_dashboard)
            self._card_layout.addWidget(more)
        self._card_layout.addStretch()
        self._card_layout.activate()
        self._update_count()
        if selected is not None and self._editing:
            for button in self._complete_buttons:
                if button.property("taskId") == selected:
                    button.setFocus()
                    break
            else:  # the card is gone (just completed): the next card's box keeps the keyboard
                if self._complete_buttons:
                    self._complete_buttons[min(position, len(self._complete_buttons) - 1)].setFocus()

    def _redraw_now(self) -> None:
        self._redraw_waiting = False
        self._draw_tasks()

    def _panel_card(self, args: tuple) -> QFrame:
        """One card of the list; its arguments are kept so that the awake copy is built the same way."""
        card = self._task_card(*args)
        self._cards_by_id[args[0]] = card
        self._card_args[args[0]] = args
        return card

    def _task_card(self, identifier: Any, title: str, due: str, status: str, tone: str, priority: int,
                   recommended_start: str, recheck: str, estimate: str, finish: str, period: str,
                   awake: bool = False) -> QFrame:
        card = QFrame()
        card.setObjectName("taskCard")
        card.setProperty("tone", tone)
        card.setProperty("awake", awake)
        live = self._editing or awake  # 조작 모드, or the hovered (awake) card: checkbox, 대기 and 상세
        act = self._wake_run if awake else (lambda action: action())
        card.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        if self._memos.get(identifier):
            from .qt_board import _tooltip, memo_tooltip_lines
            card.setToolTip(_tooltip([title, *memo_tooltip_lines({"memo": self._memos[identifier]})]))
        row = QHBoxLayout(card)
        row.setContentsMargins(10, 7, 9, 7)
        labels = QVBoxLayout()
        labels.setSpacing(3)
        headline = QHBoxLayout()
        headline.setSpacing(5)
        headline.addWidget(_text(title + (" \U0001F517" if identifier in self._linked else ""), "taskTitle", wrap=True), 1)
        if priority:
            marker = _text({-1: "낮음", 1: "중요", 2: "매우 중요"}.get(priority, "일반"), "priorityMark")
            marker.setProperty("tone", "late" if priority > 1 else "normal")
            headline.addWidget(marker, alignment=Qt.AlignmentFlag.AlignTop)
        complete = None
        if live:  # 완료 sits at the right end of the title row, centred on the title
            complete = _CompleteCheck(title)
            complete.setProperty("taskId", identifier)
            complete.clicked.connect(lambda checked=False, box=complete: act(lambda: self._complete_from_card(identifier, title, box)))
            if not awake:
                self._complete_buttons.append(complete)
            headline.addWidget(complete, 0, Qt.AlignmentFlag.AlignVCenter)
        labels.addLayout(headline)
        day = self._drawn_day or self.today_source()
        overdue = is_overdue_label(status)
        # The date line takes the whole row and breaks only after " · "; the reason sits on its own line below.
        if due:
            meta = _text(unit_wrap(("마감 초과 · " if overdue else "마감 ") + schedule_from_iso(due, day)), "taskMeta", wrap=True)
            meta.setProperty("tone", tone)
            labels.addWidget(meta)
        reason = split_overdue(status)[1] if overdue else ""
        if reason:
            labels.addWidget(_text(reason, "workflowStatus", wrap=True))
        elif status and status not in _DATE_LINE_STATUSES and not overdue:
            labels.addWidget(_text(status.removeprefix("오늘 마감 · "), "workflowStatus", wrap=True))
        if estimate:
            labels.addWidget(_text(f"추정 기한 · {schedule_from_iso(estimate, day)}", "estimatedDeadline", wrap=True))
        if period:
            labels.addWidget(_text(f"기간 · {_period_text(period, day)}", "recommendedStart", wrap=True))
        if recommended_start:
            labels.addWidget(_text(f"권장 착수 · {schedule_from_iso(recommended_start, day)}", "recommendedStart", wrap=True))
        if finish:
            labels.addWidget(_text(f"권장 완료 · {schedule_from_iso(finish, day)}", "recommendedFinish", wrap=True))
        if recheck:
            labels.addWidget(_text(f"재확인 · {schedule_from_iso(recheck, day)}", "recommendedStart", wrap=True))
        row.addLayout(labels, 1)
        if live:
            actions = QHBoxLayout()
            if self._wait_task:
                waiting = _button("대기", "completeAction", lambda: act(lambda: self._wait_task(identifier)))
                waiting.setAccessibleName(f"{title} 대기")
                actions.addWidget(waiting)
            if self._open_task:
                detail = _button("상세", "completeAction", lambda: act(lambda: self._open_task(identifier)))
                detail.setAccessibleName(f"{title} 상세")
                actions.addWidget(detail)
            actions.addStretch()
            if actions.count() > 1:
                labels.addLayout(actions)
        return card

    def _complete_from_card(self, identifier: Any, title: str, box: QCheckBox) -> None:
        """The box completes at once; a configured 완료 확인 문구 is still asked (the callback does it) and No unchecks."""
        transaction = self._complete_task(identifier)
        if not transaction:
            try:
                box.setChecked(False)
            except RuntimeError:  # the card was redrawn meanwhile
                pass
            return
        if self._undo_task is not None:
            self._add_done_row(identifier, title, transaction)

    def _add_done_row(self, identifier: Any, title: str, transaction: Any) -> None:
        for row in self._done_rows:
            if row["transaction"] == transaction:  # the main window's undo offer already made this row: it is a 완료함 row
                row.pop("label", None)
                row.pop("verb", None)
                self._draw_tasks()
                return
        entry = {"id": identifier, "title": title, "transaction": transaction}
        self._done_rows.append(entry)
        QTimer.singleShot(12000, self, lambda: self._expire_done(entry))  # same 12 s as 변경 취소 and the registration row
        self._draw_tasks()

    def _expire_done(self, entry: dict[str, Any]) -> None:
        if entry in self._done_rows and (QApplication.activeModalWidget() is not None
                                         or QApplication.activePopupWidget() is not None):
            # A confirmation or menu started from a panel row runs on top of the rows: redraw after it (CH-02).
            QTimer.singleShot(500, self, lambda: self._expire_done(entry))
            return
        if entry in self._done_rows:
            self._done_rows.remove(entry)
            self._draw_tasks()

    def _done_row(self, entry: dict[str, Any]) -> QFrame:
        frame = QFrame()
        frame.setObjectName("doneRow")
        frame.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        row = QHBoxLayout(frame)
        row.setContentsMargins(10, 6, 8, 6)
        label, verb = entry.get("label", "완료함"), entry.get("verb", "완료")
        hint = "" if self._editing else " (되돌리기: 메인 창 변경 취소 · Ctrl+Z)"
        text = _text(f"{entry['title']} · {label}{hint}", "doneText", wrap=True)
        text.setAccessibleName(f"{entry['title']} {label}")
        row.addWidget(text, 1)
        undo = _button("되돌리기", "completeAction", lambda: self._undo_done(entry))
        undo.setAccessibleName(f"{entry['title']} {verb} 되돌리기")
        undo.setProperty("role", "undo")
        set_shown(undo, self._editing)
        row.addWidget(undo, 0, Qt.AlignmentFlag.AlignVCenter)
        return frame

    def offer_registration_undo(self, identifier: Any, title: str, transaction: Any,
                                label: str = "등록함", verb: str = "등록") -> None:
        """After a task was registered (or changed while the main window is hidden): a few seconds of 되돌리기 in the
        panel's task list."""
        if self._undo_task is None:
            return
        if any(row["transaction"] == transaction for row in self._done_rows):
            return
        entry = {"id": identifier, "title": title, "transaction": transaction, "label": label, "verb": verb}
        self._done_rows.append(entry)
        QTimer.singleShot(12000, self, lambda: self._expire_done(entry))
        self._draw_tasks()

    def forget_done_rows(self, transaction: Any) -> None:
        """The change was undone somewhere else (변경 취소, Ctrl+Z, the app): its 되돌리기 row must not stay (SW-06)."""
        kept = [row for row in self._done_rows if row["transaction"] != transaction]
        if len(kept) != len(self._done_rows):
            self._done_rows[:] = kept
            self._draw_tasks()

    def _undo_done(self, entry: dict[str, Any]) -> None:
        if entry in self._done_rows:
            self._done_rows.remove(entry)
        if self._undo_task is not None:
            self._undo_task(entry["transaction"])
        self._draw_tasks()

    def show_recovery(self, missed: int = 0, unknown: int = 0, rechecks: int = 0, occurrences: int = 0,
                      *, acknowledge: Callable[[], Any] | None = None,
                      inactive_interval: tuple[datetime, datetime] | None = None, newly_overdue: int = 0) -> None:
        """What the engine found after a stop. It opens no dialog: it is the top line of the 알림함."""
        self._recovery = missed, unknown, rechecks, occurrences
        self._recovery_overdue = newly_overdue
        self._acknowledge = acknowledge
        self._inactive_interval = inactive_interval
        self.refresh_inbox()

    def set_missed_items(self, items) -> None:
        self._missed_items = tuple(items)

    # -- 알림함 ------------------------------------------------------------------------------------------------------
    def _inbox(self):
        store = self._settings_store
        if store is None or not hasattr(store, "_write") or not hasattr(store, "_connection"):
            return None
        from .alert_inbox import AlertInbox

        return AlertInbox(store)

    @property
    def summary_pending(self) -> bool:
        return any(self._recovery) or self._recovery_overdue > 0 or self._inactive_interval is not None

    @property
    def inbox_unread(self) -> int:
        return self._inbox_unread

    def refresh_inbox(self) -> None:
        """Recount the new alerts (the number on the bell, the panel chip and the tray) and tell whoever shows it."""
        inbox = self._inbox()
        try:
            unread = inbox.unread() if inbox is not None else 0
        except Exception:
            unread = 0
        self._inbox_unread = unread
        self._inbox_button.setText(f"알림 {unread}" if unread else "알림")
        self._inbox_button.setAccessibleName(f"알림함 열기, 새 알림 {unread}건" if unread else "알림함 열기")
        self._inbox_button.setToolTip("알림함: 새 알림과 놓친 알림을 한곳에서 처리합니다." if self._editing
                                      else "조작 모드에서 누르면 알림함이 열립니다. 메인 창 위쪽의 종 단추로도 열 수 있습니다.")
        self.inbox_changed.emit(unread, self.summary_pending)

    def inbox_summary(self) -> str:
        """The top line of the 알림함: how long the app stood still and the counts that have no task of their own."""
        from .desktop_timing import KST

        pieces = []
        if self._inactive_interval is not None:
            before, after = self._inactive_interval
            minutes = int((after - before).total_seconds()) // 60
            days, minute_of_day = divmod(minutes, 24 * 60)
            hours, remaining = divmod(minute_of_day, 60)
            elapsed = " ".join(f"{value}{unit}" for value, unit in ((days, "일"), (hours, "시간"), (remaining, "분")) if value) or "1분 미만"
            pieces.append(f"앱이 {elapsed} 멈춰 있었습니다 ({before.astimezone(KST):%m/%d %H:%M} ~ {after.astimezone(KST):%m/%d %H:%M})")
        _, unknown, rechecks, occurrences = self._recovery
        for count, text in ((self._recovery_overdue, "새로 마감 초과"), (rechecks, "대기 재확인"), (occurrences, "새 반복 회차")):
            if count:
                pieces.append(f"{text} {count}건")
        text = " · ".join(pieces)
        if unknown:
            text += ("\n" if text else "") + f"Windows 알림이 떴는지 확인하지 못한 알림 {unknown}건이 아래에 섞여 있습니다. 알림 센터에서도 확인하세요."
        return text

    def open_inbox(self, *, anchor: QWidget | None = None, parent: QWidget | None = None) -> None:
        """Open (or close, when it is already open) the 알림함 under `anchor`."""
        inbox = self._inbox()
        if inbox is None:
            return
        panel = self._inbox_panel
        if panel is not None and panel.isVisible():
            panel.hide()
            return
        if panel is None:
            from .qt_alert_inbox import AlertInboxPanel

            panel = self._inbox_panel = AlertInboxPanel(self, inbox, parent)
        panel.present(anchor)

    def inbox_complete(self, task_id):
        return self._complete_task(task_id)

    def inbox_can_undo(self) -> bool:
        return self._undo_task is not None

    def inbox_undo_complete(self, transaction) -> None:
        if self._undo_task is not None:
            self._undo_task(transaction)

    def inbox_snooze(self, task_id, choice: str, ids, minutes: int) -> bool:
        if self._snooze_task is not None:
            self._snooze_task(task_id, choice)
            return True
        inbox = self._inbox()
        if inbox is None:
            return False
        if choice == "morning":
            from .desktop_timing import KST

            now = datetime.now(KST)
            target = datetime(now.year, now.month, now.day, 9, 0, tzinfo=KST) + timedelta(days=1)
            minutes = max(1, int((target - now).total_seconds() // 60))
        inbox.snooze(ids, minutes)
        return True

    def inbox_mute(self, task_id):
        """The earlier choice (for 되돌리기), or False when alerts cannot be muted here."""
        return self._mute_task(task_id) if self._settings_store is not None else False

    def inbox_unmute(self, task_id, previous) -> None:
        self._unmute_task(task_id, previous)

    def inbox_open(self, task_id) -> None:
        if self._open_task is not None:
            self._open_task(task_id)
        else:
            self._visit_dashboard()

    def inbox_acknowledge(self) -> None:
        if self._acknowledge is not None:
            self._acknowledge()
        else:
            self.show_recovery()

    def _task_cards_seen(self, task_id, related=()) -> None:
        """The reminder card was closed: what it announced stays in the 알림함 as 확인함."""
        inbox = self._inbox()
        ids = [task_id] if task_id is not None else []
        ids += [ident for ident, _ in related]
        if inbox is not None and ids:
            try:
                inbox.mark_task_seen(ids)
            except Exception:
                return
            self.refresh_inbox()

    @staticmethod
    def reminder_channel(mode: str) -> str:
        return "tray" if mode in {"normal", "aggressive"} and QSystemTrayIcon.isSystemTrayAvailable() else "card"

    def attach_tray(self, tray: Any) -> None:
        """Send reminder messages through the application's own tray icon instead of a second one."""
        self._shared_tray = tray

    def handle_tray_click(self) -> bool:
        """The tray message was clicked: True when it was a reminder (now handled), False when it was another notice."""
        click = self._tray_click
        if click is None:
            return False
        self._tray_click = None
        click()
        return True

    def supersede_tray_message(self) -> None:
        """Another notice took the tray's message slot: a reminder still waiting there is no longer clickable."""
        self._tray_click = None
        self._tray_token += 1
        callback, self._tray_unconfirmed = self._tray_unconfirmed, None
        if callback is not None:
            callback()

    def expire_tray_message(self) -> None:
        if self._tray_click is not None:
            self.supersede_tray_message()

    def can_show_reminder(self, mode: str) -> bool:
        if mode == "quiet":
            return False
        if self.reminder_channel(mode) == "tray":
            return self._tray is None and self._tray_click is None
        return self._alert is None or not self._alert.isVisible()

    def sync_reminder_card(self, active_modes: Mapping[Any, str]) -> None:
        if self._alert_subject is not None:
            task_id, mode = self._alert_subject
            if self._alert is not None and self._alert.property("keepOpen"):
                return  # the card shows 업무 완료함 / 알림 끔 and its 되돌리기: the refresh that follows must not close it
            if active_modes.get(task_id) != mode:
                self._close_reminder_card()

    def sync_annual_preparation(self, active_tasks: set[int]) -> None:
        if (self._alert is not None and self._alert_subject is not None
                and self._alert.property("annualPreparation") and self._alert_subject[0] not in active_tasks):
            self._close_reminder_card()

    def _close_reminder_card(self) -> None:
        alert, self._alert = self._alert, None
        self._alert_subject = None
        if alert is not None:
            alert.close()
            alert.deleteLater()
        self._alert_hwnd = 0

    def set_quiet_reminders(self, quiet: bool) -> None:
        """Quiet hours hold new alerts back (see ReminderRuntime); a card or message already showing stays."""

    def show_reminder(self, title: str, detail: str = "", *, mode: str = "normal", task_id: Any = None,
                      snooze: Callable[[], Any] | None = None, delivered: Callable[[], Any] | None = None,
                      undelivered: Callable[[], Any] | None = None, related=()) -> bool:
        """Offer an alert; a tray display is confirmed only when the user opens it."""
        if not self.can_show_reminder(mode):
            return False
        if self.reminder_channel(mode) == "tray" and self._shared_tray is not None:
            token = self._tray_token = self._tray_token + 1

            def clicked() -> None:
                self._tray_unconfirmed = None
                if delivered is not None:
                    delivered()
                if related:
                    self._open_related(related)
                else:
                    self._open_tray_message(title, detail, task_id, snooze)

            self._tray_click = clicked
            self._tray_unconfirmed = undelivered
            self.tray_message_at = time.monotonic()  # the workspace's registration balloon yields to this newer one
            self._shared_tray.showMessage(title, detail or "알림 시각에 도달했습니다.", QSystemTrayIcon.MessageIcon.Information)
            QTimer.singleShot(30000, self, lambda: self._tray_token == token and self.expire_tray_message())
            return True
        if self.reminder_channel(mode) == "tray":
            icon = self._app.windowIcon()
            if icon.isNull():
                icon = self._app.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxInformation)
            tray = self._tray = QSystemTrayIcon(QIcon(icon), self)
            self._tray_unconfirmed = undelivered
            tray.setToolTip("업무 비서 · 알림")

            def clicked() -> None:
                if self._tray is tray:
                    self._release_tray()
                    if delivered is not None:
                        delivered()
                    if related:
                        self._open_related(related)
                    else:
                        self._open_tray_message(title, detail, task_id, snooze)

            def expired() -> None:
                if self._tray is tray:
                    self._release_tray(unconfirmed=True)

            tray.messageClicked.connect(clicked)
            tray.show()
            tray.showMessage(title, detail or "알림 시각에 도달했습니다.", QSystemTrayIcon.MessageIcon.Information)
            QTimer.singleShot(30000, tray, expired)
            return True
        return self._show_reminder_card(title, detail, mode, task_id, snooze, delivered, related)

    def _release_tray(self, *, unconfirmed: bool = False) -> None:
        tray, self._tray = self._tray, None
        callback, self._tray_unconfirmed = self._tray_unconfirmed, None
        if tray is not None:
            tray.hide()
            tray.deleteLater()
        if unconfirmed and callback is not None:
            callback()

    def _show_reminder_card(self, title, detail, mode, task_id, snooze, delivered=None, related=()) -> bool:
        self._close_reminder_card()
        if not self._edge_hidden and self._actual_placement == 1:
            self._edge_pinned = True  # the card is meant to be seen with the panel: it does not hide under the pointer
        alert = self._alert = self._window("업무 알림", "overlayAlert")
        self._alert_subject = (task_id, mode) if task_id is not None else None
        alert.setProperty("annualPreparation", detail.split("\n", 1)[0] == "권장 착수일 도래")
        persistent = mode == "persistent"
        alert.setProperty("tone", "persistent" if persistent else "normal")
        layout = QVBoxLayout(alert)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(7)
        first_line, _, remaining = detail.partition("\n")
        cue, _, inline = first_line.partition(" · ")
        if cue.startswith(("마감 ", "오늘 마감", "알림 시각", "대기 재확인", "다시 확인할")):
            caption = cue
            detail = "\n".join(line for line in (inline, remaining) if line)
        else:
            caption = "확인이 필요한 알림" if persistent else "업무 알림"
        band = _text(caption, "alertBand", wrap=True)
        band.setProperty("tone", "persistent" if persistent else "normal")
        layout.addWidget(band)
        layout.addWidget(_text(title, "alertTitle", wrap=True))
        for line in detail.splitlines():
            if line:
                layout.addWidget(_text(line, "alertDeadline" if line.startswith("기한 ") else "alertDetail", wrap=True))
        actions = QHBoxLayout()
        actions.setSpacing(5)
        if task_id is not None:
            def complete() -> None:
                # The completion refreshes the workspace, whose sync_reminder_card closes a card of a task that is no
                # longer active: keepOpen holds this card until it has turned into 업무 완료함 · 되돌리기.
                alert.setProperty("keepOpen", True)
                transaction = self._complete_task(task_id)
                if not transaction:
                    alert.setProperty("keepOpen", False)
                    return  # a configured 완료 확인 문구 was answered with No: the card stays
                if self._undo_task is None:
                    alert.hide()
                    return
                self._show_completed(alert, layout, title, task_id, transaction)
            complete_button = _button("완료", "completeAction", complete)
            complete_button.setAccessibleName(f"{title} 완료")
            actions.addWidget(complete_button)
            if self._open_task is not None:
                def inspect_task() -> None:
                    alert.hide()
                    self._open_task(task_id)
                actions.addWidget(_button("상세", "footerAction", inspect_task))
            if self._settings_store:
                def mute():
                    previous = self._mute_task(task_id)
                    self._show_muted(alert, layout, title, task_id, previous)
                silence = _button("이 업무 알림 끄기", "footerAction", mute)
                silence.setAccessibleName(f"{title} 알림 끄기")
                silence.setProperty("role", "mute")
                actions.addWidget(silence)
        if related:
            def related_list():
                alert.hide()
                self._open_related(related)
            actions.addWidget(_button("관련 업무", "footerAction", related_list))
        if snooze is not None:
            def defer() -> None:
                snooze()
                alert.hide()
            actions.addWidget(_button("60분 연기" if mode == "normal" else "10분 연기", "footerAction", defer))
        def close_card() -> None:
            self._task_cards_seen(task_id, related)
            alert.hide()

        close = _button("알림 닫기", "footerAction", close_card)  # 완료 marks the task done; this only hides the card
        close.setToolTip("업무는 그대로 두고 이 알림 카드만 닫습니다. 닫아도 알림함에서 다시 볼 수 있습니다.")
        actions.addWidget(close)
        layout.addLayout(actions)
        alert.resize(_PANEL_WIDTH, max(115, layout.totalHeightForWidth(_PANEL_WIDTH)))
        screen = self._app.screenAt(QCursor.pos()) or self._app.primaryScreen()
        area = screen.availableGeometry()
        alert.move(max(area.left(), area.right() - alert.width() - 15), max(area.top(), area.bottom() - alert.height() - 15))
        prior = self._windows.foreground() if self._windows else 0
        if self._windows:
            self._alert_hwnd = int(alert.winId())
            self._windows.style(self._alert_hwnd, passive=True)
        self._showing_from = prior
        try:
            alert.show()
            if self._windows:
                self._windows.style(self._alert_hwnd, passive=True)
                self._windows.win.ShowWindow(self._alert_hwnd, 4)
            self._restore_if_taken(prior)
        finally:
            self._showing_from = 0
        if alert.isVisible() and delivered is not None:
            delivered()
        if mode != "persistent":
            QTimer.singleShot(8000, alert, lambda: None if alert.property("keepOpen") else alert.hide())
        return True

    def _mute_task(self, task_id) -> str | None:
        """Silence this task's alerts; returns the choice it had so that it can be put back."""
        key = f"notification_task:{task_id}"
        previous = self._settings_store.get_setting(key)
        self._settings_store.set_setting(key, "0")
        return previous

    def _unmute_task(self, task_id, previous) -> None:
        self._settings_store.set_setting(f"notification_task:{task_id}", previous)

    @staticmethod
    def _clear_layout(layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
            elif item.layout() is not None:
                OverlayController._clear_layout(item.layout())

    def _show_muted(self, alert, layout, title, task_id, previous) -> None:
        """The card says what happened and offers 되돌리기 instead of just disappearing."""
        alert.setProperty("keepOpen", True)
        self._clear_layout(layout)
        layout.addWidget(_text("이 업무 알림 끔", "alertBand", wrap=True))
        layout.addWidget(_text(title, "alertTitle", wrap=True))
        layout.addWidget(_text("이 업무의 알림을 껐습니다.", "alertDetail", wrap=True))
        layout.addWidget(_text("다시 켜기: 설정 › 알림 세부 › 업무별", "alertDetail", wrap=True))
        actions = QHBoxLayout()
        actions.setSpacing(5)

        def undo() -> None:
            self._unmute_task(task_id, previous)
            alert.hide()

        undo_button = _button("되돌리기", "completeAction", undo)
        undo_button.setProperty("role", "undo")
        actions.addWidget(undo_button)
        actions.addWidget(_button("확인", "footerAction", alert.hide))
        layout.addLayout(actions)
        layout.invalidate()
        layout.activate()
        height = max(115, layout.totalHeightForWidth(_PANEL_WIDTH), layout.sizeHint().height() + 8)
        bottom = alert.geometry().bottom()
        alert.resize(_PANEL_WIDTH, height)
        alert.move(alert.x(), bottom - height + 1)  # the card grows upwards from the screen corner

    def _show_completed(self, alert, layout, title, task_id, transaction) -> None:
        """The reminder card says the task is done and offers 되돌리기 for a few seconds."""
        alert.setProperty("keepOpen", True)
        self._clear_layout(layout)
        layout.addWidget(_text("업무 완료함", "alertBand", wrap=True))
        layout.addWidget(_text(title, "alertTitle", wrap=True))
        actions = QHBoxLayout()
        actions.setSpacing(5)

        def undo() -> None:
            self._undo_task(transaction)
            alert.hide()

        undo_button = _button("되돌리기", "completeAction", undo)
        undo_button.setAccessibleName(f"{title} 완료 되돌리기")
        undo_button.setProperty("role", "undo")
        actions.addWidget(undo_button)
        actions.addWidget(_button("확인", "footerAction", alert.hide))
        layout.addLayout(actions)
        layout.invalidate()
        layout.activate()
        height = max(115, layout.totalHeightForWidth(_PANEL_WIDTH), layout.sizeHint().height() + 8)
        bottom = alert.geometry().bottom()
        alert.resize(_PANEL_WIDTH, height)
        alert.move(alert.x(), bottom - height + 1)
        QTimer.singleShot(12000, alert, lambda: alert.hide())  # the done card keeps its 되돌리기 as long as 변경 취소

    def _open_related(self, related):
        from PySide6.QtWidgets import QDialog, QListWidget, QListWidgetItem
        dialog = QDialog()
        dialog.setWindowTitle(f"관련 업무 {len(related)}건")
        layout = QVBoxLayout(dialog)
        rows = QListWidget()
        for ident, title in related:
            item = QListWidgetItem(title, rows)
            item.setData(Qt.ItemDataRole.UserRole, ident)
        rows.itemActivated.connect(lambda _: dialog.accept())
        layout.addWidget(rows)
        dialog.resize(440, 360)
        if dialog.exec() and rows.currentItem() and self._open_task:
            self._open_task(rows.currentItem().data(Qt.ItemDataRole.UserRole))

    def _open_tray_message(self, title, detail, task_id, snooze) -> None:
        box = QMessageBox()
        box.setWindowTitle("업무 알림")
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(title)
        if detail:
            box.setInformativeText(detail)
        detail_available = task_id is not None and self._open_task is not None
        dashboard = box.addButton("상세" if detail_available else "목록 보기", QMessageBox.ButtonRole.ActionRole)
        delay = box.addButton("알림 연기", QMessageBox.ButtonRole.ActionRole) if snooze else None
        complete = box.addButton("완료", QMessageBox.ButtonRole.ActionRole) if task_id is not None else None
        mute = box.addButton("이 업무 알림 끄기", QMessageBox.ButtonRole.ActionRole) if self._settings_store and task_id is not None else None
        close = box.addButton("닫기", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(close)
        box.exec()
        chosen = box.clickedButton()
        if chosen is dashboard:
            if detail_available:
                self._open_task(task_id)
            else:
                self._visit_dashboard()
        elif delay is not None and chosen is delay:
            snooze()
        elif mute is not None and chosen is mute:
            previous = self._mute_task(task_id)
            done = QMessageBox()
            done.setWindowTitle("업무 알림")
            done.setTextFormat(Qt.TextFormat.PlainText)
            done.setText(f"‘{title}’ 업무의 알림을 껐습니다.")
            done.setInformativeText("설정 › 알림 세부 › 업무별에서 다시 켤 수 있습니다.")
            undo = done.addButton("되돌리기", QMessageBox.ButtonRole.ActionRole)
            done.addButton("확인", QMessageBox.ButtonRole.AcceptRole)
            done.exec()
            if done.clickedButton() is undo:
                self._unmute_task(task_id, previous)
        elif complete is not None and chosen is complete:
            transaction = self._complete_task(task_id)
            if transaction and self._undo_task is not None:
                done = QMessageBox()
                done.setWindowTitle("업무 알림")
                done.setTextFormat(Qt.TextFormat.PlainText)
                done.setText(f"‘{title}’ 업무를 완료했습니다.")
                undo = done.addButton("되돌리기", QMessageBox.ButtonRole.ActionRole)
                done.addButton("확인", QMessageBox.ButtonRole.AcceptRole)
                done.exec()
                if done.clickedButton() is undo:
                    self._undo_task(transaction)


def _snapshot(path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    overlay = OverlayController(lambda: None, lambda: None, lambda _: None)
    overlay.update([
        {"id": 1, "title": "기자재 수리 견적 회신", "due": "2026-12-08", "status": "마감 초과"},
        {"id": 2, "title": "참여 교수 7명 확인서 취합", "due": "2026-12-09T16:00:00", "status": "알림 도달"},
        {"id": 3, "title": "교재 개발 결과보고서 제출", "due": "2026-12-15", "status": "할 일"},
        {"id": 4, "title": "강의실 변경 결재", "due": None, "status": "기다리는 중"},
    ])
    overlay.show()
    screen = overlay.header.screen()
    QCursor.setPos(screen.geometry().topLeft() + QPoint(8, 8))

    def capture() -> None:
        bounds = overlay.header.frameGeometry().united(overlay.body.frameGeometry())
        if sys.platform == "win32":
            area = QRect(bounds).translated(-screen.geometry().topLeft())
            image = screen.grabWindow(0, area.x(), area.y(), area.width(), area.height())
        else:
            image = QPixmap(bounds.size())
            image.fill(theme.color("bg"))
            with QPainter(image) as painter:
                painter.drawPixmap(0, 0, overlay.header.grab())
                painter.drawPixmap(0, overlay.header.height(), overlay.body.grab())
        path.parent.mkdir(parents=True, exist_ok=True)
        ok = not image.isNull() and image.width() >= 300 and image.height() >= 300 and image.save(str(path), "PNG")
        overlay.close()
        app.exit(0 if ok else 1)

    QTimer.singleShot(250, capture)
    if app.exec() != 0:
        raise RuntimeError("The overlay screenshot could not be saved.")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    _snapshot(parser.parse_args().snapshot)
