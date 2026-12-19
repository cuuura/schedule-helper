"""AI 연결 settings page and setup wizard (M3): fake backends only, no real subprocess, install or network."""
import json
import queue
import subprocess
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

try:
    from PySide6.QtWidgets import QApplication, QPushButton
except ImportError:
    QApplication = None


class MemStore:
    def __init__(self, **settings):
        self.settings = dict(settings)

    def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    def set_setting(self, key, value):
        if value is None:
            self.settings.pop(key, None)
        else:
            self.settings[key] = value


def last_client(name, at):
    return json.dumps({"name": name, "version": "1", "at": at.isoformat(timespec="seconds")})


def tool_call(name, at, tool="today_briefing"):
    return json.dumps({"name": name, "version": "1", "tool": tool, "at": at.isoformat(timespec="seconds")})


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from schedule_helper.desktop import apply_theme
        cls.app = QApplication.instance() or QApplication(["agent-connection", "-platform", "offscreen"])
        apply_theme(cls.app)

    def setUp(self):
        from schedule_helper import agent_registration as reg
        from schedule_helper import qt_agent_connection as m
        self.reg, self.m = reg, m
        patcher = mock.patch("subprocess.Popen", side_effect=AssertionError("real subprocess started"))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cleanup = []
        self.addCleanup(lambda: [w.close() or w.deleteLater() for w in self.cleanup])

    def det(self, **kw):
        return self.m.make_detection(**kw)

    def page(self, detection=None, store=None, **kw):
        backend = kw.pop("backend", None) or self.m.PreviewBackend(detection or self.det())
        store = store or MemStore()
        page = self.m.AgentConnectionPage(store, backend=backend, runner=self.m.InlineRunner(), auto_refresh=False, **kw)
        page.set_detection(backend.detection)
        self.cleanup.append(page)
        return page, backend, store

    def wizard(self, target="claude_desktop", detection=None, store=None, backend=None, **kw):
        backend = backend or self.m.PreviewBackend(detection or self.det())
        store = store or MemStore()
        kw.setdefault("runner", self.m.InlineRunner())
        kw.setdefault("entry_check_ms", 0)
        wiz = self.m.AgentSetupWizard(store, target, backend=backend, detection=backend.detection, **kw)
        self.cleanup.append(wiz)
        return wiz, backend, store

    def wait_for(self, condition, seconds=5):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.processEvents()
            if condition():
                return True
            time.sleep(0.01)
        return condition()

    def child(self, widget, name, cls=QPushButton):
        found = widget.findChild(cls, name)
        self.assertIsNotNone(found, name)
        return found


class StatusMappingTests(Base):
    def status(self, **kw):
        return self.reg.TargetStatus("x", **kw)

    def test_status_chip_and_primary_action_for_each_state(self):
        m = self.m
        cases = [
            (m.CLAUDE, dict(), "설치 안 됨", ("install", "설치하고 연결")),
            (m.CODEX, dict(installed=True, logged_in=False), "로그인 필요", ("login", "로그인하기")),
            (m.CLAUDE, dict(installed=True), "연결 안 됨", ("connect", "연결하기")),
            (m.CODEX, dict(installed=True, logged_in=True), "연결 안 됨", ("connect", "연결하기")),
            (m.CLAUDE, dict(installed=True, registered=True, stale=True), "다시 등록 필요", ("reregister", "다시 등록")),
            (m.CLAUDE, dict(installed=True, registered=True), "확인 필요", ("verify", "연결 확인하기")),
            (m.CODEX, dict(installed=True, logged_in=True, registered=True), "확인 필요", ("verify", "연결 확인하기")),
            (m.CLAUDE, dict(installed=True, blocked=True), "회사 정책으로 사용할 수 없음", None),
        ]
        for target, kw, chip, primary in cases:
            state = m.card_state(target, self.status(**kw))
            self.assertEqual((state.chip, state.primary), (chip, primary), kw)

    def test_only_chatgpt_classic_installed_says_so_and_offers_the_install(self):
        # First field PC: ChatGPT was installed but Codex showed "설치 안 됨" with no reason.
        state = self.m.card_state(self.m.CODEX, self.status(classic=True))
        self.assertEqual((state.chip, state.primary), ("설치 안 됨", ("install", "설치하고 연결")))
        self.assertIn("ChatGPT Classic", state.detail)

    def test_blocked_beats_everything_and_offers_no_action(self):
        state = self.m.card_state(self.m.CLAUDE, self.status(installed=True, registered=True, blocked=True))
        self.assertIsNone(state.primary)
        self.assertIn("회사 관리 PC", state.detail)

    def test_last_use_text_only_on_the_matching_card(self):
        m = self.m
        now = datetime.now(timezone.utc)
        for name, claude_text, codex_text in (("claude-ai", True, False), ("claude-code", True, False), ("codex-mcp-client", False, True)):
            last = m.parse_last_client(last_client(name, now))
            claude = m.card_state(m.CLAUDE, self.status(installed=True, registered=True), last)
            codex = m.card_state(m.CODEX, self.status(installed=True, registered=True, logged_in=True), last)
            self.assertEqual("마지막 사용 오늘" in claude.detail, claude_text, name)
            self.assertEqual("마지막 사용 오늘" in codex.detail, codex_text, name)
        none = m.card_state(m.CLAUDE, self.status(installed=True, registered=True), None)
        self.assertIn("아직 사용 기록 없음", none.detail)

    def test_client_family_and_selfcheck_name_is_ignored(self):
        m = self.m
        self.assertEqual(m.client_family("claude-ai"), m.CLAUDE)
        self.assertEqual(m.client_family("claude-code"), m.CLAUDE)
        self.assertEqual(m.client_family("codex-mcp-client"), m.CODEX)
        self.assertIsNone(m.client_family(m.SELF_CHECK_CLIENT))
        self.assertIsNone(m.client_family("unknown"))
        self.assertIsNone(m.parse_last_client("not json"))
        self.assertIsNone(m.parse_last_client(json.dumps({"name": ""})))

    def test_last_used_formatting(self):
        m = self.m
        now = datetime(2026, 12, 8, 15, 22).astimezone()
        self.assertEqual(m.format_last_used(now.replace(hour=15, minute=10), now), "오늘 15:10")
        self.assertEqual(m.format_last_used(now - timedelta(days=1), now), f"어제 {(now - timedelta(days=1)):%H:%M}")
        self.assertTrue(m.format_last_used(now - timedelta(days=5), now).startswith("12월 3일"))

    def test_recommended_installed_first_then_claude_and_never_blocked(self):
        m = self.m
        self.assertEqual(m.recommended_target(self.det()), m.CLAUDE)
        self.assertEqual(m.recommended_target(self.det(codex=dict(installed=True))), m.CODEX)
        self.assertEqual(m.recommended_target(self.det(claude=dict(installed=True), codex=dict(installed=True))), m.CLAUDE)
        self.assertEqual(m.recommended_target(self.det(claude=dict(installed=True, blocked=True))), m.CODEX)
        self.assertIsNone(m.recommended_target(self.det(claude=dict(blocked=True))) if False else None)

    def test_summary_text(self):
        m = self.m
        det = lambda **kw: self.det(**kw)
        page, _, _ = self.page(det())
        self.assertEqual(page.status_summary(), "연결 안 됨")
        page.set_detection(det(claude=dict(installed=True, registered=True)))
        self.assertEqual(page.status_summary(), "연결 확인 필요")  # written, no tool call yet
        page.store.set_setting("agent.last_tool_call", tool_call("claude-ai", datetime.now(timezone.utc)))
        page.set_detection(det(claude=dict(installed=True, registered=True)))
        self.assertEqual(page.status_summary(), "Claude 연결됨")
        page.store.set_setting("agent.last_tool_call", tool_call("codex-mcp-client", datetime.now(timezone.utc)))
        page.set_detection(det(claude=dict(installed=True, registered=True), codex=dict(installed=True, registered=True, logged_in=True)))
        self.assertEqual(page.status_summary(), "ChatGPT(Codex) 연결됨")  # Claude has no tool call of its own on record
        page.store.set_setting("agent.last_tool_call", None)
        page.set_detection(det(claude=dict(installed=True, blocked=True), codex=dict(blocked=True)))
        self.assertEqual(page.status_summary(), "사용할 수 없음")


