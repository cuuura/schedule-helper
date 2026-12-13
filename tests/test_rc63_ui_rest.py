"""RC63 remaining UI audit items (docs/ux/ui-review/UI-AUDIT-2026-12-09.md): UA-03, 04, 05a, 13b, 19, 20, 22, 24, 25, 27, 28, 29, 30, 31, 32."""
import os
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock, skipIf

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QListWidget, QPushButton, QSpinBox
    from schedule_helper.desktop import STYLE, Workspace, _arrow_style
except ImportError:
    QApplication = None

from schedule_helper.desktop_store import DesktopStore
from ui_ids import nav_action


@skipIf(QApplication is None, "PySide6 desktop dependency is unavailable")
class RestTests(TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        from schedule_helper.qt_gc import install
        self.addCleanup(self._flush)  # runs last: closed windows are deleted, or every later setStyleSheet repolishes them (CH-03)
        install(self.app)
        from schedule_helper import theme
        self.app.setStyleSheet(_arrow_style(theme.css(STYLE)))
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = DesktopStore(Path(temp.name) / "work.sqlite3")
        self.addCleanup(self.store.close)
        patch = mock.patch("schedule_helper.desktop.today", return_value=date(2026, 12, 9))
        patch.start()
        self.addCleanup(patch.stop)

    def _flush(self):
        from PySide6.QtCore import QCoreApplication, QEvent
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        import gc
        gc.collect()

    def workspace(self, width=1240, height=620):
        window = Workspace(self.store)
        window.clock.stop()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        window.resize(width, height)
        window.show()
        self.app.processEvents()
        return window

    def outer_scroll(self, window):
        return window.page.parentWidget().parentWidget().verticalScrollBar().maximum()

    def add_tasks(self):
        for title, due in (("교재 개발 결과보고서 제출", "2026-12-15"), ("참여 교수 확인서 취합", "2026-12-10"),
                           ("기자재 수리 견적 회신", "2026-12-08"), ("장비 납품 회신 확인", "2026-12-12")):
            self.store.add_manual(title, due)

    # UA-20: the dashboard (calendar + board) fits a short window without an outer scroll bar
    def test_dashboard_has_no_outer_scroll_on_a_short_window(self):
        self.add_tasks()
        for size in ((1240, 620), (900, 760), (1240, 760)):
            window = self.workspace(*size)
            window.navigate("통합 현황")
            self.app.processEvents()
            self.assertEqual(self.outer_scroll(window), 0, size)
            window.close()

    # briefing: pixel scrolling (a 20px overflow no longer scrolls a whole 56px row)
    def test_entries_scroll_per_pixel(self):
        window = self.workspace()
        self.assertEqual(window.entries.verticalScrollMode(), QListWidget.ScrollMode.ScrollPerPixel)
        self.assertIn("오른쪽 클릭", window.entries.toolTip())  # UA-24

    # UA-22: an empty board tells the user how to start
    def test_empty_board_names_the_first_step(self):
        window = self.workspace(1240, 760)
        window.navigate("통합 현황")
        self.app.processEvents()
        texts = [label.text() for label in window.board.findChildren(QLabel) if label.objectName() == "boardLane.empty"]
        self.assertTrue(any("첫 업무" in text for text in texts), texts)
        self.add_tasks()
        window.refresh()
        self.app.processEvents()
        self.app.sendPostedEvents(None, 0x10)  # DeferredDelete of the old lanes
        texts = [label.text() for label in window.board.findChildren(QLabel) if label.objectName() == "boardLane.empty" and label.isVisibleTo(window.board)]
        self.assertFalse(any("첫 업무" in text for text in texts), texts)

    # UA-25: the filters share the title row on the briefing
    def test_briefing_filters_move_into_the_title_row(self):
        window = self.workspace(1240, 760)
        window.navigate("브리핑")
        self.app.processEvents()
        self.assertGreaterEqual(window._title_bar.indexOf(window._filters), 0)
        self.assertTrue(window.search.isVisible())
        self.assertLess(abs(window.search.mapTo(window, window.search.rect().center()).y()
                            - window.title.mapTo(window, window.title.rect().center()).y()), 30)
        window.navigate("달력")
        self.app.processEvents()
        self.assertGreaterEqual(window._tools_layout.indexOf(window._filters), 0)
        self.assertEqual(window._title_bar.indexOf(window._filters), -1)
        window.navigate("설정")
        self.app.processEvents()
        self.assertFalse(window._filters.isVisible())

    def test_briefing_notes_use_one_dot_spacing(self):
        from schedule_helper.briefing import briefing_groups
        self.add_tasks()
        rows = [note for _, rows in briefing_groups(self.store.tasks(), {}, date(2026, 12, 9), [], term="") for _, _, note in rows]
        self.assertTrue(rows)
        self.assertFalse(any("  ·  " in note for note in rows), rows)

    # UA-03: spin and combo arrows are real images, not the thin native bars
    def test_arrow_images_are_written_and_referenced(self):
        from schedule_helper import theme
        style = _arrow_style(theme.css(STYLE))
        self.assertNotIn("@ARROW", style)
        for token in ("arrow_down_", "arrow_up_", "arrow_down_off_", "arrow_up_off_"):  # file names carry the theme color
            self.assertRegex(style, token + r"[0-9a-f]{6}\.png")
        import re
        for path in re.findall(r"url\(([^)]+arrow[^)]+\.png)\)", style):
            self.assertTrue(Path(path).is_file(), path)

    # UA-04: manual registration (field names match the detail dialog, the hint is not cut)
    def test_manual_fields_hint_is_short(self):
        from schedule_helper.qt_common import manual_fields
        seen = {}

        def grab():
            box = self.app.activeModalWidget()
            edits = [e for e in box.findChildren(__import__("PySide6.QtWidgets", fromlist=["QLineEdit"]).QLineEdit)
                     if "마감" in (e.accessibleName() or "") or e.placeholderText().startswith("예:")]
            seen["placeholders"] = [e.placeholderText() for e in edits]
            box.reject()

        from PySide6.QtCore import QTimer
        parent = QLabel()
        parent.store = self.store
        QTimer.singleShot(100, grab)
        manual_fields(parent, "서버 점검", "")
        self.assertTrue(seen["placeholders"], seen)
        self.assertTrue(all(len(p) <= 24 for p in seen["placeholders"]), seen)

    # UA-05a: quick input buttons explain themselves
    def test_quick_input_buttons_have_tooltips(self):
        from schedule_helper.qt_input import QuickInput
        dialog = QuickInput(self.store)
        self.addCleanup(dialog.close)
        self.assertTrue(dialog.inspect_button.toolTip())
        self.assertTrue(dialog.dismiss_button.toolTip())

    # UA-27 / UA-28
    def test_annual_candidate_column_fits_and_export_joins_the_search_row(self):
        window = self.workspace(1240, 760)
        window.navigate("업무 기록")
        self.app.processEvents()
        panel = window.plan_panel
        self.assertGreaterEqual(panel.annual.columnWidth(3), 220)
        row_of = lambda widget: widget.mapTo(window, widget.rect().topLeft()).y()
        self.assertLess(abs(row_of(panel.export_button) - row_of(panel.lookup)), 6)

    # UA-29: the review row does not say the title twice
    def test_review_row_caption_drops_the_repeated_title(self):
        window = self.workspace(1240, 760)
        item = dict(kind="reset", target="x", title="업무 데이터 초기화", caption="업무 데이터 초기화 확인", category="")
        with mock.patch("schedule_helper.confirmations.entries", return_value=[item]):
            window.navigate("확인함")
            window.refresh()
        self.app.processEvents()
        texts = [window.entries.item(i).text() for i in range(window.entries.count())]
        self.assertEqual(texts, ["업무 데이터 초기화\n확인"])

    # UA-30: inbox rows do not repeat the tab name
    def test_inbox_rows_skip_the_tab_status_and_hint_leads_with_direct_registration(self):
        from schedule_helper import qt_inbox
        self.assertLess(qt_inbox.INBOX_HINT.index("직접"), qt_inbox.INBOX_HINT.index("AI"))
        window = self.workspace(1240, 760)
        self.assertIn("오른쪽 클릭", window.inbox.rows.toolTip())
        window.inbox.refresh([dict(id=1, state="pending", input="공문 안내", first_document="", image_count=1, document_count=0,
                                   created_utc="2026-12-09T03:05:00+00:00")])
        text = window.inbox.rows.item(0).text()
        self.assertNotIn("처리 대기", text)
        self.assertIn("캡처 1장", text)

    # UA-31
    def test_empty_panel_message_is_centred(self):
        window = self.workspace(1240, 760)
        from schedule_helper.qt_overlay import OverlayController
        controller = OverlayController(lambda: None, lambda: None, lambda *_: None, settings=self.store)
        self.addCleanup(controller.close) if hasattr(controller, "close") else None
        controller.update([])
        self.app.processEvents()
        empties = [l for l in controller.body.findChildren(QLabel) if l.objectName() == "empty"]
        self.assertTrue(empties)
        self.assertTrue(empties[0].alignment() & Qt.AlignmentFlag.AlignHCenter)

    # UA-19: no voice helper -> the voice page is skipped; import buttons carry a one-line description
    def test_first_run_skips_the_voice_page_without_a_helper(self):
        from schedule_helper.onboarding import PAGE_AGENT, PAGE_IMPORT, PAGE_VOICE, SetupWizard
        window = self.workspace(1240, 760)
        window.voice = None
        wizard = SetupWizard(window)
        self.addCleanup(wizard.deleteLater)
        wizard.show()
        self.app.processEvents()
        wizard.restart()
        wizard.setStartId(PAGE_AGENT)
        wizard.restart()
        self.assertEqual(wizard.currentId(), PAGE_AGENT)
        wizard.next()
        self.assertEqual(wizard.currentId(), PAGE_IMPORT)
        wizard.back()
        self.assertEqual(wizard.currentId(), PAGE_AGENT)
        buttons = wizard.page(PAGE_IMPORT).findChildren(QPushButton)
        actions = [b for b in buttons if b.objectName().startswith("setup.import.")]
        self.assertEqual(sorted(b.objectName() for b in actions), [
            "setup.import.ai", "setup.import.connect", "setup.import.manual", "setup.import.open", "setup.import.templateMenu"])
        self.assertTrue(all(not b.autoDefault() and not b.isDefault() for b in actions))  # Enter must not start an import
        self.assertTrue(all(not b.autoDefault() and not b.isDefault() for b in buttons))

    def test_first_run_resume_on_a_skipped_voice_page_lands_on_the_import_page(self):
        from schedule_helper.onboarding import PAGE_IMPORT, SetupWizard
        window = self.workspace(1240, 760)
        window.voice = None
        self.store.set_setting("setup_step", "2")
        wizard = SetupWizard(window)
        self.addCleanup(wizard.deleteLater)
        wizard.show()
        self.app.processEvents()
        self.assertEqual(wizard.currentId(), PAGE_IMPORT)

    # UA-13b: the AI page holds the cards' place while it detects
    def test_ai_page_reserves_the_card_row_while_detecting(self):
        from schedule_helper import qt_agent_connection as ac
        det = ac.make_detection(claude=dict(installed=True, registered=True, running=False))
        ac._CARD_ROW_HEIGHT[0] = 126
        page = ac.AgentConnectionPage(self.store, None, backend=ac.PreviewBackend(det), runner=ac.InlineRunner(), auto_refresh=False)
        self.addCleanup(page.close)
        page.resize(900, 700)
        page.show()
        self.app.processEvents()
        self.assertTrue(page.loading.isVisible())
        self.assertGreaterEqual(page.loading.height(), 126)
        page.set_detection(det)
        self.app.processEvents()
        self.assertFalse(page.loading.isVisible())
        self.assertEqual(ac._CARD_ROW_HEIGHT[0], max(page.cards_layout.sizeHint().height(), 60))

    # UA-32
    def test_reminder_card_closes_with_an_explicit_label(self):
        window = self.workspace(1240, 760)
        from schedule_helper.qt_overlay import OverlayController
        controller = OverlayController(lambda: None, lambda: None, lambda *_: None, settings=self.store)
        controller.show_reminder("테스트 업무", "마감 10분 전", mode="persistent", task_id=None, snooze=lambda: None)
        self.app.processEvents()
        texts = [b.text() for b in controller._alert.findChildren(QPushButton)]
        self.assertIn("알림 닫기", texts)
        self.assertNotIn("확인", texts)
        controller._alert.hide()
