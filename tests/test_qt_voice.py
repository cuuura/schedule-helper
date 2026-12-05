import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtWidgets import QApplication, QPushButton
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