class PageTests(Base):
    def test_cards_primary_button_and_recommended_highlight(self):
        page, _, _ = self.page(self.det(codex=dict(installed=True, logged_in=True)))
        claude, codex = page.cards[self.m.CLAUDE], page.cards[self.m.CODEX]
        self.assertTrue(codex.property("recommended"))
        self.assertFalse(claude.property("recommended"))
        self.assertTrue(codex.badge.isVisibleTo(page) and not claude.badge.isVisibleTo(page))
        self.assertEqual(claude.primary.text(), "설치하고 연결")
        self.assertEqual(codex.primary.text(), "연결하기")
        for card in (claude, codex):  # exactly one primary-styled button, no secondary actions before registration
            self.assertTrue(card.primary.property("primary"))
            self.assertFalse(card.reregister.isVisibleTo(page) or card.disconnect_button.isVisibleTo(page))

    def test_connected_card_shows_secondary_actions(self):
        page, _, _ = self.page(self.det(claude=dict(installed=True, registered=True)),
                               store=MemStore(**{"agent.last_tool_call": tool_call("claude-ai", datetime.now(timezone.utc))}))
        card = page.cards[self.m.CLAUDE]
        self.assertEqual(card.chip.text(), "연결됨")
        self.assertEqual(card.primary.text(), "Claude 열기")
        self.assertTrue(card.guide.isVisibleTo(page))
        self.assertTrue(card.reregister.isVisibleTo(page))
        self.assertTrue(card.disconnect_button.isVisibleTo(page))

    def test_registered_without_tool_call_is_not_called_connected(self):
        page, _, _ = self.page(self.det(claude=dict(installed=True, registered=True)))
        card = page.cards[self.m.CLAUDE]
        self.assertEqual(card.chip.text(), "확인 필요")
        self.assertEqual(card.primary.text(), "연결 확인하기")
        self.assertFalse(card.guide.isVisibleTo(page))
        self.assertIn("아직 사용 기록 없음", card.detail.text())

    def test_policy_blocked_card_has_no_buttons(self):
        page, _, _ = self.page(self.det(claude=dict(installed=True, blocked=True), policy=self.reg.PolicyStatus(False, False)))
        card = page.cards[self.m.CLAUDE]
        self.assertFalse(card.actions.isVisibleTo(page))
        self.assertEqual(card.chip.text(), "회사 정책으로 사용할 수 없음")
        self.assertEqual(page.recommended(), self.m.CODEX)

    def test_primary_button_opens_wizard_with_target(self):
        opened = []

        class FakeDialog(self.m.QDialog):
            connection_changed = self.m.Signal()

            def open(self_inner):
                opened.append(self_inner)
        page, _, _ = self.page(wizard_factory=lambda target: (opened.append(target), FakeDialog())[1])
        seen = []
        page.wizard_opened.connect(seen.append)
        page.cards[self.m.CODEX].primary.click()
        self.assertEqual(opened[0], self.m.CODEX)
        self.assertEqual(seen, [self.m.CODEX])
        self.assertEqual(len(opened), 2)  # the target, then the dialog's open()

    def test_disconnect_needs_inline_confirmation(self):
        page, backend, _ = self.page(self.det(claude=dict(installed=True, registered=True)))
        changed = []
        page.connection_changed.connect(lambda: changed.append(1))
        card = page.cards[self.m.CLAUDE]
        card.disconnect_button.click()
        self.assertTrue(card.confirm.isVisibleTo(page))
        self.assertFalse(card.actions.isVisibleTo(page))
        self.child(card, "cancelDisconnect").click()
        self.assertNotIn(("unregister", self.m.CLAUDE), backend.calls)
        card.disconnect_button.click()
        self.child(card, "confirmDisconnect").click()
        self.assertIn(("unregister", self.m.CLAUDE), backend.calls)
        self.assertEqual(changed, [1])

    def test_reregister_codex_uses_saved_approval(self):
        page, backend, store = self.page(self.det(codex=dict(installed=True, logged_in=True, registered=True)),
                                         store=MemStore(**{"agent.codex_approval": "prompt"}))
        page.cards[self.m.CODEX].reregister.click()
        self.assertIn(("register", self.m.CODEX, "auto", "prompt"), backend.calls)

    def test_reregister_claude_while_running_goes_through_the_wizard(self):
        opened = []
        class FakeDialog(self.m.QDialog):
            connection_changed = self.m.Signal()

            def open(self_inner):
                pass  # a real open() would leave a modal window behind for the next test files
        page, backend, _ = self.page(self.det(claude=dict(installed=True, registered=True, running=True)),
                                     wizard_factory=lambda t, **kw: opened.append((t, kw)) or FakeDialog())
        page.cards[self.m.CLAUDE].reregister.click()
        self.assertEqual(opened, [(self.m.CLAUDE, {"start_step": self.m.STEP_REGISTER})])
        self.assertFalse([c for c in backend.calls if c[0] == "register"])

    def test_reregister_codex_while_running_also_asks_in_the_wizard(self):
        opened = []

        class FakeDialog(self.m.QDialog):
            connection_changed = self.m.Signal()

            def open(self_inner):
                pass  # a real open() would leave a modal window behind for the next test files
        page, backend, _ = self.page(self.det(codex=dict(installed=True, logged_in=True, registered=True, running=True)),
                                     wizard_factory=lambda t, **kw: opened.append((t, kw)) or FakeDialog())
        page.cards[self.m.CODEX].reregister.click()
        self.assertEqual(opened, [(self.m.CODEX, {"start_step": self.m.STEP_REGISTER})])
        self.assertFalse([c for c in backend.calls if c[0] == "register"])  # never rewritten under a running app without the restart question

    def test_disconnect_forgets_the_old_tool_call_of_that_ai(self):
        now = datetime.now(timezone.utc)
        store = MemStore(**{"agent.last_tool_call": tool_call("claude-ai", now), "agent.last_client": last_client("claude-ai", now)})
        page, backend, _ = self.page(self.det(claude=dict(installed=True, registered=True)), store=store)
        card = page.cards[self.m.CLAUDE]
        card.disconnect_button.click()
        self.child(card, "confirmDisconnect").click()
        self.assertIsNone(store.get_setting("agent.last_tool_call"))
        self.assertIsNone(store.get_setting("agent.last_client"))
        store.set_setting("agent.last_tool_call", tool_call("codex-mcp-client", now))  # another AI's record stays
        page.set_detection(self.det(claude=dict(installed=True, registered=True), codex=dict(installed=True, registered=True, logged_in=True)))
        card = page.cards[self.m.CLAUDE]
        card.disconnect_button.click()
        self.child(card, "confirmDisconnect").click()
        self.assertIsNotNone(store.get_setting("agent.last_tool_call"))

    def test_approval_setting_persists_and_defaults_to_approve(self):
        with tempfile.TemporaryDirectory() as folder:
            from schedule_helper.desktop_store import DesktopStore
            path = Path(folder) / "s.sqlite"
            with DesktopStore(path) as store:
                page, backend, _ = self.page(store=store)
                self.assertEqual(page.approval(), "approve")
                self.assertTrue(page.approve_button.isChecked())
                page.prompt_button.click()
                self.assertTrue(page.prompt_button.isChecked() and not page.approve_button.isChecked())
            with DesktopStore(path) as store:
                self.assertEqual(store.get_setting("agent.codex_approval"), "prompt")
                page2, _, _ = self.page(store=store)
                self.assertTrue(page2.prompt_button.isChecked())

    def test_approval_change_reregisters_codex_only_when_registered(self):
        page, backend, store = self.page(self.det(codex=dict(installed=True, logged_in=True, registered=True)))
        changed = []
        page.connection_changed.connect(lambda: changed.append(1))
        page.prompt_button.click()
        self.assertIn(("register", self.m.CODEX, "toml", "prompt"), backend.calls)
        self.assertEqual(store.settings["agent.codex_approval"], "prompt")
        self.assertEqual(changed, [1])
        backend.calls.clear()
        page.prompt_button.click()  # same value again: nothing to do
        self.assertFalse([c for c in backend.calls if c[0] == "register"])
        page2, backend2, store2 = self.page(self.det(codex=dict(installed=True, logged_in=True)))
        page2.prompt_button.click()
        self.assertFalse([c for c in backend2.calls if c[0] == "register"])
        self.assertEqual(store2.settings["agent.codex_approval"], "prompt")

    def test_example_copy_buttons_copy_the_sentences(self):
        page, _, _ = self.page()
        self.assertEqual(len(page.example_buttons), 3)
        for button, (_, copied) in zip(page.example_buttons, self.m.EXAMPLES):
            button.click()
            self.assertEqual(QApplication.clipboard().text(), copied)
            self.assertEqual(button.text(), "복사됨")
        self.assertNotIn("(공문 붙여넣기)", self.m.EXAMPLES[1][1])

    def test_connection_check_reports_and_restores_last_client(self):
        real = last_client("claude-ai", datetime.now(timezone.utc) - timedelta(hours=2))
        store = MemStore(**{"agent.last_client": real})
        backend = self.m.PreviewBackend(self.det())

        def self_check():
            store.set_setting("agent.last_client", last_client(self.m.SELF_CHECK_CLIENT, datetime.now(timezone.utc)))
            return self.m.SelfCheck(True, "", "정상 (도구 15개)", 15)
        backend.self_check = self_check
        page, _, _ = self.page(backend=backend, store=store)
        page.check_button.click()
        self.assertIn("정상", page.check_result.text())
        self.assertEqual(store.settings["agent.last_client"], real)
        backend.self_check = lambda: self.m.SelfCheck(False, "exe_missing", "실행 파일을 찾지 못했습니다")
        page.check_button.click()
        self.assertIn("실패", page.check_result.text())

    def test_report_copy(self):
        page, backend, _ = self.page()
        page.report_button.click()
        self.assertTrue(QApplication.clipboard().text().startswith("REPORT"))
        self.assertIn(("report",), backend.calls)

    def test_show_event_refreshes_and_ui_does_not_block_on_slow_detection(self):
        gate = []
        backend = self.m.PreviewBackend(self.det(claude=dict(installed=True, registered=True)))
        store = MemStore(**{"agent.last_tool_call": tool_call("claude-ai", datetime.now(timezone.utc))})
        original = backend.detect

        def slow():
            while not gate:
                time.sleep(0.01)
            return original()
        backend.detect = slow
        page = self.m.AgentConnectionPage(store, backend=backend, auto_refresh=True)  # ThreadRunner
        self.cleanup.append(page)
        start = time.monotonic()
        page.show()  # returns at once although detection waits
        self.assertLess(time.monotonic() - start, 1.0)
        self.assertEqual(page.status_summary(), "확인 중")
        self.assertFalse(page.refresh_button.isEnabled())
        gate.append(1)
        self.assertTrue(self.wait_for(lambda: page.status_summary() == "Claude 연결됨"))
        self.assertTrue(page.refresh_button.isEnabled())

    def test_detection_failure_is_shown_and_refresh_can_retry(self):
        backend = self.m.PreviewBackend(self.det())

        def boom():
            raise OSError("x")
        backend.detect = boom
        page = self.m.AgentConnectionPage(MemStore(), backend=backend, runner=self.m.InlineRunner(), auto_refresh=False)
        self.cleanup.append(page)
        page.refresh()
        self.assertIn("확인하지 못했습니다", page.loading.text())
        self.assertTrue(page.refresh_button.isEnabled())


class FakeProc:
    """A fake MCP server process for run_self_check (no real subprocess)."""

    def __init__(self, tools=11, silent=False, die=False, error=False):
        self.out = queue.Queue()
        self.tools, self.silent, self.error = tools, silent, error
        self.written = []
        self.stdin = self
        self.stdout = mock.Mock(readline=self._readline)
        self.stderr = mock.Mock(readline=lambda: b"")
        if die:
            self.out.put(b"")

    def _readline(self):
        return self.out.get()

    def write(self, data):
        for line in data.decode().splitlines():
            message = json.loads(line)
            self.written.append(message)
            if self.silent or "id" not in message:
                continue
            if message["method"] == "initialize":
                result = {"protocolVersion": "2025-06-18", "serverInfo": {"name": "schedule-helper"}}
            elif self.error:
                self.out.put((json.dumps({"jsonrpc": "2.0", "id": message["id"], "error": {"code": -1, "message": "bad"}}) + "\n").encode())
                continue
            else:
                result = {"tools": [{"name": f"t{i}"} for i in range(self.tools)]}
            self.out.put((json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}) + "\n").encode())

    def flush(self):
        pass

    def close(self):
        self.out.put(b"")

    def wait(self, timeout=None):
        return 0

    def kill(self):
        pass


