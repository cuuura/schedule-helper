"""The task detail's single 알림 row: 없음 / 마감 기준 / 날짜·시각 지정 (docs/design §5.3 AI 업무 습관, AT-23)."""
import os
import unittest
from datetime import timedelta
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QLabel, QLineEdit, QPushButton, QSpinBox, QTabWidget

from schedule_helper.operations import reminder_value
from tests.test_task_management_fixes import QtCase


class AlarmModeTests(QtCase):
    def setUp(self):
        super().setUp()
        self.due = (self.day + timedelta(days=20)).isoformat()
        patcher = mock.patch("schedule_helper.desktop_timing.describe_next_signal", create=True, return_value="")
        patcher.start()
        self.addCleanup(patcher.stop)

    def defaults(self, ident):
        found = self.store._connection.execute(
            "SELECT start_days,clock FROM work_habit_task_defaults WHERE task_id=?", (ident,)).fetchone()
        return tuple(found) if found else None

    def set_defaults(self, ident, days, clock):
        self.store._connection.execute(
            "INSERT OR REPLACE INTO work_habit_task_defaults(task_id,start_days,clock) VALUES (?,?,?)", (ident, days, clock))
        self.store._connection.commit()

    def alarm(self, dialog, name):
        return dialog.findChild(QPushButton, "task.detail.alarm." + name)

    def mode_of(self, dialog):
        return next(key for key in ("none", "due", "fixed") if self.alarm(dialog, key).isChecked())

    def test_initial_mode_follows_stored_values(self):
        plain = self.store.add_manual("없음", self.due)
        clock_only = self.store.add_manual("시각만", self.due)
        habit = self.store.add_manual("습관", self.due)
        fixed = self.store.add_manual("고정", self.due)
        self.set_defaults(clock_only, None, "09:30")
        self.set_defaults(habit, 3, None)
        self.store._connection.execute("UPDATE tasks SET reminder_at='2099-01-01T00:00:00.000000Z' WHERE id=?", (fixed,))
        self.set_defaults(fixed, 2, "08:00")
        self.store._connection.commit()
        seen = {}
        for ident, expected, days, clock in ((plain, "none", 0, ""), (clock_only, "due", 0, "09:30"),
                                              (habit, "due", 3, ""), (fixed, "fixed", 2, "08:00")):
            def act(dialog, ident=ident):
                seen[ident] = (self.mode_of(dialog), dialog.findChild(QSpinBox, "task.detail.alarm.days").value(),
                               dialog.findChild(QLineEdit, "task.detail.alarm.clock").text(),
                               dialog.findChild(QLineEdit, "task.detail.alarm.clock").isVisibleTo(dialog))
                return False
            self.detail(ident, act)
            self.assertEqual(seen[ident][:3], (expected, days, clock), ident)
            self.assertEqual(seen[ident][3], expected == "due")

    def test_saving_each_mode_stores_the_matching_values(self):
        ident = self.store.add_manual("저장", self.due)

        def due_mode(dialog):
            self.alarm(dialog, "due").click()
            dialog.findChild(QSpinBox, "task.detail.alarm.days").setValue(4)
            dialog.findChild(QLineEdit, "task.detail.alarm.clock").setText("09:30")
        self.detail(ident, due_mode)
        self.assertEqual(self.defaults(ident), (4, "09:30"))
        self.assertIsNone(self.row(ident)["reminder_utc"])

        def fixed_mode(dialog):
            self.alarm(dialog, "fixed").click()
            dialog.findChild(QLineEdit, "task.detail.alarm.date").setText("2099-05-06")
            dialog.findChild(QLineEdit, "task.detail.alarm.time").setText("07:08")
        self.detail(ident, fixed_mode)
        self.assertEqual(self.row(ident)["reminder_utc"], reminder_value({}, "2099-05-06 07:08"))
        self.assertIsNone(self.defaults(ident))

        self.detail(ident, lambda dialog: self.alarm(dialog, "none").click())
        self.assertIsNone(self.row(ident)["reminder_utc"])
        self.assertIsNone(self.defaults(ident))

    def test_due_mode_needs_a_deadline_and_a_valid_clock(self):
        ident = self.store.add_manual("마감 없음")

        def no_due(dialog):
            self.alarm(dialog, "due").click()
        seen = self.detail(ident, no_due)
        self.assertEqual(list(seen["errors"]), ["task.detail.error.alarm_due"])
        self.assertIn("실제 마감이 있어야 합니다", seen["errors"]["task.detail.error.alarm_due"])
        self.assertIsNone(self.defaults(ident))

        dated = self.store.add_manual("시각 오류", self.due)

        def bad_clock(dialog):
            self.alarm(dialog, "due").click()
            dialog.findChild(QLineEdit, "task.detail.alarm.clock").setText("9시")
        seen = self.detail(dated, bad_clock)
        self.assertEqual(list(seen["errors"]), ["task.detail.error.habit_clock"])
        self.assertIn("HH:MM(24시간)", seen["errors"]["task.detail.error.habit_clock"])
        self.assertIsNone(self.defaults(dated))

    def test_switching_fixed_to_due_and_undo_restores_both(self):
        ident = self.store.add_manual("전환", self.due)
        instant = reminder_value({}, "2099-05-06 07:08")
        self.edit(ident, reminder=instant)
        self.assertEqual(self.row(ident)["reminder_utc"], instant)
        def to_due(dialog):
            self.alarm(dialog, "due").click()
            dialog.findChild(QSpinBox, "task.detail.alarm.days").setValue(5)
        self.detail(ident, to_due)
        self.assertEqual(self.defaults(ident), (5, None))
        self.assertIsNone(self.row(ident)["reminder_utc"])
        transaction = self.commands.task_change_history(limit=1)[0]["transaction"]
        self.commands.restore_transaction(transaction)
        self.assertEqual(self.row(ident)["reminder_utc"], instant)
        self.assertIsNone(self.defaults(ident))

    def test_only_a_habit_change_is_undoable(self):
        ident = self.store.add_manual("습관만", self.due)
        self.set_defaults(ident, 2, "08:00")
        self.detail(ident, lambda dialog: dialog.findChild(QSpinBox, "task.detail.alarm.days").setValue(6))
        self.assertEqual(self.defaults(ident), (6, "08:00"))
        transaction = self.commands.task_change_history(limit=1)[0]["transaction"]
        self.commands.restore_transaction(transaction)
        self.assertEqual(self.defaults(ident), (2, "08:00"))

    def test_no_habit_tab_and_preview_row_exist(self):
        ident = self.store.add_manual("탭", self.due)
        seen = {}

        def act(dialog):
            tabs = dialog.findChild(QTabWidget)
            seen["tabs"] = [tabs.tabText(i) for i in range(tabs.count())]
            seen["preview"] = dialog.findChild(QLabel, "task.detail.alarm.preview") is not None
            seen["habit"] = dialog.findChild(QPushButton, "task.detail.makeHabit") is not None
            return False
        self.detail(ident, act)
        self.assertNotIn("습관", seen["tabs"])
        self.assertEqual(seen["tabs"][0], "기본")
        self.assertTrue(seen["preview"] and seen["habit"])

    def test_preview_uses_the_draft_and_notes_unsaved_lead_changes(self):
        ident = self.store.add_manual("미리보기", self.due)
        calls = []

        def describe(draft, store):
            calls.append(draft)
            return "다음 알림 예시"
        seen = {}

        def act(dialog):
            self.alarm(dialog, "due").click()
            dialog.findChild(QSpinBox, "task.detail.alarm.days").setValue(2)
            label = dialog.findChild(QLabel, "task.detail.alarm.preview")
            seen["plain"] = label.text()
            next(s for s in dialog.findChildren(QSpinBox) if s.suffix() == " 근무일 전").setValue(3)
            seen["changed"] = label.text()
            return False
        with mock.patch("schedule_helper.desktop_timing.describe_next_signal", describe, create=True):
            self.detail(ident, act)
        self.assertEqual(seen["plain"], "다음 알림 예시")
        self.assertIn("권장 착수 변경은 저장 후 반영됩니다.", seen["changed"])
        self.assertTrue(any(c["habit_start_days"] == 2 and c["reminder_utc"] is None for c in calls))

    def test_make_habit_button_reports_and_undoes(self):
        ident = self.store.add_manual("만들기", self.due)
        seen = {}

        def act(dialog):
            self.alarm(dialog, "due").click()
            dialog.findChild(QSpinBox, "task.detail.alarm.days").setValue(3)
            dialog.findChild(QPushButton, "task.detail.makeHabit").click()
            seen["notice"] = dialog.findChild(QLabel, "task.detail.habitNotice").text()
            dialog.findChild(QPushButton, "task.detail.habitUndo").click()
            seen["after"] = dialog.findChild(QLabel, "task.detail.habitNotice").text()
            return False
        with mock.patch("schedule_helper.qt_workspace_metadata.habit_from_task", create=True, return_value=[7]) as make, \
                mock.patch("schedule_helper.qt_workspace_metadata.undo_created_habits", create=True) as undo:
            self.detail(ident, act)
        self.assertEqual(make.call_args.kwargs["start_days"], 3)
        self.assertIsNone(make.call_args.kwargs["clock"])
        undo.assert_called_once_with(self.store, [7])
        self.assertEqual(seen["notice"], "습관 1건을 만들었습니다. 편집·중지는 설정 › 업무 습관에서 합니다.")
        self.assertEqual(seen["after"], "방금 만든 습관을 취소했습니다.")


