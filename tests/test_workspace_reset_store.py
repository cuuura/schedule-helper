"""F workspace reset storage acceptance on disposable databases."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from schedule_helper.command_store import CommandService
from schedule_helper.desktop_store import DesktopStore


class WorkspaceResetStorageTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "discardable.sqlite3"
        self.store = DesktopStore(self.path)
        self.addCleanup(self.store.close)

    def test_reset_is_scoped_and_pre_reset_callbacks_cannot_reuse_ids(self):
        from schedule_helper import confirmations, workspace_reset
        from schedule_helper.planning import PlanningStore

        commands = CommandService(self.store)
        confirmations.install(self.store)
        planning = PlanningStore(self.store)
        category = self.store.save_category("유지할 업무 구분")
        self.store.set_setting("work_end", "17:30")
        self.store.set_setting("notification_category:유지할 업무 구분", "2")
        task = self.store.add_manual("지울 업무")
        draft = self.store.create_source("지울 미처리 원본")
        history = planning.start_history_draft("지울 업무일지")
        pending = commands.begin("지울 대화", [task])
        self.store.set_setting(f"notification_task:{task}", "0")
        planning.import_annual("학기 첫날\t2028-03-05", academic=True)
        self.store.save_habit("default_clock", "지울 업무", "09:30")
        before = workspace_reset.examine(self.store._connection, batch_id=None)
        self.assertEqual(before["counts"]["tasks"], 1)
        with self.store._write() as db:
            workspace_reset.clear(db, before, batch_id=None)
        self.assertEqual(self.store.tasks(), [])
        self.assertIsNone(self.store.source(draft))
        self.assertEqual(commands.conversation(50), [])
        self.assertEqual(confirmations.entries(self.store), [])
        self.assertEqual(self.store.work_habits(), [])
        self.assertEqual(self.store._connection.execute("SELECT count(*) FROM academic_events").fetchone()[0], 0)
        self.assertEqual(self.store.get_setting("work_end"), "17:30")
        self.assertEqual(self.store.get_setting("notification_category:유지할 업무 구분"), "2")
        self.assertTrue(any(item["id"] == category for item in self.store.categories()))
        self.assertIsNone(self.store.get_setting(f"notification_task:{task}"))
        self.assertGreater(self.store.add_manual("새 업무"), task)
        self.assertGreater(self.store.create_source("새 원본"), draft)
        self.assertGreater(planning.start_history_draft("새 업무일지"), history)
        self.assertGreater(commands.begin("새 대화")["id"], pending["id"])
        self.assertFalse(commands.record_receipt(pending["id"], "{}"))
        self.assertFalse(self.store._connection.execute("PRAGMA foreign_key_check").fetchall())

    def test_stale_content_and_cross_workspace_confirmation_do_not_delete(self):
        from schedule_helper import workspace_reset
        from schedule_helper.planning import PlanningStore

        task = self.store.add_manual("지울 업무", "2028-03-01")
        before = workspace_reset.examine(self.store._connection, batch_id=None)
        target = self.path.with_name("other-workspace.sqlite3")
        PlanningStore(self.store).backup(target)
        with DesktopStore(target) as other, self.assertRaises(ValueError), other._write() as db:
            workspace_reset.clear(db, before, batch_id=None)
        self.store._connection.execute("UPDATE task_deadlines SET due_date='2028-03-02' WHERE task_id=?", (task,))
        with self.assertRaises(ValueError), self.store._write() as db:
            workspace_reset.clear(db, before, batch_id=None)
        self.assertEqual(self.store.tasks()[0]["due"], "2028-03-02")

    def test_clock_progress_and_current_request_metadata_do_not_invalidate_the_review(self):
        from schedule_helper import workspace_reset

        task = self.store.add_manual("지울 업무")
        commands = CommandService(self.store)
        request = commands.begin("초기화 요청")
        before = workspace_reset.examine(self.store._connection, batch_id=request["id"])
        commands.record_receipt(request["id"], "{}")
        self.store._connection.execute("UPDATE command_batches SET state='review',summary='확인 대기' WHERE id=?", (request["id"],))
        self.store._connection.execute("INSERT INTO reminder_checkpoint VALUES (1,'2030-01-01T01:00:00+00:00')")
        self.store._connection.execute("UPDATE tasks SET scheduled_utc='2030-01-01T01:00:00+00:00' WHERE id=?", (task,))
        self.store.set_setting(f"notification_date_only_seen:{task}:2030-01-01:1", "2030-01-01T01:00:00+00:00")
        self.assertEqual(workspace_reset.examine(self.store._connection, batch_id=request["id"]), before)
        with self.store._write() as db:
            self.assertEqual(workspace_reset.clear(db, before, batch_id=request["id"]), 1)
        self.assertEqual(commands.review(request["id"])["summary"], "확인 대기")
        self.assertFalse(self.store._connection.execute("SELECT * FROM command_receipts").fetchall())
        with self.assertRaises(ValueError), self.store._write() as db:
            workspace_reset.clear(db, before, batch_id=request["id"])

    def test_retired_highest_task_id_is_not_reused_after_reset(self):
        from schedule_helper import workspace_reset

        task = self.store.add_manual("회의실 예약")
        commands = CommandService(self.store)
        request = commands.begin("회의실 예약 업무를 영구 삭제해 줘", [task])
        commands.save(request["id"], dict(schema_version=1, request_id=request["request_key"], operations=[
            dict(id="delete", action="DELETE_TASK", target="t1", payload={}),
        ]))
        self.assertEqual(commands.apply(request["id"], commands.review(request["id"])["fingerprint"], permanent=True), 1)
        self.assertEqual(self.store.tasks(), [])
        before = workspace_reset.examine(self.store._connection, batch_id=None)
        with self.store._write() as db:
            workspace_reset.clear(db, before, batch_id=None)
        self.assertGreater(self.store.add_manual("초기화 뒤 업무"), task)

    def test_attachment_copy_recovery_backup_and_outside_file_have_distinct_lifetimes(self):
        from schedule_helper import workspace_reset
        from schedule_helper.planning import PlanningStore

        png = (Path(__file__).resolve().parents[1] / "poc2_fixtures" / "table.png").read_bytes()
        path = self.path.with_name("stored-objects.sqlite3")
        outside = self.path.with_name("outside.png")
        outside.write_bytes(png)
        backup = self.path.with_name("manual-backup.sqlite3")
        with DesktopStore(path, product_profile=True, file_attachments=True) as store:
            copy = store.create_source(images=[("image/png", png)])
            store.set_setting("source_retention", "path")
            link = store.create_source(images=[("image/png", png)], attachment_paths={("image", 0): outside})
            PlanningStore(store).backup(backup)
            before = workspace_reset.examine(store._connection, batch_id=None)
            self.assertEqual(before["counts"]["attachments"], 2)
            with self.assertRaises(RuntimeError), store._write() as db:
                workspace_reset.clear(db, before, batch_id=None)
                raise RuntimeError("reset transaction interrupted")
            self.assertEqual(store.source(copy)["images"], [("image/png", png)])
            self.assertEqual(store.source(link)["images"], [("image/png", png)])
            self.assertEqual(workspace_reset.examine(store._connection, batch_id=None), before)
            with store._write() as db:
                workspace_reset.clear(db, before, batch_id=None)
            self.assertTrue(store.collect_attachment_objects(sweep=True))
            self.assertFalse(list((path.parent / "attachments" / path.name).glob("*/*")))
            self.assertEqual(outside.read_bytes(), png)
            self.assertEqual(store.get_setting("source_retention"), "path")
            self.assertFalse(store._connection.execute("PRAGMA foreign_key_check").fetchall())
        with DesktopStore(backup, read_only=True) as retained:
            self.assertEqual(retained.source(copy)["images"], [("image/png", png)])
