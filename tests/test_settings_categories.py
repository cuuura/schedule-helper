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
NAMES = {"general": "일반", "categories": "업무 구분", "habits": "AI 업무 습관", "ai": "AI 연결", "backup": "백업·복구",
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

    def open_window(self, engine="none"):
        self.store.set_setting("ai_engine", ENGINES[engine])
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

    def test_status_lines_follow_the_saved_state_and_never_claim_unverified_connections(self):
        window = self.open_window()
        status = {key: window.settings_bar.buttons[key].status_label.text() for key in SETTINGS_CATEGORIES}
        self.assertEqual(status["categories"], f"구분 {len(self.store.categories())}개")
        self.assertEqual(status["habits"], "습관 0개")
        self.assertEqual(status["ai"], "선택 안 함")
        self.assertEqual(status["general"], "알림 일반적으로")
        self.assertEqual(status["troubleshoot"], "")
        self.assertEqual(window.settings_bar.buttons["ai"].accessibleDescription(), "선택 안 함")
        window.ai_settings.choose_engine("claude-code")
        self.assertEqual(window.settings_bar.buttons["ai"].status_label.text(), "Claude Code · 연결 확인 전")
        window.ai_settings._display_connection("claude", "x", "auth", {})
        self.assertEqual(window.settings_bar.buttons["ai"].status_label.text(), "Claude Code · 로그인 필요")
        window.ai_settings._display_connection("claude", "x", "unavailable", {})
        self.assertEqual(window.settings_bar.buttons["ai"].status_label.text(), "Claude Code · 설치 필요")
        window.ai_settings._display_connection("login", "x", "verified", {"version": "2.1.309"})
        self.assertEqual(window.settings_bar.buttons["ai"].status_label.text(), "Claude Code · 로그인 확인")
        window.ai_settings._display_connection("claude", "x", "verified", {"version": "2.1.309"})
        checked = "Claude Code · 사전 점검 확인 · 자료 전송 없음"
        self.assertEqual(window.settings_bar.buttons["ai"].status_label.text(), checked)
        self.assertEqual(window.settings_bar.buttons["ai"].accessibleDescription(), checked)
        window.ai_settings.choose_engine("codex")
        self.assertEqual(window.settings_bar.buttons["ai"].status_label.text(), "Codex · 연결 확인 전")
        window.ai_settings.choose_engine(None)
        self.assertEqual(window.settings_bar.buttons["ai"].status_label.text(), "선택 안 함")
        self.store.save_category("행사 지원")
        self.store.save_habit("split", "합동 행사", "separate")
        window.refresh()
        self.assertEqual(window.settings_bar.buttons["categories"].status_label.text(),
                         f"구분 {len(self.store.categories())}개")
        self.assertEqual(window.settings_bar.buttons["habits"].status_label.text(), "습관 1개")
        self.store.set_setting("notification_mode", "3")
        window.refresh()
        self.assertEqual(window.settings_bar.buttons["general"].status_label.text(), "알림 확실하게")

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
        self.assertEqual(settings_category(window), "categories")
        self.assertIs(self.app.focusWidget(), self.find(window, "settingsCat.categories", QAbstractButton))
        for expected in ("habits", "ai", "backup", "troubleshoot", "troubleshoot"):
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
            "ai": {"ids": ["ai.clearSelection", "ai.claudeCheck", "ai.codexCheck", "ai.useClaude", "ai.useCodex",
                           "ai.copyDiagnostics", "ai.openTroubleshoot"], "names": []},
            "backup": {"ids": ["backup.automatic", "backup.todayBackup", "backup.save", "backup.restore",
                               "backup.extraChoose", "backup.extraClear", "backup.retention", "backup.feedback"],
                       "names": ["자동 백업", "새 자료 보관 방식", "백업·복구 결과"]},
            "troubleshoot": {"ids": ["prefs.setup", "prefs.diagnose", "prefs.workspaceReset",
                                     "ai.diagnosticTools", "ai.autoUndo", "ai.ocrGuide", "ai.openConnection"],
                             "names": []},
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
        # Each hotkey editor (panel hide, quick input) exists exactly once (the old duplicate display is gone).
        self.assertEqual(sorted(w.objectName() for w in window.findChildren(QKeySequenceEdit)),
                         ["prefs.hotkey", "prefs.quickHotkey"])
        # Four presets with their effect text are the first card of 일반.
        presets = {radio.property("presetKey") for radio in window.findChildren(QAbstractButton, "preferenceOption")}
        self.assertEqual(presets, {"notificationMode", "panelPlacement", "panelContent", "reviewMode"})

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

    def test_hotkey_edit_lives_in_the_work_card_and_applies_the_panel_hotkey_only(self):
        from schedule_helper.overlay_placement import OverlaySettings

        window = self.open_window()
        editor = self.find(window, "settingsPage.general").findChild(QKeySequenceEdit)
        self.assertTrue(editor.isVisible())
        work_end = next(w for w in window.findChildren(QLineEdit) if w.accessibleName() == "근무 종료 시각")
        def card(widget):
            while widget is not None and not isinstance(widget, QGroupBox):
                widget = widget.parentWidget()
            return widget

        self.assertIsNotNone(card(editor))
        self.assertIs(card(editor), card(work_end))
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

    def test_legacy_review_notice_stays_with_the_presets(self):
        self.store.set_setting("ai_review_mode", "1")
        window = self.open_window()
        notice = [label for label in window.findChildren(QLabel) if "이전에 선택한 AI 등록 방식" in label.text()]
        self.assertEqual(len(notice), 1)
        self.assertTrue(self.in_page(window, notice[0], "general"))

    # SN-16 / SN-17 (489e647 acceptance rule: engine-dependent visibility) --------------------------------------
    def visible(self, window, name):
        widget = self.find(window, name)
        return widget.isVisible()

    def test_engine_visibility_rules_hold_on_the_new_pages(self):
        for engine in ("none", "claude", "codex"):
            with self.subTest(engine=engine):
                window = self.open_window(engine)
                show_settings_category(window, "ai")
                ai = lambda name: self.visible(window, name)  # noqa: E731
                self.assertEqual(ai("ai.claudeCheck"), engine != "codex")
                self.assertTrue(ai("ai.codexCheck"))
                self.assertEqual(ai("ai.claudeLogin"), engine == "claude")
                self.assertEqual(ai("ai.claudeSetup"), engine == "claude")
                self.assertEqual(window.ai_settings.codex_details.isVisible(), engine == "codex")
                self.assertEqual(ai("ai.useClaude"), True)
                self.assertEqual(self.find(window, "ai.useClaude", QPushButton).isEnabled(), engine != "claude")
                self.assertEqual(self.find(window, "ai.useCodex", QPushButton).isEnabled(), engine != "codex")
                self.assertTrue(ai("ai.copyDiagnostics") and ai("ai.openTroubleshoot"))
                # The diagnostic tools never appear on the connection page, whatever the engine.
                self.assertFalse(self.page(window, "ai").isAncestorOf(self.find(window, "ai.diagnosticTools")))
                self.assertFalse(self.page(window, "ai").isAncestorOf(self.find(window, "ai.registrationCheck")))
                show_settings_category(window, "troubleshoot")
                self.assertEqual(ai("ai.diagnosticTools"), engine == "none")
                self.assertEqual(ai("ai.registrationCheck"), engine == "claude")
                self.assertEqual(window.ai_settings.claude_test_details.isVisible(), engine == "claude")
                for always in ("ai.autoUndo", "ai.ocrGuide", "prefs.diagnose", "prefs.setup", "prefs.workspaceReset"):
                    self.assertTrue(ai(always), always)
                self.assertFalse(self.find(window, "ai.claudeCheck").isVisible())
                probe = window.ai_settings.open_subscription_probe()
                if engine == "codex":
                    self.assertIsNone(probe)  # no Claude trial dialog and nothing is sent while Codex is selected
                else:
                    self.assertIsNotNone(probe)
                    self.addCleanup(self.delete, probe)
                    probe.close()

    def test_switching_the_engine_updates_the_other_page(self):
        window = self.open_window("none")
        show_settings_category(window, "troubleshoot")
        self.assertTrue(self.find(window, "ai.diagnosticTools").isVisible())
        show_settings_category(window, "ai")
        QTest.mouseClick(self.find(window, "ai.useCodex", QPushButton), Qt.MouseButton.LeftButton)
        show_settings_category(window, "troubleshoot")
        self.assertFalse(self.find(window, "ai.diagnosticTools").isVisible())
        self.assertFalse(self.find(window, "ai.registrationCheck").isVisible())
        show_settings_category(window, "ai")
        self.assertFalse(self.find(window, "ai.claudeCheck").isVisible())
        QTest.mouseClick(self.find(window, "ai.useClaude", QPushButton), Qt.MouseButton.LeftButton)
        show_settings_category(window, "troubleshoot")
        self.assertTrue(self.find(window, "ai.registrationCheck").isVisible())
        self.assertFalse(self.find(window, "ai.diagnosticTools").isVisible())
        show_settings_category(window, "ai")
        QTest.mouseClick(self.find(window, "ai.clearSelection", QPushButton), Qt.MouseButton.LeftButton)
        show_settings_category(window, "troubleshoot")
        self.assertTrue(self.find(window, "ai.diagnosticTools").isVisible())

    def test_codex_selection_blocks_claude_checks_even_when_called_directly(self):
        window = self.open_window("codex")
        with patch("schedule_helper.claude.check_connection") as claude_check:
            window.ai_settings.diagnose("claude")
            window.ai_settings.diagnose("login")
            claude_check.assert_not_called()
        self.assertIsNone(window.ai_settings.open_subscription_probe())

    def test_every_troubleshooting_row_says_what_it_does_and_what_it_sends(self):
        """PHASE 7: a grey line under each row; rows that call Claude state the subscription quota use."""
        window = self.open_window("none")
        show_settings_category(window, "troubleshoot")
        page = self.page(window, "troubleshoot")
        texts = [label.text() for label in page.findChildren(QLabel) if label.isVisibleTo(page)]
        for row in ("AI 연결 화면에서", "글자를 이 PC에서", "자동으로 등록한 업무 묶음", "Claude 시험 창", "앱 버전", "다시 고릅니다",
                    "모두 지웁니다"):
            matching = [text for text in texts if row in text]
            self.assertEqual(len(matching), 1, row)
            self.assertRegex(matching[0], "보내지 않|보내며|보내고|전송", row)
        self.assertTrue(any("구독 사용량" in text for text in texts))
        window2 = self.open_window("claude")
        show_settings_category(window2, "troubleshoot")
        claude_texts = [label.text() for label in self.page(window2, "troubleshoot").findChildren(QLabel)
                        if label.isVisibleTo(self.page(window2, "troubleshoot"))]
        self.assertTrue(any("합성 공문 1건" in text and "구독 사용량" in text for text in claude_texts))
        self.assertFalse(any("Claude 시험 창" in text for text in claude_texts))

    def test_preset_radio_hover_and_focus_never_fill(self):
        """Only the checked option may be filled; hover and focus are outlines."""
        from schedule_helper.qt_preferences import _STYLE
        rules = {key.strip(): value for key, value in re.findall(r"(QRadioButton#preferenceOption[^{]*)\{([^}]*)\}", _STYLE)}
        for selector in ("QRadioButton#preferenceOption:hover", "QRadioButton#preferenceOption:focus"):
            self.assertIn("background:#fff;", rules[selector], selector)

    def test_links_move_between_connection_and_troubleshooting(self):
        window = self.open_window("claude")
        show_settings_category(window, "ai")
        link = self.find(window, "ai.openTroubleshoot", QPushButton)
        self.assertIn("문제 해결", link.text())
        link.click()
        self.assertEqual(settings_category(window), "troubleshoot")
        self.find(window, "ai.openConnection", QPushButton).click()
        self.assertEqual(settings_category(window), "ai")

    def test_ocr_state_and_masking_warning(self):
        window = self.open_window("none")
        with patch("schedule_helper.qt_ai_settings.installed_languages", return_value=()):
            show_settings_category(window, "ai")
            window.ai_settings.transmission_policy.setCurrentIndex(window.ai_settings.transmission_policy.findData("mask"))
            self.assertTrue(self.find(window, "ai.ocrWarning").isVisible())
            self.assertIn("문제 해결", self.find(window, "ai.ocrWarning", QLabel).text())
            window.ai_settings.transmission_policy.setCurrentIndex(window.ai_settings.transmission_policy.findData("plain"))
            self.assertFalse(self.find(window, "ai.ocrWarning").isVisible())
            show_settings_category(window, "troubleshoot")
            self.assertEqual(window.ai_settings.ocr_languages.text(), "Tesseract OCR 설치 필요")
        with patch("schedule_helper.qt_ai_settings.installed_languages", return_value=("한국어", "영어")):
            show_settings_category(window, "ai")
            window.ai_settings.transmission_policy.setCurrentIndex(window.ai_settings.transmission_policy.findData("mask"))
            self.assertFalse(self.find(window, "ai.ocrWarning").isVisible())
            show_settings_category(window, "general")
            show_settings_category(window, "troubleshoot")
            self.assertEqual(window.ai_settings.ocr_languages.text(), "설치 언어 · 한국어, 영어")

    # SN-18 ----------------------------------------------------------------------------------------------------
    def test_return_buttons_show_on_every_category_and_chat_link_hides_only_on_ai(self):
        window = self.open_window("claude")
        window.chat_return.show()
        window.input_return.show()
        window.toggle_chat()
        for key in SETTINGS_CATEGORIES:
            show_settings_category(window, key)
            self.assertTrue(window.chat_return.isVisible() and window.input_return.isVisible(), key)
            self.assertTrue(window.settings_area.isAncestorOf(window.chat_return))
            self.assertEqual(window.chat.connection_button.isVisible(), key != "ai", key)
        show_settings_category(window, "ai")
        self.assertFalse(window.chat.connection_button.isVisible())
        show_settings_category(window, "general")
        self.assertTrue(window.chat.connection_button.isVisible())

    def test_show_ai_settings_targets_the_connection_category(self):
        window = self.open_window("none")
        nav_action(window, "dashboard").trigger()
        window._show_ai_settings()
        self.assertEqual((window.section, settings_category(window)), ("설정", "ai"))
        self.assertIs(window.settings_page.currentWidget(), window.ai_page)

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

    def test_diagnostic_actions_keep_their_dialogs_on_the_troubleshooting_page(self):
        from PySide6.QtWidgets import QMessageBox

        window = self.open_window("none")
        show_settings_category(window, "troubleshoot")
        with patch.object(QMessageBox, "information") as info:
            self.find(window, "ai.autoUndo", QPushButton).click()
            self.assertEqual(info.call_args.args[1:], ("자동 등록 취소", "취소할 자동 등록이 없습니다."))
            info.reset_mock()
            with patch("schedule_helper.qt_diagnosis.DiagnosisDialog.exec") as shown:
                self.find(window, "prefs.diagnose", QPushButton).click()
            self.assertTrue(shown.called)

    # SN-25 ----------------------------------------------------------------------------------------------------
    def test_guidance_names_the_new_locations_and_they_exist(self):
        stale = re.compile(r"AI 연결·등록|설정 → 일반 → 세부 설정|설정의 세부 설정|설정의 업무 데이터 초기화에서|"
                           r"일반 → 세부 설정|보관·백업|보관 및 백업|사용할 에이전트|AI 등록·대화 처리 방식|확인 우선|위험도 기반|자동 처리 우선")
        offenders = []
        for path in sorted((ROOT / "schedule_helper").glob("*.py")):
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if stale.search(line):
                    offenders.append(f"{path.name}:{number}: {line.strip()}")
        self.assertEqual(offenders, [])
        from schedule_helper import desktop, qt_chat, qt_subscription_probe

        self.assertIn("설정 → 문제 해결", desktop._RESET_CLEANUP_HELP)
        for text in qt_subscription_probe._NEXT_STEPS.values():
            self.assertFalse("AI 연결·등록" in text)
        self.assertIn("설정의 ‘AI 연결’", qt_subscription_probe._NEXT_STEPS["auth"])
        source = (ROOT / "schedule_helper" / "qt_chat.py").read_text(encoding="utf-8")
        self.assertIn("설정 → 문제 해결의 업무 데이터 초기화", source)
        window = self.open_window()
        # Every named destination holds the named control.
        show_settings_category(window, "troubleshoot")
        self.assertTrue(self.find(window, "prefs.workspaceReset").isVisible())
        with patch("schedule_helper.workspace_reset.cleanup_pending", return_value=True):
            window.refresh()
        self.assertIn("설정의 문제 해결에서 다시 시도", window.summary.text())
        self.assertTrue(self.find(window, "prefs.resetCleanupRetry").isVisible())
        self.assertEqual(self.find(window, "prefs.resetCleanupRetry", QPushButton).text(), "원본 사본 정리 다시 시도")
        show_settings_category(window, "ai")
        for label in ("구독 로그인", "설치 안내"):
            self.assertTrue(any(label in b.text() for b in window.ai_settings.findChildren(QPushButton)), label)


if __name__ == "__main__":
    unittest.main()
