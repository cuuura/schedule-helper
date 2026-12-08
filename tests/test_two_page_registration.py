"""Two-page synthetic Korean notice through the ordinary Quick Input workflow."""

from base64 import b64decode
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
from runpy import run_path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
PAGES = tuple(ROOT / "examples" / "registration" / f"notice-page-{page}.png" for page in (1, 2))
MEMO = "두 페이지를 한 공문으로 등록"
DOCUMENT = {"number": "합성교육-2028-0412", "sender": "합성대학 교육지원실", "issued": "2028-04-12",
            "evidence": "공문번호: 합성교육-2028-0412"}
EXPECTED = (
    ("참여 확인서 제출", "2028-05-12", "15:00", "학사/학생/교무"),
    ("교재 결과보고서 제출", "2028-05-19", "17:30", "사업/예산"),
)


def _digest(data):
    return sha256(data).hexdigest()


def _append_provider_log(path, event):
    with Path(path).open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event, ensure_ascii=False) + "\n")


def _local_provider(log_path, mode, arguments):
    """Sign-in and source receipts from a local subprocess with no provider account."""
    phase = "version" if arguments == ["--version"] else "auth" if "auth" in arguments else "stream"
    _append_provider_log(log_path, {"step": "process-started", "mode": mode, "phase": phase})
    protocol = run_path(str(Path(__file__).with_name("claude_cli_fixture.py")))
    emit, receive, result = (protocol[name] for name in ("emit", "receive", "result"))

    def log(event):
        _append_provider_log(log_path, event)

    if arguments == ["--version"]:
        print("2.1.332 (Claude Code)")
        return 0
    if "auth" in arguments:
        log({"auth": mode})
        if mode == "signed-out":
            emit({"loggedIn": False})
            log({"step": "auth-flushed", "mode": mode})
            return 1
        emit({"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty",
              "subscriptionType": "pro", "apiKeySource": "none"})
        log({"step": "auth-flushed", "mode": mode})
        return 0
    if mode != "signed-in":
        log({"unexpected_interactive_session": mode})
        return 1
    for command, reply in (
        ("initialize", {"commands": [], "account": {"apiProvider": "firstParty"}}),
        ("mcp_status", {"mcpServers": []}),
        ("get_context_usage", {"memoryFiles": [], "mcpTools": []}),
    ):
        request = receive()
        assert request["type"] == "control_request" and request["request_id"] == command
        emit({"type": "control_response", "response": {"subtype": "success", "request_id": command,
              "pending_permission_requests": [], "pending_user_dialog_requests": [], "response": reply}})
    first_user = sys.stdin.buffer.readline()
    if not first_user:
        return 0  # Connection-only control checks close stdin without a model message.
    preflight = json.loads(first_user.decode("utf-8"))["message"]["content"]
    assert len(preflight) == 1 and preflight[0]["text"].startswith("Isolation preflight.")
    emit({"type": "system", "subtype": "init", "tools": [], "plugins": [], "mcp_servers": [], "skills": [],
          "apiKeySource": "none", "permissionMode": "dontAsk", "cwd": os.getcwd()})
    result('{"tasks":[]}')
    content = receive()["message"]["content"]
    payload = json.loads(content[0]["text"])
    assert all(part["source"]["media_type"] == "image/png" for part in content[1:])
    log({"memo": payload["user_instruction"], "pages": [_digest(b64decode(part["source"]["data"], validate=True))
                                                        for part in content[1:]]})
    proposals = []
    for title, day, clock, category in EXPECTED:
        quote = f"제출기한: {day} {clock}"
        proposals.append({"title": title, "due_date": day, "date_status": "explicit", "date_evidence": quote,
                          "due_time": clock, "due_time_evidence": quote,
                          "category": category, "category_evidence": f"업무 구분: {category}"})
    result(json.dumps({"document": DOCUMENT, "tasks": proposals}, ensure_ascii=False))
    return 0


if __name__ == "__main__" and sys.argv[1:2] == ["--local-provider"]:
    try:
        raise SystemExit(_local_provider(sys.argv[2], sys.argv[3], sys.argv[4:]))
    except Exception as error:
        _append_provider_log(sys.argv[2], {"step": "fixture-error", "type": type(error).__name__})
        raise


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QByteArray, QBuffer, QEventLoop, QIODevice, QTimer, Qt
    from PySide6.QtGui import QImage
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QCheckBox, QDialogButtonBox, QLabel, QLineEdit, QMessageBox, QPushButton
except ImportError:
    QApplication = None


