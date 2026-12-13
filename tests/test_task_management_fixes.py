"""TM-01..TM-15 of docs/qa/TASK-MANAGEMENT-FIXES.md: task status, detail, waiting, group, category and history fixes."""
import os
import re
import unittest
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent, QTimer, Qt
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QDialogButtonBox, QLabel, QLineEdit, QMessageBox,
                               QPushButton)

from schedule_helper.command_store import CommandService
from schedule_helper.desktop import Workspace
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.operations import save_details
from schedule_helper.planning import PlanningStore, today
from schedule_helper.qt_details import show_task
from schedule_helper.search_filters import STATUS_CHOICES
from schedule_helper.waiting import auto_return_enabled

DETAILS = dict(condition="", completion_check="", priority=0, lead_days=0)
ARCHIVED = "보관된 업무"
HISTORY = "변경 이력"


class StoreCase(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = DesktopStore(Path(directory.name) / "tm.db")
        self.addCleanup(self.store.close)
        self.plan = PlanningStore(self.store)
        self.commands = CommandService(self.store)
        self.day = today()

    def row(self, ident):
        return next(task for task in self.store.tasks() if task["id"] == ident)

    def board(self, ident):
        found = self.store._connection.execute("SELECT * FROM task_board WHERE task_id=?", (ident,)).fetchone()
        return dict(found) if found else None

    def edit(self, ident, **kw):
        """A detail save the way the dialog does it: untouched fields keep the values the form shows."""
        from schedule_helper.operations import task_plan

        task = self.row(ident)
        plan = task_plan(self.store, ident)
        details = dict(condition=plan.get("condition", ""), completion_check=plan.get("completion_check", ""),
                       priority=plan.get("priority", 0), lead_days=plan.get("lead_days", 0),
                       importance=task["importance"])
        details.update(kw.pop("details", {}))
        args = dict(title=task["title"], due=task["due"], recheck=task["recheck_date"], recheck_time=task["recheck_time"],
                    status=task["status"], category=task["category"], reminder=task["reminder_utc"])
        args.update(kw)
        return save_details(self.store, task, args["title"], args["due"], details, args["category"], args["recheck"],
                            args["reminder"], status=args["status"], recheck_time=args["recheck_time"],
                            auto_return=args.get("auto_return"))

    def add_waiting(self, title="대기 업무", *, auto_return=True, days=3, clock="10:00", due=10):
        ident = self.store.add_manual(title, (self.day + timedelta(days=due)).isoformat())
        self.plan.set_waiting(ident, self.day + timedelta(days=days), recheck_time=clock, auto_return=auto_return)
        return ident


class StoreTests(StoreCase):
    def test_tm01_category_assignment_on_tasks_that_already_have_a_board_row(self):
        categories = {item["name"]: item["id"] for item in self.store.categories()}
        started = self.store.add_manual("하는 중 업무")
        self.store.set_status(started, "하는 중")
        waiting = self.add_waiting("대기 업무")
        detailed = self.store.add_manual("상세 저장 업무")
        self.edit(detailed, title="상세 저장 업무 2")
        for ident in (started, waiting, detailed):
            self.assertIsNotNone(self.board(ident))
            self.store.assign_category(ident, categories["사업/예산"])
            self.assertEqual(self.row(ident)["category"], "사업/예산")
            self.store.assign_category(ident, categories["시설/서무"])
            self.assertEqual((self.row(ident)["category"], self.row(ident)["category_id"]),
                             ("시설/서무", categories["시설/서무"]))
            self.store.assign_category(ident, None)
            self.assertEqual(self.row(ident)["category"], "")
        fresh = self.store.add_manual("새 업무")
        self.store.assign_category(fresh, categories["사업/예산"])
        self.assertEqual(self.row(fresh)["category"], "사업/예산")

    def test_tm02_completing_a_waiting_task_clears_its_waiting_values(self):
        ident = self.add_waiting()
        self.assertTrue(self.store.set_status(ident, "끝남"))
        board = self.board(ident)
        self.assertNotEqual(board["state"], "기다리는 중")
        self.assertEqual((board["recheck_date"], board["waiting_revision"]), (None, None))
        self.assertFalse(auto_return_enabled(self.store._connection, ident))
        self.assertEqual((self.row(ident)["status"], self.row(ident)["recheck_date"], self.row(ident)["recheck_time"]),
                         ("끝남", None, None))
        self.edit(ident, title="완료 뒤 이름 변경")
        self.assertEqual((self.row(ident)["status"], self.board(ident)["state"]), ("끝남", "할 일"))
        # undoing the completion brings the date, clock and auto return back
        change = self.commands.recent_task_change(ident)
        self.commands.restore_transaction(change["transaction"])

    def test_tm02_completion_undo_restores_recheck_clock_and_auto_return(self):
        ident = self.add_waiting()
        self.store.set_status(ident, "끝남")
        change = self.commands.recent_task_change(ident)
        self.assertEqual(self.commands.restore_transaction(change["transaction"]), 1)
        task = self.row(ident)
        self.assertEqual((task["status"], task["recheck_date"], task["recheck_time"]),
                         ("기다리는 중", (self.day + timedelta(days=3)).isoformat(), "10:00"))
        self.assertTrue(auto_return_enabled(self.store._connection, ident))

    def test_tm02_completion_through_detail_chat_and_review_paths_clears_waiting(self):
        via_detail = self.add_waiting("상세로 완료")
        self.edit(via_detail, status="끝남")
        self.assertEqual(self.board(via_detail)["state"], "할 일")
        self.assertIsNone(self.board(via_detail)["recheck_date"])
        via_review = self.add_waiting("확인함으로 완료", auto_return=False)
        expected = next(row for row in self.plan.waiting_reviews(self.day + timedelta(days=5)) if row["id"] == via_review)
        self.assertTrue(self.plan.resolve_waiting(expected, "완료", as_of=self.day + timedelta(days=5)))
        self.assertIsNone(self.board(via_review)["recheck_date"])

    def test_tm04_saving_without_changes_writes_nothing(self):
        ident = self.store.add_manual("변경 없음", (self.day + timedelta(days=3)).isoformat())
        with self.store._write() as db:
            db.execute("UPDATE tasks SET reminder_at=?,scheduled_utc=? WHERE id=?",
                       ("2026-12-08T00:30:00+00:00", "2026-12-07T00:00:00+00:00", ident))
        before = len(self.commands.task_change_history(limit=50))
        history = self.store._connection.execute("SELECT COUNT(*) FROM task_history").fetchone()[0]
        self.assertIsNone(self.edit(ident))
        self.assertEqual(len(self.commands.task_change_history(limit=50)), before)
        self.assertEqual(self.store._connection.execute("SELECT COUNT(*) FROM task_history").fetchone()[0], history)
        self.assertEqual(self.store._connection.execute("SELECT reminder_at,scheduled_utc FROM tasks WHERE id=?",
                                                        (ident,)).fetchone()[:], ("2026-12-08T00:30:00+00:00",
                                                                                    "2026-12-07T00:00:00+00:00"))
        self.assertIsNotNone(self.edit(ident, title="바뀐 이름"))
        self.assertEqual(self.store._connection.execute("SELECT scheduled_utc FROM tasks WHERE id=?", (ident,)).fetchone()[0],
                         "2026-12-07T00:00:00+00:00")

    def test_tm07_archive_and_restore_keep_auto_return(self):
        ident = self.add_waiting(clock="09:00")
        self.assertTrue(auto_return_enabled(self.store._connection, ident))
        self.assertTrue(self.plan.archive_task(ident))
        self.assertTrue(self.plan.restore_task(ident))
        task = self.row(ident)
        self.assertEqual((task["status"], task["recheck_time"]), ("기다리는 중", "09:00"))
        self.assertTrue(auto_return_enabled(self.store._connection, ident))
        with self.store._write() as db:
            db.execute("UPDATE task_board SET recheck_date=? WHERE task_id=?", ((self.day - timedelta(days=1)).isoformat(), ident))
        self.plan.refresh_today()
        self.assertEqual(self.row(ident)["status"], "할 일")

    def test_tm07_cancel_and_restore_keep_auto_return(self):
        ident = self.add_waiting(clock="09:00")
        self.assertTrue(self.plan.archive_task(ident, cancel=True))
        self.assertTrue(self.plan.restore_task(ident))
        self.assertTrue(auto_return_enabled(self.store._connection, ident))

    def test_tm08_archived_tasks_leave_group_counts_and_state(self):
        source = self.store.create_source("교재 사업 지시")
        self.store.save_proposals(source, [dict(title=name, due_date=None, date_status="none", date_evidence=None)
                                           for name in ("가", "나", "다")])
        self.assertEqual(self.store.approve(source, [0, 1, 2]), 3)
        first, second, third = (task["id"] for task in self.store.tasks())
        group = self.store.work_group_for_source(source)
        self.plan.archive_task(second)
        self.plan.archive_task(third, cancel=True)
        info = self.store.work_group(group)
        self.assertEqual((info["progress"], info["archived"], info["state"]), ((0, 1, 1), 1, "진행 중"))
        self.assertEqual({task["id"]: task["status"] for task in info["tasks"]}, {first: "할 일", second: "보관", third: "취소"})
        self.assertEqual(self.store.work_group_progress()[group], (0, 1, 1))
        self.assertEqual(self.store.work_group_archived(), {group: 1})
        self.plan.archive_task(first)
        info = self.store.work_group(group)
        self.assertEqual((info["progress"], info["state"]), ((0, 0, 1), "취소"))
        self.plan.restore_task(third)
        self.plan.restore_task(first)
        self.plan.restore_task(second)
        self.assertEqual(self.store.work_group(group)["progress"], (0, 3, 0))

    def test_tm08_group_with_only_archived_tasks_is_archived_not_in_progress(self):
        source = self.store.create_source("보관 묶음 지시")
        self.store.save_proposals(source, [dict(title="하나", due_date=None, date_status="none", date_evidence=None)])
        self.store.approve(source, [0])
        self.plan.archive_task(self.store.tasks()[0]["id"])
        info = self.store.work_group(self.store.work_group_for_source(source))
        self.assertEqual((info["state"], info["progress"]), ("보관", (0, 0, 0)))

    def test_tm09_moving_category_tasks_is_logged_and_undoable(self):
        categories = {item["name"]: item["id"] for item in self.store.categories()}
        ids = [self.store.add_manual(f"이동 {number}") for number in range(3)]
        for ident in ids:
            self.store.assign_category(ident, categories["시설/서무"])
        self.store.set_status(ids[0], "끝남")
        self.plan.archive_task(ids[1])
        self.assertEqual(self.store.category_task_count(categories["시설/서무"]), 3)
        before = len(self.commands.task_change_history(limit=100))
        self.assertEqual(self.store.move_category_tasks(categories["시설/서무"], categories["사업/예산"]), 3)
        history = self.commands.task_change_history(limit=100)
        self.assertEqual(len(history) - before, 3)
        self.assertIn("구분 시설/서무 → 사업/예산", history[0]["event"])
        self.assertEqual(self.row(ids[2])["category"], "사업/예산")
        self.assertEqual(self.commands.restore_transaction(history[0]["transaction"]), 1)
        self.assertEqual(self.row(ids[2])["category"], "시설/서무")
        self.assertEqual(self.store.category_task_count(categories["사업/예산"]), 2)

    def test_tm12_older_change_can_be_undone_after_the_newer_one(self):
        ident = self.store.add_manual("연쇄", (self.day + timedelta(days=3)).isoformat())
        first = self.edit(ident, title="연쇄1")
        second = self.edit(ident, title="연쇄2")
        flags = {row["transaction"]: row for row in self.commands.task_change_history(limit=10)}
        self.assertFalse(flags[first]["restorable"])
        self.assertIn("이후 변경", flags[first]["reason"])
        self.assertTrue(flags[second]["restorable"])
        with self.assertRaises(ValueError):
            self.commands.restore_transaction(first)
        self.assertEqual(self.commands.restore_transaction(second), 1)
        self.assertEqual(self.row(ident)["title"], "연쇄1")
        flags = {row["transaction"]: row for row in self.commands.task_change_history(limit=10)}
        self.assertTrue(flags[first]["restorable"])
        self.assertEqual(self.commands.restore_transaction(first), 1)
        self.assertEqual(self.row(ident)["title"], "연쇄")
        self.assertTrue(all(row["closed"] for row in self.commands.task_change_history(limit=10)))

    def test_tm12_unrelated_later_edit_still_blocks_the_older_undo(self):
        ident = self.store.add_manual("차단", (self.day + timedelta(days=3)).isoformat())
        first = self.edit(ident, title="차단1")
        self.edit(ident, title="차단2")
        with self.assertRaises(ValueError):
            self.commands.restore_transaction(first)
        self.assertEqual(self.row(ident)["title"], "차단2")

    def test_tm13_history_summary_names_importance_lead_recheck_and_wait_mode(self):
        ident = self.store.add_manual("요약", (self.day + timedelta(days=9)).isoformat())
        self.edit(ident, details=dict(importance=2, priority=2, lead_days=3))
        text = self.commands.task_change_history(limit=1)[0]["event"]
        self.assertIn("중요도 일반 → 매우 중요", text)
        self.assertIn("권장 착수 0근무일 전 → 3근무일 전", text)
        self.edit(ident, status="기다리는 중", recheck=(self.day + timedelta(days=2)).isoformat(), recheck_time="10:00",
                  auto_return=False)
        text = self.commands.task_change_history(limit=1)[0]["event"]
        self.assertIn("상태 할 일 → 기다리는 중", text)
        self.assertIn(f"재확인 없음 → {(self.day + timedelta(days=2)).isoformat()} 10:00", text)
        self.assertIn("대기 방식 없음 → 회신·결재 대기", text)
        self.edit(ident, recheck=(self.day + timedelta(days=6)).isoformat(), recheck_time="15:00", auto_return=True)
        text = self.commands.task_change_history(limit=1)[0]["event"]
        self.assertIn(f"재확인 {(self.day + timedelta(days=2)).isoformat()} 10:00 → {(self.day + timedelta(days=6)).isoformat()} 15:00", text)
        self.assertIn("대기 방식 회신·결재 대기 → 지정 시각까지 대기(자동 복귀)", text)
        self.assertNotEqual(text, "업무 상세 변경")


class QtCase(StoreCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def window(self):
        window = Workspace(self.store)
        window.clock.stop()
        window.resize(1240, 820)
        window.show()
        self.addCleanup(self.delete, window)
        self.app.processEvents()
        return window

    def delete(self, widget):
        widget.close()
        widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def detail(self, ident, act):
        """Open the detail dialog, run `act(dialog)`, then press 변경 저장 unless `act` returns False."""
        seen = {}

        def drive():
            dialog = next(item for item in self.app.topLevelWidgets()
                          if isinstance(item, QDialog) and item.isVisible() and item.windowTitle() == "업무 상세")
            seen["dialog"] = dialog
            if act(dialog) is not False:
                next(b for b in dialog.findChildren(QPushButton) if b.text() == "변경 저장").click()
            if dialog.isVisible():
                seen["errors"] = {note.objectName(): note.text() for note in dialog.findChildren(QLabel)
                                  if note.objectName().startswith("task.detail.error.") and not note.isHidden()}
                dialog.reject()

        QTimer.singleShot(0, drive)
        show_task(None, self.store, self.row(ident))
        return seen

    @staticmethod
    def field(dialog, label):
        from PySide6.QtWidgets import QFormLayout

        for form in dialog.findChildren(QFormLayout):
            for index in range(form.rowCount()):
                item = form.itemAt(index, QFormLayout.LabelRole)
                if item and item.widget() and getattr(item.widget(), "text", lambda: "")() == label:
                    return form.itemAt(index, QFormLayout.FieldRole).widget()
        raise AssertionError(label)


class DetailDialogTests(QtCase):
    def test_tm03_detail_format_errors_are_korean_and_sit_under_the_field(self):
        ident = self.store.add_manual("검증", (self.day + timedelta(days=5)).isoformat())
        cases = (("실제 마감", "2027-1-5", "due", "실제 마감 날짜는 YYYY-MM-DD로 입력하세요"),
                 ("실제 마감", "2027-13-40", "due", "실제 마감 날짜가 달력에 없는 날짜입니다"),
                 ("명시 마감 시각", "9:00", "cutoff", "명시 마감 시각은 HH:MM(24시간)으로 입력하세요"),
                 ("내부 취합 마감", "내일", "internal", "내부 취합 마감 날짜는 YYYY-MM-DD로 입력하세요"),
                 ("알림 (한국 시각)", "9시", "reminder", "알림은 YYYY-MM-DD HH:MM 형식(한국 시각)으로 입력하세요"))
        for label, value, key, message in cases:
            with self.subTest(value=value), mock.patch.object(QMessageBox, "warning") as warning:
                def act(dialog, label=label, value=value, key=key):
                    if key == "reminder":
                        dialog.findChild(QPushButton, "task.detail.alarm.fixed").click()
                    if key == "reminder":
                        dialog.findChild(QLineEdit, "task.detail.alarm.date").setText("2026-12-25")
                        dialog.findChild(QLineEdit, "task.detail.alarm.time").setText(value)
                    else:
                        self.field(dialog, label).setText(value)

                seen = self.detail(ident, act)
                self.assertEqual(list(seen["errors"]), ["task.detail.error." + key])
                self.assertIn(message, seen["errors"]["task.detail.error." + key])
                self.assertFalse(any("Invalid" in text or "does not match" in text for text in seen["errors"].values()))
                warning.assert_not_called()
        self.assertEqual(self.row(ident)["due"], (self.day + timedelta(days=5)).isoformat())

    def test_tm03_waiting_fields_are_checked_in_the_detail_dialog(self):
        ident = self.store.add_manual("대기 검증")

        def act(dialog):
            next(box for box in dialog.findChildren(QComboBox) if box.findText("끝남") >= 0).setCurrentText("기다리는 중")
            self.field(dialog, "대기 재확인 날짜").setText("내일")

        seen = self.detail(ident, act)
        self.assertIn("재확인 날짜는 YYYY-MM-DD로 입력하세요", seen["errors"]["task.detail.error.recheck"])

        def clock(dialog):
            next(box for box in dialog.findChildren(QComboBox) if box.findText("끝남") >= 0).setCurrentText("기다리는 중")
            self.field(dialog, "대기 재확인 날짜").setText((self.day + timedelta(days=2)).isoformat())
            self.field(dialog, "재확인 시각 (한국 시각)").setText("25:00")

        seen = self.detail(ident, clock)
        self.assertIn("HH:MM", seen["errors"]["task.detail.error.recheck_time"])

    def test_tm04_detail_save_without_edits_keeps_reminder_and_history(self):
        ident = self.store.add_manual("알림 있음", (self.day + timedelta(days=9)).isoformat())
        with self.store._write() as db:
            db.execute("UPDATE tasks SET reminder_at=?,scheduled_utc=? WHERE id=?",
                       ("2026-12-08T00:30:00+00:00", "2026-12-07T00:00:00+00:00", ident))
        before = self.commands.task_change_history(limit=50)
        self.detail(ident, lambda dialog: None)
        self.assertEqual(self.store._connection.execute("SELECT reminder_at,scheduled_utc FROM tasks WHERE id=?",
                                                        (ident,)).fetchone()[:], ("2026-12-08T00:30:00+00:00",
                                                                                    "2026-12-07T00:00:00+00:00"))
        self.assertEqual(self.commands.task_change_history(limit=50), before)
        self.detail(ident, lambda dialog: self.field(dialog, "업무명").setText("알림 있음 2"))
        self.assertEqual(self.store._connection.execute("SELECT scheduled_utc FROM tasks WHERE id=?", (ident,)).fetchone()[0],
                         "2026-12-07T00:00:00+00:00")

    def test_tm05_invalid_input_is_reported_before_the_completion_question(self):
        ident = self.store.add_manual("완료 순서", (self.day + timedelta(days=5)).isoformat())
        asked = []

        def act(dialog):
            next(box for box in dialog.findChildren(QComboBox) if box.findText("끝남") >= 0).setCurrentText("끝남")
            self.field(dialog, "실제 마감").setText("2027-1-5")

        with mock.patch("schedule_helper.qt_details.confirm_completion", side_effect=lambda *a: asked.append(a) or True):
            seen = self.detail(ident, act)
        self.assertEqual(asked, [])
        self.assertIn("task.detail.error.due", seen["errors"])
        self.assertEqual(self.row(ident)["status"], "할 일")

        def valid(dialog):
            next(box for box in dialog.findChildren(QComboBox) if box.findText("끝남") >= 0).setCurrentText("끝남")

        with mock.patch("schedule_helper.qt_details.confirm_completion", side_effect=lambda *a: asked.append(a) or True):
            self.detail(ident, valid)
        self.assertEqual(len(asked), 1)
        self.assertEqual(self.row(ident)["status"], "끝남")

    def test_tm02_detail_of_a_completed_waiting_task_shows_no_waiting_values(self):
        ident = self.add_waiting()
        self.store.set_status(ident, "끝남")
        seen = {}

        def act(dialog):
            seen["recheck"] = self.field(dialog, "대기 재확인 날짜").text()
            seen["status"] = next(box for box in dialog.findChildren(QComboBox) if box.findText("끝남") >= 0).currentText()
            self.field(dialog, "업무명").setText("끝난 대기 이름")

        self.detail(ident, act)
        self.assertEqual(seen, {"recheck": "", "status": "끝남"})
        self.assertEqual((self.row(ident)["status"], self.row(ident)["title"]), ("끝남", "끝난 대기 이름"))
        self.assertIsNone(self.board(ident)["recheck_date"])
        self.assertNotEqual(self.board(ident)["state"], "기다리는 중")


class WaitDialogTests(QtCase):
    def drive_wait(self, ident, fill=None):
        window = self.window()
        seen = {}

        def drive():
            dialog = next(item for item in self.app.topLevelWidgets()
                          if isinstance(item, QDialog) and item.isVisible() and item.windowTitle() == "대기 재확인")
            edits = {edit.accessibleName(): edit for edit in dialog.findChildren(QLineEdit)}
            kind = dialog.findChild(QComboBox)
            seen.update(date=edits["재확인 날짜"].text(), clock=edits["재확인 시각"].text(), mode=kind.currentIndex())
            if fill:
                fill(dialog, edits, seen)
            else:
                dialog.accept()

        QTimer.singleShot(0, drive)
        window.wait_task(ident)
        return seen

    def test_tm06_resetting_a_wait_prefills_current_date_clock_and_mode(self):
        ident = self.add_waiting(clock="14:30", days=5)
        seen = self.drive_wait(ident)
        self.assertEqual(seen, {"date": (self.day + timedelta(days=5)).isoformat(), "clock": "14:30", "mode": 1})
        task = self.row(ident)
        self.assertEqual((task["recheck_date"], task["recheck_time"]), ((self.day + timedelta(days=5)).isoformat(), "14:30"))
        self.assertTrue(auto_return_enabled(self.store._connection, ident))

    def test_tm06_a_task_that_is_not_waiting_defaults_to_tomorrow(self):
        ident = self.store.add_manual("새 대기")
        seen = self.drive_wait(ident)
        self.assertEqual(seen, {"date": (self.day + timedelta(days=1)).isoformat(), "clock": "", "mode": 0})

    def test_tm03_wait_dialog_stays_open_with_a_korean_message_under_the_field(self):
        ident = self.store.add_manual("대기 형식")
        shown = {}

        def fill(dialog, edits, seen):
            edits["재확인 날짜"].setText("내일")
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
            shown["open"] = dialog.isVisible()
            shown["error"] = dialog.findChild(QLabel, "wait.error").text()
            edits["재확인 날짜"].setText("2027-01-05")
            edits["재확인 시각"].setText("9:00")
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
            shown["clock_open"] = dialog.isVisible()
            shown["clock_error"] = dialog.findChild(QLabel, "wait.error").text()
            dialog.reject()

        with mock.patch.object(QMessageBox, "information") as information:
            self.drive_wait(ident, fill)
        information.assert_not_called()
        self.assertTrue(shown["open"] and shown["clock_open"])
        self.assertEqual(shown["error"], "재확인 날짜는 YYYY-MM-DD로 입력하세요. 예: 2026-12-10")
        self.assertIn("HH:MM", shown["clock_error"])
        self.assertEqual(self.row(ident)["status"], "할 일")

    def test_tm03_a_bad_date_from_any_other_source_gets_the_same_korean_message(self):
        ident = self.store.add_manual("대기 직접")
        window = self.window()
        messages = []
        with mock.patch("schedule_helper.planning_ui.ask_wait_settings", return_value=("내일", False)), \
                mock.patch.object(QMessageBox, "information", side_effect=lambda *a: messages.append(a[2])):
            window.wait_task(ident)
        self.assertEqual(messages, ["재확인 날짜는 YYYY-MM-DD로 입력하세요. 예: 2026-12-10"])


class PanelTests(QtCase):
    def open_panel(self):
        from ui_ids import show_settings_category

        window = self.window()
        window.navigate("설정")
        show_settings_category(window, "categories")
        self.app.processEvents()
        panel = window.metadata_settings
        panel.refresh()
        return window, panel

    def select(self, panel, name):
        for index in range(panel.category_rows.count()):
            if panel.category_rows.item(index).data(Qt.ItemDataRole.UserRole)["name"] == name:
                panel.category_rows.setCurrentRow(index)
                return
        raise AssertionError(name)

    def test_tm08_board_card_shows_archived_count_of_its_group(self):
        source = self.store.create_source("카드 묶음")
        self.store.save_proposals(source, [dict(title=name, due_date=None, date_status="none", date_evidence=None)
                                           for name in ("가", "나")])
        self.store.approve(source, [0, 1])
        self.plan.archive_task(self.store.tasks()[1]["id"])
        window = self.window()
        window.navigate("통합 현황")
        self.app.processEvents()
        text = window._dashboard_board_rows["할 일"].item(0).data(Qt.ItemDataRole.AccessibleDescriptionRole)
        self.assertIn("묶음 0/1", text)
        self.assertIn("보관 1건", text)

    def test_tm08_group_dialog_counts_archived_apart(self):
        from schedule_helper.qt_workspace_metadata import show_work_groups

        source = self.store.create_source("묶음 대화상자")
        self.store.save_proposals(source, [dict(title=name, due_date=None, date_status="none", date_evidence=None)
                                           for name in ("가", "나")])
        self.store.approve(source, [0, 1])
        self.plan.archive_task(self.store.tasks()[0]["id"])
        group = self.store.work_group_for_source(source)
        texts = []

        def read():
            dialog = next(item for item in self.app.topLevelWidgets() if isinstance(item, QDialog) and item.isVisible())
            texts.extend(label.text() for label in dialog.findChildren(QLabel))
            dialog.accept()

        QTimer.singleShot(0, read)
        show_work_groups(None, self.store, [group])
        self.assertTrue(any("끝남 0/1건" in text and "보관 1건" in text for text in texts), texts)

    def test_tm09_moving_tasks_asks_for_the_count_and_reports_it(self):
        categories = {item["name"]: item["id"] for item in self.store.categories()}
        for number in range(2):
            self.store.assign_category(self.store.add_manual(f"이동 {number}"), categories["시설/서무"])
        _, panel = self.open_panel()
        self.select(panel, "시설/서무")
        asked = []

        def save(answer):
            def run():
                dialog = self.app.activeModalWidget()
                with mock.patch.object(QMessageBox, "question",
                                       side_effect=lambda *a, **k: asked.append(a[2]) or answer):
                    dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Save).click()
                if dialog.isVisible():
                    dialog.reject()
            return run

        QTimer.singleShot(30, save(QMessageBox.No))
        panel._move_category()
        self.assertEqual(self.store.category_task_count(categories["시설/서무"]), 2)
        self.assertEqual(len(asked), 1)
        self.assertIn("2건", asked[0])
        self.assertIn("시설/서무", asked[0])
        QTimer.singleShot(30, save(QMessageBox.Yes))
        panel._move_category()
        self.assertEqual(self.store.category_task_count(categories["시설/서무"]), 0)
        self.assertIn("2건", panel.category_notice.text())
        self.assertEqual(sum("구분 시설/서무 →" in row["event"] for row in self.commands.task_change_history(limit=20)), 2)

    def test_tm10_summary_explains_tasks_hidden_by_a_category(self):
        categories = {item["name"]: item["id"] for item in self.store.categories()}
        for number in range(4):
            ident = self.store.add_manual(f"업무{number}", (self.day + timedelta(days=number + 2)).isoformat())
            self.store.assign_category(ident, categories["사업/예산" if number < 2 else "시설/서무"])
        window = self.window()
        window.navigate("통합 현황")
        self.app.processEvents()
        self.assertEqual(re.sub("<[^>]+>", "", window.summary.text()), "미완료 4  ·  마감 초과 0  ·  오늘 마감 0")
        self.store.save_category("사업/예산", show_board=False, category_id=categories["사업/예산"])
        window.refresh()
        self.app.processEvents()
        self.assertIn("미완료 4", window.summary.text())
        self.assertIn("진행판에서 숨긴 구분 2건", window.summary.text())
        self.assertEqual(sum(rows.count() for rows in window._dashboard_board_rows.values()), 2)

    def test_tm11_no_effect_actions_say_nothing_changed(self):
        _, panel = self.open_panel()
        self.select(panel, "사업/예산")
        panel._restore_category()
        self.assertEqual(panel.category_notice.text(), "바뀐 것이 없습니다.")
        panel._remove_category(True)
        self.assertEqual(panel.category_notice.text(), "저장했습니다.")
        self.select(panel, "사업/예산")
        panel._remove_category(True)
        self.assertEqual(panel.category_notice.text(), "바뀐 것이 없습니다.")
        panel._restore_category()
        self.assertEqual(panel.category_notice.text(), "저장했습니다.")


class RecordsTests(QtCase):
    def records(self, kind):
        window = self.window()
        from ui_ids import nav_action

        nav_action(window, "records").trigger()
        panel = window.plan_panel
        panel.record_kind.setCurrentText(kind)
        self.app.processEvents()
        return window, panel

    def test_tm12_history_hides_restore_for_changes_that_cannot_be_undone(self):
        ident = self.store.add_manual("연쇄 화면", (self.day + timedelta(days=3)).isoformat())
        self.edit(ident, title="화면1")
        self.edit(ident, title="화면2")
        _, panel = self.records(HISTORY)
        cells = [(panel.records.item(row, 3).text(), panel.records.item(row, 3).toolTip()) for row in range(panel.records.rowCount())]
        self.assertEqual(cells[0], ("복원…", "복원…"))
        self.assertEqual(cells[1][0], "되돌릴 수 없음")
        self.assertIn("이후 변경", cells[1][1])
        panel.records.setCurrentCell(1, 0)
        with mock.patch.object(panel, "_confirm") as confirm:
            panel._open_record()
        confirm.assert_not_called()
        self.assertIn("이후 변경", panel.feedback.text())
        panel.records.setCurrentCell(0, 0)
        with mock.patch.object(panel, "_confirm", return_value=True):
            panel._open_record()
        self.assertEqual(self.row(ident)["title"], "화면1")
        cells = [panel.records.item(row, 3).text() for row in range(panel.records.rowCount())]
        self.assertEqual(cells[:3], ["처리됨", "처리됨", "복원…"])

    def test_tm15_archive_row_menu_offers_permanent_delete_through_the_confirmation(self):
        ident = self.store.add_manual("영구 삭제 대상")
        keep = self.store.add_manual("남는 업무")
        self.plan.archive_task(ident)
        _, panel = self.records(ARCHIVED)
        self.assertEqual(panel.archive.rowCount(), 1)
        panel.archive.setCurrentCell(0, 0)
        item = panel.archive.item(0, 0).data(Qt.ItemDataRole.UserRole)
        menu = panel.archive_menu(item)
        self.assertEqual([action.text() for action in menu.actions()], ["선택 업무 보관 해제", "연결 원본 삭제…", "영구 삭제…"])
        asked = []

        def decline(box):
            asked.append((box.windowTitle(), box.text()))
            return QMessageBox.StandardButton.No

        with mock.patch.object(QMessageBox, "exec", decline):
            next(action for action in menu.actions() if action.text() == "영구 삭제…").trigger()
        self.assertEqual(len(asked), 1)
        self.assertEqual(asked[0][0], "업무 영구 삭제 확인")
        self.assertIn("실행 취소할 수 없습니다", asked[0][1])
        self.assertIn("영구 삭제 대상", asked[0][1])
        self.assertTrue(any(task["id"] == ident for task in self.plan.archived()))
        with mock.patch.object(QMessageBox, "exec", lambda box: QMessageBox.StandardButton.Yes):
            next(action for action in menu.actions() if action.text() == "영구 삭제…").trigger()
        self.assertEqual(self.plan.archived(), [])
        self.assertEqual([task["id"] for task in self.store.tasks()], [keep])
        self.assertIsNone(self.store._connection.execute("SELECT 1 FROM tasks WHERE id=?", (ident,)).fetchone())
        self.assertEqual(panel.feedback.text(), "업무 1건을 영구 삭제했습니다.")

    def test_tm15_menu_names_the_restore_for_cancelled_tasks(self):
        ident = self.store.add_manual("취소 업무")
        self.plan.archive_task(ident, cancel=True)
        _, panel = self.records(ARCHIVED)
        panel.archive.setCurrentCell(0, 0)
        self.assertEqual(panel.restore_button.text(), "선택 업무 취소 해제")
        self.assertEqual(panel.archive_menu(panel.archive.item(0, 0).data(Qt.ItemDataRole.UserRole)).actions()[0].text(),
                         "선택 업무 취소 해제")


class StatusWordTests(QtCase):
    """TM-14: one word per state on every surface (the table is in the doc's 실행 기록)."""
    WORDS = ("할 일", "하는 중", "기다리는 중", "끝남", "취소", "보관")

    def test_canonical_words(self):
        self.assertEqual(STATUS_CHOICES, self.WORDS)

    def test_board_detail_history_group_and_archive_use_the_same_words(self):
        from schedule_helper.desktop import STATES

        self.assertEqual(STATES, self.WORDS[:4])
        todo = self.store.add_manual("할 일 업무", (self.day + timedelta(days=4)).isoformat())
        doing = self.store.add_manual("하는 중 업무")
        self.store.set_status(doing, "하는 중")
        waiting = self.add_waiting("대기 업무", auto_return=False)
        done = self.store.add_manual("끝난 업무")
        self.store.set_status(done, "끝남")
        window = self.window()
        window.navigate("통합 현황")
        self.app.processEvents()
        self.assertEqual({state: rows.count() for state, rows in window._dashboard_board_rows.items()},
                         {"할 일": 1, "하는 중": 1, "기다리는 중": 1, "끝남": 1})
        self.assertEqual([self.row(i)["status"] for i in (todo, doing, waiting, done)], list(self.WORDS[:4]))
        options = []

        def act(dialog):
            box = next(item for item in dialog.findChildren(QComboBox) if item.findText("끝남") >= 0)
            options.extend(box.itemText(i) for i in range(box.count()))
            return False

        self.detail(todo, act)
        self.assertEqual(options, list(self.WORDS[:4]))
        history = " ".join(row["event"] for row in self.commands.task_change_history(limit=50))
        self.assertIn("상태 할 일 → 끝남", history)
        self.assertIn("상태 할 일 → 기다리는 중", history)
        self.assertNotIn("완료", history.replace("완료 근거", ""))
        archived = self.store.add_manual("보관 업무")
        cancelled = self.store.add_manual("취소 업무")
        self.plan.archive_task(archived)
        self.plan.archive_task(cancelled, cancel=True)
        self.assertEqual({row["status"] for row in self.plan.archived()}, {"보관", "취소"})

    def test_panel_marker_for_a_waiting_task_uses_the_state_word(self):
        from datetime import datetime
        from schedule_helper.desktop_timing import KST, decorate_tasks, read_workday_calendar

        waiting = self.add_waiting("패널 대기", due=-1, auto_return=False)
        task = self.row(waiting)
        status = decorate_tasks([task], read_workday_calendar(self.store), datetime.now(KST))[0]["status"]
        self.assertTrue(status.endswith("기다리는 중") or status == "기다리는 중", status)
        self.assertNotIn("· 대기", status)


if __name__ == "__main__":
    unittest.main()
