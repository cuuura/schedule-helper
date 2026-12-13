"""Task detail bundle F: elided 업무 묶음 chip, split 알림 date/time, and the 원본·근거 tab (add / unlink / edit text)."""
import os
import unittest
from datetime import timedelta
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QLabel, QLineEdit, QMessageBox, QPushButton, QTabWidget

from schedule_helper import qt_details
from schedule_helper.command_store import (CommandService, attach_source, open_inbox_sources, unlink_source,
                                           update_source_text)
from schedule_helper.operations import reminder_value
from tests.test_task_management_fixes import QtCase

LONG_GROUP = "2026학년도 2학기 학과 교육과정 개편 및 학생 지도 계획 수립에 관한 협조 요청 공문 처리 현황 보고 " * 2


def history(store, ident):
    return [row[0] for row in store._connection.execute("SELECT event FROM task_history WHERE task_id=? ORDER BY id", (ident,))]


class SourceStoreTests(QtCase):
    def setUp(self):
        super().setUp()
        self.ident = self.store.add_manual("공문 처리", (self.day + timedelta(days=9)).isoformat())

    def links(self):
        return [row[0] for row in self.store._connection.execute(
            "SELECT request_id FROM ai_task_sources WHERE task_id=? ORDER BY request_id", (self.ident,))]

    def test_attach_new_text_links_it_and_writes_history(self):
        source = attach_source(self.store, self.ident, text="회신 기한은 12월 20일입니다.")
        self.assertEqual(self.links(), [source])
        self.assertEqual(self.store.source(source)["state"], "approved")
        self.assertEqual(history(self.store, self.ident)[-1], f"원본 연결 · 자료 {source}")
        self.assertNotIn(source, [row["id"] for row in open_inbox_sources(self.store)])

    def test_attach_inbox_item_including_an_excluded_one(self):
        pending = self.store.create_source("입력함 글")
        excluded = self.store.create_source("제외한 글")
        self.store.dismiss_source(excluded)
        self.assertEqual({row["id"] for row in open_inbox_sources(self.store)}, {pending, excluded})
        attach_source(self.store, self.ident, source_id=pending)
        attach_source(self.store, self.ident, source_id=excluded)
        self.assertEqual(self.links(), [pending, excluded])
        self.assertEqual(self.store.source(excluded)["state"], "approved")

    def test_attach_refuses_missing_and_empty_without_leaving_a_source(self):
        with self.assertRaises(ValueError):
            attach_source(self.store, self.ident, source_id=9999)
        before = len(self.store.sources(include_dismissed=True))
        with self.assertRaises(ValueError):
            attach_source(self.store, self.ident, text="  ")
        self.assertEqual(len(self.store.sources(include_dismissed=True)), before)
        self.assertEqual(self.links(), [])

    def test_attach_refuses_an_item_with_proposals_left_to_review(self):
        source = self.store.create_source("제안이 남은 글")
        with mock.patch.object(type(self.store), "_proposals", return_value=[{"approved": False}]):
            with self.assertRaises(ValueError):
                attach_source(self.store, self.ident, source_id=source)
        self.assertEqual(self.links(), [])

    def test_unlink_returns_the_source_to_the_inbox_and_keeps_its_text(self):
        source = attach_source(self.store, self.ident, text="되돌릴 근거")
        self.assertTrue(unlink_source(self.store, self.ident, source))
        self.assertEqual(self.links(), [])
        record = self.store.source(source)
        self.assertEqual((record["state"], record["input"]), ("pending", "되돌릴 근거"))
        self.assertIn(source, [row["id"] for row in open_inbox_sources(self.store)])
        self.assertIn("입력함으로 되돌림", history(self.store, self.ident)[-1])
        with self.assertRaises(ValueError):
            unlink_source(self.store, self.ident, source)

    def test_unlink_of_a_shared_source_leaves_it_with_the_other_task(self):
        other = self.store.add_manual("다른 업무")
        source = attach_source(self.store, self.ident, text="공용 근거")
        self.store._connection.execute("INSERT INTO ai_task_sources(task_id,request_id) VALUES (?,?)", (other, source))
        self.store._connection.commit()
        self.assertFalse(unlink_source(self.store, self.ident, source))
        self.assertEqual(self.store.source(source)["state"], "approved")
        self.assertNotIn("입력함", history(self.store, self.ident)[-1])

    def test_update_text_bumps_revision_and_records_each_linked_task(self):
        source = attach_source(self.store, self.ident, text="처음 글")
        revision = self.store.source(source)["revision"]
        self.assertTrue(update_source_text(self.store, source, "고친 글"))
        record = self.store.source(source)
        self.assertEqual((record["input"], record["revision"]), ("고친 글", revision + 1))
        self.assertEqual(history(self.store, self.ident)[-1], f"원본 글 수정 · 자료 {source}")
        self.assertFalse(update_source_text(self.store, source, "고친 글"))
        with self.assertRaises(ValueError):
            update_source_text(self.store, source, "   ")
        with self.assertRaises(ValueError):
            update_source_text(self.store, source, "가" * 8001)
        with self.assertRaises(ValueError):
            update_source_text(self.store, 9999, "없음")
        self.assertEqual(self.store.source(source)["input"], "고친 글")

    def test_source_changes_do_not_break_the_task_change_history(self):
        source = attach_source(self.store, self.ident, text="근거")
        unlink_source(self.store, self.ident, source)
        CommandService(self.store).task_change_history()  # still readable


