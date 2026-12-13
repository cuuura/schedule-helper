"""Theme and light/dark mode on the panel, the board and the startup splash (all 8 theme x mode looks, live switching)."""
import os
import unittest
from datetime import date, datetime, timedelta, timezone

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication, QGridLayout, QHBoxLayout, QWidget
except ModuleNotFoundError:
    QApplication = None

from schedule_helper import edition, theme

KST = timezone(timedelta(hours=9))
COMBOS = [(key, mode) for key in ("standard", "forest", "sunset", "chorong") for mode in ("light", "dark")]
TASKS = [
    {"id": 1, "title": "기자재 수리 견적 회신", "due": "2026-12-08", "status": "마감 초과"},
    {"id": 2, "title": "참여 교수 확인서 취합", "due": "2026-12-09T16:00:00", "status": "알림 도달"},
    {"id": 3, "title": "교재 개발 결과보고서 제출", "due": "2026-12-15", "status": "할 일"},
    {"id": 4, "title": "강의실 변경 결재", "due": None, "status": "기다리는 중"},
]


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class ThemePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["theme-panel", "-platform", "offscreen"])

    def setUp(self):
        self._edition = os.environ.get("SCHEDULEHELPER_EDITION")
        os.environ["SCHEDULEHELPER_EDITION"] = edition.CHORONG  # the Chorong theme is selectable
        theme.select("standard", "light", True)
        self.addCleanup(self._restore)

    def _restore(self):
        if self._edition is None:
            os.environ.pop("SCHEDULEHELPER_EDITION", None)
        else:
            os.environ["SCHEDULEHELPER_EDITION"] = self._edition
        theme.select("standard", "light", True)

    def panel(self):
        from schedule_helper.qt_overlay import OverlayController
        overlay = OverlayController(lambda: None, lambda: None, lambda _: None)
        self.addCleanup(overlay.close)
        overlay.update(TASKS)
        overlay.show()
        self.app.processEvents()
        return overlay

    def board(self):
        from schedule_helper.qt_board import fill_calendar, make_lane
        current = date(2026, 12, 9)
        calendar, lanes = QWidget(), QWidget()
        grid, row = QGridLayout(calendar), QHBoxLayout(lanes)
        events = {"2026-12-09": [("마감", "보고서", 1), ("재확인", "회신", 2), ("일정", "회의", 3)],
                  "2026-12-10": [("예상", "예상", None)]}
        fill_calendar(grid, current, current, date(2026, 12, 10), events, {1: "마감 초과"}, lambda _d: None,
                      holidays={"2026-12-25": "성탄절"})
        tasks = [{"id": 1, "title": "견적", "due": "2026-12-08", "category": "행정", "category_color": "#2f7d5b"},
                 {"id": 2, "title": "보고서", "due": "2026-12-10"}]
        for state in ("할 일", "하는 중"):
            lane, _rows = make_lane(state, tasks, current, KST, 2, lambda _i: None, lambda _i: None, overdue={1: "마감 초과"})
            row.addWidget(lane)
        for widget in (calendar, lanes):
            self.addCleanup(widget.close)
            widget.resize(700, 300)
            widget.show()
        self.app.processEvents()
        return calendar, lanes

    @staticmethod
    def pixel(widget, x, y):
        image = widget.grab().toImage()
        return image.pixelColor(x, y).name()

    def test_panel_and_board_render_in_every_theme_and_mode(self):
        panel = self.panel()
        calendar, lanes = self.board()
        for key, mode in COMBOS:
            theme.select(key, mode)
            self.app.processEvents()
            look = theme.TABLES[key][mode]
            self.assertEqual(self.pixel(panel.body, 176, 410), look["bg"], (key, mode))  # empty body area
            for widget in (panel.header, panel.body, calendar, lanes):
                image = widget.grab().toImage()
                self.assertFalse(image.isNull(), (key, mode))

    def test_live_switch_restyles_the_panel_and_repaints_the_board(self):
        panel = self.panel()
        calendar, lanes = self.board()
        before = (panel.header.styleSheet(), panel.body.styleSheet(), self.pixel(panel.body, 176, 410),
                  self.pixel(lanes, 60, 280), self.pixel(calendar, 40, 100))
        theme.select("forest", "dark")
        self.app.processEvents()
        after = (panel.header.styleSheet(), panel.body.styleSheet(), self.pixel(panel.body, 176, 410),
                 self.pixel(lanes, 60, 280), self.pixel(calendar, 40, 100))
        for old, new in zip(before, after):
            self.assertNotEqual(old, new)
        self.assertIn(theme.TABLES["forest"]["dark"]["bg"], panel.body.styleSheet())
        self.assertEqual(self.pixel(panel.body, 176, 410), theme.TABLES["forest"]["dark"]["bg"])

    def test_header_uses_the_rail_gradient(self):
        panel = self.panel()
        for key, mode in (("forest", "light"), ("chorong", "dark")):
            theme.select(key, mode)
            sheet = panel.header.styleSheet()
            look = theme.TABLES[key][mode]
            self.assertIn("qlineargradient", sheet)
            self.assertIn(look["rail"], sheet)
            self.assertIn(look["rail_end"], sheet)

    def test_sparkles_only_in_the_chorong_theme_and_only_while_visible(self):
        panel = self.panel()
        header = panel.header
        self.assertFalse(header._twinkle.isActive())
        theme.select("chorong", "light")
        self.assertTrue(header._twinkle.isActive())
        theme.select(sparkle=False)
        self.assertFalse(header._twinkle.isActive())
        theme.select(sparkle=True)
        self.assertTrue(header._twinkle.isActive())
        header.hide()
        self.assertFalse(header._twinkle.isActive())
        header.show()
        self.assertTrue(header._twinkle.isActive())
        theme.select("forest", "light")
        self.assertFalse(header._twinkle.isActive())
        # the stars are painted on the gradient: some pixel of the header differs from the same header without them
        theme.select("chorong", "light")
        with_stars = header.grab().toImage()
        theme.select(sparkle=False)
        self.assertNotEqual(with_stars, header.grab().toImage())

    def test_edge_handle_and_grips_follow_the_theme(self):
        from schedule_helper.qt_overlay import _EdgeHandle, grip_backing, grip_rest
        handle = _EdgeHandle()
        self.addCleanup(handle.close)
        handle.set_badge(2)
        handle.show()
        results = {}
        for key, mode in (("standard", "light"), ("forest", "dark")):
            theme.select(key, mode)
            results[mode] = (handle.grab().toImage().pixelColor(10, 36).name(), grip_rest(), grip_backing())
        self.assertNotEqual(results["light"], results["dark"])
        self.assertEqual(results["dark"][2], theme.TABLES["forest"]["dark"]["surface"])

    def test_splash_picks_the_chorong_look_only_for_the_chorong_theme(self):
        from schedule_helper import qt_splash
        for key, mode in COMBOS:
            theme.select(key, mode)
            for name in (edition.STANDARD, edition.CHORONG):
                splash = qt_splash.StartupSplash(name)
                self.addCleanup(splash.dispose)
                self.assertEqual(splash.chorong, key == "chorong", (key, mode, name))
                splash.freeze(0.4)
                image = QImage(splash.size(), QImage.Format_ARGB32_Premultiplied)
                image.fill(0)
                splash.render(image)
                self.assertNotEqual(image.pixelColor(splash.width() // 2, 30 + qt_splash.MARGIN).alpha(), 0)

    def test_status_colors_keep_their_meaning_in_the_board_chips(self):
        from schedule_helper.qt_board import CalendarDay
        today = date(2026, 12, 7)
        for key, mode in COMBOS:
            theme.select(key, mode)
            look = theme.TABLES[key][mode]
            cell = CalendarDay(date(2026, 12, 4), [("마감", "지난 보고", 1)], current=False, selected=False, outside=False,
                               overdue={1: "마감 초과"}, today=today)
            fill, ink, _caption, _icon = cell.chip("마감", "지난 보고", 1, 150)
            self.assertEqual((fill, ink), (look["danger_bg"], look["danger_ink"]), (key, mode))
            soon = CalendarDay(today + timedelta(days=1), [("마감", "내일", 2)], current=False, selected=False,
                               outside=False, overdue={}, today=today)
            self.assertEqual(soon.chip("마감", "내일", 2, 150)[1], look["warning_ink"], (key, mode))


class LegibleColorTests(unittest.TestCase):
    def test_user_colors_get_readable_text_in_both_modes(self):
        from schedule_helper.display_text import legible_on, readable_ink
        for color in ("#3B82F6", "#16A34A", "#D97706", "#64748B", "#ffe066", "#101820"):
            for surface in (theme.TABLES["standard"]["light"]["surface"], theme.TABLES["standard"]["dark"]["surface"]):
                text = legible_on(color, surface)
                self.assertGreaterEqual(contrast(text, surface), 4.5, (color, surface))
            ink = readable_ink(color)
            self.assertGreaterEqual(contrast(ink, color), 3.0, color)  # on a mid-tone swatch white or navy, whichever reads better


def contrast(a, b):
    def lum(value):
        r, g, bl = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
                    for c in (int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))]
        return 0.2126 * r + 0.7152 * g + 0.0722 * bl
    high, low = sorted((lum(a), lum(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


if __name__ == "__main__":
    unittest.main()
