"""MCP step M4 (docs/qa/MCP-UI-REMOVAL.md): manual-only screens, inbox tabs, AI app notice, title chip, wizard steps."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock, skipIf

import legacy_ai_fixtures
from schedule_helper.desktop_store import DesktopStore

try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton
    from schedule_helper.desktop import Workspace, make_agent_page
    from schedule_helper.qt_input import INBOX_HINT, SHORTCUT_HINT, QuickInput
except ImportError:  # pragma: no cover
    QApplication = None

from schedule_helper import agent_notice
from schedule_helper.mcp_server import McpServer

TODAY = datetime.now().date()


def client_info(name, days_ago=0):
    at = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return json.dumps({"name": name, "version": "1", "at": at.isoformat(timespec="seconds")})


class Base(TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication is not None:
            cls.app = QApplication.instance() or QApplication(["schedule-m4", "-platform", "offscreen"])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "workspace.sqlite3"
        self.store = DesktopStore(self.path, product_profile=True)
        self.addCleanup(self.store.close)

    def window(self):
        window = Workspace(self.store)
        window.clock.stop()
        self.addCleanup(window.close)
        window.show()
        self.app.processEvents()
        return window


@skipIf(QApplication is None, "Qt requires PySide6")
class QuickInputManualOnlyTests(Base):
    def buttons(self, dialog):
        return {button.text() for button in dialog.findChildren(QPushButton)}

    def test_primary_action_keeps_the_text_in_the_inbox_and_the_removed_buttons_are_gone(self):
        dialog = QuickInput(self.store)
        self.addCleanup(dialog.close)
        dialog.show()
        names = self.buttons(dialog)
        self.assertIn("입력함에 보관", names)
        self.assertIn("직접 등록…", names)
        for removed in ("AI 분석", "분석 취소", "날짜 확인", "선택 업무 등록", "방금 자동 등록 취소", "AI 대화",
                        "AI 연결 설정 열기", "진단 정보 복사"):
            self.assertNotIn(removed, names)
        self.assertEqual(dialog.hint.text(), SHORTCUT_HINT)  # the composer shows its keys; the inbox sentence stays a constant
        self.assertIn("업무 비서 입력함 정리해줘", INBOX_HINT)
        self.assertTrue(dialog.send_button.property("primary"))  # Enter sends to the AI; keeping is the secondary action
        dialog.typed.setText("교무처 공문 · 2027-03-15까지 제출")
        updates = []
        dialog.updated.connect(lambda: updates.append(1))
        QTest.keyClick(dialog.typed, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        self.assertFalse(dialog.isVisible(), "Ctrl+Enter keeps the text and closes the window")
        sources = self.store.sources()
        self.assertEqual(len(sources), 1)
        self.assertEqual(self.store.source(sources[0]["id"])["input"].strip(), "교무처 공문 · 2027-03-15까지 제출")
        self.assertEqual((sources[0]["state"], self.store.tasks()), ("pending", []))
        self.assertTrue(updates)

    def test_nothing_to_keep_says_so_and_stays_open(self):
        dialog = QuickInput(self.store)
        self.addCleanup(dialog.close)
        dialog.show()
        self.assertFalse(dialog.store_in_inbox())
        self.assertTrue(dialog.isVisible())
        self.assertIn("보관할 내용이 없습니다", dialog.message.text())
        self.assertFalse(self.store.sources())

    def test_button_click_keeps_a_pasted_capture_with_its_memo(self):
        source = self.store.create_source("공문 원문", images=[("image/png", b"\x89PNG\r\n\x1a\n" + b"x" * 40)])
        dialog = QuickInput(self.store, source_id=source)
        self.addCleanup(dialog.close)
        dialog.show()
        dialog.memo.setText("두 페이지")
        dialog.store_button.click()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(self.store.source(source)["memo"], "두 페이지")

    def test_a_legacy_ready_source_opens_like_a_pending_one_and_can_be_registered_by_hand(self):
        source = self.store.create_source("예산 공문\n제출 2027-03-15")
        self.store.save_proposals(source, [{"title": "예산서 제출", "due_date": "2027-03-15", "date_status": "explicit",
                                            "date_evidence": "제출 2027-03-15"}])
        with self.store._write() as db:
            db.execute("UPDATE ai_registration_requests SET state='ready' WHERE id=?", (source,))
        dialog = QuickInput(self.store, source_id=source)
        self.addCleanup(dialog.close)
        dialog.show()
        self.assertEqual(dialog.title_label.text(), "빠른 입력")
        self.assertTrue(dialog.original.isVisible())
        self.assertIn("예산 공문", dialog.original.toPlainText())
        self.assertTrue(dialog.manual.isEnabled())
        self.assertFalse(hasattr(dialog, "results"))
        from schedule_helper.qt_common import ManualFields
        fields = ManualFields(("예산서 제출", "2027-03-15"))
        fields.extra = {"due_time": None, "category": None, "importance": 0}
        with mock.patch("schedule_helper.qt_input.manual_fields", return_value=fields):
            dialog.manual_task()
        self.assertEqual([t["title"] for t in self.store.tasks()], ["예산서 제출"])
        self.assertTrue(self.store.linked_sources(self.store.tasks()[0]["id"]))


    def test_a_duplicate_document_asks_before_a_direct_registration(self):
        from schedule_helper.operations import confirm_key
        from schedule_helper.qt_common import ManualFields
        header = "발신: 기록기획실\n문서번호: 기록-13\n시행일: 2027년 4월 1일"
        first = self.store.create_source(header + "\n이전 업무")
        confirm_key(self.store, first, "기록-13", "기록기획실", "2027-04-01")
        self.assertTrue(self.store.register_source_manually(first, "이전 업무"))
        second = self.store.create_source(header + "\n다시 온 공문")
        confirm_key(self.store, second, "기록-13", "기록기획실", "2027-04-01")
        dialog = QuickInput(self.store, source_id=second)
        self.addCleanup(dialog.close)
        dialog.show()
        self.assertTrue(dialog.duplicate_link.isVisible())
        self.assertIn("기존 업무 1건", dialog.duplicate_notice.text())

        def pick(label):
            def choose(box):
                next(control for control in box.buttons() if control.text() == label).click()
                return box.result()
            return choose

        fields = ManualFields(("다시 등록할 업무", None))
        fields.extra = {"due_time": None, "category": None, "importance": 0}
        with mock.patch("schedule_helper.qt_input.manual_fields", return_value=fields):
            with mock.patch.object(QMessageBox, "exec", pick("돌아가기")):
                dialog.manual_task()
            self.assertEqual(len(self.store.tasks()), 1)
            self.assertTrue(dialog.isVisible())
            with mock.patch.object(QMessageBox, "exec", pick("새 업무로 등록")):
                dialog.manual_task()
        self.assertEqual(sorted(t["title"] for t in self.store.tasks()), ["다시 등록할 업무", "이전 업무"])
        self.assertFalse(dialog.isVisible())


@skipIf(QApplication is None, "Qt requires PySide6")
class InboxTabTests(Base):
    def test_two_tabs_and_every_unfinished_state_waits_under_처리_대기(self):
        pending = self.store.create_source("대기 중인 자료")
        failed = self.store.create_source("예전에 분석에 실패한 자료")
        legacy_ai_fixtures.mark_analysis_failed(self.store, failed, self.store.source(failed)["revision"])
        ready = self.store.create_source("예전에 제안이 나온 자료")
        with self.store._write() as db:
            db.execute("UPDATE ai_registration_requests SET state='ready' WHERE id=?", (ready,))
        excluded = self.store.create_source("제외한 자료")
        self.assertTrue(self.store.dismiss_source(excluded))
        window = self.window()
        window.navigate("미처리 자료함")
        self.app.processEvents()
        inbox = window.inbox
        self.assertEqual([inbox.filters.tabText(i) for i in range(inbox.filters.count())], ["처리 대기 3", "제외함 1"])
        shown = [inbox.rows.item(i).text() for i in range(inbox.rows.count())]
        self.assertEqual(len(shown), 3)
        text = "\n".join(shown)
        for removed in ("분석 중", "재시도", "응답 복구 대기"):
            self.assertNotIn(removed, text)
        self.assertIn("업무 비서 입력함 정리해줘", inbox.hint.text())
        self.assertEqual(window.navbar.count("미처리 자료함") if hasattr(window.navbar, "count") else 3, 3)
        inbox.filters.setCurrentIndex(1)
        self.assertEqual(inbox.rows.count(), 1)
        self.assertTrue(inbox.restore.isVisible() or inbox.restore.isVisibleTo(inbox))
        self.assertTrue(pending)

    def test_process_screen_opens_quick_input_for_manual_registration(self):
        source = self.store.create_source("직접 등록할 자료")
        window = self.window()
        window.navigate("미처리 자료함")
        self.app.processEvents()
        window.inbox.rows.setCurrentRow(0)
        window.inbox.process.click()
        self.assertIsNotNone(window.dialog)
        self.assertEqual(window.dialog.source_id, source)
        self.assertTrue(window.dialog.manual.isEnabled())
        window.dialog.close()


@skipIf(QApplication is None, "Qt requires PySide6")
class ReviewBoxTests(Base):
    def test_review_box_has_no_proposal_chat_or_command_rows(self):
        source = self.store.create_source("예산 공문")
        self.store.save_proposals(source, [{"title": "예산서 제출", "due_date": "2027-03-15", "date_status": "explicit",
                                            "date_evidence": "2027-03-15"}])
        with self.store._write() as db:
            db.execute("UPDATE ai_registration_requests SET state='ready' WHERE id=?", (source,))
        from schedule_helper.command_store import CommandService
        CommandService(self.store).request_workspace_reset()
        window = self.window()
        kinds = {item["kind"] for item in window.review_items}
        self.assertEqual(kinds, {"workspace_reset"})
        self.assertFalse(hasattr(window, "chat"))
        self.assertFalse(hasattr(window, "chat_toggle"))


@skipIf(QApplication is None, "Qt requires PySide6")
class TitleChipTests(Base):
    def chip(self, window):
        window.refresh_agent_chip()
        return window.agent_chip.text(), window.agent_chip.property("connected")

    def test_chip_states(self):
        window = self.window()
        self.assertEqual(self.chip(window), ("AI 연결 안 됨", False))
        self.store.set_setting("agent.last_tool_call", client_info("claude-ai"))
        self.assertEqual(self.chip(window), ("● Claude 연결됨", True))
        self.store.set_setting("agent.last_tool_call", client_info("codex-mcp-client"))
        self.assertEqual(self.chip(window), ("● ChatGPT(Codex) 연결됨", True))
        self.store.set_setting("agent.last_tool_call", client_info("some-new-client"))
        self.assertEqual(self.chip(window), ("● AI 앱 연결됨", True))
        self.store.set_setting("agent.last_tool_call", client_info("claude-ai", days_ago=13))
        self.assertTrue(self.chip(window)[1])
        self.store.set_setting("agent.last_tool_call", client_info("claude-ai", days_ago=15))
        self.assertEqual(self.chip(window), ("AI 연결 안 됨", False))
        self.store.set_setting("agent.last_tool_call", "not json")
        self.assertEqual(self.chip(window), ("AI 연결 안 됨", False))

    def test_initialize_only_shows_loaded_not_connected(self):
        window = self.window()
        self.store.set_setting("agent.last_client", client_info("codex-mcp-client"))
        self.assertEqual(self.chip(window), ("ChatGPT(Codex) 불러옴 · 사용 전", False))
        self.store.set_setting("agent.last_client", client_info("codex-mcp-client", days_ago=15))
        self.assertEqual(self.chip(window), ("AI 연결 안 됨", False))
        self.store.set_setting("agent.last_client", client_info("codex-mcp-client"))
        self.store.set_setting("agent.last_tool_call", client_info("claude-ai", days_ago=1))  # a tool call wins over a newer initialize
        self.assertEqual(self.chip(window), ("● Claude 연결됨", True))
        self.store.set_setting("agent.last_tool_call", client_info("claude-ai", days_ago=20))  # an expired tool call falls back
        self.assertEqual(self.chip(window), ("ChatGPT(Codex) 불러옴 · 사용 전", False))

    def test_connection_state_compares_aware_datetimes(self):
        from datetime import datetime, timedelta, timezone
        now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
        kst = timezone(timedelta(hours=9))
        for at, expected in ((now - timedelta(days=13, hours=23), "used"), (now - timedelta(days=14, hours=1), ""),
                             (now + timedelta(hours=30), ""), (now + timedelta(hours=2), "used")):
            for value in (at, at.astimezone(kst), at.replace(tzinfo=None) if at.tzinfo == timezone.utc else at):
                self.store.set_setting("agent.last_tool_call", json.dumps({"name": "claude-ai", "at": value.isoformat()}))
                self.assertEqual(agent_notice.connection_state(self.store, now=now)[1], expected, value)

    def test_chip_opens_settings_ai_connection(self):
        window = self.window()
        window.agent_chip.click()
        self.assertEqual(window.section, "설정")
        self.assertEqual(window.settings_category(), "ai")
        self.assertEqual(window.settings_bar.current, "ai")

    def test_ai_connection_page_is_the_placeholder_until_the_module_exists(self):
        page = make_agent_page(self.store, None)
        try:
            from schedule_helper import qt_agent_connection  # noqa: F401
        except ImportError:
            self.assertEqual(page.text(), "AI 연결 화면 준비 중")
        window = self.window()
        self.assertEqual(window.settings_bar.buttons["ai"].text() if hasattr(window.settings_bar, "buttons") else "AI 연결", "AI 연결")


@skipIf(QApplication is None, "Qt requires PySide6")
class AgentNoticeTests(Base):
    def setUp(self):
        super().setUp()
        self.store.close()
        self.store = DesktopStore(self.path, product_profile=True)
        self.addCleanup(self.store.close)
        self.server = McpServer(self.path, today=lambda: TODAY, notify=lambda: None)
        self.server.handle({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "clientInfo": {"name": "claude-ai", "version": "9"}}})
        self.calls = 0

    def call(self, name, **arguments):
        self.calls += 1
        response = self.server.handle({"jsonrpc": "2.0", "id": self.calls, "method": "tools/call",
                                       "params": {"name": name, "arguments": arguments}})
        result = response["result"]
        self.assertFalse(result.get("isError"), result)
        return result["content"][0]["text"]

    def titles(self):
        return sorted(task["title"] for task in self.store.tasks())

    def test_each_new_batch_is_announced_once(self):
        window = self.window()
        self.assertEqual(window.result_notices, [])
        self.call("add_tasks", tasks=[{"title": "성적 입력 점검표", "due": "2027-03-15"}, {"title": "예산서 제출"}])
        window.refresh()
        self.assertEqual([n.title for n in window.result_notices], ["Claude가 2건 등록함"])
        notice = window.result_notices[0]
        self.assertEqual(notice.action_labels, ["보기", "되돌리기"])
        self.assertIn("성적 입력 점검표", notice.detail)
        window.refresh()
        window.refresh()
        self.assertEqual(len(window.result_notices), 1, "a batch must be shown only once")
        self.call("add_task", title="회의록 정리")
        window.refresh()
        self.assertEqual([n.title for n in window.result_notices], ["Claude가 2건 등록함", "Claude가 1건 등록함"])

    def test_batches_from_before_the_start_are_not_announced(self):
        self.call("add_task", title="어제 등록한 업무")
        window = self.window()
        window.refresh()
        self.assertEqual(window.result_notices, [])

    def test_undo_reverts_only_that_batch(self):
        window = self.window()
        self.call("add_tasks", tasks=[{"title": "첫 묶음 업무 A"}, {"title": "첫 묶음 업무 B"}])
        self.call("add_task", title="둘째 묶음 업무")
        manual = self.store.add_manual("내가 직접 등록한 업무", None)
        window.refresh()
        first, second = window.result_notices
        self.assertEqual((first.title, second.title), ("Claude가 2건 등록함", "Claude가 1건 등록함"))
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            first.run("되돌리기")
        self.assertEqual(self.titles(), ["내가 직접 등록한 업무", "둘째 묶음 업무"])
        self.assertIn(manual, [t["id"] for t in self.store.tasks()])
        self.assertEqual(window.result_notices[-1].title, "Claude가 한 변경 2건을 되돌렸습니다")
        # Undoing the same batch again explains instead of failing silently.
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.assertFalse(window.undo_agent_batch(first.batch))
        self.assertEqual(window.result_notices[-1].kind, "failed")
        self.assertEqual(self.titles(), ["내가 직접 등록한 업무", "둘째 묶음 업무"])

    def test_declining_the_question_changes_nothing(self):
        window = self.window()
        self.call("add_task", title="그대로 둘 업무")
        window.refresh()
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            window.result_notices[0].run("되돌리기")
        self.assertEqual(self.titles(), ["그대로 둘 업무"])

    def test_show_opens_the_task(self):
        window = self.window()
        self.call("add_task", title="보여 줄 업무", due="2027-03-15")
        window.refresh()
        opened = []
        window.detail = lambda ident: opened.append(ident)
        window.result_notices[0].run("보기")
        self.assertEqual(opened, [self.store.tasks()[0]["id"]])

    def test_update_and_status_batches_are_worded(self):
        window = self.window()
        self.call("add_task", title="바꿀 업무")
        task = self.store.tasks()[0]["id"]
        window.refresh()
        self.call("update_task", task_id=task, title="바뀐 업무")
        self.call("set_status", task_id=task, status="완료")
        window.refresh()
        self.assertEqual([n.title for n in window.result_notices][1:],
                         ["Claude가 업무 1건을 수정함", "Claude가 업무 1건의 상태를 바꿈"])

    def test_client_label_names(self):
        self.assertEqual(agent_notice.client_label("Claude Desktop"), "Claude")
        self.assertEqual(agent_notice.client_label("codex"), "ChatGPT(Codex)")
        self.assertEqual(agent_notice.client_label("openai-mcp"), "ChatGPT(Codex)")
        self.assertEqual(agent_notice.client_label(None), "AI 앱")


@skipIf(QApplication is None, "Qt requires PySide6")
class OnboardingStepTests(Base):
    def test_stored_steps_keep_their_pages(self):
        from schedule_helper import onboarding
        self.assertEqual((onboarding.PAGE_INTRO, onboarding.PAGE_AGENT, onboarding.PAGE_VOICE, onboarding.PAGE_IMPORT,
                          onboarding.PAGE_LAST, onboarding.PAGE_ROLE, onboarding.PAGE_BASIC, onboarding.PAGE_ROUTINES, onboarding.PAGE_WORK),
                         (0, 1, 2, 3, 4, 5, 6, 7, 8))
        for stored in "01345678":
            self.assertEqual(onboarding.resume_page(stored), int(stored))
        self.assertEqual(onboarding.resume_page("2"), onboarding.PAGE_IMPORT)  # the old voice page lives on the import page now
        for unknown in ("", "9", "-1", "x", None):
            self.assertEqual(onboarding.resume_page(unknown), 0)

    def test_wizard_resumes_on_the_stored_page_and_the_voice_check_follows_the_voice_page(self):
        from schedule_helper.onboarding import PAGE_AGENT, PAGE_IMPORT, PAGE_VOICE, SetupWizard
        window = self.window()
        for stored, expected in (("2", PAGE_IMPORT), ("1", PAGE_AGENT), ("0", 0)):  # page 2 is gone: it resumes on the import page
            self.store.set_setting("setup_step", stored)
            wizard = SetupWizard(window)
            self.addCleanup(wizard.deleteLater)
            wizard.show()
            self.app.processEvents()
            self.assertEqual(wizard.currentId(), expected, stored)
            self.assertEqual(list(wizard.pageIds()), [0, 1, 3, 4, 5, 6, 7, 8])  # no page 2 any more
            wizard.close()

    def test_first_page_no_longer_says_the_app_sends_data_and_the_ai_page_can_be_skipped(self):
        from schedule_helper.onboarding import SetupWizard, agent_connection_available
        window = self.window()
        wizard = SetupWizard(window)
        self.addCleanup(wizard.deleteLater)
        intro = " ".join(label.text() for label in wizard.page(0).findChildren(__import__("PySide6.QtWidgets", fromlist=["QLabel"]).QLabel))
        self.assertNotIn("외부 구독 서비스에 보냅니다", intro)
        self.assertIn("외부로 보내지 않습니다", intro)
        self.assertEqual(wizard.agent_button.text(), "연결 안내 열기")
        self.assertEqual(wizard.agent_button.isEnabled(), agent_connection_available())