def _registration_snapshot(store, source_id):
    source = store.source(source_id)
    tasks = sorted(store.tasks(), key=lambda row: row["due"])
    linked_sources = [store.linked_sources(task["id"]) for task in tasks]
    return {
        "state": source["state"], "memo": source["memo"],
        "images": [_digest(data) for _, data in source["images"]],
        "attachment_files": [[file[key] for key in ("kind", "position", "mode", "state")]
                             for file in source["attachment_files"]],
        "rows": [[task[key] for key in ("title", "due", "due_time", "category")] for task in tasks],
        "task_ids": [task["id"] for task in tasks],
        "links": [[linked["id"] for linked in records] for records in linked_sources],
        "documents": [[linked[key] for key in ("number", "sender", "issued")]
                      for records in linked_sources for linked in records],
        "groups": [{"sources": group["sources"], "tasks": [task["id"] for task in group["tasks"]]}
                   for group in (store.work_group(group_id) for group_id in store.work_groups_for_source(source_id))],
        "pending": len(store.sources()),
    }


def _reopen_database(path, source_id):
    from schedule_helper.desktop import Workspace, _open_workspace_database

    app = QApplication([])
    with _open_workspace_database(path, snapshot=False) as opened:
        _, store = opened
        window = Workspace(store)
        window.clock.stop()
        window.show()
        app.processEvents()
        print(json.dumps(_registration_snapshot(store, source_id), ensure_ascii=True))
        window.close()
        app.processEvents()


if __name__ == "__main__" and sys.argv[1:2] == ["--reopen-database"]:
    sys.path.insert(0, str(ROOT))
    _reopen_database(Path(sys.argv[2]), int(sys.argv[3]))
    raise SystemExit(0)


from ui_ids import nav_action, settings_category, show_settings_category


