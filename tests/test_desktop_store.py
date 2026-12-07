import gzip
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.operations import apply_auto, resume_analyses
from schedule_helper.planning import PlanningStore
from schedule_helper.store import TaskStore


FIXTURE = Path(__file__).with_name("fixtures") / "csharp-v071.sqlite3.gz"
PNG = b"\x89PNG\r\n\x1a\nfixture bytes"


def proposal(title, due=None, status="none", evidence=None):
    return {"title": title, "due_date": due, "date_status": status, "date_evidence": evidence}


class DesktopStoreTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "schedule.sqlite3"

    def test_csharp_v071_reads_without_migration_and_replays_existing_receipt(self):
        original = gzip.decompress(FIXTURE.read_bytes())
        self.path.write_bytes(original)
        with DesktopStore(self.path) as store:
            self.assertIsNone(store.migration_backup)
            self.assertEqual([(row["id"], row["status"], row["due"]) for row in store.tasks()],
                             [(1, "기다리는 중", "2028-02-29"), (2, "끝남", None)])
            self.assertEqual(store.linked_sources(1)[0]["number"], "실습-2028-1")
            self.assertEqual(store.source(1)["proposals"][0],
                             {"title": "시설 점검표 제출", "due_date": "2028-02-29", "date_status": "explicit",
                              "date_evidence": "마감 2028년 2월 29일", "approved": True, "position": 0})
            self.assertTrue(store.source(2)["has_receipt"])
        self.assertEqual(self.path.read_bytes(), original)
        with DesktopStore(self.path) as store:
            self.assertEqual(store.replay_receipt(2), "applied")
            self.assertEqual(store.approve(2, [0]), 1)
            self.assertEqual(store.approve(2, [0]), 0)
            self.assertEqual([row["id"] for row in store.tasks()], [1, 2, 4])
            self.assertEqual(store.linked_sources(4)[0]["id"], 2)
        with DesktopStore(self.path, read_only=True) as store:
            self.assertEqual(store.tasks()[-1]["title"], "가상 자료 검토")

    def test_legacy_upgrade_snapshots_before_changes_including_wal(self):
        legacy = TaskStore(self.path)
        try:
            legacy._connection.execute("PRAGMA journal_mode=WAL")
            old = legacy.add("기존 데이터")
            with DesktopStore(self.path) as store:
                self.assertEqual(store.tasks()[0]["id"], old.id)
                self.assertIsNotNone(store.migration_backup)
                with closing(sqlite3.connect(store.migration_backup)) as backup:
                    self.assertEqual(backup.execute("PRAGMA integrity_check").fetchone(), ("ok",))
                    self.assertEqual(backup.execute("SELECT id,title FROM tasks").fetchall(), [(old.id, old.title)])
                    self.assertNotIn("scheduled_utc", [r[1] for r in backup.execute("PRAGMA table_info(tasks)")])
                backup_path = store.migration_backup
            with DesktopStore(self.path) as reopened:
                self.assertIsNone(reopened.migration_backup)
                self.assertEqual(reopened.tasks()[0]["title"], old.title)
            self.assertEqual(len(list(self.path.parent.glob("*.pre-python-migration-*.sqlite3"))), 1)
            self.assertTrue(backup_path.exists())
        finally:
            legacy._connection.close()

    def test_source_revisions_and_partial_approval_transaction(self):
        with DesktopStore(self.path) as store:
            source = store.create_source("원본", [("image/png", PNG)], "메모")
            self.assertTrue(store.save_receipt(source, "{잘못된 응답", 0))
            self.assertTrue(store.append_source(source, "추가 원문"))
            self.assertEqual(store.replay_receipt(source), "missing")
            self.assertFalse(store.save_receipt(source, "{}", 0))
            self.assertTrue(store.save_receipt(source, "{형식 오류", 1))
            self.assertEqual(store.replay_receipt(source, 1), "rejected")
            self.assertTrue(store.source(source)["failed"])
            proposed = [proposal("제출", "2028-02-29", "explicit", "원문 날짜"),
                        proposal("후속 점검", "2028-03-01", "inferred", "다음 날")]
            self.assertTrue(store.save_receipt(source, json.dumps({"tasks": proposed}), 1))
        with DesktopStore(self.path) as store:
            self.assertEqual(store.replay_receipt(source, 1), "applied")
            self.assertEqual(store.source(source)["images"], [("image/png", PNG)])
            with self.assertRaises(ValueError):
                store.approve(source, [0, 1])
            self.assertEqual(store.tasks(), [])
            with self.assertRaises(ValueError):
                store.approve(source, [0, 0])
            self.assertEqual(store.approve(source, [0, 0], {0: "2028-02-29"}), 1)
            self.assertEqual(store.source(source)["state"], "ready")
            self.assertEqual(store.approve(source, [0]), 0)
            self.assertEqual(store.approve(source, [1], {1: None}), 1)
            self.assertEqual(store.approve(source, [0, 1]), 0)
            self.assertEqual([row["due"] for row in store.tasks()], ["2028-02-29", None])

    def test_reference_and_source_deletion_are_revision_scoped(self):
        with DesktopStore(self.path) as store:
            source = store.create_source("참고 자료")
            raw = json.dumps({"tasks": [], "no_action_required": "참고용으로 표시된 자료입니다."})
            self.assertTrue(store.save_receipt(source, raw, 0))
            self.assertEqual(store.replay_receipt(source), "applied")
            self.assertEqual(store.source(source)["no_action_required"], "참고용으로 표시된 자료입니다.")
            self.assertTrue(store.dismiss_source(source))
            self.assertIsNone(store.source(source)["no_action_required"])
            self.assertEqual(store.tasks(), [])

    def test_inconclusive_receipt_and_legacy_empty_review_recover_without_remote_calls(self):
        with DesktopStore(self.path) as store:
            pending = store.create_source("원본", [("image/png", PNG)], "메모")
            empty = json.dumps({"tasks": [], "document": {"number": "123", "sender": None,
                                                           "issued": None, "evidence": "공문번호 123"}})
            self.assertTrue(store.save_receipt(pending, empty, review_mode=2))
            legacy = store.create_source("기존 빈 검토")
            db = store._connection
            db.execute("UPDATE ai_registration_requests SET state='ready' WHERE id=?", (legacy,))
            db.execute("INSERT INTO ai_registration_policy(request_id,mode) VALUES (?,2)", (legacy,))
            db.execute("INSERT INTO ai_document_suggestions(request_id,number,evidence) VALUES (?,'1','번호 1')",
                       (legacy,))
            reference = store.create_source("참고 자료")
            self.assertTrue(store.save_receipt(reference, '{"tasks":[],"no_action_required":"참고용"}'))
            self.assertEqual(store.replay_receipt(reference), "applied")
        with DesktopStore(self.path) as reopened:
            self.assertEqual(resume_analyses(reopened), {pending: "no_proposals"})
            self.assertEqual(resume_analyses(reopened), {})
            self.assertEqual(reopened.source(reference)["state"], "ready")
            self.assertEqual(reopened.source(reference)["no_action_required"], "참고용")
            for ident in (pending, legacy):
                record = reopened.source(ident)
                self.assertEqual(record["state"], "pending")
                self.assertTrue(record["failed"])
                self.assertFalse(record["has_receipt"])
                self.assertIsNone(record["suggested_number"])
            record = reopened.source(pending)
            self.assertEqual((record["input"], record["memo"], record["images"]),
                             ("원본", "메모", [("image/png", PNG)]))
            self.assertTrue(reopened.save_receipt(legacy, json.dumps({"tasks": [proposal("업무")]}), review_mode=2))
            self.assertEqual(reopened.replay_receipt(legacy), "applied")
            self.assertEqual(reopened.tasks(), [])

    def test_stale_receipt_is_replaced_without_discarding_a_current_receipt(self):
        raw = json.dumps({"tasks": [proposal("검토")]})
        with DesktopStore(self.path) as store:
            source = store.create_source("원본")
            self.assertTrue(store.set_source_memo(source, "수정한 메모"))
            store._connection.execute(
                "INSERT INTO ai_registration_receipts(request_id,revision,review_mode,response) VALUES (?,?,?,?)", (source, 0, 0, raw)
            )
        with DesktopStore(self.path) as store:
            self.assertFalse(store.source(source)["has_receipt"])
            self.assertFalse(store.sources()[0]["has_receipt"])
            self.assertTrue(store.save_receipt(source, raw, 1))
            self.assertFalse(store.save_receipt(source, raw, 0))
            self.assertEqual(store.replay_receipt(source, 0), "missing")
            self.assertTrue(store.source(source)["has_receipt"])
            self.assertEqual(store.replay_receipt(source, 1), "applied")
            self.assertEqual(store.approve(source, [0]), 1)

    def test_malformed_receipt_encoding_can_be_retried(self):
        with DesktopStore(self.path) as store:
            source = store.create_source("원본")
            store._connection.execute(
                "INSERT INTO ai_registration_receipts(request_id,revision,review_mode,response) VALUES (?,0,0,CAST(X'FF' AS TEXT))", (source,)
            )
        with DesktopStore(self.path) as store:
            self.assertEqual(store.replay_receipt(source, 0), "rejected")
            record = store.source(source)
            self.assertEqual(record["input"], "원본")
            self.assertTrue(record["failed"])
            self.assertFalse(record["has_receipt"])
            raw = json.dumps({"tasks": [proposal("재시도한 검토")]})
            self.assertTrue(store.save_receipt(source, raw, 0))
            self.assertEqual(store.replay_receipt(source, 0), "applied")

    def test_approval_rejects_invalid_persisted_positions_and_dates(self):
        cases = (
            "UPDATE ai_registration_items SET position=position+1 WHERE request_id=? AND position=1",
            "UPDATE ai_registration_items SET due_date='2028-02-30' WHERE request_id=? AND position=1",
        )
        with DesktopStore(self.path) as store:
            for statement in cases:
                with self.subTest(statement=statement):
                    source = store.create_source("원본")
                    items = [proposal("검토"), proposal("제출", "2028-02-29", "explicit", "원문 날짜")]
                    self.assertTrue(store.save_proposals(source, items))
                    with self.assertRaises(ValueError):
                        store.approve(source, [0, False])
                    store._connection.execute(statement, (source,))
                    with self.assertRaises(ValueError):
                        store.approve(source, [0, 1])
                    self.assertFalse(store.tasks())
                    self.assertEqual(store._connection.execute(
                        "SELECT SUM(approved) FROM ai_registration_items WHERE request_id=?", (source,)
                    ).fetchone()[0], 0)

    def test_source_snapshot_joins_write_and_attachment_preserves_original_text(self):
        with DesktopStore(self.path) as store:
            source = store.create_source(" \n\t ", [("image/png", PNG)])
            self.assertTrue(store.append_source(source, images=[("image/png", PNG + b"2")]))
            with store._write() as connection:
                connection.execute("UPDATE ai_registration_requests SET memo='수정' WHERE id=?", (source,))
                record = store.source(source)
                self.assertEqual(record["input"], " \n\t ")
                self.assertEqual(record["memo"], "수정")
                self.assertEqual(record["images"], [("image/png", PNG), ("image/png", PNG + b"2")])
            self.assertEqual(store.source(source)["memo"], "수정")

    def test_category_confirmed_batch_uses_only_current_exact_proposals(self):
        with DesktopStore(self.path) as store:
            store.set_setting("notification_category:학사", "default")
            store.set_setting("notification_category:시설", "default")
            self.assertEqual(store.ai_categories(), ["학사/학생/교무", "사업/예산", "시설/서무", "학사", "시설"])
            source = store.create_source("출석부 제출\n시설 점검")
            items = [dict(proposal("출석부 제출"), category="학사", category_evidence="출석부  제출"),
                     dict(proposal("시설 점검"), category="시설", category_evidence="시설 점검")]
            self.assertTrue(store.save_proposals(source, items))
        with DesktopStore(self.path) as store:
            first, second = store.source(source)["proposals"]
            self.assertEqual((first["category"], first["category_evidence"], first["category_grounded"]),
                             ("학사", "출석부 제출", True))
            self.assertTrue(second["category_grounded"])
            category = next(row for row in store.categories() if row["name"] == "시설")
            store.delete_category(category["id"], archive=True)
            with self.assertRaises(ValueError):
                store.approve(source, [0, 1], confirmed_categories={0: "학사", 1: "시설"})
            self.assertFalse(store.tasks())
            self.assertEqual(store.approve(source, [0, 1], confirmed_categories={0: "학사", 1: None}), 2)
            self.assertEqual(store.approve(source, [0, 1], confirmed_categories={0: "학사", 1: None}), 0)
            self.assertEqual([task["category"] for task in store.tasks()], ["학사", ""])

    def test_category_unsupported_text_is_omitted_and_unknown_name_cannot_be_approved(self):
        with DesktopStore(self.path) as store:
            store.set_setting("notification_category:학사", "default")
            source = store.create_source("회의 안내", memo="회의록 작성")
            items = [dict(proposal("회의 확인"), category="학사", category_evidence="회의록 작성"),
                     dict(proposal("안내 확인"), category="새 분류", category_evidence="회의 안내")]
            self.assertTrue(store.save_proposals(source, items))
            self.assertTrue(all("category" not in item for item in store.source(source)["proposals"]))
            self.assertIsNone(store._connection.execute(
                "SELECT 1 FROM sqlite_master WHERE name='ai_registration_categories'"
            ).fetchone())
            with self.assertRaises(ValueError):
                store.approve(source, [0], confirmed_categories={0: "학사"})
            self.assertEqual(store.approve(source, [0, 1]), 2)

    def test_image_category_stays_unverified_until_review_and_purges_with_original(self):
        with DesktopStore(self.path) as store:
            store.set_setting("notification_category:학사", "default")
            source = store.create_source("제출 자료 마감 2028-02-29", [("image/png", PNG)])
            item = dict(proposal("제출 자료", "2028-02-29", "explicit", "제출 자료 마감 2028-02-29"),
                        category="학사", category_evidence="수업 운영계획")
            self.assertTrue(store.save_receipt(source, json.dumps({"tasks": [item]}), review_mode=1))
            self.assertEqual(store.replay_receipt(source), "applied")
            suggested = store.source(source)["proposals"][0]
            self.assertEqual(suggested["category"], "학사")
            self.assertFalse(suggested["category_grounded"])
            self.assertEqual(apply_auto(store, source), 0)
            self.assertEqual(store.approve(source, [0], confirmed_categories={0: "학사"}), 1)
            task = store.tasks()[0]
            self.assertEqual(task["category"], "학사")
            planning = PlanningStore(store)
            self.assertTrue(planning.archive_task(task["id"]))
            self.assertEqual(planning.delete_archive_sources(task["id"], (1, 0)), (1, 0))
            self.assertFalse(store._connection.execute(
                "SELECT 1 FROM ai_registration_categories WHERE request_id=?", (source,)
            ).fetchone())

    def test_manual_tasks_validate_dates_and_keep_completed_timestamp(self):
        with DesktopStore(self.path) as store:
            task = store.add_manual("시설 점검표", "2028-02-29")
            with self.assertRaises(ValueError):
                store.add_manual("유효하지 않은 날짜", "2026-02-29")
            self.assertTrue(store.set_status(task, "하는 중"))
            self.assertTrue(store.set_status(task, "끝남"))
            completed = store.tasks()[0]["completed_utc"]
            self.assertTrue(store.set_status(task, "완료"))
            self.assertEqual(store.tasks()[0]["completed_utc"], completed)
            self.assertTrue(store.set_status(task, "할 일"))
            self.assertIsNone(store.tasks()[0]["completed_utc"])


if __name__ == "__main__":
    unittest.main()
