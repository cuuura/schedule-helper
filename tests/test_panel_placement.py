"""PP-01..PP-06 (docs/qa/PANEL-PLACEMENT.md): where the always-on panel goes, with injected monitor layouts."""
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QMenu, QPushButton
except ModuleNotFoundError:
    QApplication = None

from schedule_helper.overlay_placement import (
    ANCHORS, MonitorRef, OverlaySettings, ScreenInfo, find_monitor, place_panel, placement_summary, resolve_screen,
    screen_label, screen_number,
)

S1 = ScreenInfo("\\\\.\\DISPLAY1", (0, 0, 1920, 1080), (0, 0, 1920, 1040), 1.0, True)
S2 = ScreenInfo("\\\\.\\DISPLAY2", (-1920, 0, 1920, 1080), (-1920, 0, 1920, 1080), 1.0, False)  # left of the primary
PANEL = (352, 468)  # header 48 + body 420


def old_floating_position(area, side):
    """The pre-M1 algorithm of OverlayController._place_floating for floating mode (margin 16)."""
    left, top, width, height = area
    panel_width = min(352, width)
    header = min(48, max(1, height // 4))
    body = min(420, max(1, height - header - 24))
    right_edge, bottom_edge = left + width - 1, top + height - 1
    if side == "left":
        x = min(right_edge + 1 - panel_width, left + 16)
    else:
        x = max(left, right_edge + 1 - panel_width - 16)
    return x, min(top + 16, bottom_edge + 1 - header - body)


class PlacementMathTests(unittest.TestCase):
    def test_migration_reads_the_old_side_as_the_matching_top_corner(self):
        class Store(dict):
            def get_setting(self, key, default=None):
                return self.get(key, default)

        for side, anchor in (("left", "top-left"), ("right", "top-right")):
            read = OverlaySettings.read(Store(overlay_side=side))
            self.assertEqual((read.anchor, read.side, read.offset, read.screen_rule, read.monitor, read.return_original),
                             (anchor, side, (16, 16), "last", None, True))
        self.assertEqual(OverlaySettings.read(Store()), OverlaySettings())
        read = OverlaySettings.read(Store(overlay_side="left", overlay_anchor="bottom-right"))
        self.assertEqual((read.anchor, read.side), ("bottom-right", "right"))  # the new key wins
        broken = OverlaySettings.read(Store(overlay_anchor="middle", overlay_offset="-3,x", overlay_monitor="junk",
                                            overlay_screen_rule="x", overlay_return_original="0"))
        self.assertEqual((broken.anchor, broken.offset, broken.monitor, broken.screen_rule, broken.return_original),
                         ("top-right", (16, 16), None, "last", False))
        self.assertEqual(OverlaySettings(side="left").anchor, "top-left")

    def test_default_placement_equals_the_old_algorithm_for_every_work_area(self):
        for area in ((0, 0, 1920, 1040), (-1920, 0, 1920, 1080), (60, 0, 1860, 1080), (0, 40, 1366, 728),
                     (0, 0, 300, 300), (1920, -200, 1280, 1024), (0, 0, 800, 120)):
            for side in ("left", "right"):
                width = min(352, area[2])
                header = min(48, max(1, area[3] // 4))
                height = header + min(420, max(1, area[3] - header - 24))
                self.assertEqual(place_panel(area, (width, height), f"top-{side}", (16, 16)),
                                 old_floating_position(area, side), (area, side))

    def test_corners_use_the_offset_and_the_clamp_keeps_the_whole_panel_inside(self):
        area = (-1920, 0, 1920, 1040)
        self.assertEqual(place_panel(area, PANEL, "top-left", (16, 16)), (-1904, 16))
        self.assertEqual(place_panel(area, PANEL, "bottom-right", (16, 16)), (-368, 556))
        self.assertEqual(place_panel(area, PANEL, "bottom-left", (30, 40)), (-1890, 532))
        for anchor in ANCHORS:
            x, y = place_panel((100, 50, 500, 600), PANEL, anchor, (9000, 9000))
            self.assertTrue(100 <= x <= 100 + 500 - 352 and 50 <= y <= 50 + 600 - 468, anchor)

    def test_monitor_is_found_by_name_then_by_geometry(self):
        screens = [S1, S2]
        self.assertIs(find_monitor(screens, MonitorRef(S2.name, (5, 5, 5, 5))), S2)
        self.assertIs(find_monitor(screens, MonitorRef("\\\\.\\DISPLAY9", S2.geometry)), S2)
        self.assertIsNone(find_monitor(screens, MonitorRef("\\\\.\\DISPLAY9", (7, 7, 800, 600))))
        self.assertEqual(MonitorRef.decode(MonitorRef.of(S2).encode()), MonitorRef.of(S2))

    def test_screen_rules(self):
        screens = [S1, S2]
        ref = MonitorRef.of(S2)
        self.assertIs(resolve_screen(screens, "last", ref), S2)
        self.assertIs(resolve_screen([S1], "last", ref), S1)
        self.assertIs(resolve_screen(screens, "primary", ref), S1)
        self.assertIs(resolve_screen(screens, "fixed", ref, point=(10, 10)), S2)
        self.assertIs(resolve_screen([S1], "fixed", ref), S1)
        # Nothing remembered yet: the screen under the pointer, as before this feature.
        self.assertIs(resolve_screen(screens, "last", None, point=(-5, 5)), S2)
        self.assertIs(resolve_screen(screens, "last", None, point=(99999, 5)), S1)
        self.assertIs(resolve_screen(screens, "last", None, current=S2, point=(5, 5)), S2)

    def test_labels(self):
        self.assertEqual(screen_label([S1, S2], S1), "화면 1 · 1920×1080 · 주 모니터")
        self.assertEqual(screen_label([S1, S2], S2), "화면 2 · 1920×1080")
        self.assertEqual(screen_number([S2, S1], S2), 2)  # the Windows number, not the list position
        self.assertEqual(placement_summary([S1, S2], S2, "bottom-right"), "화면 2 · 오른쪽 아래")
        scaled = ScreenInfo("DP-1", (0, 0, 1280, 720), (0, 0, 1280, 720), 1.5, True)
        self.assertEqual(screen_label([scaled], scaled), "화면 1 · 1920×1080 · 주 모니터")


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class PanelPlacementQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from schedule_helper.desktop_store import DesktopStore
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "placement.db")
        self.addCleanup(self.store.close)
        self.screens = [S1, S2]
        self.cursor = QPoint(10, 10)
        self.overlays = []

    def make(self, settings=None, *, committer=None):
        from schedule_helper.qt_overlay import OverlayController
        for key, value in (settings or {}).items():
            self.store.set_setting(key, value)
        overlay = OverlayController(lambda: None, lambda: None, lambda _: None, settings=self.store,
                                    screens=lambda: list(self.screens))
        overlay.cursor_pos = lambda: self.cursor
        if committer:
            overlay.set_placement_committer(committer)
        self.overlays.append(overlay)
        self.addCleanup(overlay.close)
        return overlay

    @staticmethod
    def rect(overlay):
        united = overlay.header.geometry().united(overlay.body.geometry())
        return united.x(), united.y(), united.width(), united.height()

    def assert_inside(self, overlay, area):
        x, y, width, height = self.rect(overlay)
        left, top, area_width, area_height = area
        self.assertTrue(left <= x and top <= y and x + width <= left + area_width and y + height <= top + area_height,
                        f"{(x, y, width, height)} is outside {area}")

    def action(self, overlay, name, *, tray=False):
        menu = QMenu()
        self.addCleanup(menu.deleteLater)
        overlay.fill_position_menu(menu, "tray.position" if tray else "overlay.menu")
        found = menu.findChild(QAction, name)
        self.assertIsNotNone(found, name)
        return found

    # PP-01 ---------------------------------------------------------------------------------------------------
    def test_pp01_old_left_side_setting_places_the_panel_like_before_and_writes_nothing(self):
        self.cursor = QPoint(-100, 100)  # the old rule: the screen under the pointer when the panel appears
        overlay = self.make({"overlay_side": "left"})
        overlay.show()
        self.assertEqual(self.rect(overlay)[:2], (-1920 + 16, 16))
        self.assertEqual(self.rect(overlay)[:2], old_floating_position(S2.available, "left"))
        for key in ("overlay_anchor", "overlay_offset", "overlay_monitor", "overlay_screen_rule", "overlay_return_original"):
            self.assertIsNone(self.store.get_setting(key), key)
        self.assertEqual(self.store.get_setting("overlay_side"), "left")

    def test_pp01_user_without_any_placement_key_gets_top_right_of_the_pointer_screen(self):
        overlay = self.make()
        overlay.show()
        self.assertEqual(self.rect(overlay)[:2], old_floating_position(S1.available, "right"))
        self.assertEqual(self.rect(overlay)[:2], (1552, 16))
        self.assertEqual(self.store.get_setting("overlay_anchor"), None)

    # PP-02 ---------------------------------------------------------------------------------------------------
    def test_pp02_screen_and_corner_chosen_in_the_menu_come_back_after_a_restart(self):
        first = self.make()
        first.show()
        self.action(first, "overlay.menu.screen.2").trigger()
        self.action(first, "overlay.menu.corner.bottom-right").trigger()
        self.assertEqual(self.rect(first)[:2], (-368, 596))
        first.close()
        second = self.make()  # the pointer is on screen 1
        second.show()
        self.assertEqual(self.rect(second)[:2], (-368, 596))
        self.assert_inside(second, S2.available)

    # PP-03 ---------------------------------------------------------------------------------------------------
    def test_pp03_four_corners_sit_16px_from_the_work_area_and_default_is_the_old_rule(self):
        overlay = self.make({"overlay_side": "left"})
        overlay.show()
        area_left, area_top, area_width, area_height = S1.available
        expected = {"top-left": (16, 16), "top-right": (1552, 16), "bottom-left": (16, 556), "bottom-right": (1552, 556)}
        for corner, position in expected.items():
            self.action(overlay, f"overlay.menu.corner.{corner}").trigger()
            self.assertEqual(self.rect(overlay)[:2], position, corner)
            self.assertTrue(self.action(overlay, f"overlay.menu.corner.{corner}").isChecked())
            self.assertEqual(self.store.get_setting("overlay_anchor"), corner)
            self.assertEqual(self.store.get_setting("overlay_side"), corner.split("-")[1])
        self.action(overlay, "overlay.menu.position.reset").trigger()
        self.assertEqual(self.rect(overlay)[:2], old_floating_position(S1.available, "right"))
        for key in ("overlay_anchor", "overlay_side", "overlay_offset", "overlay_monitor", "overlay_screen_rule"):
            self.assertIsNone(self.store.get_setting(key), key)

    def test_pp03_menu_changes_run_through_the_settings_apply_path_and_can_be_undone(self):
        from schedule_helper.qt_preferences import PreferencesPanel
        from schedule_helper.settings_changes import SettingsChangeLog
        log = SettingsChangeLog()
        holder = {"overlay": None}
        panel = PreferencesPanel(self.store, lambda: None, overlay=lambda: holder["overlay"], ordinary_workspace=True, log=log)
        self.addCleanup(panel.close)
        overlay = holder["overlay"] = self.make(committer=panel.commit_placement)
        overlay.show()
        self.action(overlay, "overlay.menu.corner.bottom-left").trigger()
        self.assertEqual(log.latest("general").label, "패널 위치")
        self.assertEqual(self.rect(overlay)[:2], (16, 556))
        self.assertIn("화면 1 · 왼쪽 아래", panel.section_summary("panel"))
        self.assertTrue(log.undo("general").ok)
        self.assertIsNone(self.store.get_setting("overlay_anchor"))
        self.assertEqual(self.rect(overlay)[:2], (1552, 16))
        self.action(overlay, "overlay.menu.corner.bottom-left").trigger()
        self.action(overlay, "overlay.menu.position.reset").trigger()
        self.assertEqual(self.rect(overlay)[:2], (1552, 16))
        self.assertTrue(log.undo("general").ok)  # back to bottom-left
        self.assertEqual(self.rect(overlay)[:2], (16, 556))

    def test_pp03_a_failing_live_configure_rolls_the_menu_change_back(self):
        from schedule_helper.qt_preferences import PreferencesPanel
        from schedule_helper.settings_changes import SettingsChangeLog
        log = SettingsChangeLog()
        holder = {"overlay": None}
        panel = PreferencesPanel(self.store, lambda: None, overlay=lambda: holder["overlay"], ordinary_workspace=True, log=log)
        self.addCleanup(panel.close)
        overlay = holder["overlay"] = self.make(committer=panel.commit_placement)
        overlay.show()
        real = overlay.configure

        def refuse(requested):
            if requested.anchor == "bottom-right":
                raise ValueError("Windows 작업 영역을 확보하지 못했습니다.")
            real(requested)

        with patch.object(overlay, "configure", refuse):
            self.action(overlay, "overlay.menu.corner.bottom-right").trigger()
        self.assertIsNone(self.store.get_setting("overlay_anchor"))
        self.assertIsNone(log.latest("general"))
        self.assertEqual(self.rect(overlay)[:2], (1552, 16))

    def test_menu_lists_every_screen_and_the_corners_with_the_current_choice_checked(self):
        overlay = self.make({"overlay_anchor": "bottom-left", "overlay_monitor": MonitorRef.of(S2).encode()})
        overlay.show()
        menu = QMenu()
        self.addCleanup(menu.deleteLater)
        overlay.fill_position_menu(menu, "overlay.menu")
        screens = {action.objectName(): action for action in menu.findChildren(QAction)
                   if action.objectName().startswith("overlay.menu.screen.")}
        self.assertEqual({name: action.text() for name, action in screens.items()},
                         {"overlay.menu.screen.1": "화면 1 · 1920×1080 · 주 모니터", "overlay.menu.screen.2": "화면 2 · 1920×1080"})
        self.assertEqual([action.isChecked() for action in screens.values()], [False, True])
        corners = {action.objectName(): action for action in menu.findChildren(QAction)
                   if action.objectName().startswith("overlay.menu.corner.")}
        self.assertEqual({name.rsplit(".", 1)[1]: action.isChecked() for name, action in corners.items()},
                         {"top-right": False, "bottom-right": False, "top-left": False, "bottom-left": True})
        self.assertEqual(self.action(overlay, "overlay.menu.position.reset").text(), "기본 위치로 되돌리기")
        self.assertEqual(overlay.placement_summary(), "화면 2 · 왼쪽 아래")

    def test_header_menu_button_opens_the_menu_with_the_dashboard_and_the_position_submenu(self):
        opened = []
        overlay = self.make()
        menu = overlay.build_menu()
        self.addCleanup(menu.deleteLater)
        self.assertEqual(menu.findChild(QAction, "overlay.menu.dashboard").text(), "대시보드 열기")
        position = menu.findChild(QMenu, "overlay.menu.position")
        self.assertEqual(position.title(), "패널 위치")
        self.assertEqual(position.findChild(QMenu, "overlay.menu.screens").title(), "다른 화면으로")
        button = overlay.header.findChild(QPushButton, "dashboard")
        with patch.object(QMenu, "popup", lambda self_, *a: opened.append(self_)):
            button.click()
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0].objectName(), "overlay.menu")

    # PP-04 ---------------------------------------------------------------------------------------------------
    def test_pp04_removed_monitor_falls_back_to_the_primary_and_the_panel_returns_when_it_is_back(self):
        overlay = self.make({"overlay_anchor": "bottom-right", "overlay_monitor": MonitorRef.of(S2).encode()})
        overlay.show()
        self.assertEqual(self.rect(overlay)[:2], (-368, 596))
        self.screens = [S1]
        overlay.refresh_screens()
        self.assertEqual(self.rect(overlay)[:2], (1552, 556))  # same corner on the primary screen
        self.assert_inside(overlay, S1.available)
        self.assertEqual(MonitorRef.decode(self.store.get_setting("overlay_monitor")), MonitorRef.of(S2))
        self.screens = [S1, S2]
        overlay.refresh_screens()
        self.assertEqual(self.rect(overlay)[:2], (-368, 596))
        self.assert_inside(overlay, S2.available)

    def test_pp04_the_monitor_is_found_again_by_geometry_when_windows_renames_it(self):
        overlay = self.make({"overlay_monitor": MonitorRef.of(S2).encode()})
        overlay.show()
        renamed = ScreenInfo("\\\\.\\DISPLAY7", S2.geometry, S2.available, 1.0, False)
        self.screens = [S1]
        overlay.refresh_screens()
        self.assertEqual(self.rect(overlay)[:2], (1552, 16))
        self.screens = [S1, renamed]
        overlay.refresh_screens()
        self.assertEqual(self.rect(overlay)[:2], (-1920 + 1920 - 352 - 16, 16))

    def test_pp04_with_return_to_original_off_the_panel_stays_on_the_primary_after_the_settle_window(self):
        now = [100.0]
        overlay = self.make({"overlay_return_original": "0", "overlay_monitor": MonitorRef.of(S2).encode()})
        overlay.clock = lambda: now[0]
        overlay.show()
        self.screens = [S1]
        overlay.refresh_screens()
        self.assertEqual(self.rect(overlay)[:2], (1552, 16))  # moves at once to stay visible
        self.assertEqual(MonitorRef.decode(self.store.get_setting("overlay_monitor")), MonitorRef.of(S2))  # not yet
        now[0] += 1.0
        overlay.refresh_screens()
        self.assertEqual(MonitorRef.decode(self.store.get_setting("overlay_monitor")), MonitorRef.of(S2))
        now[0] += 1.5  # stable for 2.5 s
        overlay.refresh_screens()
        self.assertEqual(MonitorRef.decode(self.store.get_setting("overlay_monitor")), MonitorRef.of(S1))
        self.screens = [S1, S2]
        overlay.refresh_screens()
        self.assertEqual(self.rect(overlay)[:2], (1552, 16))

    def test_pp04_a_transient_disconnect_never_overwrites_the_remembered_monitor(self):
        now = [100.0]
        overlay = self.make({"overlay_return_original": "0", "overlay_monitor": MonitorRef.of(S2).encode()})
        overlay.clock = lambda: now[0]
        overlay.show()
        remembered = self.store.get_setting("overlay_monitor")
        self.screens = []  # every screen gone (sleep, remote session)
        for _ in range(3):
            now[0] += 5.0  # even a long empty list must not adopt anything
            overlay.refresh_screens()
        self.assertEqual(self.store.get_setting("overlay_monitor"), remembered)
        self.screens = [S1]
        overlay.refresh_screens()
        now[0] += 0.5
        overlay.refresh_screens()
        self.screens = [S1, S2]  # back inside the settle window
        overlay.refresh_screens()
        now[0] += 10.0
        overlay.refresh_screens()
        self.assertEqual(self.store.get_setting("overlay_monitor"), remembered)
        self.assertEqual(self.rect(overlay)[0], -368)

    def test_pp04_primary_rule_ignores_the_remembered_monitor_and_fixed_rule_always_returns(self):
        overlay = self.make({"overlay_screen_rule": "primary", "overlay_monitor": MonitorRef.of(S2).encode()})
        overlay.show()
        self.assertEqual(self.rect(overlay)[:2], (1552, 16))
        pinned = self.make({"overlay_screen_rule": "fixed", "overlay_return_original": "0",
                            "overlay_monitor": MonitorRef.of(S2).encode()})
        pinned.show()
        self.assertEqual(self.rect(pinned)[0], -368)
        self.screens = [S1]
        pinned.refresh_screens()
        self.assertEqual(self.rect(pinned)[0], 1552)
        self.screens = [S1, S2]
        pinned.refresh_screens()
        self.assertEqual(self.rect(pinned)[0], -368)

    # PP-05 ---------------------------------------------------------------------------------------------------
    def test_pp05_the_whole_panel_stays_inside_a_shrunken_work_area_and_the_offsets_are_kept(self):
        overlay = self.make({"overlay_anchor": "bottom-right", "overlay_offset": "300,200"})
        overlay.show()
        self.assertEqual(self.rect(overlay)[:2], (1268, 372))
        for geometry, available in (((0, 0, 1920, 1080), (0, 40, 1920, 1040)),     # taskbar moved to the top
                                    ((0, 0, 1024, 768), (0, 0, 1024, 728)),          # lower resolution
                                    ((0, 0, 500, 400), (0, 0, 500, 400))):           # tiny screen, offsets larger than it
            self.screens = [ScreenInfo(S1.name, geometry, available, 1.0, True), S2]
            overlay.refresh_screens()
            self.assert_inside(overlay, available)
            self.assertEqual(self.store.get_setting("overlay_offset"), "300,200")
        self.screens = [S1, S2]
        overlay.refresh_screens()
        self.assertEqual(self.rect(overlay)[:2], (1268, 372))

    def test_pp05_a_screen_left_of_the_primary_is_clamped_in_its_own_coordinates(self):
        overlay = self.make({"overlay_anchor": "top-left", "overlay_offset": "5000,5000",
                             "overlay_monitor": MonitorRef.of(S2).encode()})
        overlay.show()
        self.assert_inside(overlay, S2.available)
        self.assertEqual(self.rect(overlay)[:2], (-352, 612))  # pushed to the far corner of that screen, not beyond it

    # PP-06 ---------------------------------------------------------------------------------------------------
    def test_pp06_tray_reset_shows_a_hidden_panel_on_the_primary_screen_at_the_default_position(self):
        overlay = self.make({"overlay_anchor": "bottom-left", "overlay_side": "left", "overlay_offset": "9000,9000",
                             "overlay_monitor": MonitorRef.of(S2).encode()})
        overlay.show()
        overlay.hide()
        self.assertFalse(overlay.header.isVisible())
        tray = QMenu()
        self.addCleanup(tray.deleteLater)
        submenu, reset = overlay.add_tray_position_menu(tray)
        self.assertEqual((submenu.title(), reset.text()), ("패널 위치", "패널 위치 초기화"))
        self.assertEqual((submenu.objectName(), reset.objectName()), ("tray.position", "tray.position.reset"))
        reset.trigger()
        self.assertTrue(overlay.header.isVisible())
        self.assertEqual(self.rect(overlay)[:2], (1552, 16))
        self.assert_inside(overlay, S1.available)
        self.assertIsNone(self.store.get_setting("overlay_anchor"))
        self.assertIsNone(self.store.get_setting("overlay_offset"))
        self.assertEqual(MonitorRef.decode(self.store.get_setting("overlay_monitor")), MonitorRef.of(S1))

    def test_pp06_the_tray_submenu_has_the_same_entries_as_the_header_menu(self):
        overlay = self.make()
        overlay.show()
        tray = QMenu()
        self.addCleanup(tray.deleteLater)
        submenu, _ = overlay.add_tray_position_menu(tray)
        submenu.aboutToShow.emit()
        names = {action.objectName() for action in submenu.findChildren(QAction)}
        self.assertTrue({"tray.position.screen.1", "tray.position.screen.2", "tray.position.default",
                         *(f"tray.position.corner.{corner}" for corner in ANCHORS)} <= names)

    def test_workspace_connects_the_menu_to_the_settings_change_log(self):
        from schedule_helper.desktop import Workspace
        from schedule_helper.qt_overlay import OverlayController
        window = Workspace(self.store)
        self.addCleanup(window.close)
        window.clock.stop()
        overlay = OverlayController(window.open_dashboard, window.open_input, window.complete, settings=self.store,
                                    screens=lambda: list(self.screens))
        self.addCleanup(overlay.close)
        window.attach_overlay(overlay)
        overlay.show()
        self.action(overlay, "overlay.menu.corner.bottom-right").trigger()
        self.assertEqual(window.settings_log.latest("general").label, "패널 위치")
        self.assertEqual(self.store.get_setting("overlay_anchor"), "bottom-right")
        self.assertTrue(window.settings_log.undo("general").ok)
        self.assertIsNone(self.store.get_setting("overlay_anchor"))
        self.assertEqual(self.rect(overlay)[:2], (1552, 16))


if __name__ == "__main__":
    unittest.main()