if __name__ == "__main__":
    unittest.main()


class HabitMarkTests(QtCase):
    def setUp(self):
        super().setUp()
        self.due = (self.day + timedelta(days=20)).isoformat()
        patcher = mock.patch("schedule_helper.desktop_timing.describe_next_signal", create=True, return_value="")
        patcher.start()
        self.addCleanup(patcher.stop)

    def alarm(self, dialog, name):
        return dialog.findChild(QPushButton, "task.detail.alarm." + name)

    def test_values_equal_to_a_saved_habit_are_marked_and_the_mark_follows_edits(self):
        category = self.store.categories()[0]
        self.store.save_habit("category", "연말 정산", str(category["id"]))
        self.store.save_habit("reminder_start", "연말 정산", "14")
        ident = self.store.add_manual("연말 정산 서류 제출", self.due)
        seen = {}

        def act(dialog):
            from PySide6.QtWidgets import QComboBox
            category_mark = dialog.findChild(QLabel, "task.detail.habit.category")
            alarm_mark = dialog.findChild(QLabel, "task.detail.habit.alarm")
            box = next(c for c in dialog.findChildren(QComboBox) if c.accessibleName() == "업무 구분")
            box.setCurrentIndex(box.findData(category["name"]))
            seen["category"] = category_mark.text()
            self.alarm(dialog, "due").click()
            dialog.findChild(QSpinBox, "task.detail.alarm.days").setValue(14)
            seen["alarm"] = alarm_mark.text()
            dialog.findChild(QSpinBox, "task.detail.alarm.days").setValue(13)
            seen["alarm_changed"] = alarm_mark.text()
            box.setCurrentIndex(0)
            seen["category_changed"] = category_mark.text()
            return False

        self.detail(ident, act)
        self.assertEqual(seen["category"], "습관 ‘연말 정산’과 같은 값")
        self.assertEqual(seen["alarm"], "습관 ‘연말 정산’과 같은 값")
        self.assertEqual(seen["alarm_changed"], "")
        self.assertEqual(seen["category_changed"], "")

    def test_make_habit_button_creates_real_habits_and_undo_stops_them(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QDialog

        category = self.store.categories()[0]
        ident = self.store.add_manual("주간 학습 안내", self.due)
        seen = {}

        def act(dialog):
            from PySide6.QtWidgets import QComboBox
            box = next(c for c in dialog.findChildren(QComboBox) if c.accessibleName() == "업무 구분")
            box.setCurrentIndex(box.findData(category["name"]))
            self.alarm(dialog, "due").click()
            dialog.findChild(QSpinBox, "task.detail.alarm.days").setValue(2)
            dialog.findChild(QLineEdit, "task.detail.alarm.clock").setText("08:30")

            def drive_maker():
                maker = next(w for w in QApplication.topLevelWidgets()
                             if isinstance(w, QDialog) and w.isVisible() and w.windowTitle() == "이 업무로 습관 만들기")
                maker.findChild(QLineEdit, "habitFromTask.match").setText("학습 안내")
                save = maker.findChild(QPushButton, "habitFromTask.save")
                seen["save_text"] = save.text()
                save.click()

            QTimer.singleShot(0, drive_maker)
            dialog.findChild(QPushButton, "task.detail.makeHabit").click()
            seen["notice"] = dialog.findChild(QLabel, "task.detail.habitNotice").text()
            seen["habits"] = sorted((h["kind"], h["match_text"], h["effect"], bool(h["enabled"])) for h in self.store.work_habits())
            dialog.findChild(QPushButton, "task.detail.habitUndo").click()
            seen["after_undo"] = sorted(bool(h["enabled"]) for h in self.store.work_habits())
            return False

        self.detail(ident, act)
        self.assertEqual(seen["save_text"], "습관 3개 저장")
        self.assertTrue(seen["notice"].startswith("습관 3건을 만들었습니다."))
        self.assertEqual(seen["habits"], sorted([("category", "학습 안내", str(category["id"]), True),
                                                 ("default_clock", "학습 안내", "08:30", True),
                                                 ("reminder_start", "학습 안내", "2", True)]))
        self.assertEqual(seen["after_undo"], [False, False, False])


class AlarmModeStyleTests(QtCase):
    def test_the_chosen_mode_is_painted_filled(self):
        from schedule_helper.qt_details import DETAIL_STYLE

        self.assertIn('QPushButton[alarmMode="true"]:checked', DETAIL_STYLE)
        ident = self.store.add_manual("표시", (self.day + timedelta(days=3)).isoformat())
        seen = {}

        def act(dialog):
            seen["flags"] = [dialog.findChild(QPushButton, "task.detail.alarm." + key).property("alarmMode")
                             for key in ("none", "due", "fixed")]
            return False

        self.detail(ident, act)
        self.assertEqual(seen["flags"], [True, True, True])
