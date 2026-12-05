from pathlib import Path
from contextlib import closing
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from schedule_helper import attachments
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import PlanningStore

CAPTURE = b"\x89PNG\r\n\x1a\nimage fixture bytes"


class AttachmentObjectTests(TestCase):
    def test_migrates_legacy_bytes_and_portable_backup_keeps_one_shared_object(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "schedule.db"
            with DesktopStore(path) as previous:
                first = previous.create_source("첫 자료", [("image/png", CAPTURE)])
                second = previous.create_source("둘째 자료", [("image/png", CAPTURE)])
            with DesktopStore(path, product_profile=True) as store:
                self.assertEqual(store.source(first)["images"], [("image/png", CAPTURE)])
                self.assertEqual(store.source(second)["images"], [("image/png", CAPTURE)])
                self.assertEqual(store._connection.execute("SELECT COUNT(*) FROM attachment_objects").fetchone()[0], 1)
                self.assertEqual(store._connection.execute(
                    "SELECT SUM(length(data)) FROM ai_registration_images").fetchone()[0], 0)
                self.assertNotIn(CAPTURE, path.read_bytes())
                backup = PlanningStore(store).backup(root / "backup.sqlite3")
            restored = root / "new" / "restored.db"
            restored.parent.mkdir()
            PlanningStore.copy_database(backup, restored)
            with DesktopStore(restored, product_profile=True) as store:
                self.assertEqual(store.source(first)["images"], [("image/png", CAPTURE)])
                self.assertEqual(store.source(second)["images"], [("image/png", CAPTURE)])

    def test_path_mode_marks_changed_original_without_opening_replacement(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            file = root / "capture.png"
            file.write_bytes(CAPTURE)
            with DesktopStore(root / "schedule.db", product_profile=True) as store:
                store.set_setting("source_retention", "path")
                source = store.create_source(images=[("image/png", CAPTURE)], attachment_paths={("image", 0): file})
                self.assertEqual(store.source(source)["images"], [("image/png", CAPTURE)])
                file.write_bytes(CAPTURE + b"changed")
                record = store.source(source)
                self.assertEqual(record["images"], [])
                self.assertEqual(record["attachment_files"][0]["state"], "changed")
                with self.assertRaisesRegex(ValueError, "해시"):
                    store.relink_attachment(source, "image", 0, file)
                replacement = root / "same-capture.png"
                replacement.write_bytes(CAPTURE)
                self.assertTrue(store.relink_attachment(source, "image", 0, replacement))
                self.assertEqual(store.source(source)["images"], [("image/png", CAPTURE)])

    def test_changed_default_does_not_discard_existing_copy_and_new_extraction_preserves_text(self):
        with TemporaryDirectory() as directory:
            with DesktopStore(Path(directory) / "schedule.db", product_profile=True) as store:
                kept = store.create_source("먼저 선택한 원문", [("image/png", CAPTURE)])
                store.set_setting("source_retention", "extracted")
                doc = {"file_name": "안내.txt", "data": b"fixture", "status": "extracted",
                       "extracted_text": "일정 안내", "detail": "본문을 읽었습니다"}
                extracted = store.create_source("지울 원문", [("image/png", CAPTURE)], documents=[doc])
                self.assertTrue(store.dismiss_source(kept))
                self.assertTrue(store.dismiss_source(extracted))
                attachments.collect(store)
                self.assertEqual(store.source(kept)["images"], [("image/png", CAPTURE)])
                self.assertEqual(store.source(kept)["input"], "먼저 선택한 원문")
                saved = store.source(extracted)
                self.assertEqual(saved["images"], [])
                self.assertEqual(saved["documents"][0]["extracted_text"], "일정 안내")
                self.assertFalse(saved["documents"][0]["data"])

    def test_migration_disk_error_preserves_embedded_legacy_source(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "schedule.db"
            with DesktopStore(path) as previous:
                source = previous.create_source(images=[("image/png", CAPTURE)])
            with mock.patch.object(attachments, "_publish", side_effect=OSError("simulated disk failure")):
                with self.assertRaisesRegex(OSError, "disk failure"):
                    DesktopStore(path, product_profile=True)
            with DesktopStore(path) as untouched:
                self.assertEqual(untouched.source(source)["images"], [("image/png", CAPTURE)])
            with DesktopStore(path, product_profile=True) as reopened:
                self.assertEqual(reopened.source(source)["images"], [("image/png", CAPTURE)])

    def test_corrupted_embedded_copy_rejects_restore_before_publishing(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            with DesktopStore(root / "schedule.db", product_profile=True) as store:
                source = store.create_source(images=[("image/png", CAPTURE)])
                backup = PlanningStore(store).backup(root / "backup.sqlite3")
                with closing(sqlite3.connect(backup, isolation_level=None)) as damaged:
                    damaged.execute("UPDATE ai_registration_images SET data=? WHERE request_id=?",
                                    (CAPTURE.replace(b"image", b"wrong"), source))
                output = root / "restored.db"
                with self.assertRaisesRegex(ValueError, "해시"):
                    PlanningStore.copy_database(backup, output)
                self.assertFalse(output.exists())
                self.assertEqual(store.source(source)["images"], [("image/png", CAPTURE)])

    def test_work_log_joins_shared_objects_and_survives_independent_restore(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            data = b"reference document bytes"
            document = {"file_name": "일지.txt", "data": data, "status": "extracted",
                        "extracted_text": "이전 업무일지", "detail": "본문을 읽었습니다"}
            with DesktopStore(root / "schedule.db", product_profile=True) as store:
                request = store.create_source(documents=[document])
                planner = PlanningStore(store)
                draft = planner.start_history_draft(document["extracted_text"], document=document)
                self.assertEqual(planner.history_draft_file(draft), data)
                self.assertEqual(store._connection.execute("SELECT COUNT(*) FROM attachment_objects").fetchone()[0], 1)
                self.assertEqual(store._connection.execute(
                    "SELECT COUNT(*) FROM history_attachment_files").fetchone()[0], 1)
                self.assertNotIn(data, store.path.read_bytes())
                backup = planner.backup(root / "backup.sqlite3")
            restored = root / "separate" / "restored.db"
            restored.parent.mkdir()
            PlanningStore.copy_database(backup, restored)
            with DesktopStore(restored, product_profile=True) as store:
                self.assertEqual(PlanningStore(store).history_draft_file(draft), data)
                self.assertEqual(store.source(request)["documents"][0]["data"], data)

    def test_backup_with_missing_original_or_manifest_reference_is_rejected(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            with DesktopStore(root / "schedule.db", product_profile=True) as store:
                source = store.create_source(images=[("image/png", CAPTURE)])
                planner = PlanningStore(store)
                for index, sql in enumerate((
                        "UPDATE ai_registration_images SET data=X'' WHERE request_id=?",
                        "DELETE FROM source_attachment_files WHERE request_id=?")):
                    with self.subTest(sql=sql):
                        backup = planner.backup(root / f"damaged-{index}.sqlite3")
                        with closing(sqlite3.connect(backup, isolation_level=None)) as damaged:
                            damaged.execute(sql, (source,))
                        destination = root / "restore.sqlite3"
                        with self.assertRaisesRegex(ValueError, "백업"):
                            PlanningStore.copy_database(backup, destination)
                        self.assertFalse(destination.exists())

    def test_legacy_work_log_blob_migrates_without_losing_pending_draft(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "schedule.db"
            document = {"file_name": "작년.txt", "data": b"original bytes", "status": "partial",
                        "extracted_text": "이전 업무일지", "detail": "일부만 읽었습니다"}
            with DesktopStore(path) as previous:
                draft = PlanningStore(previous).start_history_draft(document["extracted_text"], document=document)
            with DesktopStore(path, product_profile=True) as store:
                planner = PlanningStore(store)
                self.assertEqual(planner.history_draft_file(draft), document["data"])
                self.assertEqual(planner.history_drafts()[0]["extraction_detail"], document["detail"])
                self.assertEqual(store._connection.execute("SELECT COUNT(*) FROM history_import_files").fetchone()[0], 0)