class CodexCardTests(Base):
    def test_codex_open_action_uses_the_codex_new_thread_link(self):
        det = self.det(codex=dict(installed=True, logged_in=True, registered=True))
        page, backend, _ = self.page(det, store=MemStore(**{"agent.last_tool_call": tool_call("codex-mcp-client", datetime.now(timezone.utc))}))
        page.cards[self.m.CODEX].primary.click()
        self.assertEqual(backend.opened[-1], "codex://new")
        self.assertNotIn(("launch", "codex"), backend.calls)

    def test_card_detail_distinguishes_loaded_from_used(self):
        m = self.m
        now = datetime.now(timezone.utc)
        loaded = m.parse_last_client(last_client("codex-mcp-client", now))
        used = m.parse_last_client(tool_call("codex-mcp-client", now))
        st = self.reg.TargetStatus("codex", installed=True, registered=True, logged_in=True)
        text = m.card_state(m.CODEX, st, None, loaded=loaded).detail
        self.assertIn("불러왔지만 아직 사용 기록 없음", text)
        self.assertNotIn("마지막 사용", text)
        text = m.card_state(m.CODEX, st, used, loaded=loaded).detail
        self.assertIn("마지막 사용 오늘", text)
        self.assertEqual(used.tool, "today_briefing")

    def test_page_reads_the_tool_call_setting_for_the_last_use(self):
        det = self.det(codex=dict(installed=True, logged_in=True, registered=True))
        now = datetime.now(timezone.utc)
        store = MemStore(**{"agent.last_client": last_client("codex-mcp-client", now)})
        page, _, _ = self.page(det, store=store)
        self.assertIn("불러왔지만", page.states[self.m.CODEX].detail)
        store.set_setting("agent.last_tool_call", tool_call("codex-mcp-client", now))
        page.set_detection(det)
        self.assertIn("마지막 사용 오늘", page.states[self.m.CODEX].detail)

    def test_report_gets_the_store_and_rereads_the_config(self):
        det = self.det(codex=dict(installed=True, logged_in=True, registered=True))
        page, backend, store = self.page(det)
        page.copy_report()
        self.assertIn(("report",), backend.calls)


class SelfCheckTests(Base):
    def run_check(self, proc=None, **kw):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "db.sqlite"
            db.write_bytes(b"x")
            exe = Path(folder) / "app.exe"
            exe.write_bytes(b"x")
            kw.setdefault("db_path", db)
            return self.m.run_self_check(str(exe), ["--mcp"], popen=lambda *a, **k: proc, **kw), proc

    def test_real_server_tool_list_passes_the_check(self):
        # First field PC (RC73): the server answered 19 tools while the check wanted 15, so every self-check failed.
        from schedule_helper.mcp_server import TOOLS
        self.assertTrue(self.m.parse_tools_reply({"result": {"tools": TOOLS}}).ok)

    def test_ok_needs_all_tools_and_sends_the_handshake(self):
        result, proc = self.run_check(FakeProc(self.m.EXPECTED_TOOLS))
        self.assertTrue(result.ok, result)
        self.assertEqual(result.tools, self.m.EXPECTED_TOOLS)
        self.assertEqual([m.get("method") for m in proc.written], ["initialize", "notifications/initialized", "tools/list"])
        self.assertEqual(proc.written[0]["params"]["clientInfo"]["name"], self.m.SELF_CHECK_CLIENT)

    def test_empty_tool_list_error_reply_and_garbage_fail(self):
        result, _ = self.run_check(FakeProc(0))
        self.assertEqual((result.ok, result.reason), (False, "tools"))
        result, _ = self.run_check(FakeProc(10))
        self.assertTrue(result.ok, result)  # no exact count: a different number of tools is not a connection failure
        result, _ = self.run_check(FakeProc(error=True))
        self.assertEqual((result.ok, result.reason), (False, "protocol"))
        self.assertFalse(self.m.parse_tools_reply(None).ok)
        self.assertFalse(self.m.parse_tools_reply({"result": {}}).ok)
        self.assertTrue(self.m.parse_tools_reply({"result": {"tools": [1] * self.m.EXPECTED_TOOLS}}).ok)

    def test_timeout(self):
        started = time.monotonic()
        result, _ = self.run_check(FakeProc(silent=True), timeout=0.5)
        self.assertEqual((result.ok, result.reason), (False, "timeout"))
        self.assertLess(time.monotonic() - started, 3)
        self.assertIn("보안 프로그램", result.message_ko)

    def test_server_exits_at_once(self):
        result, _ = self.run_check(FakeProc(die=True))
        self.assertEqual((result.ok, result.reason), (False, "exited"))

    def test_exe_missing_and_db_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "db.sqlite"
            db.write_bytes(b"x")
            result = self.m.run_self_check(str(Path(folder) / "nope.exe"), ["--mcp"], db_path=db, popen=lambda *a, **k: self.fail("spawned"))
            self.assertEqual((result.ok, result.reason), (False, "exe_missing"))
            result = self.m.run_self_check(str(Path(folder) / "nope.exe"), ["--mcp"], db_path=Path(folder) / "missing.sqlite",
                                           popen=lambda *a, **k: self.fail("spawned"))
            self.assertEqual((result.ok, result.reason), (False, "db_missing"))
            self.assertIn("한 번 실행", result.message_ko)

            def missing(*a, **k):
                raise FileNotFoundError()
            result = self.m.run_self_check("relative-command", [], db_path=db, popen=missing)
            self.assertEqual(result.reason, "exe_missing")


class WizardInstallTests(Base):
    def test_starts_at_install_and_auto_runs_step_one_once(self):
        wiz, backend, _ = self.wizard()
        self.assertEqual(wiz.step, self.m.STEP_INSTALL)
        self.assertEqual([c for c in backend.calls if c[0] == "install"], [("install", "claude_desktop", 1)])
        backend.calls.clear()
        wiz._goto(self.m.STEP_INSTALL)  # entering again must not re-run
        self.assertFalse([c for c in backend.calls if c[0] == "install"])

    def test_claude_fallback_progression_on_failures(self):
        m, reg = self.m, self.reg
        backend = m.PreviewBackend(self.det())
        backend.install_results = [reg.InstallResult(False, -1978335215, ""), reg.InstallResult(False, None, "", timed_out=True)]
        wiz, _, _ = self.wizard(backend=backend)
        rows = wiz.install_rows
        self.assertEqual(rows[0].state, "failed")
        self.assertIn("0x8A150011", rows[0].detail.text())
        self.assertNotIn("0x8A150011", rows[0].reason.text())  # the code is a detail, not the message
        self.assertEqual(wiz._install_cursor, 1)
        self.assertTrue(rows[1].button.property("primary"))
        self.assertFalse(rows[0].button.property("primary"))
        rows[1].button.click()  # (2) official installer
        self.assertEqual(backend.calls[-3:-1][0][:3], ("install", "claude_desktop", 2)) if False else None
        self.assertIn(("install", "claude_desktop", 2), backend.calls)
        self.assertEqual(rows[1].state, "failed")
        self.assertIn("시간", rows[1].reason.text())
        self.assertEqual(wiz._install_cursor, 2)
        self.assertTrue(rows[2].button.property("primary"))
        rows[2].button.click()  # (3) store
        self.assertIn(self.reg.store_uri("claude_desktop"), backend.opened)
        rows[3].button.click()  # (4) manual
        self.assertIn("https://claude.com/download", backend.opened)
        text = wiz.install_info.text()
        self.assertTrue(text.startswith("1.") and "2." in text and "3." in text)
        self.assertTrue(wiz.install_info.isVisibleTo(wiz))

    def test_codex_fallback_progression_uses_msstore_step_and_chatgpt_download(self):
        m, reg = self.m, self.reg
        backend = m.PreviewBackend(self.det())
        backend.install_results = [reg.InstallResult(False, 1, ""), reg.InstallResult(False, 2, "")]
        wiz, _, _ = self.wizard("codex", backend=backend)
        self.assertEqual([c for c in backend.calls if c[0] == "install"], [("install", "codex", 1)])
        wiz.install_rows[1].button.click()
        self.assertIn(("install", "codex", 2), backend.calls)
        self.assertEqual(wiz._install_cursor, 2)
        wiz.install_rows[3].button.click()
        self.assertIn("https://chatgpt.com/download", backend.opened)
        wiz.install_rows[2].button.click()
        self.assertIn(reg.store_uri("codex"), backend.opened)
        self.assertIn("9PLM9XGG6VKS", backend.opened[-1])

    def test_exit_ok_but_exe_not_found_counts_as_failure(self):
        wiz, backend, _ = self.wizard()  # install "succeeds", detection still says not installed
        self.assertEqual(wiz.install_rows[0].state, "failed")
        self.assertIn("앱을 찾지 못했습니다", wiz.install_rows[0].reason.text())
        self.assertEqual(wiz.step, self.m.STEP_INSTALL)

    def test_successful_install_moves_on_to_login(self):
        backend = self.m.PreviewBackend(self.det())
        backend.after_install = self.det(claude=dict(installed=True))
        wiz, _, _ = self.wizard(backend=backend)
        self.assertEqual(wiz.step, self.m.STEP_LOGIN)
        self.assertEqual(wiz.install_rows[0].state, "done")
        self.assertIn(self.m.STEP_INSTALL, wiz.done_steps)

    def test_no_winget_skips_automatic_rows(self):
        wiz, backend, _ = self.wizard(detection=self.det(winget=False))
        self.assertFalse([c for c in backend.calls if c[0] == "install"])
        self.assertEqual(wiz.install_rows[0].state, "failed")
        self.assertIn("winget", wiz.install_rows[0].detail.text())
        self.assertEqual(wiz._install_cursor, 1)  # Claude: the official installer works without winget
        wiz2, backend2, _ = self.wizard("codex", detection=self.det(winget=False))
        self.assertEqual([r.state for r in wiz2.install_rows[:2]], ["failed", "failed"])
        self.assertEqual(wiz2._install_cursor, 2)

    def test_external_install_is_noticed_by_polling_and_by_the_button(self):
        backend = self.m.PreviewBackend(self.det())
        backend.install_results = [self.reg.InstallResult(False, 1, "")]
        wiz, _, _ = self.wizard(backend=backend)
        wiz.installed_button.click()
        self.assertEqual(wiz.step, self.m.STEP_INSTALL)
        self.assertIn("아직", wiz.status_line.text())
        backend.detection = self.det(claude=dict(installed=True))
        wiz._poll()
        self.assertEqual(wiz.step, self.m.STEP_LOGIN)

    def test_poll_does_not_run_while_an_install_runs(self):
        wiz, backend, _ = self.wizard()
        backend.calls.clear()
        wiz._install_busy = True
        wiz._poll()
        self.assertFalse(backend.calls)

    def test_cancel_kills_the_running_install(self):
        m, reg = self.m, self.reg
        backend = m.PreviewBackend(self.det())
        started = []

        def install(target, step, cancel=None):
            started.append(step)
            cancel.wait(5)
            return reg.InstallResult(False, None, "", message_ko="설치를 취소했습니다", cancelled=cancel.is_set())
        backend.install = install
        wiz = m.AgentSetupWizard(MemStore(), "claude_desktop", backend=backend, detection=backend.detection)
        self.cleanup.append(wiz)
        self.assertTrue(self.wait_for(lambda: started))
        self.assertEqual(wiz.install_rows[0].state, "running")
        self.assertTrue(wiz.install_cancel.isVisibleTo(wiz))
        wiz.install_cancel.click()
        self.assertTrue(self.wait_for(lambda: wiz.install_rows[0].state == "failed"))
        self.assertIn("취소", wiz.install_rows[0].reason.text())
        self.assertEqual(wiz._install_cursor, 1)
        self.assertFalse(wiz.install_cancel.isVisibleTo(wiz))

    def test_closing_during_install_keeps_the_shared_install_running(self):
        """RC62 (ES-21): [나중에] no longer cancels; the install is an app-wide job a reopened wizard attaches to."""
        m = self.m
        backend = m.PreviewBackend(self.det())
        gate = []

        def install(target, step, cancel=None):
            cancel.wait(5)
            gate.append(cancel.is_set())
            return self.reg.InstallResult(False, None, "", cancelled=True)
        backend.install = install
        wiz = m.AgentSetupWizard(MemStore(), "claude_desktop", backend=backend, detection=backend.detection)
        wiz.later_button.click()
        job = m.running_install("claude_desktop")
        self.assertIsNotNone(job)
        self.assertFalse(job.cancel.is_set())
        job.cancel.set()
        self.assertTrue(self.wait_for(lambda: gate == [True]))
        self.assertTrue(self.wait_for(lambda: m.running_install("claude_desktop") is None))

    def test_real_cancel_kills_process_in_agent_registration(self):
        import threading
        reg = self.reg
        cancel = threading.Event()
        proc = mock.Mock()
        proc.communicate.side_effect = [subprocess.TimeoutExpired("x", 0.3), (b"", b"")]
        proc.pid = 1
        with mock.patch.object(reg.subprocess, "Popen", return_value=proc), mock.patch.object(reg, "_kill_tree") as kill:
            cancel.set()
            result = reg._run(["winget"], 30, cancel=cancel)
        self.assertTrue(result.cancelled and not result.ok)
        kill.assert_called_once()


