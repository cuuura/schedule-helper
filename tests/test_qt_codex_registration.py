"""Quick Input uses the shared approval path with a synthetic Codex transport."""

from base64 import b64encode
from contextlib import contextmanager
from datetime import date
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase, skipIf
from unittest.mock import ANY, patch

from schedule_helper.ai_selection import CLAUDE, CODEX, CODEX_REGISTRATION_ONLY, CODEX_WINDOWS_REQUIRED, engine_problem, selection_snapshot


ROOT = Path(__file__).resolve().parents[1]
PAGES = tuple(ROOT / "examples" / "registration" / f"notice-page-{number}.png" for number in (1, 2))
MEMO = "두 페이지를 한 공문으로 등록"
PROPOSALS = (("참여 확인서 제출", "2028-05-12"), ("교재 결과보고서 제출", "2028-05-19"))
TEXT = "\n".join(f"{title} 마감 {due}" for title, due in PROPOSALS)
RECEIPT = json.dumps({"tasks": [dict(title=title, due_date=due, date_status="explicit", date_evidence=f"{title} 마감 {due}")
                                for title, due in PROPOSALS]}, ensure_ascii=False)
PERIOD_TASK = "1학기 예비수강신청"
PERIOD_EVIDENCE = "2027년 1월 28일부터 1월 29일까지"
TYPED_PERIOD = f"{PERIOD_TASK} 안내 {PERIOD_EVIDENCE}임 등록해줘"
PERIOD_RECEIPT = json.dumps({"tasks": [{"title": PERIOD_TASK, "due_date": None, "date_status": "none", "date_evidence": None,
    "schedule": {"period_start": "2027-01-28", "period_end": "2027-01-29", "period_evidence": PERIOD_EVIDENCE}}]}, ensure_ascii=False)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QEventLoop, QObject, QTimer, Qt, Signal
    from PySide6.QtGui import QInputMethodEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox
except ImportError:
    QApplication = None
else:
    class _Boundary(QObject):
        reached = Signal()


from ui_ids import nav_action, show_settings_category


