"""Startup loading window: both editions paint, steps and finish work, the opt-out and --snapshot skip it."""
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from schedule_helper import edition, qt_splash, theme
from schedule_helper.qt_splash import StartupSplash

APP = QApplication.instance() or QApplication([])
EDITIONS = (edition.STANDARD, edition.CHORONG)


def _pump(until, seconds=5.0):
    end = time.monotonic() + seconds
    while not until() and time.monotonic() < end:
        APP.processEvents()
        time.sleep(0.005)
    return until()


class StartupSplashTests(unittest.TestCase):
    def setUp(self):
        self._edition = os.environ.get("SCHEDULEHELPER_EDITION")
        os.environ["SCHEDULEHELPER_EDITION"] = edition.CHORONG  # so the Chorong theme can be selected
        os.environ["SCHEDULEHELPER_SPLASH_QT"] = "1"  # these check the Qt widget; Windows would draw a native window
        theme.select("standard", "light")

    def tearDown(self):
        qt_splash.dispose()
        os.environ.pop("SCHEDULEHELPER_NO_SPLASH", None)
        os.environ.pop("SCHEDULEHELPER_SPLASH_QT", None)
        if self._edition is None:
            os.environ.pop("SCHEDULEHELPER_EDITION", None)
        else:
            os.environ["SCHEDULEHELPER_EDITION"] = self._edition
        theme.select("standard", "light")

    def test_both_editions_construct_with_identity(self):
        for name in EDITIONS:
            splash = StartupSplash(name)
            self.addCleanup(splash.dispose)
            self.assertEqual(splash.objectName(), "StartupSplash")
            self.assertEqual(splash.windowTitle(), "업무 비서 시작 중")
            self.assertFalse(splash.chorong, "the look follows the theme, not the edition")

    def test_the_sparkly_look_belongs_to_the_chorong_theme_only(self):
        for key in theme.available(edition.CHORONG):
            for mode in ("light", "dark"):
                theme.select(key, mode)
                for name in EDITIONS:
                    splash = StartupSplash(name)
                    self.addCleanup(splash.dispose)
                    self.assertEqual(splash.chorong, key == "chorong", (key, mode, name))

    def test_clean_look_uses_the_theme_colours(self):
        def centre(key, mode):
            theme.select(key, mode)
            splash = StartupSplash(edition.STANDARD)
            self.addCleanup(splash.dispose)
            splash.freeze(0.0)
            image = QImage(splash.size(), QImage.Format_ARGB32_Premultiplied)
            image.fill(0)
            splash.render(image)
            return image.pixelColor(30 + qt_splash.MARGIN, 150 + qt_splash.MARGIN).name()  # card surface, off the text

        self.assertEqual(centre("standard", "light"), theme.TABLES["standard"]["light"]["surface"])
        self.assertEqual(centre("forest", "dark"), theme.TABLES["forest"]["dark"]["surface"])
        self.assertEqual(centre("sunset", "dark"), theme.TABLES["sunset"]["dark"]["surface"])

    def test_show_step_updates_text(self):
        splash = StartupSplash(edition.STANDARD)
        self.addCleanup(splash.dispose)
        splash.start()
        splash.show_step("업무 목록을 불러오는 중…")
        self.assertEqual(splash.text, "업무 목록을 불러오는 중…")
        self.assertTrue(splash.isVisible())
        self.assertTrue(splash.windowFlags() & Qt.WindowDoesNotAcceptFocus)
        self.assertTrue(splash.testAttribute(Qt.WA_ShowWithoutActivating))

    def test_finish_closes_after_timers_run(self):
        for name in EDITIONS:
            splash = StartupSplash(name)
            splash.HOLD, splash.FADE = 0.05, 0.05
            done = []
            splash.start()
            splash.finish(lambda: done.append(True))
            self.assertEqual(splash.text, "준비가 끝났습니다")
            self.assertTrue(_pump(lambda: not splash.isVisible()))
            self.assertEqual(done, [True])

    def test_dispose_without_finish_closes_and_is_repeatable(self):
        splash = StartupSplash(edition.CHORONG)
        splash.start()
        splash.dispose()
        splash.dispose()
        self.assertFalse(splash.isVisible())

    def test_suspend_hides_and_restores(self):
        splash = StartupSplash(edition.STANDARD)
        self.addCleanup(splash.dispose)
        splash.start()
        with splash.suspend():
            self.assertFalse(splash.isVisible())
        self.assertTrue(splash.isVisible())
        splash.dispose()
        with splash.suspend():
            pass
        self.assertFalse(splash.isVisible())

    def test_paint_every_edition_at_several_times(self):
        for name, key, mode in ((edition.STANDARD, "standard", "light"), (edition.CHORONG, "chorong", "light"),
                                (edition.STANDARD, "forest", "dark"), (edition.CHORONG, "chorong", "dark")):
            theme.select(key, mode)
            splash = StartupSplash(name)
            self.addCleanup(splash.dispose)
            splash.show_step("패널과 알림을 켜는 중…")
            for seconds in (0.0, 0.4, 1.3, 7.7):
                splash.freeze(seconds)
                image = QImage(splash.size(), QImage.Format_ARGB32_Premultiplied)
                image.fill(0)
                splash.render(image)
                self.assertNotEqual(image.pixelColor(splash.width() // 2, splash.height() // 2).alpha(), 0)
            splash.finish()
            splash._done_at = 1.0
            for seconds in (1.1, 1.4, 1.9):
                splash.freeze(seconds)
                splash.render(image)

    def test_no_splash_env_is_respected(self):
        os.environ["SCHEDULEHELPER_NO_SPLASH"] = "1"
        self.assertIsNone(qt_splash.start())
        self.assertIsNone(qt_splash.current())
        qt_splash.step("ignored")
        done = []
        qt_splash.finish(lambda: done.append(1))  # helpers stay no-ops; callbacks still run
        self.assertEqual(done, [1])
        with qt_splash.suspended():
            pass

    def test_module_start_and_when_closed(self):
        splash = qt_splash.start(edition.CHORONG)
        self.assertIs(qt_splash.current(), splash)
        qt_splash.step("업무 목록을 불러오는 중…")
        seen = []
        qt_splash.when_closed(lambda: seen.append(1))
        qt_splash.dispose()
        self.assertTrue(_pump(lambda: seen))
        self.assertIsNone(qt_splash.current())


class _FakeWin32:
    """Stands in for the user32/gdi32 calls so the frame thread can run off Windows."""

    def __init__(self):
        self.frames, self.events, self.threads = [], [], set()

    def create_window(self, class_name, title):
        self.events.append(("create", title))
        return 1

    def present(self, hwnd, image, opacity):
        self.threads.add(threading.current_thread().name)
        self.frames.append((time.perf_counter(), image.size(), opacity))

    def show(self, hwnd):
        self.events.append(("show",))

    def hide(self, hwnd):
        self.events.append(("hide",))

    def pump(self):
        pass

    def wake(self, hwnd):
        pass

    def wait(self, seconds):
        time.sleep(seconds)

    def destroy(self, hwnd, class_name):
        self.events.append(("destroy",))


class NativeFrameThreadTests(unittest.TestCase):
    """The Windows loading window draws on its own thread: the ring keeps turning while the Qt thread is busy."""

    def setUp(self):
        os.environ.pop("SCHEDULEHELPER_SPLASH_QT", None)
        theme.select("standard", "light")
        self.fake = _FakeWin32()
        patches = [mock.patch.object(qt_splash.sys, "platform", "win32"),
                   mock.patch.object(qt_splash, "_Win32", lambda: self.fake)]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(qt_splash.dispose)

    def test_frames_keep_coming_while_the_qt_thread_is_blocked(self):
        splash = qt_splash.start(edition.STANDARD)
        self.assertIsNotNone(splash._native)
        self.assertFalse(splash.isVisible(), "the Qt widget itself stays hidden; the native window shows")
        self.assertTrue(splash.shown())
        time.sleep(0.05)
        before = len(self.fake.frames)
        time.sleep(0.6)  # the Qt event loop does not run here, as while the main window is being built
        during = self.fake.frames[before:]
        self.assertGreaterEqual(len(during), 15, "the ring must keep moving while the Qt thread is busy")
        self.assertEqual(self.fake.threads, {"startup-splash"})
        self.assertIn(("show",), self.fake.events)
        self.assertEqual(during[-1][1], splash._shadow.size())

    def test_suspend_finish_and_dispose(self):
        splash = qt_splash.start(edition.STANDARD)
        self.assertTrue(_pump(lambda: ("show",) in self.fake.events, 2))
        with qt_splash.suspended():
            self.assertFalse(splash.shown())
            self.assertTrue(_pump(lambda: ("hide",) in self.fake.events, 2))
        self.assertTrue(splash.shown())
        closed = []
        qt_splash.finish(lambda: closed.append(1))
        self.assertTrue(_pump(lambda: closed, 5), "fade ends and the callback runs on the Qt thread")
        self.assertIn(("destroy",), self.fake.events)
        self.assertLess(min(opacity for _t, _s, opacity in self.fake.frames), 1.0, "it fades out")
        self.assertFalse(splash._native._thread.is_alive())

    def test_a_failing_frame_thread_falls_back_to_the_qt_widget(self):
        def broken(hwnd, image, opacity):
            raise OSError("UpdateLayeredWindow failed")

        self.fake.present = broken
        splash = qt_splash.start(edition.STANDARD)
        self.assertTrue(_pump(lambda: splash.isVisible(), 3))
        self.assertIsNone(splash._native)

    def test_no_native_window_when_creation_fails(self):
        def refuse(class_name, title):
            raise OSError("CreateWindowExW failed")

        self.fake.create_window = refuse
        splash = qt_splash.start(edition.STANDARD)
        self.assertIsNone(splash._native)
        self.assertTrue(splash.isVisible())


class MainIntegrationTests(unittest.TestCase):
    def test_snapshot_never_creates_the_splash(self):
        code = (
            "import sys\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            "from schedule_helper import qt_splash, desktop\n"
            "def boom(*a, **k): raise AssertionError('splash started')\n"
            "qt_splash.StartupSplash.__init__ = boom\n"
            "from pathlib import Path\n"
            "db = Path(sys.argv[1]) / 'fixture.db'\n"
            "desktop.DesktopStore(db)\n"
            "sys.exit(desktop.main(['--snapshot', 'dashboard', '--db', str(db), '--output', str(Path(sys.argv[1]) / 'o.png')]))\n"
        )
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run([sys.executable, "-c", code, folder], capture_output=True, text=True, timeout=120,
                                    env=dict(os.environ, QT_QPA_PLATFORM="offscreen", LOCALAPPDATA=folder, HOME=folder))
            self.assertEqual(result.returncode, 0, result.stderr[-800:])
            self.assertTrue((Path(folder) / "o.png").exists())

    def test_main_closes_splash_when_startup_raises(self):
        from schedule_helper import desktop

        class Stop(Exception):
            pass

        def fail(argv):
            raise Stop

        original = desktop._run
        desktop._run = fail
        try:
            splash = qt_splash.start(edition.STANDARD)  # as _run would have started it before failing
            with self.assertRaises(Stop):
                desktop.main([])
            self.assertFalse(splash.shown())
            self.assertIsNone(qt_splash.current())
        finally:
            desktop._run = original


if __name__ == "__main__":
    unittest.main()
