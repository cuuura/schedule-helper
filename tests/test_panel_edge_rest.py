"""EH-11..EH-20 (docs/qa/PANEL-EDGE-HIDE.md): 가장자리로 비키기 · 평소 상태 "숨겨 두기".

The setting (``overlay_edge_rest``), its settings row and ≡/tray menu item, the panel that rests hidden behind its arrow
handle, the ways it closes again, the panel hotkey, and the handle's 임박·초과 badge. Pointer, clock and the left mouse
button are injected; nothing here touches the real mouse.
"""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QEnterEvent, QKeyEvent, QMouseEvent
    from PySide6.QtWidgets import QApplication, QPushButton, QRadioButton
except ModuleNotFoundError:
    QApplication = None

import test_panel_placement as base
import test_panel_settings_ui as ui
from test_panel_always_visible import EXPANDED, FAR, HIDDEN
from test_panel_drag_modes import FakeAppBar
from schedule_helper.overlay_placement import (EDGE_REST_EFFECTS, EDGE_REST_LABELS, EDGE_RESTS, OverlaySettings)

REST = {"overlay_edge_rest": "hidden"}


class MouseWindows(ui.FakeWindows):
    """FakeWindows whose left button (virtual key 0x01) is under the test's control."""

    def __init__(self):
        super().__init__()
        self.left = False

    def key_down(self, key):
        return self.left if key == 0x01 else False

    def style(self, *_args, **_kwargs):
        pass


class Store(dict):
    def get_setting(self, key, default=None):
        return self.get(key, default)