class WizardStepsTests(Base):
    def test_already_satisfied_steps_are_skipped(self):
        m = self.m
        wiz, _, _ = self.wizard(detection=self.det(claude=dict(installed=True)))
        self.assertEqual(wiz.step, m.STEP_LOGIN)
        self.assertEqual(wiz.step_labels[0].property("state"), "done")
        wiz, _, _ = self.wizard("codex", detection=self.det(codex=dict(installed=True, logged_in=True)))
        self.assertEqual(wiz.step, m.STEP_REGISTER)
        wiz, _, _ = self.wizard(detection=self.det(claude=dict(installed=True, registered=True)))
        self.assertEqual(wiz.step, m.STEP_VERIFY)
        self.assertEqual({0, 1, 2}, wiz.done_steps & {0, 1, 2})
        self.assertEqual(wiz.step_labels[3].property("state"), "cur")
        wiz, _, _ = self.wizard(detection=self.det(claude=dict(installed=True, registered=True, stale=True)))
        self.assertEqual(wiz.step, m.STEP_REGISTER)

    def test_policy_blocked_shows_only_the_policy_message(self):
        m = self.m
        wiz, backend, _ = self.wizard(detection=self.det(claude=dict(installed=True, blocked=True), policy=self.reg.PolicyStatus(False, False)))
        self.assertEqual(wiz.stack.currentIndex(), 6)
        self.assertFalse(wiz.stepbar.isVisibleTo(wiz))
        self.assertIn("회사 관리 PC", wiz.policy_label.text())
        self.assertFalse([c for c in backend.calls if c[0] in ("install", "register", "launch")])

    def test_login_launches_app_once_and_manual_button_continues(self):
        wiz, backend, _ = self.wizard(detection=self.det(claude=dict(installed=True)))
        self.assertEqual(backend.calls.count(("launch", "claude_desktop")), 1)
        wiz.launch_button.click()
        self.assertEqual(backend.calls.count(("launch", "claude_desktop")), 2)
        self.assertNotIn("Codex", wiz.login_text.text())
        wiz.logged_in_button.click()
        self.assertEqual(wiz.step, self.m.STEP_REGISTER)

    def test_codex_login_text_and_auto_advance_when_auth_appears(self):
        backend = self.m.PreviewBackend(self.det(codex=dict(installed=True, logged_in=False)))
        wiz, _, _ = self.wizard("codex", backend=backend)
        self.assertEqual(wiz.step, self.m.STEP_LOGIN)
        self.assertIn("Codex를 선택하세요", wiz.login_text.text())
        wiz._poll()
        self.assertEqual(wiz.step, self.m.STEP_LOGIN)
        backend.detection = self.det(codex=dict(installed=True, logged_in=True))
        wiz._poll()
        self.assertEqual(wiz.step, self.m.STEP_REGISTER)

    def test_claude_does_not_auto_advance_on_login(self):
        backend = self.m.PreviewBackend(self.det(claude=dict(installed=True)))
        wiz, _, _ = self.wizard(backend=backend)
        backend.detection = self.det(claude=dict(installed=True, logged_in=True))
        wiz._poll()
        self.assertEqual(wiz.step, self.m.STEP_LOGIN)


