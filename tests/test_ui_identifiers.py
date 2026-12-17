"""SN-00: stable identifiers exist on settings and navigation controls and carry the current visible text."""
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QWidget
from schedule_helper.desktop import Workspace
from schedule_helper.desktop_store import DesktopStore

from ui_ids import NAV, PLAN_TABS, SETTINGS_CATEGORIES, nav_action, plan_tab, preset_option, settings_category, show_settings_category

NAV_TEXT = {"dashboard": "통합 현황", "calendar": "달력", "board": "업무 진행판", "daily": "일자별 업무",
            "briefing": "브리핑", "annual": "연간 업무", "records": "업무 기록", "academic": "학사 일정", "review": "확인함",
            "materials": "미처리 자료함", "settings": "설정"}
# (visible text, accessible name). The AI chip shows the connection state in its text; the menu entry is a QAction (PHASE 2).
MASTHEAD = {"masthead.agent": ("AI 연결 안 됨", "AI 연결 안 됨"), "masthead.quickInput": ("＋  빠른 입력", "＋  빠른 입력")}
SETTINGS_TEXT = {"general": "일반", "sync": "서버·휴대폰 연결", "categories": "업무 구분", "habits": "업무 습관", "academic": "학사 일정", "ai": "AI 연결", "backup": "백업·복원", "troubleshoot": "문제 해결"}
PLAN_TEXT = {"annual": "연간 업무", "repeat": "반복 업무",
             "records": "검색·기록·보고"}


class UiIdentifierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = DesktopStore(Path(directory.name) / "ids.db")
        self.addCleanup(self.store.close)
        self.window = Workspace(self.store)
        self.addCleanup(self.window.close)
        self.window.clock.stop()
        self.window.resize(1400, 820)  # wide enough for the uncollapsed navigation row
        self.window.show()
        self.app.processEvents()

    def unique(self, name, kind=QWidget):
        found = self.window.findChildren(kind, name)
        self.assertEqual(len(found), 1, name)
        return found[0]

    def test_navigation_ids_map_to_sections_and_buttons(self):
        self.assertEqual(set(NAV_TEXT), set(NAV))
        for key, text in NAV_TEXT.items():
            action = nav_action(self.window, key)
            self.assertTrue(action.text().startswith(text), key)
            self.assertEqual(self.unique(f"nav.{key}", QAbstractButton).text(), action.text())
            action.trigger()
            self.assertEqual(self.window.section, text)

    def test_day_list_midnight_notice_has_an_identifier(self):
        notice = self.unique("daily.todayChanged", QAbstractButton)
        self.assertEqual(notice.text(), "오늘이 바뀌었습니다 · 오늘로 이동")
        self.assertFalse(notice.isVisible())

    def test_masthead_ids_keep_the_visible_text_as_accessible_name(self):
        for name, texts in MASTHEAD.items():
            control = self.unique(name, QAbstractButton)
            self.assertEqual((control.text(), control.accessibleName()), texts)
        manual = self.unique("masthead.manual", QAction)
        self.assertEqual(manual.text(), "직접 등록")

    def test_settings_categories_and_planning_tabs_have_ids(self):
        self.assertEqual(set(SETTINGS_TEXT), set(SETTINGS_CATEGORIES))
        for key, text in SETTINGS_TEXT.items():
            show_settings_category(self.window, key)
            self.assertEqual(settings_category(self.window), key)
            self.assertEqual(self.unique(f"settingsCat.{key}", QAbstractButton).text(), text)
            self.assertEqual(self.unique(f"settingsCat.{key}", QAbstractButton).accessibleName(), text)
        self.assertEqual(set(PLAN_TEXT), set(PLAN_TABS))
        for key, text in PLAN_TEXT.items():
            self.window.plan_panel.show_tab(key)
            self.assertEqual(plan_tab(self.window), key)
            self.assertEqual(self.window.plan_panel.tabs.tabText(self.window.plan_panel.tabs.currentIndex()), text)

    def test_records_view_selector_is_the_automation_anchor_of_the_records_page(self):
        """업무 기록 has one page, so its tab bar is hidden; UI Automation anchors on the view selector instead."""
        nav_action(self.window, "records").trigger()
        self.app.processEvents()
        selector = self.unique("records.kind", QComboBox)
        self.assertIs(selector, self.window.plan_panel.record_kind)
        self.assertEqual(selector.accessibleName(), "업무 기록 보기")
        self.assertTrue(selector.isVisible())
        self.assertTrue(self.window.plan_panel.tabs.tabBar().isHidden())

    def test_every_settings_page_has_its_own_footer_ids(self):
        for key in SETTINGS_CATEGORIES:
            page = self.window.settings_pages[key]
            for name in ("settings.changeLine", "settings.undo", "settings.undoScope"):
                self.assertEqual(len(page.findChildren(QWidget, name)), 1, (key, name))
        for name in ("settings.changeLine", "settings.undo", "settings.undoScope"):
            self.assertEqual(len(self.window.findChildren(QWidget, name)), len(SETTINGS_CATEGORIES), name)

    def test_preference_and_ai_ids_exist(self):
        for name in ("prefs.sectionToggle.notify", "prefs.sectionToggle.panel", "prefs.sectionToggle.workday",
                     "prefs.hotkey", "prefs.workspaceReset", "prefs.resetCleanupRetry", "prefs.workEnd", "prefs.login",
                     "prefs.error.workEnd", "prefs.error.hotkey", "prefs.error.stages", "prefs.error.quiet",
                     "prefs.quickHotkey", "prefs.error.quickHotkey", "prefs.warn.quickHotkey",
                     "prefs.error.login", "prefs.error.screenRule", "prefs.error.heightStep", "prefs.error.widthStep",
                     "prefs.monitorMap", "prefs.screenMonitor", "prefs.returnOriginal",
                     "settings.resetDefaults.general", "settings.resetDefaults.backup",
                     "prefs.setup", "prefs.diagnose",
                     "meta.categoryAdd", "meta.habitAdd", "meta.suggestionApprove",
                     "settingsPages", "prefs.sectionBody.panel"):
            self.unique(name)
        for removed in ("masthead.chat", "settings.inputReturn", "settings.chatReturn", "ai.claudeCheck", "ai.codexCheck",
                        "ai.useClaude", "ai.useCodex", "ai.diagnosticTools", "ai.registrationCheck", "ai.autoUndo",
                        "ai.ocrGuide", "settings.resetDefaults.ai", "quick.chat"):
            self.assertEqual(self.window.findChildren(QWidget, removed), [], removed)
        self.assertEqual(self.window.findChildren(QWidget, "ai.advancedToggle"), [])  # only the first-run wizard has it
        for key, count in (("notificationMode", 4), ("panelPlacement", None), ("panelContent", None)):
            self.assertTrue(preset_option(self.window.preferences_panel, key, 0))
            if count:
                self.assertTrue(preset_option(self.window.preferences_panel, key, count - 1))

    def test_panel_position_menu_ids_and_text_are_pinned(self):
        """Overlay header ≡ menu and tray menu: stable names for UI Automation and the packaged smoke."""
        from PySide6.QtGui import QAction as Action
        from PySide6.QtWidgets import QMenu
        from schedule_helper.overlay_placement import ScreenInfo
        from schedule_helper.qt_overlay import OverlayController
        screens = [ScreenInfo("\\.\DISPLAY1", (0, 0, 1920, 1080), (0, 0, 1920, 1040), 1.0, True),
                   ScreenInfo("\\.\DISPLAY2", (-1920, 0, 1920, 1080), (-1920, 0, 1920, 1080))]
        overlay = OverlayController(lambda: None, lambda: None, lambda _: None, screens=lambda: screens)
        self.addCleanup(overlay.close)
        menu = overlay.build_menu()
        self.addCleanup(menu.deleteLater)
        tray = QMenu()
        self.addCleanup(tray.deleteLater)
        submenu, reset = overlay.add_tray_position_menu(tray)
        expected = {
            "overlay.menu.dashboard": "대시보드 열기",
            "overlay.menu.screen.1": "화면 1 · 1920×1080 · 주 모니터", "overlay.menu.screen.2": "화면 2 · 1920×1080",
            "overlay.menu.corner.top-right": "오른쪽 위", "overlay.menu.corner.bottom-right": "오른쪽 아래",
            "overlay.menu.corner.top-left": "왼쪽 위", "overlay.menu.corner.bottom-left": "왼쪽 아래",
            "overlay.menu.position.reset": "기본 위치로 되돌리기",
        }
        for name, text in expected.items():
            found = menu.findChildren(Action, name)
            self.assertEqual([action.text() for action in found], [text], name)
        for name, title in (("overlay.menu.position", "패널 위치"), ("overlay.menu.screens", "다른 화면으로")):
            self.assertEqual([m.title() for m in menu.findChildren(QMenu, name)], [title], name)
        self.assertEqual((submenu.objectName(), submenu.title(), reset.objectName(), reset.text()),
                         ("tray.position", "패널 위치", "tray.position.reset", "패널 위치 초기화"))
        self.assertEqual([a.text() for a in submenu.findChildren(Action, "tray.position.default")], ["기본 위치로 되돌리기"])


if __name__ == "__main__":
    unittest.main()
