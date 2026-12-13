"""Startup loading window (splash): a rounded card with a spinner ring and one line naming the current task.

The look follows the theme, not the edition (the Chorong theme: sparkly gradient card with twinkling stars; every
other theme: a clean card painted in that theme's colors, light or dark). The pill still names the edition.
Everything is painted by hand. On Windows the frames are drawn and shown by a thread of their own in a native layered
window (``_LayeredWindow``), because the Qt thread is busy building the main window for seconds and a Qt timer would
not fire until it is done: the ring would stand still at each step. Elsewhere (tests) a ~60 fps Qt timer repaints the
widget itself. The window never takes focus and is hidden around modal dialogs (``suspended``) so it can neither cover
nor block them. ``SCHEDULEHELPER_NO_SPLASH=1`` turns it off.
"""

import math
import os
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QFont, QFontMetricsF, QGuiApplication, QIcon, QImage,
                           QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient)
from PySide6.QtWidgets import QApplication, QWidget

from . import edition as editions
from . import theme

TITLE = "업무 비서 시작 중"
OBJECT_NAME = "StartupSplash"
DONE_TEXT = "준비가 끝났습니다"
CARD_W, CARD_H, RADIUS, MARGIN = 340, 212, 16, 48
RING_CENTER = QPointF(CARD_W / 2, 110)
FONTS = ["Malgun Gothic", "맑은 고딕", "Segoe UI"]
# star: x, y (top-left in the 76px ring box), size, colour; dust: x, y in percent of the card
# (the colour is an index into theme.SPARKLE: pink, amber, blue, violet)
STARS = [(-16, -6, 16, 1), (70, -12, 13, 0), (90, 30, 18, 2), (74, 74, 12, 3),
         (-12, 70, 14, 0), (-30, 30, 11, 1), (30, -30, 10, 2)]
DUST = [(6, 20), (92, 30), (8, 78), (94, 70), (50, 4), (80, 94), (20, 96)]
ICON = Path(__file__).parent / "assets" / "calendar.ico"


def enabled() -> bool:
    return os.environ.get("SCHEDULEHELPER_NO_SPLASH", "").strip().lower() not in ("1", "true", "yes", "on")


def _clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


def _wave(t, period, delay=0.0):
    """0..1..0 ease-in-out cycle (the mockup's 0%/50%/100% keyframes)."""
    return (1 - math.cos(2 * math.pi * ((t + delay) / period))) / 2


def _spark(index):
    return theme.SPARKLE[index]


def _color(value, alpha=1.0):
    color = QColor(theme.hex_(value) if value in theme.TOKENS else value)
    color.setAlphaF(_clamp(alpha))
    return color


def _star_path():
    path = QPainterPath(QPointF(12, 0))
    for c1, c2, end in (((12.8, 7.5), (16.5, 11.2), (24, 12)), ((16.5, 12.8), (12.8, 16.5), (12, 24)),
                        ((11.2, 16.5), (7.5, 12.8), (0, 12)), ((7.5, 11.2), (11.2, 7.5), (12, 0))):
        path.cubicTo(QPointF(*c1), QPointF(*c2), QPointF(*end))
    path.translate(-12, -12)
    return path


STAR = _star_path()


