"""Startup loading window (splash): a rounded card with a spinner ring and one line naming the current task.

The look follows the theme, not the edition (the Chorong theme: sparkly gradient card with twinkling stars; every
other theme: a clean card painted in that theme's colors, light or dark). The pill still names the edition.
Everything is painted by hand and driven by one ~60 fps timer. The window never takes focus and is hidden around
modal dialogs (``suspended``) so it can neither cover nor block them. ``SCHEDULEHELPER_NO_SPLASH=1`` turns it off.
"""

import math
import os
from contextlib import contextmanager
from pathlib import Path

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QFont, QFontMetricsF, QGuiApplication, QIcon, QImage,
                           QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient)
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
        self._clock = QElapsedTimer()
        self._clock.start()
        self._shadow = None
        self._icon = QIcon(str(ICON))
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        theme.bus().changed.connect(self._theme_changed)
        self._center()

    # -- public API -------------------------------------------------------------------------------------------------
    def show_step(self, text):
        """Name the current task and paint it right away (the caller usually blocks the event loop afterwards)."""
        self.text = text
        if self.isVisible():
            self.repaint()
            QApplication.processEvents()

    def start(self):
        self._center()
        self.show()
        self._timer.start()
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
            if not self._timer.isActive() and self.isVisible():
                self._timer.start()

    @contextmanager
    def suspend(self):
        """Hide the splash while a modal dialog runs, then bring it back (never activated)."""
        was_visible = self.isVisible() and not self._closed
        if was_visible:
            self._timer.stop()
            self.hide()
        try:
            yield
        finally:
            if was_visible and not self._closed:
                self.show()
                self._timer.start()

    def dispose(self):
        """Close at once, finished or not; safe to call twice."""
        self._timer.stop()
        if self._closed:
            return
        self._closed = True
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
        return self._frozen if self._frozen is not None else self._clock.elapsed() / 1000

    def _tick(self):
        t = self._now()
        if self._done_at is not None:
            late = t - self._done_at - self.HOLD
            if late >= self.FADE:
                self.dispose()
                return
            self.setWindowOpacity(1 - _clamp(late / self.FADE) if late > 0 else 1.0)
        self.update()

    def _center(self):
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            self.move(screen.availableGeometry().center() - self.rect().center())

    def _theme_changed(self):
        self._shadow = None
        self.update()

    def closeEvent(self, event):
        self._timer.stop()
        super().closeEvent(event)

    # -- painting ---------------------------------------------------------------------------------------------------
    def _shadow_pixmap(self):
        if self._shadow is not None:
            return self._shadow
        ratio = self.devicePixelRatioF()
        image = QImage(int(self.width() * ratio), int(self.height() * ratio), QImage.Format_ARGB32_Premultiplied)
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
        self._shadow = QPixmap.fromImage(image)
        return self._shadow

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
        t = self._now()
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
        painter.drawPixmap(0, 0, self._shadow_pixmap())
        painter.translate(MARGIN, MARGIN)
        self._paint_card(painter, t)
        painter.end()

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
            p.drawPixmap(22, 18, self._icon.pixmap(28, 28))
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