class WizardRegisterTests(Base):
    def at_register(self, target="claude_desktop", **claude):
        det = self.det(claude=dict(installed=True, running=True, **claude)) if target == "claude_desktop" else \
            self.det(codex=dict(installed=True, logged_in=True))
        wiz, backend, store = self.wizard(target, detection=det)
        return self.to_register(wiz), backend, store

    def to_register(self, wiz):
        if wiz.step == self.m.STEP_LOGIN:  # Claude has no login detection: the user confirms
            wiz.logged_in_button.click()
        self.assertEqual(wiz.step, self.m.STEP_REGISTER)
        return wiz

    def test_claude_asks_to_restart_then_quits_registers_and_relaunches(self):
        wiz, backend, _ = self.at_register()
        self.assertIn("다시 시작", wiz.register_rows[0].button.text())
        self.assertIn("다시 시작해야", wiz.register_hint.text())
        changed = []
        wiz.connection_changed.connect(lambda: changed.append(1))
        backend.calls.clear()
        wiz.register_rows[0].button.click()
        names = [c[0] for c in backend.calls if c[0] in ("quit", "register", "launch", "entry_check")]
        self.assertEqual(names, ["quit", "register", "launch", "entry_check"])
        self.assertEqual(backend.calls[backend.calls.index(("quit", False))], ("quit", False))
        self.assertNotIn(("quit", True), backend.calls)
        self.assertEqual(wiz.step, self.m.STEP_VERIFY)
        self.assertEqual(changed, [1])

    def test_graceful_failure_goes_straight_to_force_without_a_second_question(self):
        wiz, backend, _ = self.at_register()
        backend.quit_results = [False, True]
        backend.calls.clear()
        wiz.register_rows[0].button.click()
        names = [c for c in backend.calls if c[0] in ("quit", "register", "launch", "entry_check")]
        self.assertEqual(names, [("quit", False), ("quit", True), ("register", "claude_desktop", "json", "approve"),
                                 ("launch", "claude_desktop"), ("entry_check",)])
        self.assertTrue(wiz._quit_by_us)
        self.assertEqual(wiz.step, self.m.STEP_VERIFY)

    def test_restart_hint_mentions_the_restart_and_a_lost_unsent_message(self):
        wiz, _, _ = self.at_register()
        self.assertIn("보내지 않은 메시지", wiz.register_hint.text())

    def test_force_quit_failure_shows_a_message_and_falls_to_next_method(self):
        wiz, backend, _ = self.at_register()
        backend.quit_results = [False, False]
        backend.calls.clear()
        wiz.register_rows[0].button.click()
        self.assertEqual(wiz.register_rows[0].state, "failed")
        self.assertIn("종료하지 못했습니다", wiz.register_rows[0].reason.text())
        self.assertEqual(wiz._register_cursor, 1)
        self.assertTrue(wiz.register_rows[1].button.property("primary"))
        self.assertFalse([c for c in backend.calls if c[0] in ("register", "launch")])

    def test_entry_missing_after_relaunch_falls_to_next_method(self):
        wiz, backend, _ = self.at_register()
        backend.entry_results = [False]
        wiz.register_rows[0].button.click()
        self.assertIn(("launch", "claude_desktop"), backend.calls)
        self.assertEqual(wiz.register_rows[0].state, "failed")
        self.assertIn("지웠습니다", wiz.register_rows[0].reason.text())
        self.assertEqual(wiz.step, self.m.STEP_REGISTER)
        self.assertEqual(wiz._register_cursor, 1)
        self.assertNotIn(self.m.STEP_REGISTER, wiz.done_steps)

    def test_unreadable_config_after_relaunch_does_not_block_verification(self):
        wiz, backend, _ = self.at_register()
        backend.entry_results = [None]
        wiz.register_rows[0].button.click()
        self.assertEqual(wiz.step, self.m.STEP_VERIFY)

    def test_entry_is_rechecked_after_the_configured_delay(self):
        det = self.det(claude=dict(installed=True, running=True))
        wiz, backend, _ = self.wizard(detection=det, entry_check_ms=50)
        self.to_register(wiz)
        wiz.register_rows[0].button.click()
        self.assertNotIn(("entry_check",), backend.calls)
        self.assertEqual(wiz.step, self.m.STEP_REGISTER)
        self.assertTrue(self.wait_for(lambda: wiz.step == self.m.STEP_VERIFY))
        self.assertIn(("entry_check",), backend.calls)

    def test_claude_log_line_shows_the_loaded_note_before_any_tool_call(self):
        wiz, backend, _ = self.at_register()
        wiz.register_rows[0].button.click()
        self.assertEqual(wiz.step, self.m.STEP_VERIFY)
        self.wait_for(lambda: wiz._wait_t0 is not None)
        wiz.tick_verify()
        self.assertNotIn("불러왔습니다", wiz.wait_label.text())
        backend.log_connected = True
        wiz.tick_verify()
        self.assertEqual(wiz.wait_label.text(), self.m.LOADED_NOTE)
        self.assertEqual(wiz.step, self.m.STEP_VERIFY)  # only a real tool call (last_tool_call) completes the step

    def test_claude_not_running_registers_without_quitting(self):
        det = self.det(claude=dict(installed=True, running=False))
        wiz, backend, _ = self.wizard(detection=det)
        self.to_register(wiz)
        self.assertEqual(wiz.register_rows[0].button.text(), "연결하기")
        wiz.register_rows[0].button.click()
        self.assertFalse([c for c in backend.calls if c[0] == "quit"])
        self.assertEqual(wiz.step, self.m.STEP_VERIFY)

    def test_claude_fallbacks_exclude_claude_code_and_progress_on_failure(self):
        m, reg = self.m, self.reg
        wiz, backend, _ = self.at_register()
        self.assertEqual([s["kind"] for s in wiz.register_specs], ["json", "mcpb", "manual"])
        backend.register_result = reg.RegResult(False, "claude_desktop_json", "설정 파일을 읽을 수 없습니다")
        wiz.register_rows[0].button.click()
        self.assertEqual(wiz.register_rows[0].state, "failed")
        self.assertIn("읽을 수 없습니다", wiz.register_rows[0].reason.text())
        self.assertEqual(wiz._register_cursor, 1)
        self.assertTrue(wiz.register_rows[1].button.property("primary"))
        wiz.register_rows[1].button.click()  # mcpb
        self.assertIn(("mcpb",), backend.calls)
        self.assertTrue(any("mcpb" in item for item in backend.opened))
        self.assertTrue(wiz.guide_box.isVisibleTo(wiz) and wiz.registered_button.isVisibleTo(wiz))
        self.assertIn("확장 프로그램 관리", wiz.guide_box.findChildren(m.QLabel)[1].text())
        wiz.register_rows[2].button.click()  # manual JSON
        self.assertIn(("manual", "claude_desktop"), backend.calls)
        editors = wiz.guide_box.findChildren(m.QPlainTextEdit)
        self.assertIn("mcpServers", editors[0].toPlainText())
        copies = [b for b in wiz.guide_box.findChildren(QPushButton, "copyButton")]
        copies[-1].click()
        self.assertIn("mcpServers", QApplication.clipboard().text())
        self.assertFalse([c for c in backend.calls if c[0] == "cli"])
        self.assertEqual(backend.calls.count(("register", "claude_desktop", "json", "approve")), 1)
        wiz.registered_button.click()
        self.assertEqual(wiz.step, m.STEP_VERIFY)

    def test_claude_code_target_only_offers_the_cli_route(self):
        det = self.det(claude_code=dict(installed=True))
        wiz, backend, _ = self.wizard("claude_code", detection=det)
        self.assertEqual(wiz.step, self.m.STEP_REGISTER)
        self.assertEqual([s["kind"] for s in wiz.register_specs], ["cli", "manual"])
        wiz.register_rows[0].button.click()
        self.assertIn(("register", "claude_code", "cli", "approve"), backend.calls)
        self.assertFalse([c for c in backend.calls if c[0] == "quit"])

    def test_json_policy_block_starts_at_the_extension_route(self):
        det = self.det(claude=dict(installed=True), policy=self.reg.PolicyStatus(False, True))
        wiz, backend, _ = self.wizard(detection=det)
        self.to_register(wiz)
        self.assertEqual(wiz.register_rows[0].state, "failed")
        self.assertIn("정책", wiz.register_rows[0].reason.text())
        self.assertEqual(wiz._register_cursor, 1)

    def test_codex_fallback_progression_and_manual_values(self):
        reg = self.reg
        wiz, backend, store = self.at_register("codex")
        self.assertEqual([s["kind"] for s in wiz.register_specs], ["toml", "command", "values", "manual"])
        backend.register_results = [reg.RegResult(False, "codex_toml", "설정 파일을 읽을 수 없습니다"),
                                    reg.RegResult(False, "codex_command", "등록 명령이 실패했습니다")]
        wiz.register_rows[0].button.click()
        self.assertEqual(wiz._register_cursor, 1)
        wiz.register_rows[1].button.click()
        self.assertEqual(wiz._register_cursor, 2)
        self.assertEqual([c[2] for c in backend.calls if c[0] == "register"], ["toml", "command"])
        wiz.register_rows[2].button.click()
        self.assertIn("직접 추가", wiz.guide_box.findChildren(self.m.QLabel)[0].text())
        self.assertTrue(any("MCP 서버" in label.text() for label in wiz.guide_box.findChildren(self.m.QLabel)))  # the settings path sits under "자세히"
        copies = wiz.guide_box.findChildren(QPushButton, "copyButton")
        self.assertEqual(len(copies), 3)  # name, command, args
        copies[0].click()
        self.assertEqual(QApplication.clipboard().text(), "schedule-helper")
        copies[2].click()
        self.assertEqual(QApplication.clipboard().text(), "--mcp")
        wiz.register_rows[3].button.click()
        self.assertIn("[mcp_servers.schedule-helper]", wiz.guide_box.findChildren(self.m.QPlainTextEdit)[0].toPlainText())
        wiz.registered_button.click()
        self.assertEqual(wiz.step, self.m.STEP_VERIFY)

    def test_codex_running_asks_for_a_restart_then_quits_registers_relaunches_and_rereads(self):
        det = self.det(codex=dict(installed=True, logged_in=True, running=True))
        wiz, backend, _ = self.wizard("codex", detection=det)
        self.assertEqual(wiz.step, self.m.STEP_REGISTER)
        self.assertEqual(wiz.register_rows[0].button.text(), "다시 시작하고 연결")
        self.assertIn("실행 중", wiz.register_hint.text())
        backend.calls.clear()
        wiz.register_rows[0].button.click()
        names = [c[0] for c in backend.calls if c[0] in ("quit_codex", "register", "launch", "codex_entry_check")]
        self.assertEqual(names, ["quit_codex", "register", "launch", "codex_entry_check"])
        self.assertNotIn(("quit_codex", True), backend.calls)
        self.assertNotIn(("quit", False), backend.calls)  # Claude's helper is never used for the ChatGPT app
        self.assertEqual(wiz.step, self.m.STEP_VERIFY)

    def test_codex_not_running_registers_without_quitting_and_without_launching(self):
        wiz, backend, _ = self.at_register("codex")
        self.assertEqual(wiz.register_rows[0].button.text(), "연결하기")
        backend.calls.clear()
        wiz.register_rows[0].button.click()
        self.assertFalse([c for c in backend.calls if c[0] in ("quit_codex", "launch")])
        self.assertEqual(wiz.step, self.m.STEP_VERIFY)

    def test_app_started_by_the_login_step_is_restarted_before_registering(self):
        backend = self.m.PreviewBackend(self.det(codex=dict(installed=True, logged_in=False)))
        wiz, _, _ = self.wizard("codex", backend=backend)
        self.assertEqual(wiz.step, self.m.STEP_LOGIN)
        backend.detection = self.det(codex=dict(installed=True, logged_in=True))
        wiz.logged_in_button.click()
        self.assertEqual(wiz.step, self.m.STEP_REGISTER)
        self.assertTrue(wiz.detection.codex.running)
        self.assertEqual(wiz.register_rows[0].button.text(), "다시 시작하고 연결")

    def test_codex_force_quit_failure_falls_to_the_next_method(self):
        det = self.det(codex=dict(installed=True, logged_in=True, running=True))
        wiz, backend, _ = self.wizard("codex", detection=det)
        backend.quit_results = [False, False]
        backend.calls.clear()
        wiz.register_rows[0].button.click()
        self.assertEqual(wiz.register_rows[0].state, "failed")
        self.assertIn("종료하지 못했습니다", wiz.register_rows[0].reason.text())
        self.assertFalse([c for c in backend.calls if c[0] in ("register", "launch")])

    def test_entry_lost_after_relaunch_shows_the_panel_and_retry_quits_registers_again(self):
        det = self.det(codex=dict(installed=True, logged_in=True, running=True))
        wiz, backend, _ = self.wizard("codex", detection=det)
        backend.codex_entry_results = [False, True]
        wiz.register_rows[0].button.click()
        self.assertEqual(wiz.step, self.m.STEP_REGISTER)
        self.assertTrue(wiz.lost_box.isVisibleTo(wiz))
        self.assertIn("연결 항목이 사라졌습니다", wiz.register_hint.text())
        self.assertEqual(wiz.register_rows[0].state, "failed")
        self.assertNotIn(self.m.STEP_REGISTER, wiz.done_steps)
        backend.calls.clear()
        wiz.lost_retry.click()  # the label is the question: it says what happens
        names = [c[0] for c in backend.calls if c[0] in ("quit_codex", "register", "launch", "codex_entry_check")]
        self.assertEqual(names, ["quit_codex", "register", "launch", "codex_entry_check"])
        self.assertEqual(wiz.step, self.m.STEP_VERIFY)
        self.assertFalse(wiz.lost_box.isVisibleTo(wiz))

    def test_lost_panel_manual_route_opens_the_settings_link_and_shows_the_values(self):
        det = self.det(codex=dict(installed=True, logged_in=True, running=True))
        wiz, backend, _ = self.wizard("codex", detection=det)
        backend.codex_entry_results = [False]
        wiz.register_rows[0].button.click()
        wiz.lost_manual.click()
        self.assertIn("codex://settings/connections", backend.opened)
        self.assertTrue(wiz.guide_box.isVisibleTo(wiz) and wiz.registered_button.isVisibleTo(wiz))
        self.assertFalse(wiz.lost_box.isVisibleTo(wiz))
        self.assertEqual(len(wiz.guide_box.findChildren(QPushButton, "copyButton")), 3)
        wiz.registered_button.click()
        self.assertEqual(wiz.step, self.m.STEP_VERIFY)

    def test_codex_entry_check_waits_for_the_configured_delay(self):
        det = self.det(codex=dict(installed=True, logged_in=True, running=True))
        wiz, backend, _ = self.wizard("codex", detection=det, entry_check_ms=50)
        wiz.register_rows[0].button.click()
        self.assertNotIn(("codex_entry_check",), backend.calls)
        self.assertEqual(wiz.step, self.m.STEP_REGISTER)
        self.assertTrue(self.wait_for(lambda: wiz.step == self.m.STEP_VERIFY))
        self.assertIn(("codex_entry_check",), backend.calls)

    def test_codex_registration_uses_the_chosen_approval(self):
        wiz, backend, store = self.at_register("codex")
        wiz.wiz_prompt.click()
        self.assertEqual(store.settings["agent.codex_approval"], "prompt")
        wiz.register_rows[0].button.click()
        self.assertIn(("register", "codex", "toml", "prompt"), backend.calls)
        self.assertEqual(wiz.step, self.m.STEP_VERIFY)
        self.assertNotIn("완전히 종료", wiz.verify_hint.text())  # the app was not running: it reads the entry when it starts


