from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import errno
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from schedule_helper import attachments
from schedule_helper.command_store import CommandService
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import PlanningStore
from schedule_helper.workspace_reset_backup import create_reset_backup

CAPTURE = b"\x89PNG\r\n\x1a\nsynthetic existing capture"
LINKED_CAPTURE = b"\x89PNG\r\n\x1a\nsynthetic externally linked capture"
INSTANT = datetime(2026, 12, 31, 16, tzinfo=timezone.utc)


class WorkspaceResetBackupTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.store = DesktopStore(self.root / "schedule.db", product_profile=True)
        self.addCleanup(self.store.close)
        self.planner = PlanningStore(self.store)

    def test_pre_reset_backup_restored_in_place_cannot_replay_the_old_approval(self):
        self.store.add_manual("복구 후 보존할 업무")
        commands = CommandService(self.store)
        approval = commands.request_workspace_reset()
        self.assertEqual(commands.apply(approval["id"], approval["fingerprint"], permanent=True), 1)
        backup = commands.reset_backup_path(approval["id"])
        path = self.store.path
        self.store.close()
        with closing(sqlite3.connect(backup.as_uri() + "?mode=ro", uri=True)) as saved:
            # Simulate an in-place restore at the original path without changing its inode.
            with closing(sqlite3.connect(path)) as destination:
                saved.backup(destination)
        with DesktopStore(path, product_profile=True, require_existing=True) as restored:
            previous = CommandService(restored)
            self.assertEqual(previous.apply(approval["id"], approval["fingerprint"], permanent=True), 0)
            self.assertEqual([row["title"] for row in restored.tasks()], ["복구 후 보존할 업무"])

    def test_manual_daily_and_restored_copies_dismiss_only_reset_approval(self):
        task = self.store.add_manual("변경 검토 중")
        commands = CommandService(self.store)
        with self.store._write() as db:
            from schedule_helper.command_store import _ensure
            _ensure(db)
            ordinary = db.execute("INSERT INTO command_batches(request_key,question,targets,mode,state,fingerprint,created_utc) "
                                  "VALUES ('ordinary','변경을 확인해 줘','{}','risk','review','ordinary','2026-01-01T00:00:00+00:00')").lastrowid
        approval = commands.request_workspace_reset()
        with self.store._write() as db:
            pending = db.execute("""INSERT INTO command_batches
                (request_key,question,targets,mode,state,fingerprint,created_utc)
                SELECT 'pending-reset-fixture',question,targets,mode,'pending','pending',created_utc
                FROM command_batches WHERE id=?""", (approval["id"],)).lastrowid
        old_copy = self.root / "old.sqlite3"
        with closing(sqlite3.connect(old_copy)) as previous:
            self.store._connection.backup(previous)
        original_bytes = old_copy.read_bytes()
        manual_copy = self.planner.backup(self.root / "manual.sqlite3")
        daily_copy = self.planner.daily_backup(date(2027, 1, 1))
        restored_copy = PlanningStore.copy_database(old_copy, self.root / "restored.sqlite3")
        for copy in (manual_copy, daily_copy, restored_copy):
            with self.subTest(copy=copy.name), closing(sqlite3.connect(copy)) as snapshot:
                state = dict((ident, (status, fingerprint)) for ident, status, fingerprint in
                             snapshot.execute("SELECT id,state,fingerprint FROM command_batches"))
                self.assertEqual(state[approval["id"]], ("dismissed", None))
                self.assertEqual(state[pending], ("dismissed", None))
                self.assertEqual(state[ordinary], ("review", "ordinary"))
        self.assertEqual(commands.review(approval["id"])["fingerprint"], approval["fingerprint"])
        self.assertEqual(old_copy.read_bytes(), original_bytes)

    def test_snapshot_restores_work_and_copied_attachment_without_reading_path_link(self):
        self.store.add_manual("보존된 업무")
        copied = self.store.create_source("복사 보관", [("image/png", CAPTURE)])
        original = self.root / "외부 파일.png"
        original.write_bytes(LINKED_CAPTURE)
        self.store.set_setting("source_retention", "path")
        linked = self.store.create_source("경로 참조", [("image/png", LINKED_CAPTURE)],
                                          attachment_paths={("image", 0): original})
        before = original.stat().st_mtime_ns
        read_path = attachments._read

        def read_copy(path):
            self.assertNotEqual(path, original, "Backing up read the external original")
            return read_path(path)

        with mock.patch.object(attachments, "_read", side_effect=read_copy):
            backup = create_reset_backup(self.store, now=INSTANT)
        restore = self.root / "restore.db"
        PlanningStore.copy_database(backup, restore)
        with DesktopStore(restore, product_profile=True) as opened:
            self.assertEqual([row["title"] for row in opened.tasks()], ["보존된 업무"])
            self.assertEqual(opened.source(copied)["images"], [("image/png", CAPTURE)])
            self.assertEqual(opened.source(linked)["attachment_files"][0]["mode"], "path")
            self.assertEqual(opened.source(linked)["images"], [("image/png", LINKED_CAPTURE)])
        self.assertEqual(original.read_bytes(), LINKED_CAPTURE)
        self.assertEqual(original.stat().st_mtime_ns, before)

    def test_storage_lock_and_writer_cover_exact_pre_reset_state_in_rollback_and_wal_modes(self):
        for mode in ("DELETE", "WAL"):
            with self.subTest(mode=mode):
                self.store._connection.execute(f"PRAGMA journal_mode={mode}")
                self.store.add_manual(f"승인 직전 {mode}")
                with attachments.storage_lock(self.store.path), self.store._write() as db:
                    backup = create_reset_backup(self.store, now=INSTANT, storage_locked=True)
                    with closing(sqlite3.connect(self.store.path, timeout=0.04)) as other:
                        with self.assertRaises(sqlite3.OperationalError):
                            other.execute("BEGIN IMMEDIATE")
                    db.execute("DELETE FROM tasks")
                self.assertEqual(self.store.tasks(), [])
                with DesktopStore(backup, read_only=True) as restored:
                    self.assertEqual([row["title"] for row in restored.tasks()], [f"승인 직전 {mode}"])

    def test_failure_leaves_prior_backups_and_work_and_never_publishes_candidate(self):
        self.store.add_manual("삭제하면 안 되는 업무")
        prior = self.planner.daily_backup(date(2026, 12, 1))
        previous_backup_bytes = prior.read_bytes()
        named = set(self.planner.backup_directory.iterdir())
        for target, error in (
            ("PlanningStore.copy_database", OSError(errno.ENOSPC, "가득 찬 디스크")),
            ("validate_workspace_snapshot", ValueError("실패한 재열기 검사")),
        ):
            with self.subTest(target=target):
                with mock.patch(f"schedule_helper.workspace_reset_backup.{target}", side_effect=error):
                    with self.assertRaises(type(error)):
                        with attachments.storage_lock(self.store.path), self.store._write() as db:
                            create_reset_backup(self.store, now=INSTANT, storage_locked=True)
                            db.execute("DELETE FROM tasks")
                self.assertEqual([row["title"] for row in self.store.tasks()], ["삭제하면 안 되는 업무"])
                self.assertEqual(set(self.planner.backup_directory.iterdir()), named)
                self.assertEqual(prior.read_bytes(), previous_backup_bytes)

    def test_reset_keeps_existing_names_and_rolls_over_only_during_normal_backup_maintenance(self):
        daily = self.planner.daily_backup(date(2027, 1, 1))
        manual = self.planner.backup(self.planner.backup_directory / "직접 보관.sqlite3")
        before = (daily.read_bytes(), manual.read_bytes())
        self.store.set_setting("automatic_backup", "off")
        first, second = (create_reset_backup(self.store, now=INSTANT) for _ in range(2))
        self.assertNotEqual(first, second)
        self.assertEqual((daily.read_bytes(), manual.read_bytes()), before)
        self.assertTrue(first.name.startswith("automatic-2027-01-01-reset-"))
        self.planner.daily_backup(date(2027, 1, 1) + timedelta(days=29))
        self.assertTrue(first.exists() and second.exists())
        self.planner.daily_backup(date(2027, 1, 1) + timedelta(days=30))
        self.assertFalse(first.exists() or second.exists())
        self.assertEqual(manual.read_bytes(), before[1])