class DetailLayoutTests(QtCase):
    def test_long_group_name_is_elided_with_the_full_name_in_the_tooltip(self):
        ident = self.store.add_manual("묶음 업무", (self.day + timedelta(days=9)).isoformat())
        source = self.store.create_source(LONG_GROUP)
        from schedule_helper.operations import link_source
        link_source(self.store, source, ident, None)
        seen = {}

        def act(dialog):
            chip = dialog.findChild(QLabel, "task.detail.groupChip")
            seen.update(chip=chip, tip=chip.toolTip(), type=type(chip).__name__, hint=chip.sizeHint().width())
            return False
        self.detail(ident, act)
        self.assertEqual(seen["type"], "_ElidedChip")
        self.assertTrue(seen["tip"].startswith("2026학년도"))
        self.assertGreater(seen["hint"], 600)

    def test_date_fields_keep_a_readable_minimum_width(self):
        ident = self.store.add_manual("폭", (self.day + timedelta(days=9)).isoformat())
        seen = {}

        def act(dialog):
            dialog.resize(900, 700)
            self.app.processEvents()
            due = self.field(dialog, "실제 마감")
            seen["due"] = (due.minimumWidth(), due.width(), due.fontMetrics().horizontalAdvance("2026-12-22"))
            seen["cards"] = [box.minimumWidth() for box in dialog.findChildren(qt_details.QGroupBox)[:2]]
            return False
        self.detail(ident, act)
        self.assertGreaterEqual(seen["due"][0], seen["due"][2] + 8)
        self.assertGreaterEqual(seen["due"][1], seen["due"][2])
        self.assertTrue(all(width >= qt_details.CARD_MIN_WIDTH for width in seen["cards"]))

    def test_dialog_never_exceeds_the_work_area(self):
        ident = self.store.add_manual("작은 화면")
        sizes = {}

        class Area:
            def availableGeometry(self):
                from PySide6.QtCore import QRect
                return QRect(0, 0, 1024, 720)
        with mock.patch.object(qt_details.QGuiApplication, "primaryScreen", return_value=Area()):
            dialog = qt_details.build_task_dialog(None, self.store, self.row(ident))
        self.addCleanup(self.delete, dialog)
        sizes["w"], sizes["h"] = dialog.width(), dialog.height()
        self.assertLessEqual(sizes["w"], 1024)
        self.assertLessEqual(sizes["h"], 720)


class ReminderSplitTests(QtCase):
    def setUp(self):
        super().setUp()
        self.ident = self.store.add_manual("알림", (self.day + timedelta(days=20)).isoformat())

    def fill(self, day, clock):
        def act(dialog):
            dialog.findChild(QPushButton, "task.detail.alarm.fixed").click()
            dialog.findChild(QLineEdit, "task.detail.alarm.date").setText(day)
            dialog.findChild(QLineEdit, "task.detail.alarm.time").setText(clock)
        return self.detail(self.ident, act)

    def test_date_and_time_are_stored_as_one_reminder(self):
        self.fill("2099-05-06", "07:08")
        self.assertEqual(self.row(self.ident)["reminder_utc"], reminder_value({}, "2099-05-06 07:08"))

    def test_a_stored_reminder_fills_both_fields(self):
        self.fill("2099-05-06", "07:08")
        seen = {}

        def act(dialog):
            seen["date"] = dialog.findChild(QLineEdit, "task.detail.alarm.date").text()
            seen["time"] = dialog.findChild(QLineEdit, "task.detail.alarm.time").text()
            return False
        self.detail(self.ident, act)
        self.assertEqual((seen["date"], seen["time"]), ("2099-05-06", "07:08"))

    def test_half_filled_pairs_say_what_is_missing(self):
        for day, clock, message in (("2099-05-06", "", "알림 시각을 입력하세요"), ("", "09:00", "알림 날짜를 입력하세요"),
                                    ("2099-13-01", "09:00", "알림은 YYYY-MM-DD HH:MM 형식")):
            with self.subTest(day=day, clock=clock):
                seen = self.fill(day, clock)
                self.assertIn(message, seen["errors"]["task.detail.error.reminder"])
        self.assertIsNone(self.row(self.ident)["reminder_utc"])


