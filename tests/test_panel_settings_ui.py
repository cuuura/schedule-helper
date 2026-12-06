"""PP-09, PP-10, PP-11 (docs/qa/PANEL-PLACEMENT.md): panel size steps, the monitor layout picture, 직접 조정.

Monitor layouts are injected (``ScreenInfo``); the native foreground window is replaced by a recorder, so that the
focus hand-back of 직접 조정 is checked by its call (the real window switch is a device-checklist item).
"""
import os
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QEvent, QPoint, Qt
    from PySide6.QtGui import QAction, QKeyEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QMenu, QMessageBox, QPushButton, QRadioButton, QScrollArea
except ModuleNotFoundError:
    QApplication = None

import test_panel_placement as base
from schedule_helper.overlay_placement import (
    HEIGHT_BODY_PX, MonitorRef, OverlaySettings, ScreenInfo, WIDTH_PX, panel_size, place_panel, position_text,
)

S1, S2 = base.S1, base.S2  # S2 is left of the primary: negative x
S3 = ScreenInfo("\\\\.\\DISPLAY3", (1920, -200, 1280, 1024), (1920, -200, 1280, 984), 1.0, False)  # right, higher
S4 = ScreenInfo("\\\\.\\DISPLAY4", (0, 1080, 1920, 1080), (0, 1080, 1920, 1080), 1.0, False)  # below
SMALL = ScreenInfo("\\\\.\\DISPLAY1", (0, 0, 500, 400), (0, 0, 420, 360), 1.0, True)


class SizeMathTests(unittest.TestCase):
    def test_pp09_the_default_size_is_what_the_panel_always_was(self):
        self.assertEqual(panel_size((0, 0, 1920, 1040)), (352, 48, 420))
        self.assertEqual((WIDTH_PX["default"], WIDTH_PX["wide"]), (352, 480))
        self.assertEqual(HEIGHT_BODY_PX, {"auto": 420, "small": 300, "normal": 520, "large": 700})

    def test_pp09_every_step_is_clamped_to_the_work_area(self):
        wide_large = OverlaySettings(height_step="large", width_step="wide")
        self.assertEqual(panel_size((0, 0, 1920, 1040), wide_large), (480, 48, 700))
        self.assertEqual(panel_size((0, 0, 420, 360), wide_large), (420, 48, 288))  # 360 - 48 - 24
        for step in ("auto", "small", "normal", "large"):
            for area in ((0, 0, 300, 300), (0, 0, 800, 120), (-1920, 0, 1920, 1080)):
                width, header, body = panel_size(area, OverlaySettings(height_step=step, width_step="wide"))
                self.assertTrue(width <= area[2] and header + body <= area[3], (step, area))

    def test_pp09_unknown_stored_values_mean_the_defaults(self):
        class Store(dict):
            def get_setting(self, key, default=None):
                return self.get(key, default)

        read = OverlaySettings.read(Store(overlay_height="huge", overlay_width="7"))
        self.assertEqual((read.height_step, read.width_step), ("auto", "default"))
        read = OverlaySettings.read(Store(overlay_height="large", overlay_width="wide"))
        self.assertEqual((read.height_step, read.width_step), ("large", "wide"))
        self.assertEqual(position_text(OverlaySettings(height_step="small", width_step="wide")),
                         "오른쪽 위 · 높이 작게 · 너비 넓게")


