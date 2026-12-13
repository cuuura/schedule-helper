"""AI 연결 마법사 ① 설치 (flows 47): the install fallback chain against FAKE failures only.

Nothing here installs, uninstalls or touches the real Claude, ChatGPT/Codex or winget:
- ``winget`` is a tiny stub program (compiled from the source below when the .NET ``csc.exe`` exists) that is the only ``winget`` on
  the PATH of the test process, so ``agent_registration`` runs a REAL process that is missing, exits with an error code, or hangs;
- the official-installer download is a fake downloader, or the real ``urllib`` download pointed at a dead proxy (``HTTPS_PROXY`` set
  for this process only);
- the wizard (``AgentSetupWizard``) is driven through a backend whose ``install`` calls the real ``run_install`` and whose
  ``detect`` says "not installed"; every other backend call is the ``PreviewBackend`` fake (no registration, no launching).
Each test asserts the exact winget command lines the stub received and that the wizard advances to the next row with the right words.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from schedule_helper import agent_registration as reg

CSC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
STUB_SOURCE = r"""
using System;
using System.Diagnostics;
using System.IO;
using System.Threading;
class Program {
    static int Main(string[] args) {
        string log = Environment.GetEnvironmentVariable("STUB_WINGET_LOG");
        if (log != null) File.AppendAllText(log, "pid " + Process.GetCurrentProcess().Id + " | " + string.Join(" ", args) + "\n");
        if (args.Length > 0 && args[0] == "--version") {
            string version = Environment.GetEnvironmentVariable("STUB_WINGET_VERSION_EXIT");
            if (!string.IsNullOrEmpty(version) && version != "0") return int.Parse(version);
            Console.WriteLine("v1.0-stub");
            return 0;
        }
        string mode = Environment.GetEnvironmentVariable("STUB_WINGET_MODE") ?? "fail";
        if (mode == "hang") { Thread.Sleep(600000); return 0; }
        Console.Error.WriteLine("stub winget: simulated failure");
        return unchecked((int)uint.Parse(Environment.GetEnvironmentVariable("STUB_WINGET_EXIT") ?? "2316632081"));
    }
}
"""
CODE_11 = str(0x8A150011)        # an arbitrary winget failure (no applicable installer)
CODE_ALREADY = str(0x8A150061)   # winget: already installed (counts as success)
SYSTEM32 = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32")


def fake_download_failure(url, dest, timeout):
    raise ConnectionRefusedError("[WinError 10061] fake: the connection was refused")


def fake_download_unsigned(url, dest, timeout):
    Path(dest).write_bytes(b"MZ not a signed installer")


class StubWinget(unittest.TestCase):
    """A PATH that holds a stub ``winget.exe`` (or no winget at all) and nothing of the real profile."""

    stub_dir = None

    @classmethod
    def setUpClass(cls):
        if sys.platform != "win32" or not CSC.is_file():
            raise unittest.SkipTest("needs Windows and the .NET Framework csc.exe to build the winget stub")
        cls.stub_dir = Path(tempfile.mkdtemp(prefix="sh-winget-stub-"))
        source = cls.stub_dir / "stub.cs"
        source.write_text(STUB_SOURCE, encoding="utf-8")
        built = subprocess.run([str(CSC), "/nologo", "/target:exe", f"/out:{cls.stub_dir / 'winget.exe'}", str(source)],
                               capture_output=True, text=True, timeout=120, cwd=str(cls.stub_dir))
        if built.returncode != 0 or not (cls.stub_dir / "winget.exe").is_file():
            shutil.rmtree(cls.stub_dir, ignore_errors=True)
            raise unittest.SkipTest("could not build the winget stub: " + (built.stdout + built.stderr)[:300])

    @classmethod
    def tearDownClass(cls):
        if cls.stub_dir is not None:
            shutil.rmtree(cls.stub_dir, ignore_errors=True)

    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="sh-chain-"))
        self.addCleanup(shutil.rmtree, self.work, ignore_errors=True)
        self.log = self.work / "winget.log"
        profile = self.work / "profile"
        (profile / "local").mkdir(parents=True)
        (profile / "roam").mkdir()
        self.env = mock.patch.dict(os.environ, {
            "PATH": f"{self.stub_dir}{os.pathsep}{SYSTEM32}", "STUB_WINGET_LOG": str(self.log), "STUB_WINGET_MODE": "fail",
            "STUB_WINGET_EXIT": CODE_11, "STUB_WINGET_VERSION_EXIT": "0",
            # nothing of the real profile can be reached through the environment
            "LOCALAPPDATA": str(profile / "local"), "APPDATA": str(profile / "roam"), "USERPROFILE": str(profile),
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "NO_PROXY"):
            os.environ.pop(name, None)

    def without_winget(self):
        os.environ["PATH"] = SYSTEM32  # the stub directory is gone: ``winget`` cannot be found

    def calls(self):
        """The command lines the stub received (its own ``--version`` probes included), without the process ids."""
        if not self.log.exists():
            return []
        return [line.split(" | ", 1)[1] for line in self.log.read_text(encoding="utf-8").splitlines()]

    def installs(self):
        return [call for call in self.calls() if call.startswith("install")]


class RunInstallTests(StubWinget):
    """``agent_registration`` against a real stub process (no Qt)."""

    def test_the_stub_is_the_only_winget_the_process_can_see(self):
        self.assertTrue(reg.winget_available())
        self.assertEqual(Path(shutil.which("winget")).parent, self.stub_dir)
        self.without_winget()
        self.assertIsNone(shutil.which("winget"))

    def test_winget_missing_is_reported_without_an_install_attempt(self):
        self.without_winget()
        self.assertFalse(reg.winget_available())
        result = reg.run_install("claude_desktop", 1)
        self.assertEqual((result.ok, result.exit_code, result.timed_out), (False, None, False))
        self.assertEqual(result.message_ko, "winget을 실행하지 못했습니다")
        self.assertEqual(self.calls(), [])

    def test_a_broken_winget_version_probe_means_unavailable(self):
        os.environ["STUB_WINGET_VERSION_EXIT"] = "7"
        self.assertFalse(reg.winget_available())

    def test_a_failing_exit_code_keeps_the_code_and_the_output_tail(self):
        for target, step, expected in (
                ("claude_desktop", 1, "install --id Anthropic.Claude -e --silent --accept-package-agreements --accept-source-agreements --disable-interactivity"),
                ("codex", 1, "install --id OpenAI.ChatGPT -e --silent --accept-package-agreements --accept-source-agreements --disable-interactivity"),
                ("codex", 2, "install --id 9PLM9XGG6VKS -s msstore --silent --accept-package-agreements --accept-source-agreements --disable-interactivity")):
            result = reg.run_install(target, step, timeout=60)
            self.assertEqual((result.ok, result.timed_out, result.exit_code), (False, False, int(CODE_11)), (target, step))
            self.assertIn("simulated failure", result.tail)
            self.assertIn("종료 코드", result.message_ko)
            self.assertEqual(self.installs()[-1], expected)

    def test_already_installed_counts_as_success(self):
        os.environ["STUB_WINGET_EXIT"] = CODE_ALREADY
        self.assertTrue(reg.run_install("claude_desktop", 1, timeout=60).ok)
        os.environ["STUB_WINGET_EXIT"] = "0"
        self.assertTrue(reg.run_install("codex", 1, timeout=60).ok)

    def test_a_hanging_winget_times_out_and_its_process_tree_is_killed(self):
        os.environ["STUB_WINGET_MODE"] = "hang"
        started = time.monotonic()
        result = reg.run_install("claude_desktop", 1, timeout=2)
        self.assertLess(time.monotonic() - started, 30)
        self.assertEqual((result.ok, result.timed_out), (False, True))
        self.assertEqual(result.message_ko, "설치가 시간 안에 끝나지 않았습니다")
        pid = int(self.log.read_text(encoding="utf-8").splitlines()[-1].split()[1])
        time.sleep(0.5)
        listing = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, timeout=30).stdout
        self.assertNotIn("winget.exe", listing)

    def test_cancelling_kills_the_stub_and_reports_cancelled(self):
        import threading

        os.environ["STUB_WINGET_MODE"] = "hang"
        cancel = threading.Event()
        threading.Timer(1.0, cancel.set).start()
        result = reg.run_install("claude_desktop", 1, timeout=60, cancel=cancel)
        self.assertEqual((result.ok, result.cancelled), (False, True))

    def test_a_failing_direct_download_is_a_failure_with_the_reason_in_the_detail(self):
        result = reg.run_install("claude_desktop", 2, timeout=30, downloader=fake_download_failure, work_dir=self.work / "dl")
        self.assertEqual((result.ok, result.exit_code), (False, None))
        self.assertEqual(result.message_ko, "설치 파일을 내려받지 못했습니다")
        self.assertIn("connection was refused", result.tail)
        self.assertEqual(self.calls(), [])  # no winget, and no installer was started

    def test_a_dead_proxy_makes_the_real_download_fail(self):
        os.environ["HTTPS_PROXY"] = "http://127.0.0.1:9"  # nothing listens on the discard port: for this process only
        started = time.monotonic()
        result = reg.run_install("claude_desktop", 2, timeout=30, work_dir=self.work / "dl")
        self.assertLess(time.monotonic() - started, 30)
        self.assertEqual((result.ok, result.message_ko), (False, "설치 파일을 내려받지 못했습니다"))
        self.assertTrue(result.tail)
        self.assertFalse((self.work / "dl" / "ClaudeSetup.exe").exists())

    def test_an_unsigned_download_is_deleted_and_never_run(self):
        result = reg.run_install("claude_desktop", 2, timeout=60, downloader=fake_download_unsigned, work_dir=self.work / "dl")
        self.assertEqual((result.ok, result.message_ko), (False, "설치 파일의 서명을 확인하지 못해 실행하지 않았습니다"))
        self.assertFalse((self.work / "dl" / "ClaudeSetup.exe").exists())

    def test_codex_has_no_direct_download_step(self):
        result = reg.run_install("codex", 2 + 1)
        self.assertEqual((result.ok, result.message_ko), (False, "이 단계는 자동 설치를 지원하지 않습니다"))


try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover
    QApplication = None


class MemStore:
    def __init__(self):
        self.settings = {}

    def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    def set_setting(self, key, value):
        self.settings[key] = value


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class WizardChainTests(StubWinget):
    """The wizard's rows over the real install functions: what the user reads when each fallback fails."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from schedule_helper.desktop import apply_theme

        cls.app = QApplication.instance() or QApplication(["install-chain", "-platform", "offscreen"])
        apply_theme(cls.app)

    def setUp(self):
        super().setUp()
        from schedule_helper import qt_agent_connection as m

        self.m = m
        m._INSTALL_JOBS.clear()
        self.addCleanup(m._INSTALL_JOBS.clear)
        self.wizards = []
        self.addCleanup(lambda: [w.close() or w.deleteLater() for w in self.wizards])
        self.opened = []

    def backend(self, **kwargs):
        m, test = self.m, self

        class Chain(m.PreviewBackend):
            """Real ``run_install`` (stub winget, fake or dead downloader); detection always says "not installed"."""

            timeout = kwargs.get("timeout", 60)
            downloader = kwargs.get("downloader")

            def install(self, target, step, cancel=None):
                self.calls.append(("install", target, step))
                return reg.run_install(target, step, timeout=self.timeout, downloader=self.downloader,
                                       work_dir=test.work / "dl", cancel=cancel)

        # the real winget probe, against the stub (or no) winget of this PATH
        backend = Chain(m.make_detection(winget=reg.winget_available()))
        return backend

    def wizard(self, target="claude_desktop", **kwargs):
        backend = self.backend(**kwargs)
        wizard = self.m.AgentSetupWizard(MemStore(), target, backend=backend, detection=backend.detection,
                                         runner=self.m.InlineRunner(), entry_check_ms=0)
        self.wizards.append(wizard)
        return wizard, backend

    def test_claude_winget_fails_then_the_download_fails_then_the_store_row(self):
        wizard, backend = self.wizard(downloader=fake_download_failure)
        rows = wizard.install_rows
        self.assertEqual(self.installs(), [
            "install --id Anthropic.Claude -e --silent --accept-package-agreements --accept-source-agreements --disable-interactivity"])
        self.assertEqual(rows[0].state, "failed")
        self.assertEqual(rows[0].reason.text(), "설치가 끝까지 진행되지 않았습니다")
        self.assertIn("0x8A150011", rows[0].detail.text())
        self.assertEqual(wizard._install_cursor, 1)
        self.assertTrue(rows[1].button.property("primary"))
        self.assertIn("다음 방법으로 이어서", wizard.install_hint.text())
        rows[1].button.click()
        self.assertEqual(rows[1].state, "failed")
        self.assertEqual(rows[1].reason.text(), "설치 파일을 내려받지 못했습니다")
        self.assertEqual(wizard._install_cursor, 2)
        self.assertTrue(rows[2].button.property("primary"))
        self.assertEqual(len(self.installs()), 1)  # the download row never went back to winget
        rows[2].button.click()
        self.assertIn(reg.store_uri("claude_desktop"), backend.opened)
        rows[3].button.click()
        self.assertIn("https://claude.com/download", backend.opened)
        self.assertEqual(wizard.step, self.m.STEP_INSTALL)  # still on the install step: nothing was installed

    def test_claude_without_winget_starts_on_the_direct_download(self):
        self.without_winget()
        wizard, backend = self.wizard(downloader=fake_download_failure)
        rows = wizard.install_rows
        self.assertFalse(backend.detection.winget)
        self.assertEqual(rows[0].state, "failed")
        self.assertEqual(rows[0].reason.text(), "이 PC에서는 자동 설치를 쓸 수 없습니다")
        self.assertIn("winget", rows[0].detail.text())
        self.assertIn("자동 설치를 쓸 수 없어", wizard.install_hint.text())
        self.assertEqual(wizard._install_cursor, 1)
        self.assertEqual([c for c in backend.calls if c[0] == "install"], [])  # no auto install ran
        self.assertEqual(self.calls(), [])
        rows[1].button.click()
        self.assertEqual(rows[1].reason.text(), "설치 파일을 내려받지 못했습니다")
        self.assertEqual(wizard._install_cursor, 2)

    def test_a_dead_proxy_for_the_real_download_advances_to_the_store_row(self):
        self.without_winget()
        os.environ["HTTPS_PROXY"] = "http://127.0.0.1:9"
        wizard, _ = self.wizard()
        wizard.install_rows[1].button.click()
        self.assertEqual(wizard.install_rows[1].state, "failed")
        self.assertEqual(wizard.install_rows[1].reason.text(), "설치 파일을 내려받지 못했습니다")
        self.assertEqual(wizard._install_cursor, 2)
        self.assertTrue(wizard.install_rows[2].button.property("primary"))

    def test_a_winget_timeout_reads_as_too_slow_and_moves_on(self):
        os.environ["STUB_WINGET_MODE"] = "hang"
        wizard, _ = self.wizard(timeout=2, downloader=fake_download_failure)
        row = wizard.install_rows[0]
        self.assertEqual(row.state, "failed")
        self.assertEqual(row.reason.text(), "시간이 너무 오래 걸려 중단했습니다")
        self.assertEqual(wizard._install_cursor, 1)
        self.assertTrue(wizard.install_rows[1].button.property("primary"))

    def test_winget_ok_but_the_app_still_missing_falls_through(self):
        os.environ["STUB_WINGET_EXIT"] = "0"
        wizard, _ = self.wizard()
        row = wizard.install_rows[0]
        self.assertEqual(row.state, "failed")
        self.assertIn("앱을 찾지 못했습니다", row.reason.text())
        self.assertEqual(wizard._install_cursor, 1)

    def test_codex_both_winget_rows_fail_then_the_store_row_is_next(self):
        wizard, backend = self.wizard("codex")
        rows = wizard.install_rows
        self.assertEqual(rows[0].reason.text(), "설치가 끝까지 진행되지 않았습니다")
        self.assertEqual(wizard._install_cursor, 1)
        rows[1].button.click()
        self.assertEqual(rows[1].reason.text(), "설치가 끝까지 진행되지 않았습니다")
        self.assertIn("0x8A150011", rows[1].detail.text())
        self.assertEqual(wizard._install_cursor, 2)
        self.assertEqual(self.installs(), [
            "install --id OpenAI.ChatGPT -e --silent --accept-package-agreements --accept-source-agreements --disable-interactivity",
            "install --id 9PLM9XGG6VKS -s msstore --silent --accept-package-agreements --accept-source-agreements --disable-interactivity"])
        rows[2].button.click()
        self.assertIn(reg.store_uri("codex"), backend.opened)
        rows[3].button.click()
        self.assertIn("https://chatgpt.com/download", backend.opened)

    def test_codex_without_winget_skips_both_automatic_rows(self):
        self.without_winget()
        wizard, _ = self.wizard("codex")
        self.assertEqual([row.state for row in wizard.install_rows[:2]], ["failed", "failed"])
        self.assertEqual(wizard._install_cursor, 2)
        self.assertTrue(wizard.install_rows[2].button.property("primary"))
        self.assertEqual(self.calls(), [])

    def test_a_missing_winget_that_the_probe_missed_is_still_a_clear_row(self):
        """The probe said yes (a stub existed), then winget disappeared before the click: the row says it could not start."""
        wizard, backend = self.wizard(downloader=fake_download_failure)
        self.without_winget()
        wizard.install_rows[0].button.click()
        self.assertEqual(wizard.install_rows[0].reason.text(), "winget을 실행하지 못했습니다")
        self.assertEqual(wizard._install_cursor, 1)


if __name__ == "__main__":
    unittest.main()