class StartupSplash(QWidget):
    closed = Signal()
    HOLD = 0.55  # seconds from finish() until the fade starts (check animation + a short hold)
    FADE = 0.35

    def __init__(self, edition=None):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
                         | Qt.NoDropShadowWindowHint)
        self.edition = edition or editions.current()
        self.chorong = theme.current_key() == "chorong"  # the look follows the theme; the edition only names the pill
        self.setObjectName(OBJECT_NAME)
        self.setWindowTitle(TITLE)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFixedSize(CARD_W + 2 * MARGIN, CARD_H + 2 * MARGIN)
        self.text = ""
        self._done_at = None  # animation time at which finish() was called
        self._on_done = None
        self._closed = False
        self._frozen = None
        self._t0 = time.perf_counter()
        screen = QGuiApplication.primaryScreen()
        self._ratio = screen.devicePixelRatio() if screen is not None else 1.0  # read here: the frame thread draws with it
        self._icon = QIcon(str(ICON)).pixmap(28, 28).toImage()  # a QImage: a QPixmap may not be used off the Qt thread
        self._shadow = self._shadow_image()
        self._native = _LayeredWindow.create(self)
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(16 if self._native is None else 50)  # native: only watches for the end of the fade
        self._timer.timeout.connect(self._tick)
        theme.bus().changed.connect(self._theme_changed)
        self._center()

    # -- public API -------------------------------------------------------------------------------------------------
    def shown(self):
        """Whether the loading window is on screen (the native window on Windows, the widget elsewhere)."""
        if self._native is not None:
            return self._native.visible
        return self.isVisible()

    def _show(self):
        if self._native is not None:
            self._native.show()
        else:
            self.show()

    def _hide(self):
        if self._native is not None:
            self._native.hide()
        else:
            self.hide()

    def show_step(self, text):
        """Name the current task and paint it right away (the caller usually blocks the event loop afterwards)."""
        self.text = text
        if self._native is None and self.isVisible():
            self.repaint()
            QApplication.processEvents()

    def start(self):
        self._center()
        self._show()
        self._timer.start()
        if self._native is None:
            self.repaint()
            QApplication.processEvents()

    def finish(self, on_done=None):
        if self._closed:
            if on_done:
                on_done()
            return
        self._on_done = on_done
        if self._done_at is None:
            self._done_at = self._now()
            self.text = DONE_TEXT
            if not self._timer.isActive() and self.shown():
                self._timer.start()

    @contextmanager
    def suspend(self):
        """Hide the splash while a modal dialog runs, then bring it back (never activated)."""
        was_visible = self.shown() and not self._closed
        if was_visible:
            self._timer.stop()
            self._hide()
        try:
            yield
        finally:
            if was_visible and not self._closed:
                self._show()
                self._timer.start()

    def dispose(self):
        """Close at once, finished or not; safe to call twice."""
        self._timer.stop()
        if self._closed:
            return
        self._closed = True
        if self._native is not None:
            self._native.close()
        self.hide()
        self.close()
        callback, self._on_done = self._on_done, None
        self.closed.emit()
        if callback:
            callback()

    def freeze(self, seconds):
        """Stop the timer and show the animation at a fixed time (tests, evidence images)."""
        self._timer.stop()
        self._frozen = seconds
        self.update()

    # -- timing -----------------------------------------------------------------------------------------------------
    def _now(self):
        return self._frozen if self._frozen is not None else time.perf_counter() - self._t0

    def _opacity(self, t):
        """1 until the hold after finish() is over, then down to 0 over FADE seconds."""
        if self._done_at is None:
            return 1.0
        late = t - self._done_at - self.HOLD
        return 1 - _clamp(late / self.FADE) if late > 0 else 1.0

    def _tick(self):
        t = self._now()
        if self._native is not None and self._native.failed:  # the frame thread gave up: fall back to the Qt widget
            self._native = None
            self._timer.setInterval(16)
            if not self._closed:
                self.show()
        if self._done_at is not None:
            if t - self._done_at - self.HOLD >= self.FADE:
                self.dispose()
                return
            if self._native is None:
                self.setWindowOpacity(self._opacity(t))
        if self._native is None:
            self.update()

    def _center(self):
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            self.move(screen.availableGeometry().center() - self.rect().center())

    def _theme_changed(self):
        self._shadow = self._shadow_image()  # swapped in whole: the frame thread may be drawing the old one
        self.update()

    def closeEvent(self, event):
        self._timer.stop()
        super().closeEvent(event)

    # -- painting ---------------------------------------------------------------------------------------------------
    def _shadow_image(self):
        ratio = self._ratio
        width, height = CARD_W + 2 * MARGIN, CARD_H + 2 * MARGIN
        image = QImage(math.ceil(width * ratio), math.ceil(height * ratio), QImage.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(ratio)
        image.fill(0)
        if self.chorong:
            layers = [(14, 44, theme.mix("accent", "shadow", .45), .32 + (.2 if self._dark() else 0)),
                      (0, 34, _spark(0), .3 if self._dark() else .45)]
        else:
            layers = [(14, 40, theme.hex_("shadow") if self._dark() else theme.mix("shadow", "ink_strong", .85), .28 + (.3 if self._dark() else 0))]
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing)
        for dy, blur, color, alpha in layers:
            half = blur / 2
            layer = QImage(image.size(), QImage.Format_ARGB32_Premultiplied)
            layer.setDevicePixelRatio(ratio)
            layer.fill(0)
            lp = QPainter(layer)
            lp.setRenderHint(QPainter.Antialiasing)
            lp.setCompositionMode(QPainter.CompositionMode_Source)
            lp.setPen(Qt.NoPen)
            d = half
            while d >= -half:  # outermost first; each inner layer overwrites with a higher alpha (smoothstep falloff)
                k = _clamp((half - d) / blur)
                lp.setBrush(_color(color, alpha * k * k * (3 - 2 * k)))
                lp.drawRoundedRect(QRectF(MARGIN - d, MARGIN + dy - d, CARD_W + 2 * d, CARD_H + 2 * d), RADIUS + d, RADIUS + d)
                d -= .5
            lp.end()
            painter.drawImage(0, 0, layer)
        painter.end()
        return image

    @staticmethod
    def _dark():
        return theme.current_mode() == "dark"

    def _tint(self, color, amount):
        """The card surface with a faint wash of a sparkle colour (stronger on the dark surface)."""
        return theme.mix("surface", color, amount * (2.2 if self._dark() else 1))

    def _font(self, size, bold=False):
        font = QFont()
        font.setFamilies(FONTS)
        font.setPixelSize(size)
        font.setBold(bold)
        return font

    def paintEvent(self, event):
        painter = QPainter(self)
        self._paint_frame(painter, self._now())
        painter.end()

    def frame_image(self, t):
        """One whole frame at the screen's pixel ratio (the frame thread calls this; nothing here touches a QWidget)."""
        image = QImage(self._shadow.size(), QImage.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(self._ratio)
        image.fill(0)
        painter = QPainter(image)
        self._paint_frame(painter, t)
        painter.end()
        return image

    def _paint_frame(self, painter, t):
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
        painter.drawImage(0, 0, self._shadow)
        painter.translate(MARGIN, MARGIN)
        self._paint_card(painter, t)

    def _paint_card(self, p, t):
        done = 0.0 if self._done_at is None else max(0.0, t - self._done_at)
        card = QRectF(0, 0, CARD_W, CARD_H)
        if self.chorong:
            direction = QPointF(math.sin(math.radians(160)), -math.cos(math.radians(160)))
            half = (CARD_W * abs(direction.x()) + CARD_H * abs(direction.y())) / 2
            middle = card.center()
            fill = QLinearGradient(middle - direction * half, middle + direction * half)
            for stop, color in ((0, self._tint(_spark(0), .04)), (.55, self._tint(_spark(3), .06)), (1, self._tint(_spark(2), .09))):
                fill.setColorAt(stop, QColor(color))
            p.setBrush(QBrush(fill))
            p.setPen(QPen(_color(theme.mix("line", _spark(3), .3), .8), 1))
        else:
            p.setBrush(theme.color("surface"))
            p.setPen(QPen(_color("line") if self._dark() else _color("ink_strong", .08), 1))
        p.drawRoundedRect(card.adjusted(.5, .5, -.5, -.5), RADIUS, RADIUS)
        if self.chorong:
            self._paint_dust(p, t)
        self._paint_header(p)
        self._paint_ring(p, t, done)
        if self.chorong:
            self._paint_stars(p, t, done)
        self._paint_message(p, t)

    def _paint_header(self, p):
        cy = 18 + 14
        if self.chorong:
            self._paint_chorong_icon(p, QRectF(22, 18, 28, 28))
        else:
            p.drawImage(QRectF(22, 18, 28, 28), self._icon)
        font = self._font(17, True)
        metrics = QFontMetricsF(font)
        x = 22 + 28 + 9
        baseline = cy + (metrics.ascent() - metrics.descent()) / 2
        if self.chorong:
            width = metrics.horizontalAdvance("업무 비서")
            gradient = QLinearGradient(x, 0, x + width, 0)
            stops = ((0, theme.mix("primary", "primary_ink", .3)), (.6, theme.hex_("focus")), (1, theme.hex_("info_line"))) \
                if self._dark() else ((0, theme.hex_("primary")), (.6, theme.hex_("accent")), (1, theme.hex_("info_line")))
            for stop, color in stops:
                gradient.setColorAt(stop, QColor(color))
            path = QPainterPath()
            path.addText(x, baseline, font, "업무 비서")
            p.fillPath(path, QBrush(gradient))
        else:
            p.setFont(font)
            p.setPen(theme.color("ink_strong"))
            p.drawText(QPointF(x, baseline), "업무 비서")
        label = ("✦ " if self.chorong else "") + editions.label(self.edition)
        pill_font = self._font(11, True)
        width = QFontMetricsF(pill_font).horizontalAdvance(label) + 16
        pill = QRectF(CARD_W - 22 - width, cy - 10.5, width, 21)
        p.setPen(Qt.NoPen)
        if self.chorong:
            for grow, alpha in ((3, .08), (2, .12), (1, .18)):
                p.setBrush(_color(_spark(0), alpha))
                p.drawRoundedRect(pill.adjusted(-grow, -grow, grow, grow), 10.5 + grow, 10.5 + grow)
            gradient = QLinearGradient(pill.topLeft(), pill.topRight())
            gradient.setColorAt(0, QColor(_spark(0)))
            gradient.setColorAt(1, QColor(_spark(3)))
            p.setBrush(QBrush(gradient))
        else:
            p.setBrush(theme.color("chip_bg"))
        p.drawRoundedRect(pill, 10.5, 10.5)
        p.setFont(pill_font)
        p.setPen(theme.color("primary_ink" if self.chorong else "chip_ink"))
        p.drawText(pill, Qt.AlignCenter, label)

    def _paint_chorong_icon(self, p, rect):
        p.save()
        p.translate(rect.topLeft())
        p.scale(rect.width() / 40, rect.height() / 40)
        gradient = QLinearGradient(0, 0, 40, 40)
        for stop, color in ((0, _spark(0)), (.55, _spark(3)), (1, _spark(2))):
            gradient.setColorAt(stop, QColor(color))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(gradient))
        p.drawRoundedRect(QRectF(0, 0, 40, 40), 11, 11)
        p.setBrush(theme.color("primary_ink"))
        p.drawRoundedRect(QRectF(9, 11, 22, 20), 3, 3)
        p.setBrush(QColor(theme.mix(_spark(0), "primary_ink", .75)))
        p.drawRoundedRect(QRectF(9, 11, 22, 5), 2, 2)
        p.setBrush(theme.color("primary_ink"))
        p.drawRoundedRect(QRectF(13, 8, 2.5, 6), 1.2, 1.2)
        p.drawRoundedRect(QRectF(24.5, 8, 2.5, 6), 1.2, 1.2)
        pen = QPen(QColor(theme.mix(_spark(0), "primary", .6)), 2.6)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPolyline([QPointF(14.5, 23.5), QPointF(18.1, 26.9), QPointF(25.5, 19.5)])
        p.restore()

    def _paint_ring(self, p, t, done):
        c = RING_CENTER
        radius = 35.5  # centre line of the 5px ring (outer radius 38)
        box = QRectF(c.x() - radius, c.y() - radius, 2 * radius, 2 * radius)
        ring_alpha = 1 - _clamp(done / .2)
        angle = (t / (1.3 if self.chorong else 1.0)) % 1 * 360  # clockwise degrees
        if self.chorong:
            glow = .5 + .5 * _wave(t, 1.8)
            scale = .9 + .16 * _wave(t, 1.8)
            gradient = QRadialGradient(c, 30 * scale / .7)
            glow_color = theme.mix(_spark(0), "primary_ink", .55)
            gradient.setColorAt(0, _color(glow_color, .95 * glow if not self._dark() else .6 * glow))
            gradient.setColorAt(.7, _color(glow_color, 0))
            gradient.setColorAt(1, _color(glow_color, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(gradient))
            p.drawEllipse(c, 30 * scale / .7, 30 * scale / .7)
        track = QPen(QColor(theme.mix("line_soft", _spark(3), .12) if self.chorong else theme.hex_("line_soft")), 5)
        p.setPen(track)
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(box)
        if ring_alpha > 0:
            p.setOpacity(ring_alpha)
            if self.chorong:
                self._paint_comet(p, box, c, radius, angle)
            else:
                pen = QPen(theme.color("primary"), 5)
                pen.setCapStyle(Qt.FlatCap)
                p.setPen(pen)
                p.drawArc(box, int((135 - angle) * 16), -180 * 16)
            p.setOpacity(1)
        if done > 0:
            self._paint_check(p, c, _clamp(done / .3))

    def _paint_comet(self, p, box, c, radius, angle):
        def gradient(alpha):
            g = QConicalGradient(c, 90 - angle)  # Qt runs counter-clockwise; the opaque end sits at the seam
            for stop, color, a in ((0, _spark(3), 1), (1 - 300 / 360, _spark(2), 1), (1 - 200 / 360, _spark(1), 1),
                                   (1 - 90 / 360, _spark(0), 1), (1, _spark(0), 0)):
                g.setColorAt(stop, _color(color, a * alpha))
            return g

        for width, alpha in ((10, .18), (8, .25), (5, 1)):
            pen = QPen(QBrush(gradient(alpha)), width)
            pen.setCapStyle(Qt.FlatCap)
            p.setPen(pen)
            p.drawEllipse(box)
        head = c + QPointF(math.sin(math.radians(angle)), -math.cos(math.radians(angle))) * 33.5
        p.setPen(Qt.NoPen)
        for r, color, alpha in ((16, _spark(3), .12), (11, _spark(3), .2), (8, theme.mix(_spark(0), "primary_ink", .55), .45)):
            p.setBrush(_color(color, alpha))
            p.drawEllipse(head, r * .75, r * .75)
        p.setBrush(theme.color("primary_ink"))
        p.drawEllipse(head, 5.5, 5.5)

    def _paint_check(self, p, c, progress):
        k = .6 + .4 * (1 - (1 - progress) ** 3)
        p.save()
        p.setOpacity(progress)
        p.translate(c)
        p.scale(k, k)
        if self.chorong:
            halo = QRadialGradient(QPointF(0, 0), 56)
            halo.setColorAt(38 / 56, _color(_spark(0), .55))
            halo.setColorAt(1, _color(_spark(0), 0))
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(halo))
            p.drawEllipse(QPointF(0, 0), 56, 56)
            fill = QLinearGradient(-38, -38, 38, 38)
            fill.setColorAt(0, QColor(_spark(0)))
            fill.setColorAt(1, QColor(_spark(3)))
            p.setBrush(QBrush(fill))
        else:
            p.setPen(Qt.NoPen)
            p.setBrush(theme.color("success_line"))
        p.drawEllipse(QPointF(0, 0), 38, 38)
        pen = QPen(theme.color("primary_ink"), 2.8 * 40 / 24)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        s = 40 / 24
        p.drawPolyline([QPointF((6 - 12) * s, (12.5 - 12) * s), QPointF((10 - 12) * s, (16.3 - 12) * s),
                        QPointF((18 - 12) * s, (8.3 - 12) * s)])
        p.restore()

    def _paint_stars(self, p, t, done):
        origin = QPointF(RING_CENTER.x() - 38, RING_CENTER.y() - 38)
        p.setPen(Qt.NoPen)
        for i, (x, y, size, index) in enumerate(STARS):
            color = _spark(index)
            period = 1.5 + (i % 3) * .45
            u = _wave(t, period, i * .37)
            opacity, scale, rotation = .3 + .7 * u, .5 + .5 * u, 45 * u
            dx = dy = 0.0
            if self._done_at is not None:  # burst: fly outwards, grow, spin and fade (0.7s ease-out)
                b = _clamp(done / .7)
                b = 1 - (1 - b) ** 2
                opacity, scale, rotation = 1 - b, 1 + .6 * b, 90 * b
                dx, dy = (x - 30) * .6 * b, (y - 30) * .6 * b
            if opacity <= 0:
                continue
            centre = origin + QPointF(x + size / 2 + dx, y + size / 2 + dy)
            halo = QRadialGradient(centre, size * scale * .9)
            halo.setColorAt(0, _color(color, .45 * opacity))
            halo.setColorAt(1, _color(color, 0))
            p.setOpacity(1)
            p.setBrush(QBrush(halo))
            p.drawEllipse(centre, size * scale * .9, size * scale * .9)
            p.save()
            p.setOpacity(opacity)
            p.translate(centre)
            p.rotate(rotation)
            p.scale(size * scale / 24, size * scale / 24)
            p.setBrush(QColor(color))
            p.drawPath(STAR)
            p.restore()
        p.setOpacity(1)

    def _paint_dust(self, p, t):
        p.setPen(Qt.NoPen)
        for i, (x, y) in enumerate(DUST):
            u = _wave(t, 2.2 + (i % 3) * .5, i * .6)
            centre = QPointF(CARD_W * x / 100 + 2, CARD_H * y / 100 + 2 + 6 - 16 * u)
            halo = QRadialGradient(centre, 9)
            halo.setColorAt(0, _color(_spark(0), .75 * u))
            halo.setColorAt(1, _color(_spark(0), 0))
            p.setBrush(QBrush(halo))
            p.drawEllipse(centre, 9, 9)
            p.setBrush(_color("primary_ink", u))
            p.drawEllipse(centre, 2, 2)

    def _paint_message(self, p, t):
        font = self._font(15)
        p.setFont(font)
        rect = QRectF(0, 166, CARD_W, 22)
        if not self.chorong:
            p.setPen(theme.color("chip_ink"))
            p.drawText(rect, Qt.AlignCenter, self.text)
            return
        width = QFontMetricsF(font).horizontalAdvance(self.text)
        offset = -1.5 * width + 3.75 * width * ((t / 2.2) % 1)  # background-position 100% -> -150% of a 250% gradient
        gradient = QLinearGradient(rect.center().x() - width / 2 + offset, 0, rect.center().x() - width / 2 + offset + 2.5 * width, 0)
        base = theme.color("ink_muted")
        shine = QColor(_spark(0) if self._dark() else theme.hex_("primary"))
        for stop, color in ((0, base), (.4, base), (.5, shine), (.6, base), (1, base)):
            gradient.setColorAt(stop, color)
        p.setPen(QPen(QBrush(gradient), 1))
        p.drawText(rect, Qt.AlignCenter, self.text)