@unittest.skipIf(QApplication is None, "Qt is required for the ordinary Quick Input path")
class TwoPageRegistrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _click_and_wait(self, button, changed, finished, message):
        loop = QEventLoop()
        deadline = QTimer(singleShot=True, interval=30000)
        deadline.timeout.connect(loop.quit)

        def complete(*_):
            if finished():
                loop.quit()

        # A real Qt loop leaves time for the Python worker and its pipe-reader threads.
        # Repeated QTest.qWait calls can starve those threads on the Windows runner.
        changed.connect(complete)
        try:
            button.click()
            if not finished():
                deadline.start()
                loop.exec()
        finally:
            deadline.stop()
            changed.disconnect(complete)
        self.assertTrue(finished(), f"Qt did not complete {button.text()!r}: {message()}")

    def _clipboard_capture(self, dialog, path):
        image = QImage(str(path))
        self.assertFalse(image.isNull())
        self.app.clipboard().setImage(image)
        # Qt encodes the clipboard pixels on paste. Keep exactly those capture bytes for comparison.
        data = QByteArray()
        buffer = QBuffer(data)
        self.assertTrue(buffer.open(QIODevice.OpenModeFlag.WriteOnly))
        self.assertTrue(self.app.clipboard().image().save(buffer, "PNG"))
        buffer.close()
        dialog.memo.setFocus()
        QTest.keyClick(dialog.memo, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        return ("image/png", bytes(data))

    def _act_on_modals(self, trigger, actions):
        """Drive visible Qt confirmations, handling assertion failures outside the nested loop."""
        pending = list(actions)
        errors = []
        end = monotonic() + 8
        timer = QTimer(interval=15)

        def respond():
            active = self.app.activeModalWidget()
            if active is None:
                return
            try:
                self.assertLess(monotonic(), end, active.windowTitle())
                self.assertTrue(pending, active.windowTitle())
                title, choose = pending.pop(0)
                self.assertEqual(active.windowTitle(), title)
                choose(active)
            except Exception as error:
                errors.append(error)
                active.reject()

        timer.timeout.connect(respond)
        timer.start()
        try:
            trigger.click()
        finally:
            timer.stop()
        if errors:
            raise errors[0]
        self.assertFalse(pending, [title for title, _ in pending])

    def _confirm_date(self, modal, day):
        previews = [label.accessibleName() for label in modal.findChildren(QLabel) if label.accessibleName().startswith("원본 캡처")]
        self.assertEqual(previews, ["원본 캡처 1", "원본 캡처 2"])
        field = modal.findChild(QLineEdit)
        self.assertEqual(field.text(), "")
        field.setText(day)
        modal.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()

    def _choose_details(self, modal, clock, category):
        controls = modal.findChildren(QCheckBox, options=Qt.FindChildOption.FindDirectChildrenOnly)
        self.assertEqual([choice.text() for choice in controls], [f"시각 {clock} 사용", f"분류 {category} 사용"])
        for choice in controls:
            self.assertTrue(choice.isEnabled())
            self.assertFalse(choice.isChecked())
            choice.click()
        modal.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()

    def test_capture_auth_settings_retry_approve_and_reopen_same_database(self):
        from schedule_helper import claude
        from schedule_helper.desktop import Workspace
        from schedule_helper.desktop_store import DesktopStore

        mode = "signed-out"

        def make_available():
            nonlocal mode
            mode = "signed-in"

        with TemporaryDirectory() as temp:
            database, provider_log = (Path(temp) / name for name in ("schedule.db", "provider.jsonl"))

            @contextmanager
            def provider(_deadline):
                _append_provider_log(provider_log, {"step": "provider-resolved", "mode": mode})
                command = [sys.executable, "-I", "-S", str(Path(__file__).resolve()), "--local-provider", str(provider_log), mode]
                yield command, sys.executable, None

            def transcript():
                try:
                    return provider_log.read_text(encoding="utf-8")
                except FileNotFoundError:
                    return ""

            def events():
                return [event for event in map(json.loads, transcript().splitlines()) if "step" not in event]

            with (DesktopStore(database, product_profile=True) as store, patch.object(claude, "_verified_binary", provider),
                  patch.object(claude, "_check_policy"), patch.object(claude, "_SESSION", claude._SessionPolicy())):
                window = Workspace(store)
                window.clock.stop()
                window.show()
                self.app.processEvents()
                try:
                    source_id, captures = self._register_from_dashboard(window, store, events, make_available)
                    expected = _registration_snapshot(store, source_id)
                except Exception as error:
                    trace = transcript() or "(no provider subprocess reached)"
                    error.add_note(f"Synthetic provider trace:\n{trace}")
                    raise
                finally:
                    if window.dialog and window.dialog.isVisible():
                        window.dialog.reject()
                    window.close()
                    self.app.clipboard().clear()
                    self.app.processEvents()

            child = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--reopen-database", str(database), str(source_id)],
                                   cwd=ROOT, capture_output=True, timeout=20)
            self.assertEqual(child.returncode, 0, child.stderr.decode("utf-8", errors="replace"))
            reopened = json.loads(child.stdout)
            self.assertEqual(reopened, expected)
            self.assertEqual(reopened["state"], "approved")
            self.assertEqual(reopened["memo"], MEMO)
            self.assertEqual(reopened["images"], [_digest(data) for _, data in captures])
            self.assertEqual(reopened["attachment_files"], [["image", index, "copy", "available"] for index in range(2)])
            self.assertEqual(reopened["rows"], [list(row) for row in EXPECTED])
            self.assertEqual(reopened["links"], [[source_id], [source_id]])
            self.assertEqual(reopened["documents"], [[DOCUMENT["number"], DOCUMENT["sender"].replace(" ", ""), DOCUMENT["issued"]]] * 2)
            self.assertEqual(reopened["groups"], [{"sources": [source_id], "tasks": reopened["task_ids"]}])
            self.assertEqual(reopened["pending"], 0)
            self.assertEqual(len([event for event in events() if "pages" in event]), 1)

    def _register_from_dashboard(self, window, store, events, make_available):
        nav_action(window, "settings").trigger()
        show_settings_category(window, "ai")
        window.ai_settings.use_claude_button.click()
        nav_action(window, "dashboard").trigger()
        quick_input = window.findChild(QPushButton, "masthead.quickInput")
        quick_input.click()
        dialog = window.dialog
        self.assertTrue(dialog.isVisible())
        first = self._clipboard_capture(dialog, PAGES[0])
        source_id = dialog.source_id
        self.assertIsNotNone(source_id)
        self.assertEqual(store.source(source_id)["images"], [first])
        dialog.memo.setText(MEMO)
        second = self._clipboard_capture(dialog, PAGES[1])
        captures = [first, second]
        self.assertNotEqual(first, second)
        self.assertEqual(dialog.source_id, source_id)
        self.assertEqual(store.source(source_id)["images"], captures)
        self.assertEqual(store.source(source_id)["memo"], MEMO)
        self.assertEqual(store.source(source_id)["state"], "pending")
        self.assertEqual(len(store.sources()), 1)
        self.assertFalse(store.tasks())
        self.assertEqual(dialog.preview.count(), 2)

        self._click_and_wait(dialog.analyze_button, dialog.analysis_changed, lambda: dialog.attempt is None,
                             dialog.message.text)
        dialog.show()  # reopened after the background failure
        self.assertEqual(events(), [{"auth": "signed-out"}])
        self.assertIn("로그인", dialog.message.text())
        self.assertTrue(dialog.connection_button.isVisible())
        self.assertTrue(dialog.manual.isEnabled())
        self.assertTrue(store.source(source_id)["failed"])
        self.assertEqual(store.source(source_id)["state"], "pending")
        self.assertFalse(store.tasks())

        dialog.connection_button.click()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(window.section, "설정")
        self.assertEqual(settings_category(window), "ai")
        self.assertTrue(window.input_return.isVisible())
        make_available()
        self._click_and_wait(window.ai_settings.claude_check, window.ai_settings.connection_checked,
                             window.ai_settings.claude_check.isEnabled, window.ai_settings.claude_status.text)
        self.assertIn("로그인 확인", window.ai_settings.claude_status.text())
        window.input_return.click()
        dialog = window.dialog
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.source_id, source_id)
        self.assertEqual(dialog.memo.text(), MEMO)
        self.assertEqual(dialog.preview.count(), 2)
        self.assertEqual(store.source(source_id)["images"], captures)
        self.assertEqual(events(), [{"auth": "signed-out"}, {"auth": "signed-in"}])
        self.assertTrue(dialog.analyze_button.isVisible())
        self.assertTrue(dialog.analyze_button.isEnabled())
        self.assertIsNone(dialog.attempt)

        self._click_and_wait(dialog.analyze_button, dialog.analysis_changed, lambda: dialog.attempt is None,
                             dialog.message.text)
        self.assertEqual(events()[-1], {"memo": MEMO, "pages": [_digest(data) for _, data in captures]})
        self.assertEqual(store.source(source_id)["state"], "ready", dialog.message.text())
        self.assertFalse(store.tasks())
        self.assertEqual(dialog.results.count(), 2)

        def confirm_document(modal):
            fields = modal.findChildren(QLineEdit, options=Qt.FindChildOption.FindDirectChildrenOnly)
            self.assertEqual([field.text() for field in fields], [DOCUMENT[key] for key in ("number", "sender", "issued")])
            save = next(button for button in modal.findChildren(QPushButton) if button.text() == "공문 정보 확인")
            save.click()
            modal.reject()

        self._act_on_modals(dialog.inspect_button, [("원본·공문 정보", confirm_document)])
        for index, (title, day, _, _) in enumerate(EXPECTED):
            row = dialog.results.item(index)
            self.assertIn(title, row.text())
            self.assertIn(day, row.text())
            self.assertIn("원문 확인 필요", row.text())
            row.setCheckState(Qt.CheckState.Checked)
        dialog.approve_button.click()
        self.assertIn("날짜 확인", dialog.message.text())
        self.assertFalse(store.tasks())
        for index, (_, day, _, _) in enumerate(EXPECTED):
            dialog.results.setCurrentRow(index)
            self._act_on_modals(dialog.check_date, [("날짜 확인", lambda modal, value=day: self._confirm_date(modal, value))])
            self.assertIn("사용자 확인", dialog.results.item(index).text())

        def approve_choice(modal, choice):
            for title, day, _, _ in EXPECTED:
                self.assertIn(title, modal.text())
                self.assertIn(day, modal.text())
            self.assertEqual(modal.defaultButton(), modal.button(QMessageBox.StandardButton.No))
            modal.button(choice).click()

        self._act_on_modals(dialog.approve_button, [("선택 업무 등록", lambda modal: approve_choice(modal, QMessageBox.StandardButton.No))])
        self.assertFalse(store.tasks())
        self._act_on_modals(dialog.approve_button, [
            ("선택 업무 등록", lambda modal: approve_choice(modal, QMessageBox.StandardButton.Yes)),
            *(("마감 시각·조건·분류 확인", lambda modal, c=clock, name=category: self._choose_details(modal, c, name))
              for _, _, clock, category in EXPECTED),
        ])
        self.assertFalse(dialog.isVisible())
        self._act_on_modals(dialog.approve_button, [])
        self.assertEqual(len(store.tasks()), 2)
        return source_id, captures


if __name__ == "__main__":
    unittest.main()