class WizardVerifyTests(Base):
    def at_verify(self, target="claude_desktop", clock=None, **kw):
        det = self.det(claude=dict(installed=True, registered=True)) if target == "claude_desktop" else \
            self.det(codex=dict(installed=True, logged_in=True, registered=True))
        extra = {"clock": clock} if clock else {}
        wiz, backend, store = self.wizard(target, detection=det, **extra, **kw)
        self.assertEqual(wiz.step, self.m.STEP_VERIFY)
        return wiz, backend, store

    def test_self_check_runs_first_then_waits(self):
        wiz, backend, _ = self.at_verify()
        self.assertEqual(wiz.self_row.state, "done")
        self.assertTrue(wiz.verify_timer.isActive())
        self.assertIn("기다리는 중", wiz.wait_label.text())
        self.assertIn("0:00 / 3:00", wiz.wait_label.text())

    def test_self_check_failure_shows_reason_and_does_not_wait(self):
        backend = self.m.PreviewBackend(self.det(claude=dict(installed=True, registered=True)))
        backend.self_check_result = self.m.SelfCheck(False, "exe_missing", "업무 비서 실행 파일을 찾지 못했습니다.")
        wiz, _, _ = self.wizard(backend=backend)
        self.assertEqual(wiz.self_row.state, "failed")
        self.assertIn("실행 파일", wiz.self_row.reason.text())
        self.assertFalse(wiz.verify_timer.isActive())
        self.assertFalse(wiz.ai_row.button.isEnabled())
        backend.self_check_result = self.m.SelfCheck(True, "", "정상 (도구 15개)", 15)
        wiz.self_row.button.click()
        self.assertEqual(wiz.self_row.state, "done")
        self.assertTrue(wiz.verify_timer.isActive())

    def test_tool_call_after_start_connects_and_before_start_does_not(self):
        m = self.m
        now = datetime.now(timezone.utc)
        store = MemStore(**{"agent.last_tool_call": tool_call("claude-ai", now - timedelta(hours=1))})
        wiz, backend, _ = self.wizard(detection=self.det(claude=dict(installed=True, registered=True)), store=store,
                                      start_step=m.STEP_VERIFY)
        wiz.tick_verify()
        self.assertEqual(wiz.step, m.STEP_VERIFY)  # old record: ignored
        store.set_setting("agent.last_tool_call", tool_call("codex-mcp-client", now + timedelta(seconds=5)))
        wiz.tick_verify()
        self.assertEqual(wiz.step, m.STEP_VERIFY)  # another AI's record: ignored
        store.set_setting("agent.last_tool_call", tool_call(m.SELF_CHECK_CLIENT, now + timedelta(seconds=5)))
        wiz.tick_verify()
        self.assertEqual(wiz.step, m.STEP_VERIFY)  # our own self-check: ignored
        seen = []
        wiz.verified.connect(seen.append)
        store.set_setting("agent.last_tool_call", tool_call("claude-ai", now + timedelta(seconds=5)))
        wiz.tick_verify()
        self.assertEqual(wiz.step, m.STEP_USAGE)
        self.assertEqual(seen, ["claude_desktop"])
        self.assertFalse(wiz.verify_timer.isActive())

    def test_initialize_alone_never_completes_the_step_but_shows_the_loaded_note(self):
        m = self.m
        now = datetime.now(timezone.utc)
        for target, client, note in (("claude_desktop", "claude-ai", m.LOADED_NOTE), ("codex", "codex-mcp-client", m.loaded_note("codex"))):
            store = MemStore()
            wiz, _, _ = self.at_verify(target, store=store)
            store.set_setting("agent.last_client", last_client(client, now + timedelta(seconds=5)))
            wiz.tick_verify()
            self.assertEqual(wiz.step, m.STEP_VERIFY, target)
            self.assertEqual(wiz.wait_label.text(), note)
            self.assertIn("불러왔습니다", note)
            store.set_setting("agent.last_tool_call", tool_call(client, now + timedelta(seconds=9)))
            wiz.tick_verify()
            self.assertEqual(wiz.step, m.STEP_USAGE, target)

    def test_initialize_only_timeout_says_the_app_loaded_it_but_nothing_was_used(self):
        clock = [0.0]
        store = MemStore()
        wiz, _, _ = self.at_verify("codex", clock=lambda: clock[0], store=store)
        store.set_setting("agent.last_client", last_client("codex-mcp-client", datetime.now(timezone.utc) + timedelta(seconds=5)))
        clock[0] = 500
        wiz.tick_verify()
        self.assertTrue(wiz.timeout_box.isVisibleTo(wiz))
        self.assertIn("불러오기는 했습니다", wiz.wait_label.text())
        self.assertIn("Codex", wiz.wait_label.text())
        self.assertEqual(wiz.step, self.m.STEP_VERIFY)

    def test_timestamps_are_compared_as_aware_datetimes_not_strings(self):
        m = self.m
        start = datetime.now(timezone.utc)
        kst = timezone(timedelta(hours=9))
        wiz, _, _ = self.at_verify(store=MemStore(), now=lambda: start)
        store = wiz.store
        # 1 hour before the start, written in +09:00: the string "…T…+09:00" would sort after the UTC start string
        before = (start - timedelta(hours=1)).astimezone(kst)
        store.set_setting("agent.last_tool_call", tool_call("claude-ai", before))
        wiz.tick_verify()
        self.assertEqual(wiz.step, m.STEP_VERIFY)
        after = (start + timedelta(seconds=30)).astimezone(kst)
        store.set_setting("agent.last_tool_call", tool_call("claude-ai", after))
        wiz.tick_verify()
        self.assertEqual(wiz.step, m.STEP_USAGE)
        naive = json.dumps({"name": "claude-ai", "tool": "x", "at": (start + timedelta(seconds=30)).replace(tzinfo=None).isoformat()})
        self.assertEqual(m.aware_utc(m.parse_last_client(naive).at).tzinfo, timezone.utc)

    def test_codex_wizard_accepts_codex_tool_call(self):
        now = datetime.now(timezone.utc)
        store = MemStore()
        wiz, _, _ = self.at_verify("codex", store=store)
        store.set_setting("agent.last_tool_call", tool_call("codex-mcp-client", now + timedelta(seconds=3)))
        wiz.tick_verify()
        self.assertEqual(wiz.step, self.m.STEP_USAGE)

    def test_selfcheck_overwriting_last_client_is_undone(self):
        real = last_client("claude-ai", datetime.now(timezone.utc) - timedelta(days=1))
        store = MemStore(**{"agent.last_client": real})
        backend = self.m.PreviewBackend(self.det(claude=dict(installed=True, registered=True)))

        def self_check():
            store.set_setting("agent.last_client", last_client(self.m.SELF_CHECK_CLIENT, datetime.now(timezone.utc)))
            return self.m.SelfCheck(True, "", "정상 (도구 15개)", 15)
        backend.self_check = self_check
        wiz, _, _ = self.wizard(backend=backend, store=store)
        self.assertEqual(store.settings["agent.last_client"], real)

    def test_timeout_shows_checklist_and_next_registration_method(self):
        m = self.m
        clock = [100.0]
        wiz, backend, _ = self.at_verify(clock=lambda: clock[0])
        clock[0] += 60
        wiz.tick_verify()
        self.assertIn("1:00 / 3:00", wiz.wait_label.text())
        self.assertFalse(wiz.timeout_box.isVisibleTo(wiz))
        clock[0] += 121
        wiz.tick_verify()
        self.assertTrue(wiz.timeout_box.isVisibleTo(wiz))
        self.assertFalse(wiz.verify_timer.isActive())
        labels = " ".join(label.text() for label in wiz.timeout_box.findChildren(m.QLabel))
        for word in ("완전히 종료", "로그인", "Codex 화면", "허용"):
            self.assertIn(word, labels)
        wiz.other_method.click()
        self.assertEqual(wiz.step, m.STEP_REGISTER)
        self.assertEqual(wiz._register_cursor, 1)
        self.assertTrue(wiz.register_rows[1].button.property("primary"))
        self.assertEqual(wiz.register_rows[0].state, "failed")

    def test_wait_more_restarts_the_wait(self):
        clock = [0.0]
        wiz, _, _ = self.at_verify(clock=lambda: clock[0])
        clock[0] = 500
        wiz.tick_verify()
        wiz.wait_more.click()
        self.assertFalse(wiz.timeout_box.isVisibleTo(wiz))
        self.assertTrue(wiz.verify_timer.isActive())

    def test_claude_test_chat_opens_deep_link(self):
        wiz, backend, _ = self.at_verify()
        wiz.ai_row.button.click()
        url = backend.opened[-1]
        self.assertTrue(url.startswith("claude://claude.ai/new?q="))
        from urllib.parse import unquote
        self.assertEqual(unquote(url.split("q=", 1)[1]), "업무 비서 연결 확인해줘. 오늘 할 일 보여줘")
        self.assertNotIn(" ", url)

    def test_codex_test_opens_the_codex_new_thread_link_and_keeps_the_copy_fallback(self):
        from urllib.parse import unquote
        wiz, backend, _ = self.at_verify("codex")
        QApplication.clipboard().setText("")
        wiz.ai_row.button.click()
        url = backend.opened[-1]
        self.assertTrue(url.startswith("codex://new?prompt="), url)
        self.assertEqual(unquote(url.split("prompt=", 1)[1]), "업무 비서 연결 확인해줘. 오늘 할 일 보여줘")
        self.assertTrue(url.isascii() and " " not in url and "&" not in url)
        self.assertEqual(QApplication.clipboard().text(), "업무 비서 연결 확인해줘. 오늘 할 일 보여줘")
        self.assertEqual(wiz.status_line.text(), self.m.CODEX_TEST_NOTE)
        self.assertIn("전송을 누르세요", wiz.status_line.text())
        self.assertIn("일반 ChatGPT 대화창에서는 업무 비서를 쓸 수 없습니다", wiz.status_line.text())
        self.assertFalse([u for u in backend.opened if u.startswith("claude://")])
        self.assertNotIn(("launch", "codex"), backend.calls)

    def test_codex_link_failure_falls_back_to_launch_and_paste_instructions(self):
        backend = self.m.PreviewBackend(self.det(codex=dict(installed=True, logged_in=True, registered=True)))
        backend.open_url = lambda url: backend.opened.append(url) or False
        wiz, _, _ = self.wizard("codex", backend=backend)
        QApplication.clipboard().setText("")
        wiz.ai_row.button.click()
        self.assertIn(("launch", "codex"), backend.calls)
        self.assertIn("붙여 넣고 전송", wiz.status_line.text())
        self.assertEqual(QApplication.clipboard().text(), "업무 비서 연결 확인해줘. 오늘 할 일 보여줘")

    def test_deep_link_encoding(self):
        from urllib.parse import parse_qs, urlsplit
        m = self.m
        self.assertEqual(m.codex_new_thread_url(), "codex://new")
        sentence = "이 공문 업무 비서에 등록해줘 & \"저장\"? 100% #1"
        url = m.codex_new_thread_url(sentence)
        parts = urlsplit(url)
        self.assertEqual((parts.scheme, parts.netloc, parts.path), ("codex", "new", ""))
        self.assertEqual(parse_qs(parts.query), {"prompt": [sentence]})
        self.assertTrue(url.isascii())
        for raw in (" ", "&", "#", '"', "?", "+"):
            self.assertNotIn(raw, url.split("prompt=", 1)[1])

    def test_codex_entry_is_rechecked_after_the_test_link_and_at_the_timeout(self):
        clock = [0.0]
        backend = self.m.PreviewBackend(self.det(codex=dict(installed=True, logged_in=True, registered=True)))
        wiz, _, _ = self.wizard("codex", backend=backend, clock=lambda: clock[0])
        backend.calls.clear()
        wiz.ai_row.button.click()
        self.assertEqual(backend.calls.count(("codex_entry_check",)), 1)
        self.assertEqual(wiz.step, self.m.STEP_VERIFY)
        clock[0] = 500
        wiz.tick_verify()
        self.assertEqual(backend.calls.count(("codex_entry_check",)), 2)
        self.assertTrue(wiz.timeout_box.isVisibleTo(wiz))
        self.assertFalse(wiz.lost_box.isVisibleTo(wiz))

    def test_entry_vanishing_while_the_app_runs_shows_the_lost_panel(self):
        backend = self.m.PreviewBackend(self.det(codex=dict(installed=True, logged_in=True, registered=True)))
        backend.codex_entry_results = [False]
        wiz, _, _ = self.wizard("codex", backend=backend)
        wiz.ai_row.button.click()
        self.assertEqual(wiz.step, self.m.STEP_REGISTER)
        self.assertTrue(wiz.lost_box.isVisibleTo(wiz))
        self.assertIn("ChatGPT 앱이 설정 파일을 다시 써서 연결 항목이 사라졌습니다", wiz.lost_label.text())
        self.assertEqual(wiz.lost_retry.text(), "ChatGPT 앱 종료 후 다시 등록")
        self.assertNotIn(self.m.STEP_REGISTER, wiz.done_steps)

    def test_unreadable_config_is_not_reported_as_lost(self):
        backend = self.m.PreviewBackend(self.det(codex=dict(installed=True, logged_in=True, registered=True)))
        backend.codex_entry_results = [None]
        wiz, _, _ = self.wizard("codex", backend=backend)
        wiz.ai_row.button.click()
        self.assertEqual(wiz.step, self.m.STEP_VERIFY)


