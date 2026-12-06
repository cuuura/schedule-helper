"""Kill independent processes at real desktop persistence boundaries."""

from __future__ import annotations

import importlib.util
import json
import os
from datetime import date, datetime, time as local_time, timedelta
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.operations import resume_analyses
from schedule_helper.planning import KST, PlanningStore

ROOT = Path(__file__).resolve().parents[1]
HAS_QT = importlib.util.find_spec("PySide6") is not None
ORIGINAL = "가상 공문 · 시설 점검표 제출 기한 2028년 2월 29일\n회의록 점검을 준비합니다."
MEMO = "합성 입력에서 확인이 필요한 항목을 알려 주세요."
CAPTURE = ("image/png", (ROOT / "poc2_fixtures" / "table.png").read_bytes())
PROPOSALS = [
    {"title": "시설 점검표 제출", "due_date": "2028-02-29", "date_status": "explicit",
     "date_evidence": "제출 기한 2028년 2월 29일"},
    {"title": "회의록 점검", "due_date": None, "date_status": "none", "date_evidence": None},
]
RECEIPT = json.dumps({"tasks": PROPOSALS}, ensure_ascii=False)
RECURRENCE_START = date(2028, 2, 28)
RECURRENCE_SEED = 7
RECURRENCE_COUNT = 500
RECURRENCE_HORIZON = datetime.combine(RECURRENCE_START + timedelta(days=RECURRENCE_COUNT - 1), local_time(12), KST)
CONFIRMED_DATES = {1: None}  # The capture could contain a date for the second proposal.


def _record_call(folder: Path, kind: str) -> None:
    with (folder / "engine.log").open("a", encoding="utf-8") as log:
        log.write(kind + "\n")


def _hold(folder: Path, phase: str) -> None:
    staging = folder / "boundary.tmp"
    staging.write_text(phase, encoding="utf-8")
    staging.replace(folder / "boundary")
    while True:
        time.sleep(1)


def _run_child(phase: str, folder: Path, source_id: int) -> None:
    db = folder / "working.sqlite3"

    if phase == "inside-recurrence":
        class PausedStore(DesktopStore):
            def _insert_task(self, connection, title, due):
                identifier = super()._insert_task(connection, title, due)
                # Pause after inserting a task and before linking its occurrence.
                if due == (RECURRENCE_START + timedelta(days=257)).isoformat():
                    assert connection.in_transaction
                    assert connection.execute("SELECT COUNT(*) FROM recurrence_occurrences").fetchone()[0] == 257
                    assert connection.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 258
                    _hold(folder, phase)
                return identifier

        with PausedStore(db) as store:
            PlanningStore(store).refresh_today(RECURRENCE_HORIZON)
        raise AssertionError("recurrence child exited before its interrupt boundary")

    if phase == "backup-during-recurrence":
        with DesktopStore(db, read_only=True) as store:
            PlanningStore(store).backup(folder / "concurrent-backup.sqlite3")
        return

    if phase in ("before-receipt", "after-receipt"):
        # Exercise the production QuickInput worker/receipt signal path with a
        # deterministic provider. The test never contacts a paid AI account.
        from PySide6.QtWidgets import QApplication
        from schedule_helper.qt_input import QuickInput

        app = QApplication([])
        class PausedStore(DesktopStore):
            def replay_receipt(self, source_id, expected_revision=None):
                if phase == "after-receipt":
                    _hold(folder, phase)
                return super().replay_receipt(source_id, expected_revision)

        def provider(body, images, **_):
            payload = json.loads(body)
            if ORIGINAL not in payload["materials"] or payload["user_instruction"] != MEMO or images != [CAPTURE]:
                raise AssertionError("QuickInput passed different source contents to its provider")
            _record_call(folder, "initial-analysis")
            if phase == "before-receipt":
                _hold(folder, phase)
            return RECEIPT

        with PausedStore(db) as store:
            quick = QuickInput(store, source_id=source_id, analyze=provider)
            quick.show()
            quick.start()
            app.exec()
        raise AssertionError("analysis child exited before its interrupt boundary")

    if phase == "inside-approval":
        class PausedStore(DesktopStore):
            @staticmethod
            def _mark_approved(connection, request_id, position):
                DesktopStore._mark_approved(connection, request_id, position)
                if position == 0:
                    assert connection.in_transaction
                    assert connection.execute("SELECT count(*) FROM ai_task_sources").fetchone()[0] == 1
                    assert connection.execute("SELECT count(*) FROM tasks").fetchone()[0] == 1
                    _hold(folder, phase)
        with PausedStore(db) as store:
            store.approve(source_id, [0, 1], CONFIRMED_DATES)
        raise AssertionError("approval child exited before its interrupt boundary")

    if phase == "restart":
        from schedule_helper import claude, codex

        def accidental_call(*_, **__):
            _record_call(folder, "unexpected-analysis-on-restart")
            raise AssertionError("startup must resume local state without starting a provider")

        with patch.object(claude, "analyze_receipt", accidental_call), patch.object(subprocess, "Popen", accidental_call):
            # Codex has its own diagnostic/provider path; when present, guard it too.
            with patch.object(codex, "analyze_receipt", accidental_call, create=True):
                with DesktopStore(db) as store:
                    replayed = resume_analyses(store)
                    (folder / "restart.json").write_text(json.dumps(replayed), encoding="utf-8")
        return

    raise AssertionError(f"unrecognized child phase {phase}")


class ProductCrashRecoveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="schedule-poc6-")
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.db = self.folder / "working.sqlite3"
        with DesktopStore(self.db) as store:
            store.set_setting("ai_engine", "claude-code")
            store.set_setting("command_review_mode", "confirm")
            self.source_id = store.create_source(ORIGINAL, [CAPTURE], MEMO)
        self.env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        self.env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(ROOT), self.env.get("PYTHONPATH"))))

    def launch(self, phase: str, log):
        return subprocess.Popen(
            [sys.executable, __file__, "--child", phase, str(self.folder), str(self.source_id)],
            cwd=ROOT, env=self.env, stdout=log, stderr=subprocess.STDOUT,
        )

    def interrupt(self, phase: str, *, while_paused=None):
        boundary = self.folder / "boundary"
        boundary.unlink(missing_ok=True)
        log_path = self.folder / f"{phase}.log"
        with log_path.open("wb") as log:
            child = self.launch(phase, log)
            try:
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline and child.poll() is None and not boundary.exists():
                    time.sleep(0.03)
                if not boundary.exists() or child.poll() is not None:
                    self.fail(f"{phase} did not reach its crash boundary: {log_path.read_text(errors='replace')}")
                self.assertEqual(boundary.read_text(encoding="utf-8"), phase)
                if while_paused is not None:
                    while_paused()
                    self.assertIsNone(child.poll(), "writer exited before the concurrent operation completed")
            finally:
                if child.poll() is None:
                    child.kill()
                child.wait(timeout=10)
        self.assertNotEqual(child.returncode, 0, "the child must be killed before normal teardown")

    def restart(self):
        log_path = self.folder / "restart.log"
        with log_path.open("wb") as log:
            child = self.launch("restart", log)
            try:
                status = child.wait(timeout=20)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=10)
        self.assertEqual(status, 0, log_path.read_text(errors="replace"))
        return json.loads((self.folder / "restart.json").read_text(encoding="utf-8"))

    def assert_original(self, record):
        self.assertEqual(record["input"], ORIGINAL)
        self.assertEqual(record["memo"], MEMO)
        self.assertEqual(record["images"], [CAPTURE])

    @unittest.skipUnless(HAS_QT, "requires PySide6 for production quick input")
    def test_kill_with_provider_pending_preserves_source_without_invented_proposals(self):
        self.interrupt("before-receipt")
        self.assertEqual(self.restart(), {})
        with DesktopStore(self.db) as store:
            record = store.source(self.source_id)
            self.assert_original(record)
            self.assertEqual(record["state"], "pending")
            self.assertFalse(record["has_receipt"])
            self.assertEqual(record["proposals"], [])
            self.assertEqual(store.tasks(), [])
        self.assertEqual((self.folder / "engine.log").read_text(encoding="utf-8").splitlines(), ["initial-analysis"])

    @unittest.skipUnless(HAS_QT, "requires PySide6 for production quick input")
    def test_kill_after_raw_receipt_replays_on_restart_and_approves_once(self):
        self.interrupt("after-receipt")
        with DesktopStore(self.db) as store:
            record = store.source(self.source_id)
            self.assert_original(record)
            self.assertTrue(record["has_receipt"])
            self.assertEqual(record["state"], "pending")
            self.assertEqual(store.tasks(), [])
        self.assertEqual(self.restart(), {str(self.source_id): "applied"})
        self.assertEqual(self.restart(), {})
        with DesktopStore(self.db) as store:
            record = store.source(self.source_id)
            self.assert_original(record)
            self.assertEqual(record["state"], "ready")
            self.assertFalse(record["has_receipt"])
            self.assertEqual([item["title"] for item in record["proposals"]], [item["title"] for item in PROPOSALS])
            self.assertTrue(record["proposals"][0]["date_grounded"])
            self.assertTrue(record["proposals"][1]["deadline_omitted"])
            self.assertEqual(store.tasks(), [])
            self.assertEqual(store.approve(self.source_id, [0, 1], CONFIRMED_DATES), 2)
        self.assertEqual(self.restart(), {})
        with DesktopStore(self.db) as store:
            self.assert_original(store.source(self.source_id))
            self.assertEqual(store.approve(self.source_id, [0, 1], CONFIRMED_DATES), 0)
            self.assertEqual([item["title"] for item in store.tasks()], [item["title"] for item in PROPOSALS])
            self.assertEqual([item["due"] for item in store.tasks()], ["2028-02-29", None])
            self.assertTrue(all(store.linked_sources(item["id"])[0]["id"] == self.source_id for item in store.tasks()))
        self.assertEqual((self.folder / "engine.log").read_text(encoding="utf-8").splitlines(), ["initial-analysis"])

    def test_kill_inside_real_approval_transaction_rolls_back_tasks_links_and_markers(self):
        with DesktopStore(self.db) as store:
            self.assertTrue(store.save_receipt(self.source_id, RECEIPT, expected_revision=0))
            self.assertEqual(resume_analyses(store), {self.source_id: "applied"})
        self.interrupt("inside-approval")
        self.assertEqual(self.restart(), {})
        with DesktopStore(self.db) as store:
            record = store.source(self.source_id)
            self.assert_original(record)
            self.assertEqual(record["state"], "ready")
            self.assertEqual([item["approved"] for item in record["proposals"]], [False, False])
            self.assertEqual(store.tasks(), [])
            self.assertEqual(store.linked_sources(1), [])
            self.assertEqual(store.approve(self.source_id, [0, 1], CONFIRMED_DATES), 2)
        with DesktopStore(self.db) as store:
            self.assertEqual(store.approve(self.source_id, [0, 1], CONFIRMED_DATES), 0)
            self.assertEqual(len(store.tasks()), 2)
        self.assertFalse((self.folder / "engine.log").exists())

    def test_recurrence_interruption_preserves_online_backup_and_replays_500_occurrences(self):
        def occurrence_rows(store):
            db = store._connection
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            return [tuple(row) for row in db.execute("""
                SELECT o.occurrence_date,o.task_id,d.due_date,t.completed_at,COALESCE(b.state,'할 일')
                FROM recurrence_occurrences o JOIN tasks t ON t.id=o.task_id
                JOIN task_deadlines d ON d.task_id=t.id LEFT JOIN task_board b ON b.task_id=t.id
                ORDER BY o.occurrence_date""")]

        seeded_through = datetime.combine(RECURRENCE_START + timedelta(days=RECURRENCE_SEED - 1), local_time(12), KST)
        with DesktopStore(self.db) as store:
            planning = PlanningStore(store)
            with patch("schedule_helper.planning.today", return_value=RECURRENCE_START - timedelta(days=1)):
                planning.add_recurrence("일일 기록 검토", RECURRENCE_START, 1)
            self.assertEqual(planning.refresh_today(seeded_through), (RECURRENCE_SEED, 0))
            tasks = store.tasks()
            self.assertTrue(store.set_status(tasks[0]["id"], "끝남"))
            self.assertTrue(store.set_status(tasks[1]["id"], "하는 중"))
            original_rows = occurrence_rows(store)

        def concurrent_backup():
            log_path = self.folder / "concurrent-backup.log"
            with log_path.open("wb") as log:
                child = self.launch("backup-during-recurrence", log)
                try:
                    result = child.wait(timeout=20)
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.wait(timeout=10)
            self.assertEqual(result, 0, log_path.read_text(errors="replace"))

        self.interrupt("inside-recurrence", while_paused=concurrent_backup)
        restored = PlanningStore.copy_database(self.folder / "concurrent-backup.sqlite3", self.folder / "restore.sqlite3")
        with DesktopStore(restored) as backup:
            self.assert_original(backup.source(self.source_id))
            self.assertEqual(occurrence_rows(backup), original_rows)
            self.assertEqual(len(backup.tasks()), RECURRENCE_SEED)

        with DesktopStore(self.db) as reopened:
            self.assert_original(reopened.source(self.source_id))
            self.assertEqual(occurrence_rows(reopened), original_rows)
            self.assertEqual(len(reopened.tasks()), RECURRENCE_SEED)
            planning = PlanningStore(reopened)
            self.assertEqual(planning.refresh_today(RECURRENCE_HORIZON), (RECURRENCE_COUNT - RECURRENCE_SEED, 0))
            all_rows = occurrence_rows(reopened)
            self.assertEqual(all_rows[:RECURRENCE_SEED], original_rows)
            days = [(RECURRENCE_START + timedelta(days=offset)).isoformat() for offset in range(RECURRENCE_COUNT)]
            self.assertEqual([row[0] for row in all_rows], days)
            self.assertEqual([row[2] for row in all_rows], days)
            self.assertEqual(len({row[1] for row in all_rows}), RECURRENCE_COUNT)
            self.assertEqual(len(reopened.tasks()), RECURRENCE_COUNT)
            self.assertEqual(planning.refresh_today(seeded_through), (0, 0))
            self.assertEqual(planning.refresh_today(RECURRENCE_HORIZON), (0, 0))
            self.assertEqual(occurrence_rows(reopened), all_rows)


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "--child":
        _run_child(sys.argv[2], Path(sys.argv[3]), int(sys.argv[4]))
    else:
        unittest.main()