class EdgeRestSettingTests(unittest.TestCase):
    def test_eh11_default_open_and_invalid_or_missing_values_mean_open(self):
        self.assertEqual(OverlaySettings().edge_rest, "open")
        self.assertEqual(OverlaySettings.read(Store()).edge_rest, "open")
        self.assertEqual(OverlaySettings.read(Store(overlay_edge_rest="hidden")).edge_rest, "hidden")
        for bad in ("", "1", "Hidden", "none", "closed"):
            self.assertEqual(OverlaySettings.read(Store(overlay_edge_rest=bad)).edge_rest, "open", bad)
        self.assertEqual(OverlaySettings(edge_rest="nonsense").edge_rest, "open")
        self.assertEqual(EDGE_RESTS, ("open", "hidden"))
        self.assertEqual(EDGE_REST_LABELS, ("펼쳐 두기", "숨겨 두기"))
        self.assertEqual(EDGE_REST_EFFECTS[0], "평소에는 펼쳐 두고, 마우스를 올리면 화면 밖으로 숨습니다.")
        self.assertEqual(EDGE_REST_EFFECTS[1], "평소에는 화면 밖에 숨겨 두고, 가장자리의 화살표를 눌러야 펼쳐집니다.")

    def test_eh11_the_rest_state_is_not_part_of_the_position_key(self):
        self.assertEqual(OverlaySettings(placement=1).position_key,
                         OverlaySettings(placement=1, edge_rest="hidden").position_key)


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class EdgeRestSettingsUiTests(unittest.TestCase):
    setUpClass = base.PanelPlacementQtTests.setUpClass
    make = base.PanelPlacementQtTests.make
    build = ui.PanelSettingsUiTests.build
    action = base.PanelPlacementQtTests.action

    def setUp(self):
        base.PanelPlacementQtTests.setUp(self)
        self.screens = [base.S1, base.S2]
        self.holder = {"overlay": None}
        patcher = patch("schedule_helper.qt_overlay.QCursor.pos", lambda: FAR)
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def rows(panel, key):
        return [radio for radio in panel.findChildren(QRadioButton) if radio.property("presetKey") == key]

    def rest_radios(self, panel):
        radios = self.rows(panel, "panelEdgeRest")
        self.assertEqual([radio.text() for radio in radios], ["펼쳐 두기", "숨겨 두기"])
        return radios

    def test_eh12_the_row_is_visible_and_enabled_only_for_가장자리로_비키기(self):
        panel, overlay = self.build({"overlay_placement": "1"})
        open_radio, hidden_radio = self.rest_radios(panel)
        self.assertTrue(hidden_radio.isVisibleTo(panel) and hidden_radio.isEnabled())
        self.assertEqual(hidden_radio.parentWidget().objectName(), "panelEdgeRest")
        self.assertTrue(open_radio.isChecked())
        self.assertEqual(hidden_radio.accessibleName(), "평소 상태 · 숨겨 두기")
        self.assertEqual(hidden_radio.toolTip(), EDGE_REST_EFFECTS[1])
        for mode in (0,):  # (자리 확보 needs the real AppBar API: its row logic is the same)
            self.rows(panel, "panelPlacement")[mode].click()
            QApplication.processEvents()
            self.assertEqual(self.store.get_setting("overlay_placement"), str(mode))
            self.assertFalse(hidden_radio.isVisibleTo(panel), mode)
            self.assertFalse(hidden_radio.isEnabled(), mode)
        self.rows(panel, "panelPlacement")[1].click()
        QApplication.processEvents()
        self.assertTrue(hidden_radio.isVisibleTo(panel) and hidden_radio.isEnabled())

    def test_eh12_choosing_숨겨_두기_is_stored_applied_summarised_and_undone(self):
        panel, overlay = self.build({"overlay_placement": "1"})
        open_radio, hidden_radio = self.rest_radios(panel)
        self.assertFalse(overlay._edge_hidden)
        hidden_radio.click()
        QApplication.processEvents()
        self.assertEqual(self.store.get_setting("overlay_edge_rest"), "hidden")
        self.assertEqual(overlay._preferences.edge_rest, "hidden")
        self.assertTrue(overlay._edge_hidden)  # the live panel follows at once
        self.assertEqual(self.log.latest("general").label, "평소 상태")
        self.assertIn(("overlay_edge_rest", "가장자리로 비키기 평소 상태", None, "숨겨 두기", "펼쳐 두기"),
                      panel._default_plan())
        self.assertTrue(self.log.undo("general").ok)
        QApplication.processEvents()
        self.assertIn(self.store.get_setting("overlay_edge_rest"), (None, "open"))
        self.assertEqual(overlay._preferences.edge_rest, "open")
        self.assertFalse(overlay._edge_hidden)
        self.assertTrue(open_radio.isChecked())

    def test_eh12_the_defaults_button_restores_open(self):
        panel, overlay = self.build({"overlay_placement": "1", **REST})
        self.assertTrue(self.rest_radios(panel)[1].isChecked())
        with patch("schedule_helper.qt_preferences.confirm_reset", return_value=True):
            panel.reset_defaults()
        QApplication.processEvents()
        self.assertEqual(OverlaySettings.read(self.store).edge_rest, "open")

    def test_eh13_the_menu_item_is_checkable_enabled_in_mode_1_only_and_goes_through_the_commit_path(self):
        panel, overlay = self.build({"overlay_placement": "1"})
        for tray in (False, True):
            item = self.action(overlay, "tray.position.edgeRest" if tray else "overlay.menu.edgeRest", tray=tray)
            self.assertEqual(item.text(), "평소에 숨겨 두기")
            self.assertTrue(item.isCheckable() and item.isEnabled() and not item.isChecked())
        item = self.action(overlay, "overlay.menu.edgeRest")
        item.trigger()
        QApplication.processEvents()
        self.assertEqual(self.store.get_setting("overlay_edge_rest"), "hidden")
        self.assertEqual(self.log.latest("general").label, "평소 상태")
        self.assertTrue(self.action(overlay, "overlay.menu.edgeRest").isChecked())
        self.assertTrue(self.rest_radios(panel)[1].isChecked())  # the settings page follows
        self.action(overlay, "tray.position.edgeRest", tray=True).trigger()  # unchecking from the tray menu
        QApplication.processEvents()
        self.assertEqual(OverlaySettings.read(self.store).edge_rest, "open")
        self.assertTrue(self.log.undo("general").ok)  # one entry per change
        self.assertEqual(OverlaySettings.read(self.store).edge_rest, "hidden")
        self.store.set_setting("overlay_placement", "0")
        overlay.configure(OverlaySettings.read(self.store))
        self.assertFalse(self.action(overlay, "overlay.menu.edgeRest").isEnabled())

    def test_eh13_the_menu_item_works_without_a_settings_page_too(self):
        overlay = self.make({"overlay_placement": "1"})
        overlay.show()
        self.action(overlay, "overlay.menu.edgeRest").trigger()
        self.assertEqual(self.store.get_setting("overlay_edge_rest"), "hidden")
        self.assertTrue(overlay._edge_hidden)


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class EdgeRestPanelTests(unittest.TestCase):
    setUpClass = base.PanelPlacementQtTests.setUpClass
    make = base.PanelPlacementQtTests.make

    def setUp(self):
        base.PanelPlacementQtTests.setUp(self)
        self.now = 100.0
        self.pointer = FAR
        patcher = patch("schedule_helper.qt_overlay.QCursor.pos", lambda: self.pointer)
        patcher.start()
        self.addCleanup(patcher.stop)

    def open(self, settings=None, *, mode=1, rest=True):
        values = {"overlay_placement": str(mode), **(REST if rest else {}), **(settings or {})}
        overlay = self.make(values)
        overlay.clock = lambda: self.now
        if mode == 2:
            overlay._appbar = FakeAppBar(overlay)
        overlay.show()
        self.windows = overlay._windows = MouseWindows()
        return overlay

    def poll(self, overlay, pointer=None, seconds=0.0):
        self.now += seconds
        if pointer is not None:
            self.pointer = pointer
        overlay._poll_pointer()

    def state(self, overlay):
        handle = overlay._edge_handle
        return overlay.header.isVisible(), overlay.body.isVisible(), handle is not None and handle.isVisible()

    @staticmethod
    def whole(overlay):
        return overlay._edge_rect

    def on_handle(self, overlay):
        return overlay._edge_handle.geometry().center()

    def click_handle(self, overlay):
        handle = overlay._edge_handle
        point = handle.rect().center()
        for kind, buttons in ((QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton),
                              (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
            QApplication.sendEvent(handle, QMouseEvent(kind, QPointF(point), QPointF(handle.mapToGlobal(point)),
                                                       Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier))

    def open_by_click(self, overlay):
        self.poll(overlay, self.on_handle(overlay))
        self.click_handle(overlay)
        self.assertEqual(self.state(overlay), EXPANDED)

    def press_at(self, overlay, point):
        """One left-button press (rising edge seen by one poll tick) with the pointer at ``point``, then the release."""
        self.windows.left = True
        self.poll(overlay, point)
        self.windows.left = False
        self.poll(overlay)

    # EH-14: the rest state is hidden --------------------------------------------------------------------------
    def test_eh14_it_starts_hidden_with_only_the_handle(self):
        for settings, glyph in (({}, "‹"), ({"overlay_anchor": "top-left"}, "›")):
            overlay = self.open(settings)
            self.assertEqual(self.state(overlay), HIDDEN)
            self.assertEqual(overlay._edge_handle.glyph, glyph)
            self.poll(overlay, seconds=30)
            self.assertEqual(self.state(overlay), HIDDEN)
            overlay.close()

    def test_eh14_it_is_hidden_even_with_the_pointer_on_the_panel_when_shown(self):
        self.pointer = QPoint(1800, 100)  # where the panel would be
        overlay = self.open()
        self.assertEqual(self.state(overlay), HIDDEN)

    def test_eh14_the_open_rest_state_is_unchanged(self):
        overlay = self.open(rest=False)
        self.assertEqual(self.state(overlay), EXPANDED)
        self.assertTrue(overlay._collapse.isHidden())
        self.poll(overlay, overlay.body.geometry().center())
        self.assertEqual(self.state(overlay), HIDDEN)  # today's hide under the pointer
        self.poll(overlay, FAR)
        self.poll(overlay, seconds=0.4)
        self.assertEqual(self.state(overlay), EXPANDED)  # and today's auto-expand

    def test_eh14_other_modes_ignore_the_setting(self):
        for mode in (0, 2):
            overlay = self.open(mode=mode)
            self.assertEqual(overlay.header.isVisible() and overlay.body.isVisible(), True, mode)
            self.assertTrue(overlay._collapse.isHidden(), mode)
            overlay.close()

    def test_eh14_switching_the_setting_while_visible_follows_without_a_new_placement(self):
        overlay = self.open(rest=False)
        placed = overlay.header.geometry()
        self.assertEqual(self.state(overlay), EXPANDED)
        with patch.object(type(overlay), "_place", side_effect=AssertionError("no re-placement")):
            overlay.configure(OverlaySettings.read(_View(self.store, REST)))
            self.poll(overlay)
            self.assertEqual(self.state(overlay), HIDDEN)
            overlay.configure(OverlaySettings.read(_View(self.store, {"overlay_edge_rest": "open"})))
            self.poll(overlay)
            self.assertEqual(self.state(overlay), EXPANDED)
        self.assertEqual(overlay.header.geometry(), placed)

    def test_eh14_leaving_조작_모드_returns_to_hidden(self):
        overlay = self.open()
        self.open_by_click(overlay)
        self.poll(overlay, FAR, seconds=0.0)
        overlay._toggle_edit()
        self.assertTrue(overlay._editing)
        self.poll(overlay, FAR, seconds=5)
        self.assertEqual(self.state(overlay), EXPANDED)  # never closes while operating
        overlay._leave_edit(True)
        self.assertEqual(self.state(overlay), HIDDEN)

    def test_eh14_leaving_조작_모드_with_the_pointer_on_the_panel_closes_by_the_leave_rule(self):
        overlay = self.open()
        self.open_by_click(overlay)
        overlay._toggle_edit()
        self.pointer = overlay.body.geometry().center()
        overlay._leave_edit(True)
        self.assertEqual(self.state(overlay), EXPANDED)
        self.poll(overlay, FAR)
        self.poll(overlay, seconds=0.2)
        self.assertEqual(self.state(overlay), EXPANDED)
        self.poll(overlay, seconds=0.2)
        self.assertEqual(self.state(overlay), HIDDEN)

    def test_eh14_entering_조작_모드_from_hidden_brings_the_panel_back(self):
        overlay = self.open()
        overlay._toggle_edit()
        self.assertEqual(self.state(overlay), EXPANDED)
        overlay._leave_edit(True)
        self.assertEqual(self.state(overlay), HIDDEN)

    def test_eh14_a_new_show_starts_hidden_again(self):
        overlay = self.open()
        self.open_by_click(overlay)
        overlay.hide()
        self.assertEqual(self.state(overlay), (False, False, False))
        overlay.show()
        self.assertEqual(self.state(overlay), HIDDEN)

    # EH-15: hover and distance never open -----------------------------------------------------------------------
    def test_eh15_resting_on_the_handle_does_not_open_but_highlights(self):
        overlay = self.open()
        self.poll(overlay, self.on_handle(overlay))
        self.poll(overlay, seconds=0.3)
        self.poll(overlay, seconds=10)
        self.assertEqual(self.state(overlay), HIDDEN)
        self.assertTrue(overlay._edge_hidden and overlay._edge_rest_at is None)
        handle = overlay._edge_handle
        here = QPointF(5, 5)
        QApplication.sendEvent(handle, QEnterEvent(here, here, here))
        self.assertTrue(handle._hot)
        QApplication.sendEvent(handle, QEvent(QEvent.Type.Leave))
        self.assertFalse(handle._hot)

    def test_eh15_a_far_pointer_never_opens_and_neither_does_one_near_the_panel(self):
        overlay = self.open()
        for point in (FAR, overlay._edge_rect.center(), QPoint(1900, 5)):
            self.poll(overlay, point)
            self.poll(overlay, seconds=2)
            self.assertEqual(self.state(overlay), HIDDEN, point)

    def test_eh15_the_handle_click_opens_at_once(self):
        overlay = self.open()
        self.open_by_click(overlay)
        self.assertFalse(overlay._edge_hidden)
        self.assertTrue(overlay._wake_allowed())  # cards wake, the header drags, 조작 모드 works: a normal panel
        self.assertTrue(overlay._drag_allowed())

    # EH-16: closing -----------------------------------------------------------------------------------------------
    def test_eh16_the_pointer_outside_for_0_35_seconds_closes_and_a_short_trip_does_not(self):
        overlay = self.open()
        self.open_by_click(overlay)
        self.poll(overlay, overlay.body.geometry().center(), seconds=1)
        self.assertEqual(self.state(overlay), EXPANDED)  # staying on it never closes
        self.poll(overlay, FAR)
        self.poll(overlay, seconds=0.3)
        self.assertEqual(self.state(overlay), EXPANDED)
        self.poll(overlay, overlay.body.geometry().center(), seconds=0.01)  # back in time: the wait starts over
        self.poll(overlay, FAR)
        self.poll(overlay, seconds=0.3)
        self.assertEqual(self.state(overlay), EXPANDED)
        self.poll(overlay, seconds=0.1)
        self.assertEqual(self.state(overlay), HIDDEN)

    def test_eh16_the_margin_around_the_panel_counts_as_inside(self):
        overlay = self.open()
        self.open_by_click(overlay)
        rect = overlay._edge_rect
        self.poll(overlay, QPoint(rect.center().x(), rect.top() - 20))
        self.poll(overlay, seconds=2)
        self.assertEqual(self.state(overlay), EXPANDED)
        self.poll(overlay, QPoint(rect.center().x(), rect.top() - 40))
        self.poll(overlay, seconds=0.4)
        self.assertEqual(self.state(overlay), HIDDEN)

    def test_eh16_a_press_outside_closes_and_a_press_inside_does_not(self):
        overlay = self.open()
        self.open_by_click(overlay)
        self.poll(overlay, overlay.body.geometry().center())
        self.press_at(overlay, overlay.body.geometry().center())
        self.press_at(overlay, overlay.header.geometry().center())
        self.assertEqual(self.state(overlay), EXPANDED)
        self.press_at(overlay, self.on_handle(overlay) if overlay._edge_handle_rect.isNull() else overlay._edge_rect.center())
        self.assertEqual(self.state(overlay), EXPANDED)
        self.press_at(overlay, QPoint(300, 300))  # the desktop or another window
        self.assertEqual(self.state(overlay), HIDDEN)

    def test_eh16_a_held_button_is_one_press_not_a_series(self):
        overlay = self.open()
        self.windows.left = True  # held while the panel opens: the press was not outside
        self.poll(overlay, self.on_handle(overlay))
        self.click_handle(overlay)
        self.poll(overlay, QPoint(300, 300))
        self.assertEqual(self.state(overlay), EXPANDED)
        self.windows.left = False
        self.poll(overlay)

    def test_eh16_a_press_on_an_awake_card_is_inside(self):
        overlay = self.open()
        overlay.update([{"id": 1, "title": "보고서", "status": "할 일", "due": "2030-01-02"}])
        self.open_by_click(overlay)
        self.poll(overlay, overlay.body.geometry().center())
        overlay._wake_card(1)
        self.assertIsNotNone(overlay._wake)
        point = overlay._wake.frameGeometry().center()
        self.press_at(overlay, point)
        self.assertEqual(self.state(overlay), EXPANDED)

    def test_eh16_the_collapse_button_closes(self):
        overlay = self.open()
        self.open_by_click(overlay)
        button = overlay.header.findChild(QPushButton, "panel.collapse")
        self.assertIs(button, overlay._collapse)
        self.assertTrue(button.isVisibleTo(overlay.header))
        self.assertEqual((button.accessibleName(), button.toolTip(), button.text()), ("패널 숨기기", "패널 숨기기", "›"))
        button.click()
        self.assertEqual(self.state(overlay), HIDDEN)
        overlay.close()
        left = self.open({"overlay_anchor": "top-left"})
        self.open_by_click(left)
        self.assertEqual(left._collapse.text(), "‹")

    def test_eh16_the_collapse_button_exists_only_in_mode_1_with_숨겨_두기(self):
        overlay = self.open(rest=False)
        self.assertTrue(overlay._collapse.isHidden())
        overlay.close()
        overlay = self.open(mode=0)
        self.assertTrue(overlay._collapse.isHidden())

    def test_eh16_nothing_closes_while_a_menu_or_dialog_runs(self):
        overlay = self.open()
        self.open_by_click(overlay)
        overlay._menu_open = True
        self.poll(overlay, FAR, seconds=0.0)
        self.poll(overlay, seconds=5)
        self.press_at(overlay, QPoint(300, 300))
        self.assertEqual(self.state(overlay), EXPANDED)
        overlay._menu_open = False
        with patch.object(QApplication, "activeModalWidget", return_value=overlay.header):
            self.poll(overlay, seconds=5)
            self.press_at(overlay, QPoint(300, 300))
            self.assertEqual(self.state(overlay), EXPANDED)
        with patch.object(QApplication, "activePopupWidget", return_value=overlay.header):
            self.poll(overlay, seconds=5)
            self.press_at(overlay, QPoint(300, 300))
            self.assertEqual(self.state(overlay), EXPANDED)
        self.poll(overlay, seconds=0.0)  # the wait only starts once the menu is gone
        self.poll(overlay, seconds=0.2)
        self.assertEqual(self.state(overlay), EXPANDED)
        self.poll(overlay, seconds=0.2)
        self.assertEqual(self.state(overlay), HIDDEN)

    def test_eh16_nothing_closes_in_조작_모드_or_during_a_drag_resize_or_adjustment(self):
        overlay = self.open()
        self.open_by_click(overlay)
        overlay._toggle_edit()
        self.poll(overlay, FAR)
        self.press_at(overlay, QPoint(300, 300))
        self.poll(overlay, seconds=5)
        self.assertEqual(self.state(overlay), EXPANDED)
        self.assertFalse(overlay._collapse.isEnabled())
        overlay._collapse.click()
        self.assertEqual(self.state(overlay), EXPANDED)
        overlay._leave_edit(True)
        self.assertEqual(self.state(overlay), HIDDEN)
        self.open_by_click(overlay)
        for name, value in (("_drag", {"mode": 1}), ("_resize", {}), ("_adjust", {})):
            setattr(overlay, name, value)
            self.pointer = QPoint(300, 300)
            self.windows.left = True
            overlay._update_edge_hide(self.pointer)
            self.now += 5
            self.windows.left = False
            overlay._update_edge_hide(self.pointer)
            self.now += 5
            overlay._update_edge_hide(self.pointer)
            self.assertFalse(overlay._edge_hidden, name)
            setattr(overlay, name, None)
            overlay._edge_left_at = None
            overlay._edge_mouse_down = False

    def test_eh16_there_is_no_escape_close(self):
        overlay = self.open()
        self.open_by_click(overlay)
        QApplication.sendEvent(overlay.body, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
        self.poll(overlay, overlay.body.geometry().center())
        self.assertEqual(self.state(overlay), EXPANDED)

    # EH-17: the panel hotkey ---------------------------------------------------------------------------------------
    def test_eh17_the_hotkey_toggles_opened_and_hidden_and_keeps_the_handle(self):
        overlay = self.open()
        overlay._toggle_visible()
        self.assertEqual(self.state(overlay), EXPANDED)
        self.assertTrue(overlay._visible)
        overlay._toggle_visible()
        self.assertEqual(self.state(overlay), HIDDEN)
        self.assertTrue(overlay._visible)

    def test_eh17_a_hotkey_open_with_the_pointer_elsewhere_waits_for_the_pointer(self):
        overlay = self.open()
        overlay._toggle_visible()
        self.poll(overlay, FAR, seconds=10)
        self.assertEqual(self.state(overlay), EXPANDED)
        self.poll(overlay, overlay.body.geometry().center())
        self.poll(overlay, FAR)
        self.poll(overlay, seconds=0.4)
        self.assertEqual(self.state(overlay), HIDDEN)

    def test_eh17_the_hotkey_in_조작_모드_leaves_it_and_hides(self):
        overlay = self.open()
        overlay._toggle_edit()
        overlay._toggle_visible()
        self.assertFalse(overlay._editing)
        self.assertEqual(self.state(overlay), HIDDEN)

    def test_eh17_the_open_rest_state_keeps_hiding_the_whole_panel(self):
        overlay = self.open(rest=False)
        overlay._toggle_visible()
        self.assertFalse(overlay._visible)
        self.assertEqual(self.state(overlay), (False, False, False))
        overlay._toggle_visible()
        self.assertTrue(overlay._visible)

    # EH-18: reminder cards and the workspace ----------------------------------------------------------------------
    def test_eh18_a_workspace_window_over_the_panel_takes_the_handle(self):
        from PySide6.QtWidgets import QWidget
        overlay = self.open()
        workspace = QWidget()
        self.addCleanup(workspace.close)
        rect = overlay._edge_rect
        workspace.setGeometry(rect.x() - 300, rect.y() + 40, 600, 300)
        workspace.show()
        self.windows.foreground_widget = lambda: workspace
        overlay._workspace = workspace
        self.poll(overlay)
        self.assertEqual(self.state(overlay), (False, False, False))
        workspace.move(0, 0)
        self.poll(overlay)
        self.assertEqual(self.state(overlay), HIDDEN)
        overlay._workspace = None

    # EH-19: the handle's badge ------------------------------------------------------------------------------------
    @staticmethod
    def tasks(imminent, overdue=0, calm=2):
        rows = [{"id": 100 + n, "title": f"곧 {n}", "status": "오늘 마감", "due": "2030-01-02"} for n in range(imminent)]
        rows += [{"id": 200 + n, "title": f"초과 {n}", "status": "마감 초과", "due": "2020-01-02"} for n in range(overdue)]
        rows += [{"id": 300 + n, "title": f"여유 {n}", "status": "할 일", "due": "2030-06-0%d" % (n + 1)} for n in range(calm)]
        return rows

    def test_eh19_without_imminent_tasks_the_handle_is_the_plain_arrow(self):
        overlay = self.open()
        overlay.update(self.tasks(0))
        handle = overlay._edge_handle
        self.assertEqual((handle.badge, handle.badge_text()), (0, ""))
        self.assertEqual((handle.accessibleName(), handle.toolTip()), ("패널 펼치기", "패널 펼치기"))

    def test_eh19_imminent_and_overdue_tasks_count_amber_and_named(self):
        overlay = self.open()
        overlay.update(self.tasks(2, 1))
        handle = overlay._edge_handle
        self.assertEqual((handle.badge, handle.badge_text()), (3, "3"))
        self.assertEqual(handle.accessibleName(), "패널 펼치기 · 임박 3건")
        self.assertEqual(handle.toolTip(), "패널 펼치기 · 임박 3건")
        self.assertEqual(handle.windowTitle(), "업무 비서 · 패널 펼치기")  # the window title the smoke tests read is unchanged
        pixels = handle.grab().toImage()
        centre = pixels.pixelColor(10, 36)  # inside the pill, off the glyphs: amber fill
        from schedule_helper.display_text import soon_colors
        self.assertEqual(centre.name().lower(), soon_colors()[1].lower())
        overlay.update(self.tasks(0))
        self.assertEqual((handle.badge, handle.accessibleName()), (0, "패널 펼치기"))

    def test_eh19_more_than_nine_shows_9_plus(self):
        overlay = self.open()
        overlay.update(self.tasks(9))
        self.assertEqual((overlay._edge_handle.badge_text(), overlay._edge_handle.accessibleName()),
                         ("9", "패널 펼치기 · 임박 9건"))
        overlay.update(self.tasks(8, 4))
        self.assertEqual((overlay._edge_handle.badge_text(), overlay._edge_handle.accessibleName()),
                         ("9+", "패널 펼치기 · 임박 12건"))

    def test_eh19_the_badge_is_there_when_the_handle_first_appears_and_in_the_open_rest_state_too(self):
        overlay = self.open()
        overlay.update(self.tasks(1))
        overlay._edge_handle.deleteLater()
        overlay._edge_handle = None
        self.poll(overlay)
        self.assertEqual(overlay._edge_handle.accessibleName(), "패널 펼치기 · 임박 1건")
        overlay.close()
        plain = self.open(rest=False)
        plain.update(self.tasks(4))
        self.poll(plain, plain.body.geometry().center())  # hides under the pointer
        self.assertEqual(plain._edge_handle.badge_text(), "4")


class _View:
    """A store view with some raw values replaced (what the settings page hands to OverlaySettings.read)."""

    def __init__(self, store, raw):
        self.store, self.raw = store, raw

    def get_setting(self, key, default=None):
        return self.raw[key] if key in self.raw else self.store.get_setting(key, default)


if __name__ == "__main__":
    unittest.main()