class SourcesTabTests(QtCase):
    def setUp(self):
        super().setUp()
        self.ident = self.store.add_manual("원본 탭", (self.day + timedelta(days=9)).isoformat())

    def tab(self, act):
        def drive(dialog):
            return act(dialog)
        return self.detail(self.ident, drive)

    def test_empty_tab_offers_three_buttons(self):
        seen = {}

        def act(dialog):
            for key in ("inbox", "file", "text"):
                seen[key] = dialog.findChild(QPushButton, "task.detail.sources.add." + key).text()
            seen["empty"] = dialog.findChild(QLabel, "task.detail.sources.empty") is not None
            return False
        self.tab(act)
        self.assertEqual(seen, {"inbox": "입력함 항목 연결…", "file": "파일·캡처 추가…", "text": "글 붙여넣기…", "empty": True})

    def test_pasted_text_is_linked_then_edited_then_unlinked_back_to_the_inbox(self):
        seen = {}

        def act(dialog):
            with mock.patch.object(qt_details, "ask_source_text", return_value="붙여 넣은 근거"):
                dialog.findChild(QPushButton, "task.detail.sources.add.text").click()
            seen["after_add"] = dialog.findChild(QPushButton, "task.detail.sources.unlink") is not None
            with mock.patch.object(qt_details, "ask_source_text", return_value="고친 근거"):
                dialog.findChild(QPushButton, "task.detail.sources.edit").click()
            seen["text"] = [row["input"] for row in self.store.linked_sources(self.ident)]
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes) as ask:
                dialog.findChild(QPushButton, "task.detail.sources.unlink").click()
            seen["asked"] = ask.call_args[0][2]
            seen["back"] = dialog.findChild(QLabel, "task.detail.sources.empty") is not None
            return False
        self.tab(act)
        self.assertTrue(seen["after_add"])
        self.assertEqual(seen["text"], ["고친 근거"])
        self.assertIn("입력함으로 돌아가", seen["asked"])
        self.assertTrue(seen["back"])
        self.assertEqual([row["state"] for row in self.store.sources()], ["pending"])

    def test_declining_the_confirmation_keeps_the_link(self):
        attach_source(self.store, self.ident, text="유지")

        def act(dialog):
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No):
                dialog.findChild(QPushButton, "task.detail.sources.unlink").click()
            return False
        self.tab(act)
        self.assertEqual(len(self.store.linked_sources(self.ident)), 1)

    def test_inbox_item_can_be_picked_and_cancel_changes_nothing(self):
        item = self.store.create_source("입력함에서 고를 글")

        def cancel(dialog):
            with mock.patch.object(qt_details, "choose_inbox_source", return_value=None):
                dialog.findChild(QPushButton, "task.detail.sources.add.inbox").click()
            return False
        self.tab(cancel)
        self.assertEqual(self.store.linked_sources(self.ident), [])

        def pick(dialog):
            with mock.patch.object(qt_details, "choose_inbox_source", return_value=item):
                dialog.findChild(QPushButton, "task.detail.sources.add.inbox").click()
            return False
        self.tab(pick)
        self.assertEqual([row["id"] for row in self.store.linked_sources(self.ident)], [item])

    def test_empty_inbox_says_so(self):
        def act(dialog):
            with mock.patch.object(QMessageBox, "information") as info:
                dialog.findChild(QPushButton, "task.detail.sources.add.inbox").click()
            self.assertIn("연결할 입력함 항목이 없습니다", info.call_args[0][2])
            return False
        self.tab(act)

    def test_file_button_links_a_text_document(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "공문.txt"
            path.write_text("제출 기한 2026-12-30", encoding="utf-8")

            def act(dialog):
                with mock.patch.object(qt_details.QFileDialog, "getOpenFileNames", return_value=([str(path)], "")):
                    dialog.findChild(QPushButton, "task.detail.sources.add.file").click()
                return False
            self.tab(act)
        linked = self.store.linked_sources(self.ident)
        self.assertEqual(len(linked), 1)
        self.assertEqual(self.store.source(linked[0]["id"])["documents"][0]["file_name"], "공문.txt")

    def test_attach_error_is_shown_not_raised(self):
        def act(dialog):
            with mock.patch.object(qt_details, "ask_source_text", return_value="가" * 9000), \
                    mock.patch.object(QMessageBox, "information") as info:
                dialog.findChild(QPushButton, "task.detail.sources.add.text").click()
            self.assertIn("8,000", info.call_args[0][2])
            return False
        self.tab(act)
        self.assertEqual(self.store.linked_sources(self.ident), [])

    def test_saving_after_linking_is_not_refused_as_changed(self):
        def act(dialog):
            with mock.patch.object(qt_details, "ask_source_text", return_value="연결 뒤 저장"):
                dialog.findChild(QPushButton, "task.detail.sources.add.text").click()
            dialog.findChild(QLineEdit, "task.detail.name").setText("이름 바꿈")
        with mock.patch.object(QMessageBox, "warning") as warning:
            self.tab(act)
        warning.assert_not_called()
        self.assertEqual(self.row(self.ident)["title"], "이름 바꿈")


if __name__ == "__main__":
    unittest.main()