class FakeWindows:
    """Stands in for the native window helper: records who gets the keyboard back."""

    def __init__(self, foreground=4242):
        self.current, self.restored, self.win = foreground, [], MagicMock()

    def foreground(self):
        return self.current

    def foreground_widget(self):
        return None

    def identity(self, hwnd):
        return hwnd, 77

    def restore(self, hwnd, identity=None):
        self.restored.append((hwnd, identity))

    def style(self, *_args, **_kwargs):
        pass

    def key_down(self, _key):
        return False


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class PanelSettingsUiTests(unittest.TestCase):
    setUpClass = base.PanelPlacementQtTests.setUpClass
    make = base.PanelPlacementQtTests.make
    rect = staticmethod(base.PanelPlacementQtTests.rect)
    assert_inside = base.PanelPlacementQtTests.assert_inside
    action = base.PanelPlacementQtTests.action

    def setUp(self):
        base.PanelPlacementQtTests.setUp(self)
        self.screens = [S1, S2, S3]
        self.holder = {"overlay": None}

    def build(self, settings=None, *, show=True):
        """A settings panel and the live panel wired like the application wires them."""
        from schedule_helper.qt_preferences import PreferencesPanel
        from schedule_helper.settings_changes import SettingsChangeLog
        from ui_ids import expand_section
        self.log = SettingsChangeLog()
        panel = PreferencesPanel(self.store, lambda: None, overlay=lambda: self.holder["overlay"], ordinary_workspace=True,
                                 log=self.log, screens=lambda: list(self.screens))
        panel.resize(760, 1100)
        panel.show()
        self.addCleanup(panel.close)
        overlay = self.holder["overlay"] = self.make(settings, committer=panel.commit_placement)
        if show:
            overlay.show()
        expand_section(panel, "panel")
        panel.refresh_saved_settings()
        QApplication.processEvents()
        return panel, overlay

    @staticmethod
    def field(panel, name, kind):
        found = panel.findChild(kind, name)
        assert found is not None, name
        return found

    def picture(self, panel):
        from schedule_helper.qt_monitor_map import MonitorMap
        return self.field(panel, "prefs.monitorMap", MonitorMap)

    def click(self, picture, index, corner=""):
        rect = picture.corner_rect(index, corner) if corner else picture.screen_rect(index)
        point = rect.center()
        if not corner:  # the middle of the screen, away from the corner hotspots
            point = QPoint(rect.center().x(), rect.center().y())
        QTest.mouseClick(picture, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)

    def index_of(self, picture, screen):
        return next(i for i, info in enumerate(picture.screens) if info.name == screen.name)

    # PP-09 ------------------------------------------------------------------------------------------------
    def test_pp09_each_height_and_width_step_resizes_the_live_panel_and_is_stored(self):
        panel, overlay = self.build()
        height, width = self.field(panel, "prefs.heightStep", QComboBox), self.field(panel, "prefs.widthStep", QComboBox)
        self.assertEqual([height.itemText(i) for i in range(height.count())], ["자동", "작게", "보통", "크게"])
        self.assertEqual([width.itemText(i) for i in range(width.count())], ["기본", "넓게"])
        self.assertEqual(self.rect(overlay)[2:], (352, 468))
        for step, body in (("small", 300), ("normal", 520), ("large", 700), ("auto", 420)):
            height.setCurrentIndex(height.findData(step))
            self.assertEqual(overlay.body.height(), body, step)
            self.assertEqual(self.store.get_setting("overlay_height"), None if step == "auto" else step)
            self.assert_inside(overlay, S1.available)
        width.setCurrentIndex(width.findData("wide"))
        self.assertEqual(self.rect(overlay)[2], 480)
        self.assertEqual(overlay.header.width(), overlay.body.width())
        self.assertEqual(self.store.get_setting("overlay_width"), "wide")
        self.assert_inside(overlay, S1.available)
        self.assertEqual(self.rect(overlay)[0], 1920 - 480 - 16)  # still 16 px from the right edge
        width.setCurrentIndex(width.findData("default"))
        self.assertIsNone(self.store.get_setting("overlay_width"))

    def test_pp09_a_small_work_area_shrinks_the_panel_and_the_task_list_stays_scrollable(self):
        self.screens = [SMALL]
        panel, overlay = self.build({"overlay_height": "large", "overlay_width": "wide"})
        self.assertEqual(self.rect(overlay)[2:], (420, 48 + 288))
        self.assert_inside(overlay, SMALL.available)
        scroll = overlay.body.findChild(QScrollArea, "taskScroll")
        self.assertIsNotNone(scroll)
        self.assertNotEqual(scroll.verticalScrollBarPolicy(), Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        overlay.update([{"id": n, "title": f"업무 {n}", "due": "2030-01-0%d" % (n % 9 + 1), "status": "할 일"}
                        for n in range(1, 30)])
        QApplication.processEvents()
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)

    def test_pp09_size_changes_are_undoable_and_the_summary_names_the_size(self):
        panel, overlay = self.build()
        self.assertIn("화면 1 · 오른쪽 위", panel.section_summary("panel"))
        self.assertIn("높이 자동 · 너비 기본", panel.section_summary("panel"))
        height = self.field(panel, "prefs.heightStep", QComboBox)
        height.setCurrentIndex(height.findData("large"))
        self.assertEqual(self.log.latest("general").label, "패널 높이")
        self.assertIn("높이 크게 · 너비 기본", panel.section_summary("panel"))
        self.assertTrue(self.log.undo("general").ok)
        self.assertEqual(height.currentData(), "auto")
        self.assertIsNone(self.store.get_setting("overlay_height"))
        self.assertEqual(overlay.body.height(), 420)

    # PP-10 ------------------------------------------------------------------------------------------------
    def test_pp10_the_picture_draws_every_screen_to_scale_including_negative_and_reversed_coordinates(self):
        for screens in ([S1], [S1, S2], [S1, S2, S3], [S3, S2, S1], [S1, S2, S3, S4]):
            self.screens = screens
            panel, overlay = self.build()
            picture = self.picture(panel)
            self.assertEqual(len(picture.screens), len(screens))
            rects = [picture.screen_rect(i) for i in range(len(screens))]
            for rect in rects:
                self.assertTrue(picture.rect().contains(rect), (screens, rect))
            for i, a in enumerate(rects):
                for b in rects[i + 1:]:
                    self.assertFalse(a.intersects(b), screens)
            by_name = {info.name: rects[i] for i, info in enumerate(picture.screens)}
            if S2 in screens:
                self.assertLess(by_name[S2.name].x(), by_name[S1.name].x())  # the screen left of the primary is drawn left
            if S3 in screens:
                self.assertGreater(by_name[S3.name].x(), by_name[S1.name].x())
                self.assertLess(by_name[S3.name].y(), by_name[S1.name].y())  # y -200: drawn higher
            for index in range(len(screens)):
                self.assertEqual(picture.hit_test(rects[index].center()), (index, ""))
                for corner in ("top-left", "top-right", "bottom-left", "bottom-right"):
                    self.assertTrue(rects[index].contains(picture.corner_rect(index, corner)))
                    self.assertEqual(picture.hit_test(picture.corner_rect(index, corner).center()), (index, corner))
            self.assertFalse(picture.grab().isNull())
            self.holder["overlay"].close()

    def test_pp10_clicking_a_screen_moves_the_panel_there_keeping_the_corner_and_can_be_undone(self):
        panel, overlay = self.build({"overlay_anchor": "bottom-right"})
        picture = self.picture(panel)
        self.assertEqual(self.rect(overlay)[:2], (1552, 556))
        self.click(picture, self.index_of(picture, S2))
        self.assertEqual(MonitorRef.decode(self.store.get_setting("overlay_monitor")), MonitorRef.of(S2))
        self.assertEqual(self.rect(overlay)[:2], (-368, 596))
        self.assertEqual(self.store.get_setting("overlay_anchor"), "bottom-right")
        self.assertEqual(self.log.latest("general").label, "패널 위치")
        self.assertIn("화면 2 · 오른쪽 아래", panel.section_summary("panel"))
        self.assertTrue(self.log.undo("general").ok)
        # Nothing was remembered before: undo goes back to the screen the panel stood on, not to "stay here".
        self.assertEqual(MonitorRef.decode(self.store.get_setting("overlay_monitor")), MonitorRef.of(S1))
        self.assertEqual(self.rect(overlay)[:2], (1552, 556))

    def test_pp10_clicking_a_corner_hotspot_sets_that_corner_with_16px_gaps(self):
        panel, overlay = self.build({"overlay_offset": "300,200"})
        picture = self.picture(panel)
        self.click(picture, self.index_of(picture, S3), "bottom-left")
        area = S3.available
        expected = place_panel(area, (352, 468), "bottom-left", (16, 16))
        self.assertEqual(self.rect(overlay)[:2], expected)
        self.assertEqual(self.store.get_setting("overlay_anchor"), "bottom-left")
        self.assertIsNone(self.store.get_setting("overlay_offset"))  # 16,16 is the default: reset
        self.assertEqual(MonitorRef.decode(self.store.get_setting("overlay_monitor")), MonitorRef.of(S3))
        self.assertEqual(len([e for e in self.log.entries if e.category == "general"]), 1)
        self.click(picture, self.index_of(picture, S2), "top-left")
        self.assertEqual(self.rect(overlay)[:2], (-1904, 16))
        self.assertTrue(self.log.undo("general").ok)  # one entry per item: back to before the first click
        self.assertEqual(self.rect(overlay)[:2], expected)

    def test_pp10_the_picture_marks_the_panel_where_it_is(self):
        panel, overlay = self.build({"overlay_anchor": "top-left", "overlay_monitor": MonitorRef.of(S2).encode()})
        picture = self.picture(panel)
        index, rect = panel._panel_spot(picture.screens, OverlaySettings.read(self.store))
        self.assertEqual(picture.screens[index].name, S2.name)
        self.assertEqual(rect[:2], (-1904, 16))
        self.assertEqual(self.rect(overlay)[:2], (-1904, 16))

    def test_pp10_keyboard_walks_screens_and_corners_and_enter_applies(self):
        panel, overlay = self.build()
        picture = self.picture(panel)
        picture.setFocus()
        self.assertEqual(picture.cursor, (self.index_of(picture, S1), ""))
        self.assertTrue(picture.accessibleName())
        self.assertIn("화면 1", picture.accessibleDescription())
        QTest.keyClick(picture, Qt.Key.Key_Right)  # screens left to right: S2, S1, S3
        self.assertEqual(picture.cursor, (self.index_of(picture, S3), ""))
        QTest.keyClick(picture, Qt.Key.Key_Right)
        self.assertEqual(picture.cursor[0], self.index_of(picture, S3))  # the end: stays
        QTest.keyClick(picture, Qt.Key.Key_Down)
        QTest.keyClick(picture, Qt.Key.Key_Down)
        QTest.keyClick(picture, Qt.Key.Key_Down)
        self.assertEqual(picture.cursor[1], "bottom-left")
        self.assertIn("화면 3", picture.accessibleDescription())
        self.assertIn("왼쪽 아래", picture.accessibleDescription())
        QTest.keyClick(picture, Qt.Key.Key_Up)
        QTest.keyClick(picture, Qt.Key.Key_Return)
        self.assertEqual(self.store.get_setting("overlay_anchor"), "top-right")
        self.assertEqual(MonitorRef.decode(self.store.get_setting("overlay_monitor")), MonitorRef.of(S3))
        self.assertEqual(self.rect(overlay)[:2], place_panel(S3.available, (352, 468), "top-right", (16, 16)))
        QTest.keyClick(picture, Qt.Key.Key_Left)
        QTest.keyClick(picture, Qt.Key.Key_Left)
        self.assertEqual(picture.cursor, (self.index_of(picture, S2), "top-right"))  # moving sideways keeps the corner
        QTest.keyClick(picture, Qt.Key.Key_Space)
        self.assertEqual(self.rect(overlay)[:2], (-368, 16))
        QTest.keyClick(picture, Qt.Key.Key_Up)
        QTest.keyClick(picture, Qt.Key.Key_Up)
        self.assertEqual(picture.cursor[1], "")
        QTest.keyClick(picture, Qt.Key.Key_Space)  # the whole screen: the corner stays as it is
        self.assertEqual(self.rect(overlay)[:2], (-368, 16))

    def test_pp10_the_picture_is_reachable_with_tab_and_names_itself_for_screen_readers(self):
        panel, _ = self.build()
        picture = self.picture(panel)
        self.assertTrue(picture.focusPolicy() & Qt.FocusPolicy.TabFocus)
        self.assertEqual(picture.accessibleName(), "모니터 배치")
        self.assertTrue(picture.accessibleDescription())

    def test_pp10_screen_rules_last_primary_and_fixed(self):
        panel, overlay = self.build({"overlay_monitor": MonitorRef.of(S2).encode()})
        self.cursor = QPoint(10, 10)  # the pointer is on the primary screen the whole time
        radios = {rule: self.field(panel, f"prefs.screenRule.{rule}", QRadioButton) for rule in ("last", "primary", "fixed")}
        monitor = self.field(panel, "prefs.screenMonitor", QComboBox)
        self.assertEqual([radio.text() for radio in radios.values()], ["마지막에 둔 화면", "항상 주 모니터", "특정 모니터 고정"])
        self.assertTrue(radios["last"].isChecked())
        self.assertFalse(monitor.isEnabled())
        self.assertEqual(self.rect(overlay)[0], -368)  # last used: screen 2
        radios["primary"].click()
        self.assertEqual(self.store.get_setting("overlay_screen_rule"), "primary")
        self.assertEqual(self.rect(overlay)[0], 1552)
        self.assertFalse(monitor.isEnabled())
        radios["fixed"].click()
        self.assertTrue(monitor.isEnabled())
        self.assertEqual(self.store.get_setting("overlay_screen_rule"), "fixed")
        monitor.setCurrentIndex(next(i for i in range(monitor.count()) if "화면 3" in monitor.itemText(i)))
        self.assertEqual(MonitorRef.decode(self.store.get_setting("overlay_monitor")), MonitorRef.of(S3))
        self.assertEqual(self.rect(overlay)[:2], place_panel(S3.available, (352, 468), "top-right", (16, 16)))
        # Fixed ignores the pointer: a fresh start with the pointer on another screen still opens on screen 3.
        overlay.hide()
        self.cursor = QPoint(-100, 100)
        overlay.show()
        self.assert_inside(overlay, S3.available)
        self.assertEqual(self.rect(overlay)[0], place_panel(S3.available, (352, 468), "top-right", (16, 16))[0])
        radios["last"].click()
        self.assertIsNone(self.store.get_setting("overlay_screen_rule"))
        self.assertFalse(monitor.isEnabled())
        self.assertTrue(self.log.undo("general").ok)  # back to fixed
        self.assertTrue(radios["fixed"].isChecked())

    def test_pp10_choosing_fixed_pins_the_screen_the_panel_is_on(self):
        panel, overlay = self.build()
        self.field(panel, "prefs.screenRule.fixed", QRadioButton).click()
        self.assertEqual(MonitorRef.decode(self.store.get_setting("overlay_monitor")), MonitorRef.of(S1))
        self.assertEqual(self.rect(overlay)[:2], (1552, 16))

    def test_pp10_the_return_checkbox_defaults_on_and_is_stored_and_undoable(self):
        panel, overlay = self.build()
        box = self.field(panel, "prefs.returnOriginal", QCheckBox)
        self.assertTrue(box.isChecked())
        self.assertEqual(box.text(), "원래 모니터가 다시 연결되면 돌아가기")
        box.click()
        self.assertEqual(self.store.get_setting("overlay_return_original"), "0")
        self.assertFalse(OverlaySettings.read(self.store).return_original)
        self.assertTrue(self.log.undo("general").ok)
        self.assertTrue(box.isChecked())
        self.assertIsNone(self.store.get_setting("overlay_return_original"))

    def test_pp10_a_failing_live_panel_leaves_the_settings_and_the_picture_alone(self):
        panel, overlay = self.build()
        picture = self.picture(panel)
        with patch.object(overlay, "configure", side_effect=ValueError("Windows 작업 영역을 확보하지 못했습니다.")):
            self.click(picture, self.index_of(picture, S2), "bottom-left")
        self.assertIsNone(self.store.get_setting("overlay_anchor"))
        self.assertIsNone(self.log.latest("general"))
        self.assertEqual(self.rect(overlay)[:2], (1552, 16))

    def test_pp10_the_old_side_combo_is_gone_but_an_old_side_setting_still_places_the_panel(self):
        panel, overlay = self.build({"overlay_side": "left"})
        self.assertIsNone(panel.findChild(QComboBox, "prefs.side"))
        self.assertEqual(self.rect(overlay)[:2], (16, 16))
        self.assertIn("왼쪽 위", panel.section_summary("panel"))

    def test_pp10_defaults_reset_covers_screen_rule_return_corner_monitor_and_size_but_not_work_end(self):
        panel, overlay = self.build({"overlay_screen_rule": "fixed", "overlay_monitor": MonitorRef.of(S2).encode(),
                                     "overlay_anchor": "bottom-left", "overlay_offset": "40,50",
                                     "overlay_return_original": "0", "overlay_height": "large",
                                     "overlay_width": "wide", "workday_end_time": "17:30"})
        before = {key: self.store.get_setting(key) for key in ("workday_end_time",)}
        with patch.object(QMessageBox, "exec", new=lambda box: box.findChild(
                QPushButton, "settings.resetConfirm.accept").click() or 0):
            self.assertTrue(panel.reset_defaults())
        for key in ("overlay_anchor", "overlay_side", "overlay_offset", "overlay_screen_rule", "overlay_monitor",
                    "overlay_return_original", "overlay_height", "overlay_width"):
            self.assertIsNone(self.store.get_setting(key), key)
        self.assertEqual({key: self.store.get_setting(key) for key in before}, before)
        self.assertEqual(self.rect(overlay)[2:], (352, 468))
        self.assertEqual(self.field(panel, "prefs.heightStep", QComboBox).currentData(), "auto")
        self.assertTrue(self.field(panel, "prefs.returnOriginal", QCheckBox).isChecked())
        self.assertTrue(self.field(panel, "prefs.screenRule.last", QRadioButton).isChecked())
        self.assertTrue(self.log.undo("general").ok)
        self.assertEqual(self.store.get_setting("overlay_height"), "large")
        self.assertEqual(self.store.get_setting("overlay_screen_rule"), "fixed")
        self.assertEqual(self.store.get_setting("overlay_offset"), "40,50")
        self.assertEqual(self.rect(overlay)[2], 480)

    def test_pp10_defaults_reset_sees_a_remembered_screen_or_a_size_alone(self):
        panel, _ = self.build({"overlay_height": "small"})
        self.assertTrue(any(row[1] == "패널 위치·크기" for row in panel._default_plan()))
        panel2, _ = self.build({"overlay_monitor": MonitorRef.of(S2).encode()})
        self.assertTrue(any(row[1] == "패널 위치·크기" for row in panel2._default_plan()))

    # PP-11 ------------------------------------------------------------------------------------------------
    def start_adjust(self, settings=None):
        panel, overlay = self.build(settings)
        overlay._windows = self.windows = FakeWindows()
        self.assertTrue(overlay.begin_adjust())
        self.windows.current = int(overlay.body.winId())  # the panel has the keyboard now
        return panel, overlay

    def press(self, overlay, key, modifiers=Qt.KeyboardModifier.NoModifier):
        event = QKeyEvent(QEvent.Type.KeyPress, key, modifiers)
        QApplication.sendEvent(overlay._adjust_keys, event)
        return event.isAccepted()

    def test_pp11_the_menus_list_the_command_and_it_starts_the_mode(self):
        panel, overlay = self.build()
        overlay._windows = FakeWindows()
        for tray in (False, True):
            action = self.action(overlay, "tray.position.adjust" if tray else "overlay.menu.adjust", tray=tray)
            self.assertEqual(action.text(), "직접 조정…")
            self.assertTrue(action.isEnabled())
        self.action(overlay, "overlay.menu.adjust").trigger()
        QApplication.processEvents()
        self.assertIsNotNone(overlay._adjust)
        self.assertEqual(overlay._heading.text(), "방향키로 이동 · Enter 확정 · Esc 취소")
        self.assertTrue(overlay._adjust_keys.hasFocus() or overlay.body.focusWidget() is overlay._adjust_keys)
        overlay._leave_edit(True)

    def test_pp11_the_command_is_disabled_when_the_panel_is_not_floating(self):
        panel, overlay = self.build({"overlay_placement": "1"})
        self.assertFalse(self.action(overlay, "overlay.menu.adjust").isEnabled())
        self.assertFalse(overlay.begin_adjust())

    def test_pp11_arrow_keys_move_10px_shift_1px_and_ctrl_jumps_to_the_edge_with_the_16px_margin(self):
        panel, overlay = self.start_adjust()
        x, y = self.rect(overlay)[:2]
        self.assertEqual((x, y), (1552, 16))
        self.press(overlay, Qt.Key.Key_Left)
        self.assertEqual(self.rect(overlay)[:2], (1542, 16))
        self.press(overlay, Qt.Key.Key_Down)
        self.assertEqual(self.rect(overlay)[:2], (1542, 26))
        self.press(overlay, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.rect(overlay)[:2], (1541, 26))
        self.press(overlay, Qt.Key.Key_Up, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.rect(overlay)[:2], (1541, 25))
        self.press(overlay, Qt.Key.Key_Left, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.rect(overlay)[:2], (16, 25))
        self.press(overlay, Qt.Key.Key_Down, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.rect(overlay)[:2], (16, 1040 - 468 - 16))
        self.press(overlay, Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.rect(overlay)[:2], (1920 - 352 - 16, 556))
        self.press(overlay, Qt.Key.Key_Up, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.rect(overlay)[:2], (1552, 16))
        for _ in range(30):  # never out of the work area
            self.press(overlay, Qt.Key.Key_Right)
            self.press(overlay, Qt.Key.Key_Up)
        self.assertEqual(self.rect(overlay)[:2], (1920 - 352, 0))
        self.assert_inside(overlay, S1.available)
        self.assertEqual(overlay.header.geometry().bottom() + 1, overlay.body.geometry().top())  # still glued
        self.assertFalse(self.press(overlay, Qt.Key.Key_A))  # other keys are not taken
        overlay._leave_edit(True)

    def test_pp11_pgdn_and_pgup_move_to_the_next_and_previous_screen_keeping_the_corner(self):
        panel, overlay = self.start_adjust({"overlay_anchor": "bottom-right"})
        self.assertEqual(self.rect(overlay)[:2], (1552, 556))
        self.press(overlay, Qt.Key.Key_PageDown)
        self.assertEqual(self.rect(overlay)[:2], (-368, 596))
        self.assert_inside(overlay, S2.available)
        self.press(overlay, Qt.Key.Key_PageDown)
        self.assert_inside(overlay, S3.available)
        self.assertEqual(self.rect(overlay)[:2], place_panel(S3.available, (352, 468), "bottom-right", (16, 16)))
        self.press(overlay, Qt.Key.Key_PageUp)
        self.assertEqual(self.rect(overlay)[:2], (-368, 596))
        self.press(overlay, Qt.Key.Key_PageUp)
        self.assertEqual(self.rect(overlay)[:2], (1552, 556))
        overlay._leave_edit(True)

    def test_pp11_enter_commits_one_undoable_entry_and_gives_the_keyboard_back(self):
        panel, overlay = self.start_adjust()
        self.press(overlay, Qt.Key.Key_Left, Qt.KeyboardModifier.ControlModifier)
        self.press(overlay, Qt.Key.Key_Down, Qt.KeyboardModifier.ControlModifier)
        self.press(overlay, Qt.Key.Key_Right)
        self.assertIsNone(self.store.get_setting("overlay_anchor"))  # nothing saved while moving
        self.assertEqual(self.log.entries, ())
        self.press(overlay, Qt.Key.Key_Return)
        self.assertEqual(self.store.get_setting("overlay_anchor"), "bottom-left")
        self.assertEqual(self.store.get_setting("overlay_offset"), "26,16")
        self.assertEqual(MonitorRef.decode(self.store.get_setting("overlay_monitor")), MonitorRef.of(S1))
        self.assertEqual(self.rect(overlay)[:2], (26, 556))
        self.assertEqual([e.label for e in self.log.entries], ["패널 위치"])
        self.assertIsNone(overlay._adjust)
        self.assertFalse(overlay._editing)
        self.assertEqual(overlay._heading.text(), "업무 비서")
        self.assertFalse(overlay._count.isHidden())
        self.assertEqual(self.windows.restored, [(4242, (4242, 77))])  # the window that had the keyboard gets it back
        self.assertTrue(self.log.undo("general").ok)
        self.assertIsNone(self.store.get_setting("overlay_anchor"))
        self.assertEqual(self.rect(overlay)[:2], (1552, 16))

    def test_pp11_enter_on_a_moved_to_other_screen_stores_that_monitor(self):
        panel, overlay = self.start_adjust()
        self.press(overlay, Qt.Key.Key_PageDown)
        self.press(overlay, Qt.Key.Key_Return)
        self.assertEqual(MonitorRef.decode(self.store.get_setting("overlay_monitor")), MonitorRef.of(S2))
        self.assertEqual(self.store.get_setting("overlay_anchor"), "top-right")  # same corner, stored with the screen
        self.assertIsNone(self.store.get_setting("overlay_offset"))  # the standard 16,16 gaps
        self.assertEqual(self.rect(overlay)[:2], (-368, 16))

    def test_pp11_escape_restores_the_original_spot_saves_nothing_and_gives_the_keyboard_back(self):
        panel, overlay = self.start_adjust()
        self.press(overlay, Qt.Key.Key_PageDown)
        self.press(overlay, Qt.Key.Key_Left, Qt.KeyboardModifier.ControlModifier)
        self.assertNotEqual(self.rect(overlay)[:2], (1552, 16))
        self.press(overlay, Qt.Key.Key_Escape)
        self.assertEqual(self.rect(overlay)[:2], (1552, 16))
        self.assertEqual(self.log.entries, ())
        for key in ("overlay_anchor", "overlay_offset", "overlay_monitor"):
            self.assertIsNone(self.store.get_setting(key), key)
        self.assertIsNone(overlay._adjust)
        self.assertFalse(overlay._editing)
        self.assertEqual(overlay._heading.text(), "업무 비서")
        self.assertEqual(self.windows.restored, [(4242, (4242, 77))])

    def test_pp11_the_window_shortcut_for_escape_cancels_too_and_a_layout_refresh_does_not_undo_the_move(self):
        panel, overlay = self.start_adjust()
        self.press(overlay, Qt.Key.Key_Left, Qt.KeyboardModifier.ControlModifier)
        moved = self.rect(overlay)[:2]
        overlay._place()  # e.g. a screen event while the user is adjusting
        self.assertEqual(self.rect(overlay)[:2], moved)
        overlay._leave_edit(True)  # what the panel's Esc shortcut calls
        self.assertEqual(self.rect(overlay)[:2], (1552, 16))
        self.assertEqual(self.windows.restored, [(4242, (4242, 77))])

    def test_pp11_hiding_the_panel_during_the_mode_cancels_it(self):
        panel, overlay = self.start_adjust()
        self.press(overlay, Qt.Key.Key_Left, Qt.KeyboardModifier.ControlModifier)
        overlay.hide()
        self.assertIsNone(overlay._adjust)
        self.assertEqual(self.log.entries, ())
        overlay.show()
        self.assertEqual(self.rect(overlay)[:2], (1552, 16))

    def test_pp11_a_refused_commit_leaves_the_settings_and_returns_the_panel(self):
        panel, overlay = self.start_adjust()
        self.press(overlay, Qt.Key.Key_Left, Qt.KeyboardModifier.ControlModifier)
        with patch.object(overlay, "configure", side_effect=ValueError("Windows 작업 영역을 확보하지 못했습니다.")):
            self.press(overlay, Qt.Key.Key_Return)
        self.assertEqual(self.log.entries, ())
        self.assertIsNone(self.store.get_setting("overlay_anchor"))
        self.assertEqual(self.rect(overlay)[:2], (1552, 16))
        self.assertIsNone(overlay._adjust)

    def test_pp11_the_size_steps_apply_to_the_keyboard_limits(self):
        panel, overlay = self.start_adjust({"overlay_height": "large", "overlay_width": "wide"})
        self.press(overlay, Qt.Key.Key_Down, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.rect(overlay)[:2], (1920 - 480 - 16, 1040 - 748 - 16))
        self.assert_inside(overlay, S1.available)
        overlay._leave_edit(True)


if __name__ == "__main__":
    unittest.main()
