"""Monitor layout picture for 설정 › 일반 › 상시 패널 세부 (docs/ux/panel-placement/README.md, PP-10).

Every screen is drawn to scale at its place in the Windows desktop (negative and reversed coordinates included) with
its number, size and 주 모니터 marker. The panel is a small rectangle at its current spot. Clicking a screen moves the
panel there; clicking one of the four corner hotspots of a screen puts the panel at that corner of that screen.

Keyboard: Tab enters the picture; Left/Right choose the previous/next screen (left to right), Up/Down choose the screen
itself and then its corners; Enter or Space applies the choice. The accessible description tells what is chosen.
"""
from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QAccessible, QAccessibleEvent, QColor, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from .overlay_placement import ANCHOR_LABELS, Rect, ScreenInfo, screen_label

# Order the corners are visited with Up/Down (after the screen itself).
CORNER_ORDER = ("top-left", "top-right", "bottom-left", "bottom-right")
_MARGIN = 8
_HOTSPOT = 20


class MonitorMap(QWidget):
    chosen = Signal(int, str)  # index in the screens given to set_layout, corner ("" = the screen itself)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("prefs.monitorMap")
        self.setAccessibleName("모니터 배치")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumSize(260, 150)
        self.setFixedHeight(190)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._screens: tuple[ScreenInfo, ...] = ()
        self._panel_screen: int | None = None
        self._panel_rect: Rect | None = None
        self._anchor = ""
        self._cursor: tuple[int, str] = (0, "")
        self._refresh_text()

    # -- state ---------------------------------------------------------------------------------------------
    def set_layout(self, screens: Sequence[ScreenInfo], panel_screen: int | None, panel_rect: Rect | None,
                   anchor: str) -> None:
        """``panel_screen`` is an index into ``screens``; ``panel_rect`` is the panel in desktop coordinates."""
        screens = tuple(screens)
        changed = [(s.name, s.geometry, s.primary) for s in screens] != [(s.name, s.geometry, s.primary) for s in self._screens]
        self._screens, self._panel_screen, self._panel_rect, self._anchor = screens, panel_screen, panel_rect, anchor
        if changed or self._cursor[0] >= len(screens):
            self._cursor = (panel_screen if panel_screen is not None else 0, "")
        self._refresh_text()
        self.update()

    @property
    def cursor(self) -> tuple[int, str]:
        return self._cursor

    @property
    def screens(self) -> tuple[ScreenInfo, ...]:
        return self._screens

    def describe(self, index: int, corner: str) -> str:
        if not 0 <= index < len(self._screens):
            return "연결된 화면이 없습니다."
        label = screen_label(self._screens, self._screens[index])
        if corner:
            return f"{label}의 {ANCHOR_LABELS[corner]} 모서리"
        return f"{label}"

    def _refresh_text(self) -> None:
        index, corner = self._cursor
        what = self.describe(index, corner)
        if self._screens:
            action = "Enter로 이 모서리에 놓습니다." if corner else "Enter로 패널을 이 화면으로 옮깁니다."
            text = (f"{what} 선택됨. {action} 좌우 방향키로 화면, 위아래 방향키로 화면과 모서리를 고릅니다. "
                    f"패널은 {self.describe(self._panel_screen, self._anchor) if self._panel_screen is not None else '표시 안 됨'}에 있습니다.")
        else:
            text = what
        self.setAccessibleDescription(text)
        self.setToolTip(what)
        if self.hasFocus() or self.isVisible():
            try:
                QAccessible.updateAccessibility(QAccessibleEvent(self, QAccessible.Event.DescriptionChanged))
            except Exception:  # accessibility may be inactive
                pass

    # -- geometry ------------------------------------------------------------------------------------------
    def _bounds(self) -> Rect:
        left = min(s.geometry[0] for s in self._screens)
        top = min(s.geometry[1] for s in self._screens)
        right = max(s.geometry[0] + s.geometry[2] for s in self._screens)
        bottom = max(s.geometry[1] + s.geometry[3] for s in self._screens)
        return left, top, right - left, bottom - top

    def _scale(self) -> tuple[float, float, float]:
        left, top, width, height = self._bounds()
        room_x, room_y = max(1, self.width() - 2 * _MARGIN), max(1, self.height() - 2 * _MARGIN)
        scale = min(room_x / width, room_y / height)
        return scale, _MARGIN + (room_x - width * scale) / 2 - left * scale, _MARGIN + (room_y - height * scale) / 2 - top * scale

    def _map_rect(self, rect: Rect) -> QRectF:
        scale, offset_x, offset_y = self._scale()
        return QRectF(rect[0] * scale + offset_x, rect[1] * scale + offset_y, rect[2] * scale, rect[3] * scale)

    def screen_rect(self, index: int) -> QRect:
        x, y, w, h = self._map_rect(self._screens[index].geometry).getRect()
        return QRect(round(x) + 1, round(y) + 1, max(1, round(w) - 2), max(1, round(h) - 2))

    def corner_rect(self, index: int, anchor: str) -> QRect:
        box = self.screen_rect(index)
        size = max(8, min(_HOTSPOT, box.width() // 3, box.height() // 3))
        x = box.left() + 2 if anchor.endswith("left") else box.right() - size - 1
        y = box.top() + 2 if anchor.startswith("top") else box.bottom() - size - 1
        return QRect(x, y, size, size)

    def hit_test(self, point: QPoint) -> tuple[int, str] | None:
        for index in range(len(self._screens)):
            for anchor in CORNER_ORDER:
                if self.corner_rect(index, anchor).contains(point):
                    return index, anchor
        for index in range(len(self._screens)):
            if self.screen_rect(index).contains(point):
                return index, ""
        return None

    # -- painting ------------------------------------------------------------------------------------------
    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        painter.fillRect(self.rect(), palette.window())
        if not self._screens:
            painter.setPen(palette.windowText().color())
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "연결된 화면이 없습니다.")
            return
        accent = palette.highlight().color()
        ink = palette.text().color()
        outline = palette.mid().color()
        small = painter.font()
        small.setPointSizeF(max(7.0, small.pointSizeF() - 1))
        painter.setFont(small)
        for index, screen in enumerate(self._screens):
            box = self.screen_rect(index)
            painter.setPen(QPen(outline, 1.5))
            painter.setBrush(palette.base())
            painter.drawRoundedRect(box, 3, 3)
            hotspot = max(8, min(_HOTSPOT, box.width() // 3, box.height() // 3))
            painter.setPen(ink)
            text_box = box.adjusted(hotspot + 2, 2, -hotspot - 2, -2)
            label = screen_label(self._screens, screen).replace(" · ", "\n", 1)
            painter.drawText(text_box, int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), label)
        if self._panel_rect is not None and self._panel_screen is not None:
            marker = self._map_rect(self._panel_rect)
            marker = QRectF(marker.x(), marker.y(), max(8.0, marker.width()), max(10.0, marker.height()))
            painter.setPen(QPen(palette.highlightedText().color(), 1))
            fill = QColor(accent)
            fill.setAlpha(190)
            painter.setBrush(fill)
            painter.drawRect(marker)
        for index in range(len(self._screens)):
            for anchor in CORNER_ORDER:
                spot = self.corner_rect(index, anchor)
                active = index == self._panel_screen and anchor == self._anchor
                painter.setPen(QPen(accent if active else outline, 1))
                fill = QColor(accent) if active else QColor(palette.button().color())
                painter.setBrush(fill)
                painter.drawRoundedRect(spot, 2, 2)
        if self.hasFocus():
            index, corner = self._cursor
            target = self.corner_rect(index, corner) if corner else self.screen_rect(index)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(ink, 2, Qt.PenStyle.DashLine))
            painter.drawRect(target.adjusted(-2, -2, 2, 2) if corner else target.adjusted(2, 2, -2, -2))

    # -- input ---------------------------------------------------------------------------------------------
    def _order(self) -> list[int]:
        """Screen indexes from left to right, then top to bottom."""
        return sorted(range(len(self._screens)), key=lambda i: (self._screens[i].geometry[0], self._screens[i].geometry[1]))

    def move_cursor(self, key: int) -> bool:
        if not self._screens:
            return False
        index, corner = self._cursor
        order = self._order()
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            position = order.index(index) + (-1 if key == Qt.Key.Key_Left else 1)
            if not 0 <= position < len(order):
                return True  # at the end: stay
            index = order[position]
        else:
            steps = ("", *CORNER_ORDER)
            position = steps.index(corner) + (-1 if key == Qt.Key.Key_Up else 1)
            if not 0 <= position < len(steps):
                return True
            corner = steps[position]
        self._cursor = (index, corner)
        self._refresh_text()
        self.update()
        return True

    def apply_cursor(self) -> None:
        if self._screens:
            self.chosen.emit(*self._cursor)

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
            if self.move_cursor(key):
                event.accept()
                return
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.apply_cursor()
            event.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            hit = self.hit_test(event.position().toPoint())
            if hit is not None:
                self._cursor = hit
                self.setFocus(Qt.FocusReason.MouseFocusReason)
                self._refresh_text()
                self.update()
                self.chosen.emit(*hit)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        hit = self.hit_test(event.position().toPoint())
        self.setCursor(Qt.CursorShape.PointingHandCursor if hit is not None else Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)
        self._refresh_text()
        self.update()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self.update()
