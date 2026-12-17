"""PHASE 3 (SN-01, SN-06, SN-16..SN-19, SN-25): settings categories replace the tab widget; features only move."""
import os
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QGroupBox, QKeySequenceEdit, QLabel, QLineEdit, QPushButton, QTabWidget, QToolButton, QWidget,
)
from schedule_helper.desktop import Workspace
from schedule_helper.desktop_store import DesktopStore

from ui_ids import SETTINGS_CATEGORIES, expand_section, nav_action, settings_category, show_settings_category

ROOT = Path(__file__).resolve().parent.parent
NAMES = {"general": "일반", "sync": "서버·휴대폰 연결", "categories": "업무 구분", "habits": "업무 습관", "academic": "학사 일정", "ai": "AI 연결", "backup": "백업·복원",
         "troubleshoot": "문제 해결"}
ENGINES = {"none": None, "claude": "claude-code", "codex": "codex"}


class SettingsCategoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = DesktopStore(Path(directory.name) / "categories.db")
        self.addCleanup(self.store.close)

    def open_window(self):
        window = Workspace(self.store)
        window.clock.stop()
        window.resize(1240, 820)
        window.show()
        nav_action(window, "settings").trigger()
        self.app.processEvents()
        self.addCleanup(self.delete, window)
        return window

    def delete(self, widget):
        widget.close()
        widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def page(self, window, key):
        return window.settings_pages[key]

    def find(self, window, name, kind=QWidget):
        found = window.findChildren(kind, name)
        self.assertEqual(len(found), 1, name)
        return found[0]

    def in_page(self, window, widget, key):
        return self.page(window, key).isAncestorOf(widget)

    # SN-06 ----------------------------------------------------------------------------------------------------
    def test_category_list_is_real_buttons_in_the_designed_order(self):
        window = self.open_window()
        self.assertEqual(window.settings_page.findChildren(QTabWidget), [])
        self.assertEqual(window.findChildren(QTabWidget, "settingsTabs"), [])
        self.assertEqual(tuple(window.settings_bar.keys), SETTINGS_CATEGORIES)
        order = []
        for key in SETTINGS_CATEGORIES:
            button = self.find(window, f"settingsCat.{key}", QAbstractButton)
            self.assertTrue(button.isCheckable())
            self.assertEqual(button.text(), NAMES[key])
            self.assertEqual(button.accessibleName(), NAMES[key])
            order.append(button.mapTo(window.settings_bar, button.rect().topLeft()).y())
        self.assertEqual(order, sorted(order))
        self.assertEqual(settings_category(window), "general")
        for key in SETTINGS_CATEGORIES:
            show_settings_category(window, key)
            self.assertEqual(settings_category(window), key)
            self.assertTrue(window.settings_page.currentWidget().isVisible())
            self.assertEqual([k for k in SETTINGS_CATEGORIES
                              if window.findChild(QPushButton, f"settingsCat.{k}").isChecked()], [key])

    def test_ai_connection_page_fills_its_page_without_a_second_scroll_or_an_empty_footer(self):
        """RC56: the self-scrolling connection page sat in another scroll area above a stretch (empty band, early scroll)."""
        window = self.open_window()
        page = window.settings_pages["ai"]
        self.assertIs(page.layout().itemAt(0).widget(), window.agent_page)
        self.assertFalse(page.footer.isVisibleTo(page))  # nothing to undo and no reset on this page

    def test_status_lines_follow_the_saved_state_and_never_claim_unverified_connections(self):
        window = self.open_window()
        status = {key: window.settings_bar.buttons[key].status_label.text() for key in SETTINGS_CATEGORIES}
        self.assertEqual(status["categories"], f"구분 {len(self.store.categories())}개")
        self.assertEqual(status["habits"], "습관 0개")
        self.assertEqual(status["ai"], "")  # the connection page says nothing before its first check
        self.assertEqual(status["general"], "알림 일반적으로")
        self.assertEqual(status["troubleshoot"], "")
        self.store.save_category("행사 지원")
        self.store.save_habit("split", "합동 행사", "separate")
        window.refresh()
        self.assertEqual(window.settings_bar.buttons["categories"].status_label.text(),
                         f"구분 {len(self.store.categories())}개")
        self.assertEqual(window.settings_bar.buttons["habits"].status_label.text(), "습관 1개")
        self.store.set_setting("notification_mode", "3")
        window.refresh()
        self.assertEqual(window.settings_bar.buttons["general"].status_label.text(), "알림 확실하게")

    def test_habit_count_follows_a_habit_made_elsewhere_without_a_refresh(self):
        """RC 실기: 업무 상세 › 이 업무로 습관 만들기 뒤에도 메뉴 옆 '습관 N개'가 바로 바뀌어야 한다."""
        from schedule_helper.metadata_bus import notify

        window = self.open_window()
        self.assertEqual(window.settings_bar.buttons["habits"].status_label.text(), "습관 0개")
        self.store.apply_habit_changes(add=[{"kind": "default_clock", "match_text": "연말 정산", "effect": "08:30",
                                             "priority": 0}], actor="manual")
        notify()
        self.assertEqual(window.settings_bar.buttons["habits"].status_label.text(), "습관 1개")

    def test_the_last_opened_category_is_remembered_within_a_run(self):
        window = self.open_window()
        show_settings_category(window, "habits")
        nav_action(window, "dashboard").trigger()
        nav_action(window, "settings").trigger()
        self.assertEqual(settings_category(window), "habits")

    def test_up_down_move_between_categories_and_tab_enters_the_page(self):
        window = self.open_window()
        general = self.find(window, "settingsCat.general", QAbstractButton)
        general.setFocus()
        self.assertIs(self.app.focusWidget(), general)
        QTest.keyClick(general, Qt.Key_Down)
        self.assertEqual(settings_category(window), "sync")
        QTest.keyClick(self.app.focusWidget(), Qt.Key_Down)
        self.assertEqual(settings_category(window), "categories")
        self.assertIs(self.app.focusWidget(), self.find(window, "settingsCat.categories", QAbstractButton))
        for expected in ("habits", "academic", "ai", "backup", "troubleshoot", "troubleshoot"):
            QTest.keyClick(self.app.focusWidget(), Qt.Key_Down)
            self.assertEqual(settings_category(window), expected)
        QTest.keyClick(self.app.focusWidget(), Qt.Key_Up)
        self.assertEqual(settings_category(window), "backup")
        # Roving focus: Tab from the list reaches the page, not the next category.
        focused = self.app.focusWidget()
        self.assertEqual(focused.objectName(), "settingsCat.backup")
        for key, button in window.settings_bar.buttons.items():
            self.assertEqual(bool(button.focusPolicy() & Qt.FocusPolicy.TabFocus), key == "backup", key)
        show_settings_category(window, "general")
        general.setFocus()
        QTest.keyClick(general, Qt.Key_Tab)
        entered = self.app.focusWidget()
        self.assertTrue(self.page(window, "general").isAncestorOf(entered), entered)
        QTest.keyClick(entered, Qt.Key_Backtab)
        self.assertIs(self.app.focusWidget(), general)

    # SN-01 ----------------------------------------------------------------------------------------------------
    def test_every_control_of_the_moved_pages_is_reachable_in_exactly_one_category(self):
        window = self.open_window()
        expected = {
            "general": {
                "ids": ["prefs.hotkey", "prefs.hotkeyDefault", "prefs.panelToggle", "prefs.workEnd", "prefs.login",
                        "prefs.stages", "prefs.dateOnly", "prefs.screenRule.last", "prefs.screenRule.primary",
                        "prefs.screenRule.fixed", "prefs.screenMonitor", "prefs.returnOriginal", "prefs.monitorMap",
                        "prefs.heightStep", "prefs.widthStep", "prefs.transparency", "prefs.workdayKind",
                        "prefs.error.workEnd", "prefs.error.hotkey", "prefs.error.stages", "prefs.error.quiet",
                        "prefs.quickHotkey", "prefs.error.quickHotkey", "prefs.warn.quickHotkey",
                        "settings.resetDefaults.general"],
                "names": ["근무 종료 시각", "패널 숨김 단축키", "빠른 입력 단축키",
                          "시각 미명시 마감 알림 기준", "여러 업무 알림을 묶는 시간", "적극적 알림 마감 전 분",
                          "조용한 시간 시작", "조용한 시간 종료", "분류별 알림 대상", "분류별 알림 강도",
                          "업무별 알림 대상", "업무별 알림 강도", "근무 예외 날짜", "단축 근무 종료 시각",
                          "마감 임박이 아닌 업무 최대 건수", "표시할 화면", "고정할 모니터", "모니터 배치", "패널 높이", "패널 너비", "마우스를 올렸을 때 보이는 정도"],
            },
            "categories": {"ids": ["meta.categoryAdd", "meta.categoryEdit", "meta.categoryMove", "meta.categoryArchive",
                                   "meta.categoryRestore", "meta.categoryDelete"], "names": ["등록된 업무 구분"]},
            "habits": {"ids": ["meta.habitAdd", "meta.habitEdit", "meta.habitStop", "meta.habitUndo", "meta.autoLearning",
                               "meta.suggestionScan", "meta.suggestionApprove", "meta.suggestionDismiss",
                               "meta.suggestionUndo"], "names": ["등록된 업무 습관", "반복 수정 기반 습관 제안"]},
            "ai": {"ids": [], "names": []},
            "backup": {"ids": ["backup.automatic", "backup.todayBackup", "backup.save", "backup.restore",
                               "backup.extraChoose", "backup.extraClear", "backup.retention", "backup.feedback"],
                       "names": ["자동 백업", "새 자료 보관 방식", "백업·복원 결과"]},
            "troubleshoot": {"ids": ["prefs.setup", "prefs.diagnose", "prefs.workspaceReset"], "names": []},
        }
        for key, group in expected.items():
            for name in group["ids"]:
                found = window.findChildren(QWidget, name)
                self.assertEqual(len(found), 1, name)
                self.assertTrue(self.in_page(window, found[0], key), f"{name} belongs to {key}")
            for name in group["names"]:
                found = [w for w in window.settings_page.findChildren(QWidget) if w.accessibleName() == name]
                self.assertGreaterEqual(len(found), 1, name)
                self.assertTrue(all(self.in_page(window, w, key) for w in found), f"{name} belongs to {key}")
        # Each hotkey editor (panel hide, quick input) exists exactly once (the old duplicate display is gone); the other
        # editors are the 단축키 card's window shortcuts (one per changeable registry entry).
        names = sorted(w.objectName() for w in window.findChildren(QKeySequenceEdit))
        self.assertEqual(names.count("prefs.hotkey"), 1)
        self.assertEqual(names.count("prefs.quickHotkey"), 1)
        self.assertTrue(all(name.startswith("prefs.shortcut.") for name in names if "otkey" not in name), names)
        # Three presets with their effect text are the first card of 일반 (no "AI가 바꿀 때" any more).
        presets = {radio.property("presetKey") for radio in window.findChildren(QAbstractButton, "preferenceOption")}
        self.assertEqual(presets, {"notificationMode", "panelPlacement", "panelEdgeRest", "panelContent"})
        for removed in ("ai.claudeCheck", "ai.codexCheck", "ai.useClaude", "ai.useCodex", "ai.diagnosticTools",
                        "ai.autoUndo", "ai.ocrGuide"):
            self.assertEqual(window.findChildren(QWidget, removed), [], removed)

    def test_collapsed_sections_summarise_current_values_and_reveal_their_controls(self):
        window = self.open_window()
        show_settings_category(window, "general")
        names = {"notify": "알림 세부", "panel": "상시 패널 세부", "workday": "근무일·휴일 예외"}
        hidden = {"notify": "적극적 알림 마감 전 분", "panel": "패널 높이", "workday": "근무 예외 날짜"}
        for key, title in names.items():
            toggle = self.find(window, f"prefs.sectionToggle.{key}", QToolButton)
            body = self.find(window, f"prefs.sectionBody.{key}")
            self.assertEqual(toggle.text(), title)
            self.assertFalse(toggle.isChecked())
            self.assertTrue(body.isHidden())
            self.assertTrue(toggle.accessibleDescription())
            control = next(w for w in body.findChildren(QWidget) if w.accessibleName() == hidden[key])
            self.assertFalse(control.isVisible())
            toggle.click()
            self.assertTrue(body.isVisible() and control.isVisible(), key)
        panel = window.preferences_panel
        self.assertIn("조용한 시간 없음", panel.section_summary("notify"))
        self.assertIn("적극적 마감 180·60·10분 전", panel.section_summary("notify"))
        self.assertIn("위치 오른쪽", panel.section_summary("panel"))
        self.assertEqual(panel.section_summary("workday"), "날짜별 예외 없음")
        self.store.set_setting("workday_override:2030-01-02", "holiday")
        self.store.set_setting("notification_quiet_hours", "22:00/07:00")
        panel.refresh_saved_settings()
        self.assertEqual(panel.section_summary("workday"), "날짜별 예외 1건")
        self.assertIn("조용한 시간 22:00–07:00", self.find(window, "prefs.section.notify").findChild(
            QLabel, "presetHint").text())

    def test_hotkey_edit_lives_in_the_shortcut_card_and_applies_the_panel_hotkey_only(self):
        from schedule_helper.overlay_placement import OverlaySettings

        window = self.open_window()
        editor = self.find(window, "prefs.hotkey", QKeySequenceEdit)
        self.assertTrue(editor.isVisible())
        work_end = next(w for w in window.findChildren(QLineEdit) if w.accessibleName() == "근무 종료 시각")
        def card(widget):
            while widget is not None and not isinstance(widget, QGroupBox):
                widget = widget.parentWidget()
            return widget

        self.assertIsNotNone(card(editor))
        self.assertEqual(card(editor).objectName(), "prefs.shortcuts")  # moved from 근무와 시작 into the 단축키 card
        self.assertIsNot(card(editor), card(work_end))
        before = OverlaySettings.read(self.store)
        from PySide6.QtGui import QKeySequence
        editor.setKeySequence(QKeySequence("Ctrl+Alt+J"))
        editor.editingFinished.emit()
        after = OverlaySettings.read(self.store)
        self.assertNotEqual(after.hotkey, before.hotkey)
        self.assertEqual((after.side, after.hover_transparency, after.preparation_limit),
                         (before.side, before.hover_transparency, before.preparation_limit))
        expand_section(window, "panel")
        editor.setKeySequence(QKeySequence("Ctrl+Alt+K"))
        self.find(window, "prefs.hotkeyDefault", QPushButton).click()
        self.assertNotEqual(editor.keySequence().toString(), "Ctrl+Alt+K")


    # SN-16 / SN-17 (489e647 acceptance rule: engine-dependent visibility) --------------------------------------
    def visible(self, window, name):
        widget = self.find(window, name)
        return widget.isVisible()


    def test_preset_radio_hover_and_focus_never_fill(self):
        """Only the checked option may be filled; hover and focus are outlines."""
        from schedule_helper.qt_preferences import _STYLE
        rules = {key.strip(): value for key, value in re.findall(r"(QRadioButton#preferenceOption[^{]*)\{([^}]*)\}", _STYLE)}
        for selector in ("QRadioButton#preferenceOption:hover", "QRadioButton#preferenceOption:focus"):
            self.assertIn("background:@surface@;", rules[selector], selector)  # plain card surface, never a fill


    # SN-18 ----------------------------------------------------------------------------------------------------


    def test_the_ai_connection_category_stays_and_the_chip_and_factory_open_it(self):
        window = self.open_window()
        nav_action(window, "dashboard").trigger()
        window.open_agent_settings()
        self.assertEqual((window.section, settings_category(window)), ("설정", "ai"))
        self.assertIs(window.settings_page.currentWidget(), window.ai_page)

    def test_diagnosis_keeps_its_dialog_on_the_troubleshooting_page_and_has_no_ai_or_ocr_lines(self):
        window = self.open_window()
        show_settings_category(window, "troubleshoot")
        with patch("schedule_helper.qt_diagnosis.DiagnosisDialog") as built:
            self.find(window, "prefs.diagnose", QPushButton).click()
        self.assertTrue(built.return_value.exec.called)
        details = built.call_args.args[1]
        text = "\n".join(details)
        for removed in ("사용할 AI", "캡처 OCR"):
            self.assertNotIn(removed, text)
        self.assertIn("업무 저장소", text)

    # SN-19 ----------------------------------------------------------------------------------------------------
    def test_danger_zone_is_last_outlined_and_cleanup_retry_only_when_pending(self):
        window = self.open_window()
        show_settings_category(window, "troubleshoot")
        page = self.page(window, "troubleshoot")
        cards = [w for w in page.findChildren(QWidget) if w.objectName() in ("settingsCard", "settingsDanger")]
        self.assertGreaterEqual(len(cards), 3)  # 진단, 다시 시작, 위험 영역
        ys = [card.mapTo(page, card.rect().topLeft()).y() for card in cards]
        danger = self.find(window, "settingsDanger")
        self.assertEqual(max(ys), danger.mapTo(page, danger.rect().topLeft()).y())
        self.assertIs(danger, self.find(window, "prefs.workspaceReset").parentWidget().parentWidget())
        self.assertFalse(self.find(window, "prefs.resetCleanupRetry").isVisible())
        with patch("schedule_helper.workspace_reset.cleanup_pending", return_value=True):
            window.refresh()
        self.assertTrue(self.find(window, "prefs.resetCleanupRetry").isVisible())
        self.assertEqual(window.settings_bar.buttons["troubleshoot"].status_label.text(), "원본 사본 정리 대기")
        self.assertTrue(self.in_page(window, self.find(window, "prefs.resetCleanupRetry"), "troubleshoot"))


    # SN-25 ----------------------------------------------------------------------------------------------------


if __name__ == "__main__":
    unittest.main()
