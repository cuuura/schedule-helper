import os
import sys
import tempfile
import unittest
import uuid
import json
from pathlib import Path
from contextlib import ExitStack
from threading import Event
from time import monotonic
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QInputDialog, QPlainTextEdit, QPushButton
    from PySide6.QtTest import QTest
except ModuleNotFoundError:
    qt_voice = None
else:
    from schedule_helper import qt_voice


@unittest.skipIf(qt_voice is None, "PySide6 is not installed")
class VoiceInstallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_frozen_portable_cannot_open_installed_microphone_helper(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            alias = root / "Microsoft" / "WindowsApps" / "ScheduleHelperKoreanVoice.exe"
            alias.parent.mkdir(parents=True)
            alias.touch()
            installed, portable = root / "Installed.exe", root / "Portable.exe"
            installed.touch()
            portable.touch()
            with patch.dict(os.environ, {"LOCALAPPDATA": folder}), \
                    patch.object(sys, "platform", "win32"), patch.object(sys, "frozen", True, create=True), \
                    patch.object(sys, "executable", str(portable)), \
                    patch.object(qt_voice, "_registered_executable", return_value=str(installed)), \
                    patch.object(qt_voice, "_windows_api") as api:
                voice = qt_voice.VoiceInputController(lambda: None)
                controls = voice.controls(lambda _: None, lambda: True)
                action = controls.findChild(QPushButton)
                self.assertEqual(action.text(), "음성 · 설치형 전용")
                self.assertFalse(action.isEnabled())
                self.assertIsNone(voice.alias)
                voice.trigger("A")
                self.assertIsNone(voice.session)
                api.assert_not_called()
                voice.close()

    def test_frozen_installer_path_can_offer_voice_only_after_opt_in(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            alias = root / "Microsoft" / "WindowsApps" / "ScheduleHelperKoreanVoice.exe"
            alias.parent.mkdir(parents=True)
            alias.touch()
            executable = root / "ScheduleHelper.exe"
            executable.touch()
            with patch.dict(os.environ, {"LOCALAPPDATA": folder}), \
                    patch.object(sys, "platform", "win32"), patch.object(sys, "frozen", True, create=True), \
                    patch.object(sys, "executable", str(executable)), \
                    patch.object(qt_voice, "_registered_executable", return_value=str(executable)), \
                    patch.object(qt_voice, "_windows_api", return_value=(object(), object(), object())):
                voice = qt_voice.VoiceInputController(lambda: None)
                controls = voice.controls(lambda _: None, lambda: True)
                self.assertTrue(controls.findChild(QPushButton).isEnabled())
                self.assertFalse(voice.opted_in)
                self.assertEqual(voice.alias, alias)
                voice.trigger("A")
                self.assertIsNone(voice.session)
                voice.close()

    @unittest.skipUnless(sys.platform == "win32", "Windows named pipe and package identity")
    def test_unpackaged_pipe_peer_cannot_authenticate_as_signed_helper(self):
        kernel, security, _ = qt_voice._windows_api()
        session = uuid.uuid4().hex
        pipe = qt_voice._Pipe(kernel, security, session)
        try:
            self.assertFalse(pipe.connect())
            with open(rf"\\.\pipe\ScheduleHelperVoice-{session}", "r+b", buffering=0) as client:
                self.assertTrue(pipe.connect())
                prefix = qt_voice._PACKAGE_PREFIX
                suffix = qt_voice._PUBLISHER_SUFFIX
                claim = prefix + "1.0.0.0_x64_" + suffix
                client.write(f"HELLO\t{claim}\n".encode())
                self.assertEqual(pipe.read(), "HELLO\t" + claim)
                self.assertFalse(pipe.validate_helper(claim))
        finally:
            pipe.close()


@unittest.skipIf(qt_voice is None, "PySide6 is not installed")
class VoiceCorrectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.qt_input import QuickInput

        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.store = self.stack.enter_context(DesktopStore(root / "voice.sqlite3"))
        self.dialog_type = QuickInput

    def dialog(self, ident=None):
        dialog = self.dialog_type(self.store, source_id=ident)
        dialog.show()
        self.addCleanup(dialog.close)
        return dialog

    def test_corrects_only_selected_saved_utterance_after_reopening(self):
        document = {"file_name": "다른 문서.txt", "data": b"document", "status": "extracted",
                    "extracted_text": "첨부 문서 본문", "detail": ""}
        ident = self.store.create_source("같은 문장 📝", memo="자료 메모", documents=[document])
        other = self.store.create_source("다른 자료")
        original = self.dialog(ident)
        original.receive_voice("같은 문장 📝")
        original.receive_voice("두 번째 받아쓰기")
        self.assertEqual(self.store.source(ident)["input"], "같은 문장 📝\n\n같은 문장 📝\n\n두 번째 받아쓰기")
        original.close()
        reopened = self.dialog(ident)
        with patch.object(QInputDialog, "getItem", return_value=("받아쓰기 1", True)), \
                patch.object(QInputDialog, "getMultiLineText", return_value=("길이가 다른 교정 문장", True)):
            reopened.edit_voice()
        saved = self.store.source(ident)
        self.assertEqual(saved["input"], "같은 문장 📝\n\n길이가 다른 교정 문장\n\n두 번째 받아쓰기")
        self.assertEqual(saved["memo"], "자료 메모")
        self.assertEqual(saved["documents"][0]["extracted_text"], "첨부 문서 본문")
        self.assertEqual(self.store.source(other)["input"], "다른 자료")
        with patch.object(QInputDialog, "getItem", return_value=("받아쓰기 2", True)), \
                patch.object(QInputDialog, "getMultiLineText", return_value=("두 번째 교정", True)):
            reopened.edit_voice()
        self.assertEqual(self.store.source(ident)["input"], "같은 문장 📝\n\n길이가 다른 교정 문장\n\n두 번째 교정")

    def test_correction_cannot_overwrite_a_receipt_saved_while_dialog_is_open(self):
        dialog = self.dialog()
        dialog.receive_voice("받아쓴 원문")
        saved = self.store.source(dialog.source_id)

        def late_receipt(*_):
            self.assertTrue(self.store.save_receipt(dialog.source_id, '{"tasks":[]}', saved["revision"]))
            return "저장할 수 없는 교정", True

        with patch.object(QInputDialog, "getMultiLineText", side_effect=late_receipt):
            dialog.edit_voice()
        after = self.store.source(dialog.source_id)
        self.assertEqual(after["input"], saved["input"])
        self.assertEqual(after["revision"], saved["revision"])
        self.assertTrue(after["has_receipt"])

    def test_stale_edit_cannot_replace_speech_after_another_authorized_append(self):
        dialog = self.dialog()
        dialog.receive_voice("받아쓴 원문")
        saved = self.store.source(dialog.source_id)

        def change_source(*_):
            self.store.append_source(dialog.source_id, "추가한 본문")
            return "오래된 입력에서 바꾼 문장", True

        with patch.object(QInputDialog, "getMultiLineText", side_effect=change_source):
            dialog.edit_voice()
        after = self.store.source(dialog.source_id)
        self.assertEqual(after["input"], "받아쓴 원문\n\n추가한 본문")
        self.assertEqual(after["revision"], saved["revision"] + 1)

    def test_native_correction_editor_saves_multiline_korean_text(self):
        dialog = self.dialog()
        dialog.receive_voice("받아쓴 원문")
        displayed = []

        def use_editor():
            modal = self.app.activeModalWidget()
            if modal is not None:
                try:
                    editor = modal.findChild(QPlainTextEdit)
                    if editor is not None:
                        displayed.append(editor.toPlainText())
                        editor.setPlainText("교정한 한글\n두 번째 줄")
                finally:
                    modal.accept()

        QTimer.singleShot(0, use_editor)
        dialog.voice_correction.click()
        self.assertEqual(displayed, ["받아쓴 원문"])
        self.assertEqual(self.store.source(dialog.source_id)["input"], "교정한 한글\n두 번째 줄")

    def test_finished_transcript_stays_bound_to_the_capture_target(self):
        dialog = self.dialog()
        voice = qt_voice.VoiceInputController(lambda: None)
        self.addCleanup(voice.close)
        target = (dialog, dialog.receive_voice, lambda: False)
        voice.target = target
        voice.session = qt_voice._Session("A", target)
        voice._finish(voice.session, "합성 응답", "도착한 받아쓰기")
        self.assertEqual(self.store.source(dialog.source_id)["input"], "도착한 받아쓰기")
        following = self.dialog()
        voice.session = qt_voice._Session("A", target)
        voice.target = (following, following.receive_voice, lambda: True)
        voice._finish(voice.session, "합성 응답", "다른 대상에 저장하면 안 되는 문장")
        self.assertIsNone(following.source_id)
        self.assertEqual(self.store.source(dialog.source_id)["input"], "도착한 받아쓰기")

    def test_analysis_cancel_unlocks_correction_and_retry_uses_new_revision(self):
        self.store.set_setting("ai_engine", "claude-code")
        dialog = self.dialog()
        dialog.receive_voice("받아쓴 문장")
        ident = dialog.source_id
        before = self.store.source(ident)["revision"]
        started, release = Event(), Event()
        payloads = []

        def wait_for(predicate):
            finish = monotonic() + 5
            while not predicate() and monotonic() < finish:
                QTest.qWait(10)
            self.assertTrue(predicate())

        def engine(body, images, *, cancel):
            payloads.append(json.loads(body)["materials"])
            started.set()
            release.wait(5)
            return '{"tasks":[]}'

        dialog.engine = engine
        try:
            dialog.start()
            wait_for(started.is_set)
            self.assertFalse(dialog.voice_correction.isEnabled())
            dialog.cancel_analysis()
            with patch.object(QInputDialog, "getMultiLineText") as edit:
                dialog.edit_voice()
                edit.assert_not_called()
            dialog.receive_voice("나중에 도착한 받아쓰기")
            self.assertEqual(self.store.source(ident)["input"], "받아쓴 문장")
            self.assertIn("나중에 도착한 받아쓰기", [item["input"] for item in self.store.sources() if item["id"] != ident])
            release.set()
            wait_for(lambda: dialog.attempt is None)
            self.assertFalse(self.store.source(ident)["has_receipt"])
            with patch.object(QInputDialog, "getMultiLineText", return_value=("새로 교정한 문장", True)):
                dialog.voice_correction.click()
            self.assertEqual(self.store.source(ident)["revision"], before + 1)
            self.assertFalse(self.store.save_receipt(ident, '{"tasks":[]}', before))
            dialog.start()
            wait_for(lambda: len(payloads) == 2 and dialog.attempt is None)
            self.assertEqual(payloads, [["받아쓴 문장"], ["새로 교정한 문장"]])
        finally:
            release.set()
