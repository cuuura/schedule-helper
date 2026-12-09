"""RC62 AI connection fixes: ES-01 one wizard, ES-02 approval only after re-registration, ES-21 shared install job."""
import threading
import unittest

from test_qt_agent_connection import Base, MemStore


class WizardAndApproval(Base):
    def test_es01_connect_guide_twice_reuses_the_open_wizard(self):
        made = []

        class Fake(self.m.QDialog):
            connection_changed = self.m.Signal()
            target = self.m.CLAUDE

        def factory(target, **options):
            dialog = Fake()
            dialog.target = target
            made.append(dialog)
            self.cleanup.append(dialog)
            return dialog
        page, _, _ = self.page(wizard_factory=factory)
        first = page.open_wizard(self.m.CLAUDE)
        self.assertTrue(first.isVisible())
        again = page.open_wizard(self.m.CLAUDE)
        self.assertIs(again, first)
        self.assertEqual(len(made), 1)
        other = page.open_wizard(self.m.CODEX)  # another target: the open one comes forward and the page says so
        self.assertIs(other, first)
        self.assertEqual(len(made), 1)
        self.assertIn("이미 열려 있습니다", page.message.text())
        first.close()
        second = page.open_wizard(self.m.CODEX)  # closed: a new one may open
        self.assertIsNot(second, first)
        self.assertEqual(len(made), 2)

    def test_es02_failed_reregistration_keeps_the_old_approval(self):
        page, backend, store = self.page(self.det(codex=dict(installed=True, logged_in=True, registered=True)))
        backend.register_result = self.reg.RegResult(False, "toml", "설정 파일을 쓸 수 없습니다", changed=False)
        page.prompt_button.click()
        self.assertEqual(store.settings.get("agent.codex_approval", "approve"), "approve")
        self.assertTrue(page.approve_button.isChecked() and not page.prompt_button.isChecked())
        self.assertTrue(page.approve_button.text().startswith("✓"))
        self.assertIn("다시 등록하지 못했습니다", page.message.text())
        self.assertIn("설정 파일을 쓸 수 없습니다", page.message.text())
        backend.register_result = self.reg.RegResult(True, "toml", "ok", changed=True)
        page.prompt_button.click()
        self.assertEqual(store.settings["agent.codex_approval"], "prompt")
        self.assertTrue(page.prompt_button.text().startswith("✓"))


class SharedInstallJob(Base):
    def blocking_backend(self, started, release):
        backend = self.m.PreviewBackend(self.det())

        def install(target, step, cancel=None):
            started.append(step)
            while not release.is_set() and not cancel.is_set():
                release.wait(0.02)
            return self.reg.InstallResult(False, None, "", message_ko="설치를 취소했습니다", cancelled=cancel.is_set())
        backend.install = install
        return backend

    def test_es21_reopened_wizard_attaches_instead_of_installing_again(self):
        m = self.m
        started, release = [], threading.Event()
        backend = self.blocking_backend(started, release)
        first = m.AgentSetupWizard(MemStore(), "claude_desktop", backend=backend, detection=backend.detection)
        self.cleanup.append(first)
        self.assertTrue(self.wait_for(lambda: started == [1]))
        first.later_button.click()  # [나중에] while it installs
        second = m.AgentSetupWizard(MemStore(), "claude_desktop", backend=backend, detection=backend.detection)
        self.cleanup.append(second)
        self.assertTrue(self.wait_for(lambda: second.install_rows[0].state == "running"))
        self.assertIn("설치가 아직 진행 중입니다", second.status_line.text())
        self.assertTrue(second.install_cancel.isVisibleTo(second))
        self.app.processEvents()
        self.assertEqual(started, [1])  # one install only
        second.install_cancel.click()  # cancelling really stops it (the fake honours the same event the subprocess kill uses)
        self.assertTrue(self.wait_for(lambda: second.install_rows[0].state == "failed"))
        self.assertIsNone(m.running_install("claude_desktop"))
        self.assertEqual(started, [1])

    def test_es21_the_attached_wizard_follows_a_finished_install(self):
        m = self.m
        started, release = [], threading.Event()
        backend = self.blocking_backend(started, release)
        first = m.AgentSetupWizard(MemStore(), "claude_desktop", backend=backend, detection=backend.detection)
        self.cleanup.append(first)
        self.assertTrue(self.wait_for(lambda: started == [1]))
        first.later_button.click()
        second = m.AgentSetupWizard(MemStore(), "claude_desktop", backend=backend, detection=backend.detection)
        self.cleanup.append(second)
        backend.detection = self.det(claude=dict(installed=True))
        backend.install_results = []
        release.set()
        # the fake reports failure (not cancelled by anyone): the attached wizard shows the failure, never a second install
        self.assertTrue(self.wait_for(lambda: second.install_rows[0].state == "failed"))
        self.assertEqual(started, [1])



class RealCancel(unittest.TestCase):
    def test_real_cancel_stops_a_real_process(self):
        import sys
        import time

        from schedule_helper import agent_registration as reg
        cancel = threading.Event()
        threading.Timer(0.6, cancel.set).start()
        t0 = time.monotonic()
        result = reg._run([sys.executable, "-c", "import time; time.sleep(60)"], 60, cancel=cancel)
        self.assertTrue(result.cancelled)
        self.assertLess(time.monotonic() - t0, 10)


if __name__ == "__main__":
    unittest.main()