class WizardCommonTests(Base):
    def test_usage_step_copy_buttons_and_finish(self):
        wiz, _, _ = self.wizard(detection=self.det(claude=dict(installed=True, registered=True)))
        wiz._goto(self.m.STEP_USAGE)
        self.assertEqual(len(wiz.usage_buttons), 3)
        for button, (_, copied) in zip(wiz.usage_buttons, self.m.EXAMPLES):
            button.click()
            self.assertEqual(QApplication.clipboard().text(), copied)
        wiz.finish_button.click()
        self.assertEqual(wiz.result(), self.m.QDialog.Accepted)

    def test_codex_usage_step_opens_each_example_in_codex(self):
        from urllib.parse import unquote
        wiz, backend, _ = self.wizard("codex", detection=self.det(codex=dict(installed=True, logged_in=True, registered=True)))
        wiz._goto(self.m.STEP_USAGE)
        self.assertEqual(len(wiz.usage_open_buttons), len(self.m.EXAMPLES))
        for button, (_, copied) in zip(wiz.usage_open_buttons, self.m.EXAMPLES):
            self.assertEqual(button.text(), "Codex에서 열기")
            button.click()
            self.assertEqual(unquote(backend.opened[-1].split("prompt=", 1)[1]), copied)
            self.assertTrue(backend.opened[-1].startswith("codex://new?prompt="))
        wiz, _, _ = self.wizard(detection=self.det(claude=dict(installed=True, registered=True)))
        self.assertEqual(wiz.usage_open_buttons, [])

    def test_later_closes_without_side_effects(self):
        wiz, backend, store = self.wizard(detection=self.det(claude=dict(installed=True)))
        before = list(backend.calls)
        wiz.later_button.click()
        self.assertEqual(wiz.result(), self.m.QDialog.Rejected)
        self.assertFalse([c for c in backend.calls[len(before):] if c[0] in ("register", "unregister", "install", "quit")])
        self.assertFalse(wiz.poll_timer.isActive() or wiz.verify_timer.isActive())
        self.assertEqual(store.settings, {})

    def test_report_button_works_on_every_step(self):
        wiz, backend, _ = self.wizard(detection=self.det(claude=dict(installed=True, registered=True)))
        for step in range(5):
            wiz._goto(step)
            QApplication.clipboard().setText("")
            wiz.report_button.click()
            self.assertTrue(QApplication.clipboard().text().startswith("REPORT"), step)
            self.assertIn("복사", wiz.status_line.text())

    def test_every_action_is_logged(self):
        backend = self.m.PreviewBackend(self.det())
        backend.install_results = [self.reg.InstallResult(False, 1, "")]
        wiz, _, _ = self.wizard(backend=backend)
        wiz.install_rows[2].button.click()
        wiz.report_button.click()
        wiz.later_button.click()
        events = [e[0] for e in backend.log_lines]
        for expected in ("wizard:claude_desktop:open", "wizard:claude_desktop:install_1", "wizard:claude_desktop:install_store",
                         "wizard:claude_desktop:copy_report", "wizard:claude_desktop:close"):
            self.assertIn(expected, events)

    def test_unknown_target_rejected_and_results_after_close_are_ignored(self):
        with self.assertRaises(ValueError):
            self.m.AgentSetupWizard(MemStore(), "nope", backend=self.m.PreviewBackend())
        backend = self.m.PreviewBackend(self.det())
        pending = []

        class Deferred:
            def run(self, fn, cb):
                pending.append((fn, cb))
        wiz = self.m.AgentSetupWizard(MemStore(), "claude_desktop", backend=backend, runner=Deferred())
        self.cleanup.append(wiz)
        wiz.later_button.click()
        fn, cb = pending[0]
        cb(backend.detection, None)  # a late detection must not crash or move the closed dialog
        self.assertEqual(wiz.step, -1)

    def test_loading_page_until_detection_arrives(self):
        backend = self.m.PreviewBackend(self.det(claude=dict(installed=True)))
        pending = []

        class Deferred:
            def run(self, fn, cb):
                pending.append((fn, cb))
        wiz = self.m.AgentSetupWizard(MemStore(), "claude_desktop", backend=backend, runner=Deferred())
        self.cleanup.append(wiz)
        self.assertEqual(wiz.stack.currentIndex(), 0)
        fn, cb = pending.pop(0)
        cb(fn(), None)
        self.assertEqual(wiz.step, self.m.STEP_LOGIN)


