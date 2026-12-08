"""F workspace reset storage acceptance on disposable databases."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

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
        with self.store._write() as db:
            from schedule_helper.command_store import _ensure
            _ensure(db)
            pending = db.execute("INSERT INTO command_batches(request_key,question,targets,mode,state,created_utc) "
                                 "VALUES ('old-chat','지울 대화','{}','risk','applied','2026-01-01T00:00:00+00:00')").lastrowid
        self.store.set_setting(f"notification_task:{task}", "0")
        planning.import_annual("학기 첫날\t2028-03-05", academic=True)
        self.store.save_habit("default_clock", "지울 업무", "09:30")
        before = workspace_reset.examine(self.store._connection, batch_id=None)
        self.assertEqual(before["counts"]["tasks"], 1)
        with self.store._write() as db:
            workspace_reset.clear(db, before, batch_id=None)
        self.assertEqual(self.store.tasks(), [])
        self.assertIsNone(self.store.source(draft))
        self.assertEqual(self.store._connection.execute("SELECT count(*) FROM command_batches").fetchone()[0], 0)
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
        self.assertGreater(commands.request_workspace_reset()["id"], pending)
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
        request = commands.request_workspace_reset()
        before = workspace_reset.examine(self.store._connection, batch_id=request["id"])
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
        from datetime import datetime, timezone
        from schedule_helper import task_deletion
        from schedule_helper.planning import PlanningStore

        PlanningStore(self.store).archive_task(task)
        review = task_deletion.review_archived(self.store, task)
        task_deletion.delete_archived(self.store, task, review["sources"], datetime.now(timezone.utc).isoformat())
        self.assertEqual(self.store.tasks(), [])
        with self.store._write() as db:  # the record the removed chat deletion left behind in older databases
            db.execute("INSERT INTO command_batches(request_key,question,targets,mode,state,summary,created_utc) "
                       "VALUES ('old-delete','업무 영구 삭제','{}','risk','applied','업무 1건을 영구 삭제했습니다.',"
                       "'2026-01-01T00:00:00+00:00')")
        before = workspace_reset.examine(self.store._connection, batch_id=None)
        with self.store._write() as db:
            workspace_reset.clear(db, before, batch_id=None)
        self.assertGreater(self.store.add_manual("초기화 뒤 업무"), task)

    def test_reset_removes_direct_rules_and_approved_learning_but_preserves_learning_preference(self):
        from schedule_helper import workspace_reset
        from schedule_helper.operations import save_details

        manual = self.store.save_habit("default_clock", "직접 만든 업무 규칙", "08:15")
        details = dict(condition="", completion_check="", priority=0, lead_days=0, habit_start_days=2)
        for _ in range(3):
            task = self.store.add_manual("반복 교정 업무", "2030-12-31")
            original = next(item for item in self.store.tasks() if item["id"] == task)
            save_details(self.store, original, original["title"], original["due"], details, "")
        self.store.refresh_habit_suggestions()
        proposal = next(item for item in self.store.habit_suggestions() if item["kind"] == "reminder_start")
        learned = self.store.accept_habit_suggestion(proposal["id"], proposal["revision"])
        self.assertEqual({item["id"] for item in self.store.work_habits()}, {manual, learned})
        self.store.set_setting("rule_auto_learning", "1")
        before = workspace_reset.examine(self.store._connection, batch_id=None)
        self.assertEqual(before["counts"]["habits"], 2)
        with self.store._write() as db:
            workspace_reset.clear(db, before, batch_id=None)
        self.assertFalse(self.store.work_habits())
        self.assertFalse(self.store.habit_suggestions(include_resolved=True))
        self.assertEqual(self.store.get_setting("rule_auto_learning"), "1")
        self.assertFalse(self.store._connection.execute("PRAGMA foreign_key_check").fetchall())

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

    def test_committed_attachment_cleanup_failure_retries_on_next_writable_open(self):
        from schedule_helper import workspace_reset

        png = (Path(__file__).resolve().parents[1] / "poc2_fixtures" / "table.png").read_bytes()
        path = self.path.with_name("locked-attachment.sqlite3")
        with DesktopStore(path, product_profile=True, file_attachments=True) as store:
            source = store.create_source(images=[("image/png", png)])
            root = path.parent / "attachments" / path.name
            copied = next(root.glob("*/*"))
            snapshot = workspace_reset.examine(store._connection, batch_id=None)
            with self.assertRaises(RuntimeError), store._write() as db:
                workspace_reset.clear(db, snapshot, batch_id=None)
                self.assertTrue(workspace_reset.cleanup_pending(store))
                raise RuntimeError("cancel before commit")
            self.assertFalse(workspace_reset.cleanup_pending(store))
            with store._write() as db:
                workspace_reset.clear(db, snapshot, batch_id=None)
            self.assertIsNone(store.source(source))
            self.assertTrue(workspace_reset.cleanup_pending(store))
            with mock.patch("schedule_helper.attachments._relative_to_root", side_effect=PermissionError("file in use")):
                self.assertFalse(workspace_reset.collect_pending(store))
            self.assertTrue(workspace_reset.cleanup_pending(store))
            self.assertTrue(copied.is_file())
        with DesktopStore(path, read_only=True) as read_only:
            self.assertTrue(workspace_reset.cleanup_pending(read_only))
            self.assertTrue(copied.is_file())
        with DesktopStore(path, product_profile=True, file_attachments=True) as reopened:
            self.assertFalse(workspace_reset.cleanup_pending(reopened))
            self.assertFalse(copied.exists())
        self.assertFalse(list(root.glob("*/*")))
