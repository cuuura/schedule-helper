"""Interrupt the actual reset transaction and reopen the same on-disk workspace."""
from multiprocessing import get_context
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from schedule_helper.command_store import CommandService
from schedule_helper.desktop_store import DesktopStore


def interrupt_reset(path, phase):
    with DesktopStore(path, product_profile=True, require_existing=True) as store:
        service = CommandService(store)
        request = service.request_workspace_reset()
        if phase == "before-approval":
            os._exit(71)
        if phase == "during-delete":
            store._connection.create_function("stop_reset_test_process", 0, lambda: os._exit(72))
            store._connection.execute("""
                CREATE TEMP TRIGGER interrupt_after_row AFTER DELETE ON main.tasks
                BEGIN SELECT stop_reset_test_process(); END
            """)
        service.apply(request["id"], request["fingerprint"], permanent=True)
        os._exit(73)


class WorkspaceResetCrashTests(unittest.TestCase):
    def test_reopen_before_during_and_after_reset(self):
        for phase, expected_exit in (("before-approval", 71), ("during-delete", 72), ("after-commit", 73)):
            with self.subTest(phase=phase), TemporaryDirectory() as root:
                image = (Path(__file__).parent / "fixtures" / "synthetic-sensitive-capture.png").read_bytes()
                path = Path(root) / "device.db"
                with DesktopStore(path, product_profile=True) as store:
                    for title in ("기한 A", "기한 B"):
                        store.add_manual(title)
                    source = store.create_source("공문 A", images=[("image/png", image)])
                    store.set_setting("work_end", "16:45")
                child = get_context("spawn").Process(target=interrupt_reset, args=(path, phase))
                child.start()
                try:
                    child.join(25)
                    self.assertEqual(child.exitcode, expected_exit)
                finally:
                    if child.is_alive():
                        child.terminate()
                        child.join(5)
                    child.close()
                with DesktopStore(path, product_profile=True, require_existing=True) as reopened:
                    CommandService(reopened).resume()
                    self.assertEqual(reopened.get_setting("work_end"), "16:45")
                    self.assertEqual(reopened._connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                    self.assertFalse(reopened._connection.execute("PRAGMA foreign_key_check").fetchall())
                    if phase == "after-commit":
                        self.assertFalse(reopened.tasks())
                        self.assertIsNone(reopened.source(source))
                    else:
                        self.assertEqual({task["title"] for task in reopened.tasks()}, {"기한 A", "기한 B"})
                        self.assertEqual(reopened.source(source)["images"], [("image/png", image)])
