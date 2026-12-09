"""RC62 settings / AI connection / MCP fixes (docs/qa/EXPLORE-SETTINGS-AI-2026-12-09.md ES-xx)."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import sqlite3
from unittest import TestCase

from schedule_helper.desktop_store import DesktopStore
from test_mcp_server import Base


class TaskIdsNeverReused(Base):
    """ES-13."""

    def test_register_undo_register_gets_a_new_number(self):
        self.ok("add_task", title="보고서", due="2026-12-10")
        first = self.tasks()[0]["id"]
        self.ok("undo_last")
        self.ok("add_task", title="예산 서류", due="2026-12-11")
        self.assertGreater(self.tasks()[0]["id"], first)

    def test_old_database_without_the_mark_opens_keeps_rows_and_never_reuses(self):
        with DesktopStore(self.path, product_profile=True) as store:
            ids = [store.add_manual(f"업무 {i}", "2026-12-1%d" % i) for i in range(1, 4)]
            store._connection.execute("DROP TRIGGER task_id_floor_insert")
            store._connection.execute("DROP TABLE task_id_floor")
            store._connection.commit()
        with DesktopStore(self.path, product_profile=True) as store:  # the migration runs here, with a snapshot first
            self.assertIsNotNone(store.migration_backup)
            self.assertEqual(store._connection.execute("SELECT floor FROM task_id_floor").fetchone()[0], ids[-1])
            self.assertEqual([t["id"] for t in store.tasks()], ids)
            self.assertFalse(store._connection.execute("PRAGMA foreign_key_check").fetchall())
        with DesktopStore(self.path, product_profile=True) as store:  # idempotent: reopening changes nothing
            self.assertIsNone(store.migration_backup)
            with store._write() as db:
                db.execute("DELETE FROM task_deadlines WHERE task_id=?", (ids[-1],))
                db.execute("DELETE FROM task_plan WHERE task_id=?", (ids[-1],))
                db.execute("DELETE FROM task_board WHERE task_id=?", (ids[-1],))
                db.execute("DELETE FROM tasks WHERE id=?", (ids[-1],))
            new = store.add_manual("새 업무", "2026-12-12")
            self.assertGreater(new, ids[-1])

    def test_reset_keeps_the_mark(self):
        from schedule_helper import workspace_reset

        with DesktopStore(self.path, product_profile=True) as store:
            top = store.add_manual("업무", "2026-12-12")
            snapshot = workspace_reset.examine(store._connection, batch_id=None)
            with store._write() as db:
                workspace_reset.clear(db, snapshot, batch_id=None)
            self.assertGreater(store.add_manual("새 업무"), top)


class UndoReport(Base):
    """ES-14 / ES-15."""

    def test_undo_names_the_task_and_what_changed(self):
        self.ok("add_task", title="보고서", due="2026-12-10")
        text = self.ok("undo_last")
        self.assertIn("보고서", text)
        self.assertIn("등록 취소", text)
        self.assertIn("그 변경을 한 때", text)
        self.assertNotIn("예전(다른 대화", text)

    def test_complete_and_deadline_undo_are_described(self):
        self.ok("add_task", title="업무", due="2026-12-10")
        task_id = self.tasks()[0]["id"]
        self.ok("update_task", task_id=task_id, due="2026-12-20")
        self.ok("set_status", task_id=task_id, status="완료")
        self.assertIn("완료 취소", self.ok("undo_last"))
        text = self.ok("undo_last")
        self.assertIn("마감 원래대로(2026-12-20 (시각 미지정) → 2026-12-10 (시각 미지정))", text)

    def test_an_old_batch_says_when_it_was_made(self):
        self.ok("add_task", title="어제 업무", due="2026-12-10")
        old = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat(timespec="microseconds")
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("UPDATE command_batches SET created_utc=?", (old,))
            db.commit()
        text = self.ok("undo_last")
        self.assertIn("5시간 전", text)
        self.assertIn("예전", text)

    def test_blocked_batch_is_named_and_skipping_needs_the_flag(self):
        self.ok("add_task", title="앞 업무", due="2026-12-10")
        self.ok("add_task", title="뒤 업무", due="2026-12-11")
        later = [t for t in self.tasks() if t["title"] == "뒤 업무"][0]["id"]
        with DesktopStore(self.path, product_profile=True) as store:
            store.set_status(later, "완료")  # the user finished it in the app
        text = self.fails("undo_last", "되돌리지 못했습니다")
        self.assertIn("뒤 업무", text)
        self.assertIn("skip_blocked", text)
        self.assertEqual(len(self.tasks()), 2)
        text = self.ok("undo_last", skip_blocked=True)
        self.assertIn("건너뜀", text)
        self.assertIn("앞 업무", text)
        self.assertEqual([t["title"] for t in self.tasks()], ["뒤 업무"])


class DateRules(Base):
    """ES-16 / ES-17."""

    def test_far_dates_are_refused_like_the_app(self):
        self.fails("add_task", "2025년부터 2031년 사이", title="x", due="9999-12-31")
        self.fails("add_task", "2025년부터 2031년 사이", title="x", due="1999-01-01")
        self.assertEqual(self.tasks(), [])
        self.ok("add_task", title="x", due="2031-12-31")
        self.fails("update_task", "사이여야", task_id=self.tasks()[0]["id"], due="2040-01-01")

    def test_reversed_range_is_an_error(self):
        self.fails("list_tasks", "거꾸로", due_from="2026-12-31", due_to="2026-01-01")
        self.assertEqual(self.data("list_tasks", due_from="2026-01-01", due_to="2026-12-31")["count"], 0)