class _LayeredWindow:
    """The loading window on Windows: a per-pixel-alpha Win32 window that a thread of its own creates, draws and serves.

    The window belongs to that thread, so its messages are handled and its frames keep coming while the Qt thread is
    busy for seconds building the main window. The Qt thread only flips ``visible`` and reads ``failed``; the frames
    come from ``StartupSplash.frame_image`` (QPainter on a QImage, which Qt allows off its GUI thread).
    """

    FRAME = 1 / 50  # seconds between frames; leaves the busy Qt thread most of the interpreter
    CLASS_NAME = "ScheduleHelperStartupSplash"

    def __init__(self, splash):
        self.splash = splash
        self.visible = False  # wanted state, set by the Qt thread
        self.failed = False
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._error = None
        self._hwnd = None
        self._api = None
        self._thread = threading.Thread(target=self._run, name="startup-splash", daemon=True)

    @classmethod
    def create(cls, splash):
        """The native window on Windows, or None (other systems, ``SCHEDULEHELPER_SPLASH_QT=1``, or it failed)."""
        if sys.platform != "win32" or os.environ.get("SCHEDULEHELPER_SPLASH_QT", "").strip() in ("1", "true", "yes"):
            return None
        window = cls(splash)
        window._thread.start()
        if not window._ready.wait(3) or window._error is not None:
            window.close()
            return None
        return window

    def show(self):
        self.visible = True
        self._wake()

    def hide(self):
        self.visible = False
        self._wake()

    def close(self):
        self.visible = False
        self._stop.set()
        self._wake()
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(2)

    def _wake(self):
        hwnd, api = self._hwnd, self._api
        if hwnd and api is not None:
            api.wake(hwnd)

    # -- frame thread -----------------------------------------------------------------------------------------------
    def _run(self):
        try:
            api = _Win32()
            hwnd = api.create_window(self.CLASS_NAME, TITLE)
        except Exception as error:  # noqa: BLE001 - any failure means "use the Qt widget instead"
            self._error = error
            self._ready.set()
            return
        self._api, self._hwnd = api, hwnd
        self._ready.set()
        on_screen = False
        try:
            while not self._stop.is_set():
                api.pump()
                if self._stop.is_set():
                    break
                started = time.perf_counter()
                if self.visible:
                    t = self.splash._now()
                    api.present(hwnd, self.splash.frame_image(t), self.splash._opacity(t))
                    if not on_screen:
                        api.show(hwnd)
                        on_screen = True
                elif on_screen:
                    api.hide(hwnd)
                    on_screen = False
                api.wait(max(0.001, self.FRAME - (time.perf_counter() - started)))
        except Exception:  # noqa: BLE001
            self.failed = True
        finally:
            self._hwnd = None
            api.destroy(hwnd, self.CLASS_NAME)