@skipIf(QApplication is None, "Qt is required for Quick Input registration")
class CodexQuickInputTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from schedule_helper import claude
        from schedule_helper.desktop import Workspace
        from schedule_helper.desktop_store import DesktopStore

        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.database = Path(folder.name) / "schedule.db"
        self.store = DesktopStore(self.database, product_profile=True)
        self.addCleanup(self.store.close)
        self.store.set_setting("command_review_mode", "confirm")
        self.images = [("image/png", path.read_bytes()) for path in PAGES]
        self.source_id = self.store.create_source(TEXT, images=self.images, memo=MEMO)
        self.window = Workspace(self.store)
        self.window.clock.stop()
        self.window.show()
        self.addCleanup(self._close_window)
        nav_action(self.window, "settings").trigger()
        show_settings_category(self.window, "ai")
        self.window.ai_settings.use_codex_button.click()
        self.window.open_input(self.source_id)
        self.app.processEvents()
        self.dialog = self.window.dialog
        session = patch.object(claude, "_SESSION", claude._SessionPolicy())
        session.start()
        self.addCleanup(session.stop)

    def _close_window(self):
        if self.window.dialog and self.window.dialog.isVisible():
            self.window.dialog.reject()
        self.window.close()
        self.app.processEvents()

    @contextmanager
    def _synthetic_capability(self):
        from schedule_helper import codex

        # Test transport only. The actual application gate remains unavailable and no process is launched.
        with patch.object(codex, "registration_transport_available", return_value=True):
            self.dialog.refresh_analysis_engine()
            yield

    def _analyze(self, submit=None):
        loop = QEventLoop()
        timeout = QTimer(singleShot=True, interval=8000)
        timeout.timeout.connect(loop.quit)

        def finished():
            if self.dialog.attempt is None:
                loop.quit()

        self.assertTrue(self.dialog.analyze_button.isEnabled())
        self.dialog.analysis_changed.connect(finished)
        try:
            (submit or self.dialog.analyze_button.click)()
            self.assertIsNotNone(self.dialog.attempt, self.dialog.message.text())
            timeout.start()
            loop.exec()
        finally:
            timeout.stop()
            self.dialog.analysis_changed.disconnect(finished)
        self.assertIsNone(self.dialog.attempt, self.dialog.message.text())

    def _open_typed_period(self):
        from schedule_helper.command_store import registration_review_mode

        self.dialog.reject()
        self.store.set_setting("command_review_mode", None)
        self.assertEqual(registration_review_mode(self.store), 1)
        self.window.open_input()
        self.dialog = self.window.dialog
        self.dialog.typed.setText(TYPED_PERIOD)

    def _register_typed_period(self, *, keyboard):
        from schedule_helper import claude, codex
        from schedule_helper.desktop import Workspace
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.operations import resume_analyses
        from schedule_helper.qt_board import CalendarDay
        from test_codex_registration import THREAD, ScriptedPipe, complete, item

        self._open_typed_period()
        ready_to_reply = Event()

        def before_read(_):
            if not ready_to_reply.wait(5):
                raise TimeoutError("The UI did not release the synthetic response.")

        pipe = ScriptedPipe(item(PERIOD_RECEIPT), complete(), before_read=before_read, thread_already_open=True)
        observed = []

        @contextmanager
        def verified(deadline, *, max_line, base_instructions):
            yield pipe, THREAD, 3

        def submit():
            try:
                if keyboard:
                    self.dialog.typed.setFocus()
                    QTest.keyClick(self.dialog.typed, Qt.Key.Key_Return)
                else:
                    QTest.mouseClick(self.dialog.analyze_button, Qt.MouseButton.LeftButton)
                observed.append((self.dialog.attempt is not None, self.dialog.typed.isReadOnly(), self.dialog.message.text()))
                self.dialog.analyze_button.click()
                QTest.keyClick(self.dialog.typed, Qt.Key.Key_Return)
                for _ in range(100):
                    if "전송 시도" in self.dialog.message.text():
                        break
                    QTest.qWait(10)
                observed.append(self.dialog.message.text())
            finally:
                ready_to_reply.set()

        with (self._synthetic_capability(), patch.object(codex, "open_registration_session", side_effect=verified) as provider,
              patch.object(claude, "analyze_receipt") as claude_call,
              patch.object(self.dialog, "approve") as approve):
            self.assertEqual(self.dialog.analyze_button.text(), "Codex로 등록")
            self._analyze(submit)
            started, readonly, message = observed[0]
            self.assertTrue(started and readonly)
            self.assertIn("등록 중", message)
            self.assertIn("전송 시도", observed[1])
            provider.assert_called_once()
            claude_call.assert_not_called()
            approve.assert_not_called()
            self.dialog.start()
            self.assertEqual(provider.call_count, 1)
        self.assertEqual([frame["method"] for frame in pipe.sent], ["turn/start"])
        self.assertEqual(json.loads(pipe.sent[0]["params"]["input"][0]["text"])["materials"], [TYPED_PERIOD])
        self.dialog.show()  # the window closed itself; the user reopens the source to see its result
        self.assertEqual(self.dialog.message.text(), "자동 등록 1건")
        diagnostic = json.loads(self.store.get_setting("ai_diagnostics:v1:codex:analysis"))
        self.assertEqual(tuple(diagnostic[key] for key in ("status", "phase", "source_attempted", "receipt_received")),
                         ("complete", "complete", True, True))
        self.assertEqual(diagnostic["registered_count"], 1)
        self.assertTrue(self.dialog.undo_button.isVisible())
        source = self.dialog.source_id
        self._close_window()
        self.store.close()

        with DesktopStore(self.database, product_profile=True, require_existing=True) as restored:
            resume_analyses(restored)
            resume_analyses(restored)
            self.assertEqual(len(restored.tasks()), 1)
            task = restored.tasks()[0]
            self.assertEqual((task["title"], task["due"], task["period_start"], task["period_end"], task["deadline_precision"]),
                             (PERIOD_TASK, None, "2027-01-28", "2027-01-29", "period"))
            self.assertEqual(restored.linked_sources(task["id"])[0]["id"], source)
            reopened = Workspace(restored)
            reopened.clock.stop()
            try:
                reopened.view_month = date(2027, 1, 1)
                reopened.navigate("달력")
                for day, kind in ((28, "기간 시작"), (29, "기간 끝")):
                    cell = next(widget for widget in reopened.cal.findChildren(CalendarDay)
                                if widget.day == date(2027, 1, day))
                    self.assertEqual([event for event in cell.events if event[2] == task["id"]],
                                     [(kind, PERIOD_TASK, task["id"])])
                    self.assertIn(f"{kind} · {PERIOD_TASK}", cell.accessibleDescription())
            finally:
                reopened.close()

    def test_typed_period_registers_with_one_button_press(self):
        self._register_typed_period(keyboard=False)

    def test_typed_period_registers_with_one_enter_press(self):
        self._register_typed_period(keyboard=True)

    def test_korean_preedit_enter_does_not_start_a_provider_request(self):
        from schedule_helper import codex

        self._open_typed_period()
        self.dialog.typed.setFocus()
        with self._synthetic_capability(), patch.object(codex, "open_registration_session") as provider:
            self.app.sendEvent(self.dialog.typed, QInputMethodEvent("등", []))
            QTest.keyClick(self.dialog.typed, Qt.Key.Key_Return)
            self.assertIsNone(self.dialog.source_id)
            self.assertIsNone(self.dialog.attempt)
            provider.assert_not_called()

    def test_typed_enter_auth_failure_keeps_original_for_manual_registration(self):
        from schedule_helper import codex
        from schedule_helper._claude_process import ProcessInterrupted

        self._open_typed_period()
        with (self._synthetic_capability(), patch.object(codex, "open_registration_session", side_effect=ProcessInterrupted("auth")) as provider):
            self._analyze(lambda: QTest.keyClick(self.dialog.typed, Qt.Key.Key_Return))
            provider.assert_called_once()
        stored = self.store.source(self.dialog.source_id)
        self.assertEqual((stored["input"], stored["state"], stored["failed"]), (TYPED_PERIOD, "pending", True))
        self.assertIn("구독 로그인", self.dialog.message.text())
        self.assertTrue(self.dialog.manual.isEnabled())
        self.assertFalse(self.store.tasks())

    def test_typed_registration_protocol_failure_copies_the_preflight_step(self):
        from schedule_helper import codex
        from schedule_helper.codex_capabilities import CAPABILITY_CHECKS, CodexCapabilityError

        self._open_typed_period()
        failure = CodexCapabilityError("protocol_account")
        with (self._synthetic_capability(),
              patch.object(codex, "open_registration_session", side_effect=failure) as provider):
            self._analyze(self.dialog.analyze_button.click)
            provider.assert_called_once()
        reason = CAPABILITY_CHECKS["protocol_account"]
        self.dialog.show()  # reopened after the background failure
        self.assertIn(reason, self.dialog.message.text())
        self.assertTrue(self.dialog.copy_diagnostics.isVisible())
        clipboard = QApplication.clipboard()
        self.addCleanup(clipboard.setText, clipboard.text())
        self.dialog.copy_diagnostics.click()
        copied = clipboard.text()
        self.assertIn(f"{reason} [protocol_account]", copied)
        self.assertIn("[preflight]", copied)
        self.assertIn("CLI 자료 전송 시도 · 없음", copied)
        self.assertNotIn(TYPED_PERIOD, copied)
        self.assertEqual(self.store.source(self.dialog.source_id)["input"], TYPED_PERIOD)
        self.assertFalse(self.store.tasks())

    def test_cv06_version_policy_messages_in_quick_input_and_copied_report(self):
        from schedule_helper import codex
        from schedule_helper.codex_capabilities import CAPABILITY_CHECKS, CodexCapabilityError

        clipboard = QApplication.clipboard()
        self.addCleanup(clipboard.setText, clipboard.text())
        for version, check, expected in (("0.180.0", "protocol_features", "아직 앱이 검증하지 않은"),
                                         ("0.163.0", "version", "0.174.0 이상 필요")):
            with self.subTest(version=version):
                self._open_typed_period()
                failure = CodexCapabilityError(check)
                failure.cli_version = version
                with (self._synthetic_capability(), patch.object(codex, "open_registration_session", side_effect=failure)):
                    self._analyze(self.dialog.analyze_button.click)
                text = self.dialog.message.text()
                self.assertIn(expected, text)
                self.assertIn(version, text)
                self.assertNotIn("npm", text)
                if check == "version":
                    self.assertIn("처음 설치한 방법으로 Codex를 업데이트한 뒤 [연결 확인]을 누르세요", text)
                if check != "version":
                    self.assertTrue(text.endswith(check), text)
                self.dialog.copy_diagnostics.click()
                copied = clipboard.text()
                self.assertIn(f"[{check}]", copied)
                self.assertIn(version, copied)
                self.assertNotIn("정확히", copied)
                self.assertFalse(self.store.tasks())

    def test_response_isolation_and_cli_failure_are_distinct_in_quick_input_and_copied_report(self):
        from schedule_helper import claude, codex
        from schedule_helper._claude_process import ProcessInterrupted
        from test_codex_registration import THREAD, ScriptedPipe

        private = "fixture-private-account-or-path"
        clipboard = QApplication.clipboard()
        self.addCleanup(clipboard.setText, clipboard.text())
        raw_request = {"id": 9, "method": "item/commandExecution/requestApproval", "params": {"cwd": private}}
        for failure, detail, status in ((False, "셸 명령 실행 또는 승인 요청", "isolation"),
                                        (True, "Codex 등록 요청을 완료하지 못했습니다", "cli_error")):
            with self.subTest(status=status), patch.object(claude, "_SESSION", claude._SessionPolicy()):
                self._open_typed_period()

                def before_read(_):
                    if failure:
                        raise ProcessInterrupted("cli_error")

                pipe = ScriptedPipe(raw_request, before_read=before_read, thread_already_open=True)

                @contextmanager
                def verified(deadline, *, max_line, base_instructions):
                    yield pipe, THREAD, 3

                with (self._synthetic_capability(),
                      patch.object(codex, "open_registration_session", side_effect=verified) as gateway):
                    self._analyze()
                    gateway.assert_called_once()
                self.assertEqual([frame["method"] for frame in pipe.sent], ["turn/start"])
                self.assertIn(detail, self.dialog.message.text())
                self.assertNotIn(private, self.dialog.message.text())
                self.assertIsNone(claude.session_block_reason())
                self.dialog.copy_diagnostics.click()
                copied = clipboard.text()
                self.assertIn(f"[{status}]", copied)
                self.assertIn("[response]", copied)
                self.assertIn("CLI 자료 전송 시도 · 있음", copied)
                self.assertIn("등록 응답 수신 · 없음", copied)
                if not failure:
                    self.assertIn("Codex 분석 응답 차단 [isolation]", copied)
                    self.assertIn("응답 차단 사유 ·", copied)
                    self.assertIn("[response_command]", copied)
                    self.assertNotIn("로그인", self.dialog.message.text())
                    self.assertTrue(self.dialog.analyze_button.isEnabled())
                    self.assertIn("[response_command]", copied)
                    self.assertIn("차단한 메시지 · item/commandExecution/requestApproval", copied)
                    self.assertTrue(self.dialog.manual.isEnabled())
                self.assertNotIn(private, copied)
                self.assertNotIn(TYPED_PERIOD, copied)
                self.assertEqual(self.store.source(self.dialog.source_id)["input"], TYPED_PERIOD)
                self.assertFalse(self.store.tasks())

    def _check_codex_from(self, control):
        settings = self.window.ai_settings
        loop = QEventLoop()
        timeout = QTimer(singleShot=True, interval=4000)
        timeout.timeout.connect(loop.quit)
        outcomes = []

        def finished(provider, _, outcome):
            outcomes.append((provider, outcome))
            loop.quit()

        settings.connection_checked.connect(finished)
        try:
            control.click()
            timeout.start()
            loop.exec()
        finally:
            timeout.stop()
            settings.connection_checked.disconnect(finished)
        self.assertEqual(outcomes, [(CODEX, "verified")])
        self.assertTrue(settings.codex_check.isEnabled())

    def _approve(self, dialog):
        confirmation = []

        def confirm():
            modal = self.app.activeModalWidget()
            if isinstance(modal, QMessageBox):
                title = modal.windowTitle()
                button = modal.button(QMessageBox.StandardButton.Yes)
                cancel = modal.button(QMessageBox.StandardButton.No)
                confirmation.append((title, modal.text(), cancel is not None and modal.defaultButton() == cancel))
                if title == "선택 업무 등록" and button is not None:
                    button.click()
                    return
            if modal is not None:
                modal.reject()

        timer = QTimer(interval=20)
        timer.timeout.connect(confirm)
        timer.start()
        try:
            dialog.approve_button.click()
            dialog.approve_button.click()
        finally:
            timer.stop()
        self.assertEqual(len(confirmation), 1)
        title, details, cancel_is_default = confirmation[0]
        self.assertEqual(title, "선택 업무 등록")
        self.assertTrue(cancel_is_default)
        for task, day in PROPOSALS:
            self.assertIn(task, details)
            self.assertIn(day, details)

    def test_production_codex_selection_never_dispatches_document_material(self):
        from schedule_helper import claude, codex, codex_registration

        unavailable = patch.object(codex, "registration_transport_available", return_value=False)
        unavailable.start()
        self.addCleanup(unavailable.stop)
        self.dialog.refresh_analysis_engine()
        self.assertEqual(selection_snapshot(self.store)[0], CODEX)
        self.assertFalse(self.dialog.analyze_button.isEnabled())
        self.assertTrue(self.dialog.manual.isEnabled())
        self.assertIn(CODEX_WINDOWS_REQUIRED, self.dialog.message.text())
        with (patch.object(codex_registration, "analyze_receipt") as codex_call,
              patch.object(claude, "analyze_receipt") as claude_call):
            self.dialog.analyze_button.click()
            self.dialog.start()  # A direct activation must obey the same production gate.
            self.assertIsNone(self.dialog.attempt)
            codex_call.assert_not_called()
            claude_call.assert_not_called()
        source = self.store.source(self.source_id)
        self.assertEqual((source["state"], source["memo"], source["images"]), ("pending", MEMO, self.images))
        self.assertFalse(source["has_receipt"])
        self.assertEqual(self.store.tasks(), [])

    def test_source_draft_recovers_from_codex_diagnostic_with_login_and_analysis_distinct(self):
        from schedule_helper import claude, codex, codex_registration

        unavailable = patch.object(codex, "registration_transport_available", return_value=False)
        unavailable.start()
        self.addCleanup(unavailable.stop)
        self.dialog.refresh_analysis_engine()
        report = codex.CodexStatus(True, True, "0.174.0", "ChatGPT 로그인 확인")
        self.dialog.memo.setText("진단 전에 적은 새 메모")
        self.assertIn("Codex 연결", self.dialog.connection_button.text())
        self.assertIn("로그인", self.dialog.message.text())
        with (patch.object(codex, "check_subscription", return_value=report) as check,
              patch.object(codex_registration, "analyze_receipt") as codex_call,
              patch.object(claude, "analyze_receipt") as claude_call):
            nav_action(self.window, "settings").trigger()
            show_settings_category(self.window, "ai")
            self.app.processEvents()
            check.assert_not_called()
            self._check_codex_from(self.dialog.connection_button)
            check.assert_called_once_with(cancel=ANY)
            self.window.input_return.click()
            dialog = self.window.dialog
            dialog.start()
            self.assertFalse(dialog.analyze_button.isEnabled())
            self.assertIn("이전 Codex 구독 로그인 확인 기록", dialog.message.text())
            self.assertIn(CODEX_WINDOWS_REQUIRED, dialog.message.text())
            self.assertEqual((dialog.source_id, dialog.memo.text()), (self.source_id, "진단 전에 적은 새 메모"))
            nav_action(self.window, "settings").trigger()
            show_settings_category(self.window, "ai")
            self.app.processEvents()
            check.assert_called_once_with(cancel=ANY)
            codex_call.assert_not_called()
            claude_call.assert_not_called()

    def test_chat_codex_block_keeps_current_draft_and_local_queries_available(self):
        from schedule_helper import codex, codex_registration, qt_chat

        self.dialog.reject()
        self.window.navigate("오늘 업무")
        chat = self.window._ensure_chat()
        chat.show()
        self.assertIn("Codex 연결", chat.connection_button.text())
        self.assertIn("ChatGPT 구독 로그인 상태", chat.engine_notice.text())
        draft = "어떤 순서로 준비하면 좋을까요?"
        report = codex.CodexStatus(True, True, "0.174.0", "ChatGPT 로그인 확인")
        with (patch.object(codex, "check_subscription", return_value=report) as check,
              patch.object(qt_chat, "propose_task_commands") as claude_call,
              patch.object(codex_registration, "analyze_receipt") as codex_call):
            chat.question.setText(draft)
            chat.send_button.click()
            self.assertEqual(chat.question.text(), draft)
            self.assertIsNone(chat.job)
            self.assertIn(CODEX_REGISTRATION_ONLY, chat.engine_notice.text())
            check.assert_not_called()
            self._check_codex_from(chat.connection_button)
            self.assertFalse(chat.isVisible())
            self.window.chat_return.click()
            self.assertEqual(chat.question.text(), draft)
            self.assertIn("이전 Codex 구독 로그인 확인 기록", chat.engine_notice.text())
            self.window.ai_settings.use_claude_button.click()
            self.assertEqual(chat.question.text(), draft)
            self.assertIn("Claude Code", chat.engine_notice.text())
            self.assertNotIn(CODEX_REGISTRATION_ONLY, chat.notice.text())
            with patch.object(self.window.ai_settings, "diagnose") as diagnose:
                chat.connection_button.click()
                self.window.chat_return.click()
                diagnose.assert_not_called()
            self.assertEqual(chat.question.text(), draft)
            self.window.ai_settings.use_codex_button.click()
            chat.question.setText("오늘 할 일 알려줘")
            chat.send_button.click()
            self.assertEqual(chat.question.text(), "")
            self.assertIn("로컬 조회", chat.history.toPlainText())
            check.assert_called_once_with(cancel=ANY)
            claude_call.assert_not_called()
            codex_call.assert_not_called()

    def test_claude_quick_input_settings_link_preserves_draft_without_starting_a_check(self):
        from schedule_helper import claude, codex, subscription_probe

        settings = self.window.ai_settings
        settings.use_claude_button.click()
        with patch.object(claude, "analyze_receipt", side_effect=claude.ClaudeError("auth")) as analyze:
            self._analyze()
            analyze.assert_called_once()
        self.dialog.show()  # reopened after the background failure
        self.assertEqual(self.dialog.connection_button.text(), "AI 연결 설정 열기")
        self.assertTrue(self.dialog.connection_button.isVisible())
        with (patch.object(claude, "check_subscription") as claude_check,
              patch.object(codex, "check_subscription") as codex_check,
              patch.object(subscription_probe, "run_probe") as fixture):
            self.dialog.connection_button.click()
            self.assertTrue(self.window.input_return.isVisible())
            self.app.processEvents()
            self.window.input_return.click()
            self.assertEqual((self.window.dialog.source_id, self.window.dialog.memo.text()), (self.source_id, MEMO))
            claude_check.assert_not_called()
            codex_check.assert_not_called()
            fixture.assert_not_called()

    def test_codex_adapter_refusal_never_falls_back_to_claude(self):
        from schedule_helper import claude, codex
        from schedule_helper._claude_process import ProcessInterrupted

        with (self._synthetic_capability(), patch.object(claude, "analyze_receipt") as claude_call,
              patch.object(codex, "open_registration_session", side_effect=ProcessInterrupted("isolation"))):
            self._analyze()
            claude_call.assert_not_called()
        source = self.store.source(self.source_id)
        self.assertEqual(selection_snapshot(self.store)[0], CODEX)
        self.assertIsNone(claude.session_block_reason())
        self.assertTrue(source["failed"], self.dialog.message.text())
        self.assertEqual((source["state"], source["images"]), ("pending", self.images))
        self.assertFalse(source["has_receipt"])
        self.assertTrue(self.dialog.manual.isEnabled())
        self.assertEqual(self.store.tasks(), [])

    def test_schema_or_protocol_failure_fails_only_that_request_and_keeps_manual_registration(self):
        from schedule_helper import claude, codex_registration

        with self._synthetic_capability(), patch.object(
            codex_registration, "analyze_receipt", side_effect=codex_registration.CodexRegistrationError("invalid_response")
        ):
            self._analyze()
            self.assertIsNone(claude.session_block_reason())
            self.assertTrue(self.dialog.analyze_button.isEnabled())
            self.assertTrue(self.dialog.manual.isEnabled())
            self.assertFalse(self.store.tasks())

    def test_verified_registration_honors_blocking_and_masking_before_source_frame(self):
        from schedule_helper import codex
        from schedule_helper.transmission import set_policy
        from test_codex_registration import THREAD, ScriptedPipe, complete, item

        private_phone = "010-1234-5678"
        self.store.save_category("과내 업무 구분")
        self.store.save_habit("split", "참여 확인서", "separate")
        self.store.save_habit("default_clock", "관계 없는 정기 업무", "07:00")
        self.dialog.reject()
        source_id = self.store.create_source(TEXT, memo=f"연락처 {private_phone}")
        self.window.open_input(source_id)
        self.dialog = self.window.dialog
        pipe = ScriptedPipe(item(RECEIPT), complete(), thread_already_open=True)

        @contextmanager
        def verified(deadline, *, max_line, base_instructions):
            yield pipe, THREAD, 3

        with self._synthetic_capability(), patch.object(codex, "open_registration_session", side_effect=verified) as start:
            set_policy(self.store, "blocked")
            self.dialog.start()
            self.assertIsNone(self.dialog.attempt)
            start.assert_not_called()
            set_policy(self.store, "confirm")

            def reject_confirmation():
                modal = QApplication.activeModalWidget()
                if modal is not None:
                    modal.reject()

            timer = QTimer(self.dialog, singleShot=True)
            timer.timeout.connect(reject_confirmation)
            timer.start(20)
            try:
                self.dialog.start()
            finally:
                timer.stop()
            self.assertIsNone(self.dialog.attempt)
            start.assert_not_called()

            set_policy(self.store, "mask")
            self.assertTrue(self.dialog.include_analysis_context.isChecked())  # default on (CH-12)
            self.dialog.include_analysis_context.setChecked(True)
            self._analyze()
            start.assert_called_once()

        frame = pipe.sent[0]["params"]["input"][0]["text"]
        self.assertIn("[민감정보 가림]", frame)
        self.assertNotIn(private_phone, frame)
        metadata = json.loads(frame)
        self.assertIn("과내 업무 구분", metadata["candidate_categories"])
        self.assertEqual(metadata["application_habits"], [{"kind": "split", "effect": "separate"}])
        self.assertEqual(self.store.source(source_id)["memo"], f"연락처 {private_phone}")
        self.dialog.reject()
        self.window.open_input(self.source_id)
        self.assertTrue(self.window.dialog.include_analysis_context.isChecked())  # the last choice is remembered (CH-12)

    def test_synthetic_codex_uses_the_common_approval_and_recovery_path(self):
        from schedule_helper import claude, codex
        from schedule_helper.desktop import Workspace
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.operations import resume_analyses
        from test_codex_registration import THREAD, ScriptedPipe, complete, item

        pipe = ScriptedPipe(item(RECEIPT), complete(), thread_already_open=True)
        unrelated = self.store.create_source("비공개 별개 원본", memo="보내지 않을 별개 메모")

        @contextmanager
        def verified_session(deadline, *, max_line, base_instructions):
            yield pipe, THREAD, 3

        with (self._synthetic_capability(), patch.object(codex, "open_registration_session", side_effect=verified_session) as open_session,
              patch.object(claude, "analyze_receipt") as claude_call):
            self.assertIn("Codex", self.dialog.analyze_button.text())
            self.dialog.include_analysis_context.setChecked(False)  # on by default now (CH-12); this checks it off
            self._analyze()
            open_session.assert_called_once()
            claude_call.assert_not_called()
        self.assertEqual([frame["method"] for frame in pipe.sent], ["turn/start"])
        starts = [frame["params"]["input"] for frame in pipe.sent if frame["method"] == "turn/start"]
        self.assertEqual(len(starts), 1)
        content = starts[0]
        payload = json.loads(content[0]["text"])
        self.assertEqual(payload["materials"], [TEXT])
        self.assertEqual(payload["user_instruction"], MEMO)
        self.assertNotIn("candidate_categories", payload)
        self.assertNotIn("application_habits", payload)
        self.assertNotIn("비공개 별개 원본", content[0]["text"])
        self.assertNotIn("보내지 않을 별개 메모", content[0]["text"])
        self.assertEqual(content[1:], [{"type": "image", "url": f"data:{mime};base64,{b64encode(data).decode('ascii')}"}
                                      for mime, data in self.images])
        self.assertEqual(self.store.source(self.source_id)["state"], "ready", self.dialog.message.text())
        self.assertEqual(self.store.tasks(), [])
        self.assertTrue(self.store.dismiss_source(unrelated))
        self._close_window()
        self.store.close()

        with DesktopStore(self.database, product_profile=True, require_existing=True) as store:
            resume_analyses(store)
            self.assertEqual(selection_snapshot(store)[0], CODEX)
            self.assertIsNotNone(engine_problem(CODEX))
            reopened = Workspace(store)
            reopened.clock.stop()
            reopened.show()
            try:
                nav_action(reopened, "review").trigger()
                index = next(index for index, row in enumerate(reopened.review_items)
                             if row["kind"] == "source" and row["target"] == self.source_id)
                reopened.entries.itemActivated.emit(reopened.entries.item(index))
                dialog = reopened.dialog
                self.assertEqual(dialog.results.count(), 2)
                for index, (title, day) in enumerate(PROPOSALS):
                    candidate = dialog.results.item(index)
                    self.assertIn(title, candidate.text())
                    self.assertIn(day, candidate.text())
                    candidate.setCheckState(Qt.CheckState.Checked)
                self._approve(dialog)
                self.assertFalse(dialog.isVisible(), dialog.message.text())
                stored = sorted(store.tasks(), key=lambda row: row["due"])
                self.assertEqual([(row["title"], row["due"]) for row in stored], list(PROPOSALS))
                self.assertEqual([[item["id"] for item in store.linked_sources(row["id"])] for row in stored],
                                 [[self.source_id], [self.source_id]])
                groups = store.work_groups_for_source(self.source_id)
                self.assertEqual(len(groups), 1)
                self.assertEqual([task["id"] for task in store.work_group(groups[0])["tasks"]], [task["id"] for task in stored])
                self.assertEqual(store.sources(), [])
                source = store.source(self.source_id)
                self.assertEqual((source["state"], source["memo"], source["images"]), ("approved", MEMO, self.images))
            finally:
                if reopened.dialog and reopened.dialog.isVisible():
                    reopened.dialog.reject()
                reopened.close()
                self.app.processEvents()

    def test_selection_round_trip_blocks_pending_send_and_drops_late_receipt(self):
        from schedule_helper import claude, codex_registration
        from test_codex_registration import ScriptedPipe, complete, item

        for stage in ("before material", "after response"):
            with self.subTest(stage=stage):
                initial = selection_snapshot(self.store)
                pipe = ScriptedPipe(item(RECEIPT), complete())
                boundary = _Boundary()
                changed = Event()
                selected = []

                def switch_engines():
                    self.window.ai_settings.use_claude_button.click()
                    selected.append(selection_snapshot(self.store)[0])
                    self.window.ai_settings.use_codex_button.click()
                    selected.append(selection_snapshot(self.store)[0])
                    changed.set()

                boundary.reached.connect(switch_engines, Qt.ConnectionType.QueuedConnection)

                def wait_for_switch():
                    boundary.reached.emit()
                    if not changed.wait(5):
                        raise RuntimeError("The UI did not switch agents")

                def dispatch(text, images, *, transmission_guard, **options):
                    def guarded_send():
                        if stage == "before material":
                            wait_for_switch()
                        transmission_guard()

                    receipt = codex_registration._analyze_synthetic(pipe, text, images, transmission_guard=guarded_send, **options)
                    if stage == "after response":
                        wait_for_switch()
                    return receipt

                with (self._synthetic_capability(), patch.object(codex_registration, "analyze_receipt", side_effect=dispatch),
                      patch.object(claude, "analyze_receipt") as claude_call):
                    self._analyze()
                    claude_call.assert_not_called()
                self.assertEqual(selected, [CLAUDE, CODEX])
                self.assertNotEqual(selection_snapshot(self.store), initial)
                frames = [frame for frame in pipe.sent if frame["method"] == "turn/start"]
                self.assertEqual(len(frames), int(stage == "after response"))
                if not frames:
                    self.assertTrue(all(MEMO not in str(frame) and "data:image/png" not in str(frame) for frame in pipe.sent))
                self.assertIn("선택이 바뀌었습니다", self.dialog.message.text())
                source = self.store.source(self.source_id)
                self.assertEqual((source["state"], source["memo"], source["images"]), ("pending", MEMO, self.images))
                self.assertFalse(source["has_receipt"])
                self.assertEqual(self.store.tasks(), [])