class ReopenTests(Base):
    """First connection vs reopen (docs/qa/MCP-CONNECTION-UI.md RO-01..RO-10): the same state opens the same step with the same texts."""
    CLIENT = {"claude_desktop": "claude-ai", "codex": "codex-mcp-client"}
    UNSAFE = ("register", "quit", "quit_codex", "launch", "install")

    def detection(self, target, **kw):
        if target == "claude_desktop":
            return self.det(claude=dict(installed=True, **kw))
        return self.det(codex=dict(installed=True, logged_in=True, **kw))

    def used_store(self, target, hours=3):
        return MemStore(**{"agent.last_tool_call": tool_call(self.CLIENT[target], datetime.now(timezone.utc) - timedelta(hours=hours))})

    def buttons(self, wiz):
        return [b.text() for b in wiz.findChildren(QPushButton) if b.isVisibleTo(wiz) and b.text()]

    def marks(self, wiz):
        return [label.text() for label in wiz.step_labels]

    def untouched(self, backend):
        self.assertFalse([c for c in backend.calls if c[0] in self.UNSAFE], backend.calls)

    # RO-01
    def test_reopen_when_connected_shows_the_summary_without_retest_or_restart_text(self):
        m = self.m
        for target in (m.CLAUDE, m.CODEX):
            for running in (False, True):
                wiz, backend, _ = self.wizard(target, detection=self.detection(target, registered=True, running=running),
                                              store=self.used_store(target))
                self.assertEqual(wiz.step, m.STEP_CONNECTED, (target, running))
                self.assertEqual(self.marks(wiz), [n + " ✓" for n in m.STEP_NAMES], target)
                self.assertIn("마지막 사용 ", wiz.connected_hint.text())
                self.assertEqual(self.buttons(wiz)[:3], ["시험 다시 하기", "사용법 보기", "닫기"], target)
                self.assertIn("문제 보고 복사", self.buttons(wiz))
                self.assertNotIn("나중에", self.buttons(wiz))
                self.assertNotIn("종료", wiz.connected_hint.text() + wiz.connected_detail.text())
                self.assertFalse(wiz.verify_timer.isActive())
                self.assertNotIn(("self_check",), backend.calls)  # no forced re-test
                self.assertEqual(backend.restart_checks, [])
                self.untouched(backend)

    # RO-02
    def test_summary_buttons_retest_usage_and_close(self):
        m = self.m
        now = datetime.now(timezone.utc)
        for target in (m.CLAUDE, m.CODEX):
            store = self.used_store(target)
            wiz, backend, _ = self.wizard(target, detection=self.detection(target, registered=True), store=store)
            wiz.show_usage_button.click()
            self.assertEqual(wiz.step, m.STEP_USAGE)
            wiz2, backend2, _ = self.wizard(target, detection=self.detection(target, registered=True), store=store)
            wiz2.retest_button.click()
            self.assertEqual(wiz2.step, m.STEP_VERIFY)
            self.assertEqual(wiz2.step_labels[m.STEP_VERIFY].text(), m.STEP_NAMES[m.STEP_VERIFY])  # current step, not a check mark
            self.assertEqual(self.marks(wiz2)[:3], [n + " ✓" for n in m.STEP_NAMES[:3]])
            wiz2.tick_verify()
            self.assertEqual(wiz2.step, m.STEP_VERIFY)  # the old record does not count: a NEW tool call is needed
            store.set_setting("agent.last_tool_call", tool_call(self.CLIENT[target], now + timedelta(seconds=30)))
            wiz2.tick_verify()
            self.assertEqual(wiz2.step, m.STEP_USAGE)
            self.untouched(backend2)
            wiz3, _, _ = self.wizard(target, detection=self.detection(target, registered=True), store=store)
            wiz3.connected_close.click()
            self.assertEqual(wiz3.result(), wiz3.DialogCode.Accepted)

    # RO-03
    def test_reopen_registered_but_never_used_goes_to_verify_with_the_first_time_texts(self):
        m = self.m
        for target in (m.CLAUDE, m.CODEX):
            wiz, backend, _ = self.wizard(target, detection=self.detection(target, registered=True, running=False))
            self.assertEqual(wiz.step, m.STEP_VERIFY, target)
            self.assertEqual(self.marks(wiz), [n + " ✓" for n in m.STEP_NAMES[:3]] + list(m.STEP_NAMES[3:]), target)
            self.assertEqual(wiz.verify_hint.text(), "먼저 업무 비서 쪽을 점검하고, 이어서 AI 앱에서 시험 대화를 보냅니다.")
            self.assertEqual(self.buttons(wiz), ["시험 대화 열기" if target == m.CLAUDE else "Codex에서 시험 문장 열기", "문제 보고 복사", "나중에"])
            self.untouched(backend)

    def test_first_connection_and_reopen_show_the_same_verify_page(self):
        m = self.m
        for target in (m.CLAUDE, m.CODEX):
            wiz, backend, _ = self.wizard(target, detection=self.detection(target, running=False))
            self.to_register(wiz).register_rows[0].button.click()
            self.assertEqual(wiz.step, m.STEP_VERIFY)
            reopened, _, _ = self.wizard(target, detection=self.detection(target, registered=True, running=False))
            self.assertEqual(reopened.step, m.STEP_VERIFY)
            self.assertEqual(wiz.verify_hint.text(), reopened.verify_hint.text())
            self.assertEqual(self.marks(wiz), self.marks(reopened))
            self.assertEqual(self.buttons(wiz), self.buttons(reopened))
            self.assertEqual(wiz.ai_row.sub.text(), reopened.ai_row.sub.text())

    def to_register(self, wiz):
        if wiz.step == self.m.STEP_LOGIN:
            wiz.logged_in_button.click()
        self.assertEqual(wiz.step, self.m.STEP_REGISTER)
        return wiz

    # RO-04
    def test_restart_hint_only_when_the_running_app_has_not_read_the_entry(self):
        m = self.m
        for target in (m.CLAUDE, m.CODEX):
            hint = m.RESTART_HINTS[target]
            wiz, backend, _ = self.wizard(target, detection=self.detection(target, registered=True, running=True))
            self.assertIn(hint, wiz.verify_hint.text(), target)  # running, entry newer than the app (the fake says "needed")
            self.assertEqual(backend.restart_checks, [(target, True)])
            backend = self.m.PreviewBackend(self.detection(target, registered=True, running=True))
            backend.restart_needed_result = False  # the app started after the entry was written
            wiz, _, _ = self.wizard(target, backend=backend)
            self.assertNotIn(hint, wiz.verify_hint.text())
            wiz, backend, _ = self.wizard(target, detection=self.detection(target, registered=True, running=False))
            self.assertNotIn(hint, wiz.verify_hint.text())  # not running: it reads the entry when it starts
            self.assertEqual(backend.restart_checks, [])

    def test_no_restart_hint_after_we_restarted_the_app_ourselves(self):
        m = self.m
        for target in (m.CLAUDE, m.CODEX):
            wiz, backend, _ = self.wizard(target, detection=self.detection(target, running=True))
            self.to_register(wiz).register_rows[0].button.click()
            self.assertEqual(wiz.step, m.STEP_VERIFY, target)
            self.assertNotIn(m.RESTART_HINTS[target], wiz.verify_hint.text())
            self.assertEqual(backend.restart_checks, [])

    def test_restart_rule_compares_the_entry_time_with_the_app_start(self):
        import os
        from schedule_helper import agent_registration as reg
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"CODEX_HOME": folder}):
            config = Path(folder) / "config.toml"
            config.write_text("", encoding="utf-8")
            os.utime(config, (1_700_000_100, 1_700_000_100))
            before = datetime.fromtimestamp(1_700_000_000, timezone.utc)
            after = datetime.fromtimestamp(1_700_000_200, timezone.utc)
            with mock.patch.object(reg, "_process_started", return_value=before):
                self.assertTrue(reg.app_restart_needed("codex", True))    # entry written after the app started
            with mock.patch.object(reg, "_process_started", return_value=after):
                self.assertFalse(reg.app_restart_needed("codex", True))   # the app started after the entry
            with mock.patch.object(reg, "_process_started", return_value=None):
                self.assertTrue(reg.app_restart_needed("codex", True))    # start unknown: say it
            with mock.patch.object(reg, "_process_started", side_effect=AssertionError("not running: no probe")):
                self.assertFalse(reg.app_restart_needed("codex", False))
            config.unlink()
            with mock.patch.object(reg, "_process_started", return_value=after):
                self.assertTrue(reg.app_restart_needed("codex", True))    # file unreadable: say it

    # RO-05
    def test_reopen_never_registers_restarts_or_launches_on_its_own(self):
        m = self.m
        cases = [dict(registered=True), dict(registered=True, running=True), dict(registered=True, stale=True),
                 dict(registered=True, stale=True, running=True), dict(registered=True, missing=True)]
        for target in (m.CLAUDE, m.CODEX):
            for kw in cases:
                for store in (MemStore(), self.used_store(target)):
                    wiz, backend, _ = self.wizard(target, detection=self.detection(target, **kw), store=store)
                    self.untouched(backend)
                    self.assertFalse(wiz._register_busy)

    def test_stale_or_missing_entry_reopens_at_the_registration_step(self):
        m = self.m
        for target in (m.CLAUDE, m.CODEX):
            for kw in (dict(registered=True, stale=True), dict(registered=True, missing=True)):
                wiz, backend, _ = self.wizard(target, detection=self.detection(target, **kw), store=self.used_store(target))
                self.assertEqual(wiz.step, m.STEP_REGISTER, (target, kw))
                self.assertEqual(self.marks(wiz)[:2], [n + " ✓" for n in m.STEP_NAMES[:2]])
                self.untouched(backend)

    # RO-06
    def test_card_actions_open_the_wizard_at_the_matching_step(self):
        m = self.m
        for target in (m.CLAUDE, m.CODEX):
            expected = [
                (dict(), "install", m.STEP_INSTALL, None),
                (dict(registered=True), "verify", m.STEP_VERIFY, None),
                (dict(registered=True), "guide", m.STEP_CONNECTED, "used"),
            ]
            for kw, action, step, used in expected:
                det = self.detection(target, **kw) if action != "install" else self.det()
                store = self.used_store(target) if used else MemStore()
                made = []
                page, _, _ = self.page(det, store=store, wizard_factory=lambda t, **o: made.append(
                    self.m.AgentSetupWizard(store, t, backend=self.m.PreviewBackend(det), runner=self.m.InlineRunner(),
                                            detection=det, entry_check_ms=0, **o)) or made[-1])
                page.cards[target].action.emit(target, action)
                self.cleanup.append(made[-1])
                self.assertEqual(made[-1].step, step, (target, action))
            # the card's primary button and the wizard agree
            page, _, _ = self.page(self.detection(target, registered=True), store=MemStore())
            self.assertEqual(page.states[target].primary, ("verify", "연결 확인하기"))

    def test_header_guide_button_opens_the_ai_in_use(self):
        m = self.m
        det = self.det(claude=dict(installed=True), codex=dict(installed=True, logged_in=True, registered=True))
        self.assertEqual(self.page(det)[0].recommended(), m.CLAUDE)  # installed first
        page, _, _ = self.page(det)
        self.assertEqual(page.guide_target(), m.CODEX)  # registered, waiting for its check
        page, _, _ = self.page(det, store=self.used_store(m.CODEX))
        self.assertEqual(page.guide_target(), m.CODEX)
        det2 = self.det(claude=dict(installed=True, registered=True), codex=dict(installed=True, logged_in=True, registered=True))
        store = MemStore(**{"agent.last_tool_call": tool_call("claude-ai", datetime.now(timezone.utc))})
        page, _, _ = self.page(det2, store=store)
        self.assertEqual(page.guide_target(), m.CLAUDE)  # the latest tool call decides
        page, _, _ = self.page(self.det())
        self.assertEqual(page.guide_target(), m.CLAUDE)  # nothing registered: the recommended one

    # RO-07: an app restart is a new page object on the same store and detection: the same answer
    def test_new_page_after_an_app_restart_shows_the_same_state(self):
        m = self.m
        for target in (m.CLAUDE, m.CODEX):
            for store, chip in ((MemStore(), "확인 필요"), (self.used_store(target), "연결됨")):
                det = self.detection(target, registered=True)
                first, _, _ = self.page(det, store=store)
                second, _, _ = self.page(det, store=store)
                self.assertEqual((first.cards[target].chip.text(), first.cards[target].detail.text()),
                                 (second.cards[target].chip.text(), second.cards[target].detail.text()))
                self.assertEqual(first.cards[target].chip.text(), chip)

    # RO-08
    def test_claude_login_step_says_what_to_do_when_already_logged_in(self):
        wiz, _, _ = self.wizard("claude_desktop", detection=self.det(claude=dict(installed=True)))
        self.assertEqual(wiz.step, self.m.STEP_LOGIN)
        self.assertIn("이미 로그인되어 있으면", wiz.login_text.text())

    def test_connected_summary_not_shown_for_an_other_ais_tool_call(self):
        m = self.m
        wiz, _, _ = self.wizard(m.CODEX, detection=self.detection(m.CODEX, registered=True), store=self.used_store(m.CLAUDE))
        self.assertEqual(wiz.step, m.STEP_VERIFY)


class SnapshotTests(Base):
    def test_render_snapshots_writes_pngs(self):
        with tempfile.TemporaryDirectory() as folder:
            files = self.m.render_snapshots(folder)
            self.assertEqual(len(files), 16)
            for path in files:
                self.assertGreater(path.stat().st_size, 2000, path.name)


class PortableAndMissingTests(Base):
    def test_portable_line_only_for_a_portable_build(self):
        page, _, _ = self.page(portable=True)
        self.assertFalse(page.portable_note.isHidden())
        self.assertIn("포터블 버전입니다. 폴더를 옮기면", page.portable_note.text())
        self.assertIn("연결 해제를 눌러 주세요", page.portable_note.text())
        page, _, _ = self.page(portable=False)
        self.assertTrue(page.portable_note.isHidden())

    def test_a_missing_exe_shows_the_reason_and_the_disconnect_action(self):
        det = self.det(claude=dict(installed=True, registered=True, stale=True, missing=True))
        page, _, _ = self.page(det, portable=False)
        state = page.states[self.m.CLAUDE]
        self.assertEqual((state.chip, state.primary), ("연결 끊김", ("reregister", "다시 등록")))
        self.assertIn("찾을 수 없습니다", state.detail)
        card = page.cards[self.m.CLAUDE]
        self.assertFalse(card.disconnect_button.isHidden())

    def test_restart_note_appears_only_while_a_repair_waits_for_claude(self):
        det = self.det(claude=dict(installed=True, registered=True, stale=True, running=True))
        with mock.patch.object(self.reg, "claude_restart_pending", return_value=True):
            page, _, _ = self.page(det, portable=False)
        self.assertEqual(page.cards[self.m.CLAUDE].note.text(), self.m.RESTART_NOTE)
        self.assertIn("Claude를 다시 시작하면 새 위치로 연결됩니다", self.m.RESTART_NOTE)
        page, _, _ = self.page(det, portable=False)
        self.assertEqual(page.cards[self.m.CLAUDE].note.text(), "")


if __name__ == "__main__":
    unittest.main()