class _Win32:
    """The few user32/gdi32 calls the layered loading window needs, with 64-bit-safe signatures."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes as w

        self.ctypes, self.w = ctypes, w
        user32, gdi32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("gdi32")
        kernel32 = ctypes.WinDLL("kernel32")
        self.user32, self.gdi32 = user32, gdi32
        LRESULT = ctypes.c_ssize_t
        self.WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [("cbSize", w.UINT), ("style", w.UINT), ("lpfnWndProc", self.WNDPROC), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", w.HINSTANCE), ("hIcon", w.HICON),
                        ("hCursor", w.HANDLE), ("hbrBackground", w.HBRUSH), ("lpszMenuName", w.LPCWSTR),
                        ("lpszClassName", w.LPCWSTR), ("hIconSm", w.HICON)]

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG), ("biPlanes", w.WORD),
                        ("biBitCount", w.WORD), ("biCompression", w.DWORD), ("biSizeImage", w.DWORD),
                        ("biXPelsPerMeter", w.LONG), ("biYPelsPerMeter", w.LONG), ("biClrUsed", w.DWORD),
                        ("biClrImportant", w.DWORD)]

        class BLENDFUNCTION(ctypes.Structure):
            _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                        ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]

        self.WNDCLASSEXW, self.BITMAPINFOHEADER, self.BLENDFUNCTION = WNDCLASSEXW, BITMAPINFOHEADER, BLENDFUNCTION
        kernel32.GetModuleHandleW.restype = w.HMODULE
        kernel32.GetModuleHandleW.argtypes = [w.LPCWSTR]
        self.hinstance = kernel32.GetModuleHandleW(None)
        sig = [
            (user32.DefWindowProcW, LRESULT, [w.HWND, w.UINT, w.WPARAM, w.LPARAM]),
            (user32.RegisterClassExW, w.ATOM, [ctypes.POINTER(WNDCLASSEXW)]),
            (user32.UnregisterClassW, w.BOOL, [w.LPCWSTR, w.HINSTANCE]),
            (user32.CreateWindowExW, w.HWND, [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
                                              ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]),
            (user32.DestroyWindow, w.BOOL, [w.HWND]),
            (user32.ShowWindow, w.BOOL, [w.HWND, ctypes.c_int]),
            (user32.SetWindowPos, w.BOOL, [w.HWND, w.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.UINT]),
            (user32.PeekMessageW, w.BOOL, [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT]),
            (user32.TranslateMessage, w.BOOL, [ctypes.POINTER(w.MSG)]),
            (user32.DispatchMessageW, LRESULT, [ctypes.POINTER(w.MSG)]),
            (user32.MsgWaitForMultipleObjects, w.DWORD, [w.DWORD, w.LPVOID, w.BOOL, w.DWORD, w.DWORD]),
            (user32.PostMessageW, w.BOOL, [w.HWND, w.UINT, w.WPARAM, w.LPARAM]),
            (user32.SystemParametersInfoW, w.BOOL, [w.UINT, w.UINT, w.LPVOID, w.UINT]),
            (user32.GetDC, w.HDC, [w.HWND]),
            (user32.ReleaseDC, ctypes.c_int, [w.HWND, w.HDC]),
            (user32.UpdateLayeredWindow, w.BOOL, [w.HWND, w.HDC, ctypes.POINTER(w.POINT), ctypes.POINTER(w.SIZE), w.HDC,
                                                  ctypes.POINTER(w.POINT), w.COLORREF, ctypes.POINTER(BLENDFUNCTION), w.DWORD]),
            (gdi32.CreateCompatibleDC, w.HDC, [w.HDC]),
            (gdi32.DeleteDC, w.BOOL, [w.HDC]),
            (gdi32.CreateDIBSection, w.HBITMAP, [w.HDC, ctypes.POINTER(BITMAPINFOHEADER), w.UINT,
                                                 ctypes.POINTER(ctypes.c_void_p), w.HANDLE, w.DWORD]),
            (gdi32.SelectObject, w.HGDIOBJ, [w.HDC, w.HGDIOBJ]),
            (gdi32.DeleteObject, w.BOOL, [w.HGDIOBJ]),
        ]
        for function, restype, argtypes in sig:
            function.restype, function.argtypes = restype, argtypes
        self._wndproc = self.WNDPROC(("DefWindowProcW", user32))  # straight to Windows: no Python on window messages
        self._bitmap = None  # (size, hbitmap, bits pointer, memory dc)

    def create_window(self, class_name, title):
        ctypes = self.ctypes
        wc = self.WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(self.WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = self.hinstance
        wc.lpszClassName = class_name
        self.user32.RegisterClassExW(ctypes.byref(wc))  # 0 when an earlier splash left it registered: still usable
        ex_style = 0x00080000 | 0x00000080 | 0x00000008 | 0x08000000  # LAYERED | TOOLWINDOW | TOPMOST | NOACTIVATE
        hwnd = self.user32.CreateWindowExW(ex_style, class_name, title, 0x80000000, 0, 0, 1, 1,  # WS_POPUP
                                           None, None, self.hinstance, None)
        if not hwnd:
            raise OSError(ctypes.get_last_error() or "CreateWindowExW failed")
        return hwnd

    def present(self, hwnd, image, opacity):
        """Put one premultiplied ARGB frame on the window, centred on the primary work area, at the given opacity."""
        ctypes, w = self.ctypes, self.w
        width, height = image.width(), image.height()
        if self._bitmap is None or self._bitmap[0] != (width, height):
            self._free_bitmap()
            header = self.BITMAPINFOHEADER(ctypes.sizeof(self.BITMAPINFOHEADER), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
            bits = ctypes.c_void_p()
            screen = self.user32.GetDC(None)
            memory = self.gdi32.CreateCompatibleDC(screen)
            self.user32.ReleaseDC(None, screen)
            bitmap = self.gdi32.CreateDIBSection(memory, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
            if not bitmap or not bits.value:
                self.gdi32.DeleteDC(memory)
                raise OSError("CreateDIBSection failed")
            old = self.gdi32.SelectObject(memory, bitmap)
            self._bitmap = ((width, height), bitmap, bits.value, memory, old)
        _size, _bitmap, bits, memory, _old = self._bitmap
        # Qt's ARGB32_Premultiplied is B,G,R,A in memory on little-endian Windows: exactly what the layered window takes
        data = bytes(image.constBits())
        ctypes.memmove(bits, data, min(len(data), width * height * 4))
        area = w.RECT()
        if not self.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(area), 0):  # SPI_GETWORKAREA, physical pixels
            area.left, area.top, area.right, area.bottom = 0, 0, width, height
        position = w.POINT((area.left + area.right - width) // 2, (area.top + area.bottom - height) // 2)
        size, origin = w.SIZE(width, height), w.POINT(0, 0)
        blend = self.BLENDFUNCTION(0, 0, round(255 * _clamp(opacity)), 1)  # AC_SRC_OVER, per-pixel AC_SRC_ALPHA
        screen = self.user32.GetDC(None)
        try:
            if not self.user32.UpdateLayeredWindow(hwnd, screen, ctypes.byref(position), ctypes.byref(size), memory,
                                                   ctypes.byref(origin), 0, ctypes.byref(blend), 2):  # ULW_ALPHA
                raise OSError("UpdateLayeredWindow failed")
        finally:
            self.user32.ReleaseDC(None, screen)

    def show(self, hwnd):
        self.user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
        topmost = self.ctypes.c_void_p(-1 & ((1 << (8 * self.ctypes.sizeof(self.ctypes.c_void_p))) - 1))  # HWND_TOPMOST
        self.user32.SetWindowPos(hwnd, topmost, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)  # TOPMOST; NOSIZE|NOMOVE|NOACTIVATE

    def hide(self, hwnd):
        self.user32.ShowWindow(hwnd, 0)  # SW_HIDE

    def pump(self):
        msg = self.w.MSG()
        while self.user32.PeekMessageW(self.ctypes.byref(msg), None, 0, 0, 1):  # PM_REMOVE
            self.user32.TranslateMessage(self.ctypes.byref(msg))
            self.user32.DispatchMessageW(self.ctypes.byref(msg))

    def wake(self, hwnd):
        """From any thread: end the frame thread's wait now (a posted WM_USER)."""
        self.user32.PostMessageW(hwnd, 0x0400, 0, 0)

    def wait(self, seconds):
        self.user32.MsgWaitForMultipleObjects(0, None, False, max(1, int(seconds * 1000)), 0x04FF)  # QS_ALLINPUT

    def _free_bitmap(self):
        if self._bitmap is not None:
            _size, bitmap, _bits, memory, old = self._bitmap
            self.gdi32.SelectObject(memory, old)
            self.gdi32.DeleteObject(bitmap)
            self.gdi32.DeleteDC(memory)
            self._bitmap = None

    def destroy(self, hwnd, class_name):
        self._free_bitmap()
        self.user32.DestroyWindow(hwnd)
        self.user32.UnregisterClassW(class_name, self.hinstance)


_current = None


def start(edition=None):
    """Show the splash (once); returns it, or None when disabled by ``SCHEDULEHELPER_NO_SPLASH``."""
    global _current
    if not enabled() or QApplication.instance() is None:
        return None
    dispose()
    _current = StartupSplash(edition)
    _current.show_step("프로그램을 준비하는 중…")
    _current.start()
    return _current


def current():
    return _current if _current is not None and not _current._closed else None


def step(text):
    if (splash := current()) is not None:
        splash.show_step(text)


def finish(on_done=None):
    if (splash := current()) is not None:
        splash.finish(on_done)
    elif on_done:
        on_done()


@contextmanager
def suspended():
    """Around anything that opens a modal dialog during startup."""
    splash = current()
    if splash is None:
        yield
    else:
        with splash.suspend():
            yield


def when_closed(callback):
    """Run ``callback`` on the event loop once the splash is gone (right away when there is none)."""
    splash = current()
    if splash is None:
        QTimer.singleShot(0, callback)
    else:
        splash.closed.connect(lambda: QTimer.singleShot(0, callback))


def dispose():
    global _current
    splash, _current = _current, None
    if splash is not None:
        splash.dispose()
