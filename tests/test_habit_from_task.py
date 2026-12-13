"""AT-23 / §5.3: 업무 상세 › 이 업무로 습관 만들기… (habit_from_task) and its undo."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

try:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QLineEdit, QPushButton
except ImportError:  # pragma: no cover
    QApplication = None


@unittest.skipIf(QApplication is None, "Qt needs PySide6")
class HabitFromTaskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["habit-from-task", "-platform", "offscreen"])

    def setUp(self):
        from schedule_helper.desktop_store import DesktopStore

        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = DesktopStore(Path(directory.name) / "h.sqlite", product_profile=True)
        self.addCleanup(self.store.close)
        self.ids = {row["name"]: str(row["id"]) for row in self.store.categories()}
        self.name = next(iter(self.ids))

    def run_dialog(self, script, **kwargs):
        from schedule_helper.qt_workspace_metadata import habit_from_task

        seen = {}

        def drive():
            box = QApplication.activeModalWidget()
            seen["box"] = box
            script(box, seen)
            if box.isVisible():
                box.reject()

        values = dict(title="연말 정산 보고 14일 전", category_name=self.name, start_days=14, clock="08:30")
        values.update(kwargs)
        QTimer.singleShot(0, drive)
        return habit_from_task(None, self.store, **values), seen

    @staticmethod
    def parts(box):
        find = lambda cls, name: box.findChild(cls, name)
        return (find(QLineEdit, "habitFromTask.match"), find(QCheckBox, "habitFromTask.category"),
                find(QCheckBox, "habitFromTask.reminderStart"), find(QCheckBox, "habitFromTask.defaultClock"),
                find(QPushButton, "habitFromTask.save"), find(QLabel, "habitFromTask.conflict"))

    def test_prefill_labels_and_cancel(self):
        def script(box, seen):
            match, cat, days, clock, save, conflict = self.parts(box)
            seen.update(match=match.text(), texts=[cat.text(), days.text(), clock.text()],
                        checked=[cat.isChecked(), days.isChecked(), clock.isChecked()], save=save.text(),
                        title=box.windowTitle(), conflict=conflict.isHidden())
        result, seen = self.run_dialog(script)
        self.assertEqual(result, [])
        self.assertEqual(seen["match"], "연말 정산 보고 14일 전")
        self.assertEqual(seen["texts"], [f"업무 구분 → {self.name}", "알림 시작일 → 마감 14일 전", "기본 알림 시각 → 08:30"])
        self.assertEqual(seen["checked"], [True] * 3)
        self.assertEqual(seen["save"], "습관 3개 저장")
        self.assertEqual(seen["title"], "이 업무로 습관 만들기")
        self.assertTrue(seen["conflict"])
        self.assertEqual(self.store.work_habits(), [])

    def test_blank_match_disables_save(self):
        def script(box, seen):
            match, *_, save, _ = self.parts(box)
            match.setText("  ")
            seen["blank"] = save.isEnabled()
            match.setText("정산")
            seen["back"] = save.isEnabled()
        _, seen = self.run_dialog(script)
        self.assertFalse(seen["blank"])
        self.assertTrue(seen["back"])

    def test_missing_value_disables_checkboxes(self):
        def script(box, seen):
            _, cat, days, clock, save, _ = self.parts(box)
            seen.update(enabled=[cat.isEnabled(), days.isEnabled(), clock.isEnabled()],
                        texts=[cat.text(), days.text(), clock.text()], save=save.text())
        _, seen = self.run_dialog(script, category_name="", start_days=None, clock="")
        self.assertEqual(seen["enabled"], [False, False, False])
        self.assertTrue(all(t.endswith(" (값 없음)") for t in seen["texts"]))
        self.assertEqual(seen["save"], "습관 0개 저장")

    def test_archived_category_reason(self):
        extra = [n for n in self.ids if n != self.name][0]
        self.store.delete_category(int(self.ids[extra]), archive=True)

        def script(box, seen):
            seen["text"] = self.parts(box)[1].text()
            seen["enabled"] = self.parts(box)[1].isEnabled()
        _, seen = self.run_dialog(script, category_name=extra)
        self.assertFalse(seen["enabled"])
        self.assertTrue(seen["text"].endswith(" (보관된 구분)"))

    def test_existing_identical_habit_disables_and_follows_match_text(self):
        self.store.save_habit("reminder_start", "정산", "14")

        def script(box, seen):
            match, cat, days, clock, save, _ = self.parts(box)
            match.setText("정산")
            seen["same"] = (days.isEnabled(), days.text())
            seen["count"] = save.text()
            match.setText("  ＺＺ정산 ")  # a different phrase: no habit yet
            seen["other"] = days.isEnabled()
            match.setText("정 산")  # not the same folded text
            seen["spaced"] = days.isEnabled()
            match.setText("ＮＦＫＣ")
        _, seen = self.run_dialog(script)
        self.assertEqual(seen["same"], (False, "알림 시작일 → 마감 14일 전 (이미 있음)"))
        self.assertEqual(seen["count"], "습관 2개 저장")
        self.assertTrue(seen["other"] and seen["spaced"])

    def test_same_phrase_other_value_is_refused_by_the_store_so_the_box_is_disabled(self):
        self.store.save_habit("reminder_start", "정산", "3")

        def script(box, seen):
            match, _, days, *_ = self.parts(box)
            match.setText("연말 정산")  # overlapping phrase, other value: _refuse_overlap would reject
            seen["text"], seen["enabled"] = days.text(), days.isEnabled()
        _, seen = self.run_dialog(script)
        self.assertFalse(seen["enabled"])
        self.assertTrue(seen["text"].endswith(" (다른 값의 습관이 있음)"))
        with self.assertRaises(ValueError):
            self.store.apply_habit_changes(add=[{"kind": "reminder_start", "match_text": "연말 정산",
                                                 "effect": "14", "priority": 0}], actor="manual")

    def test_higher_priority_same_phrase_is_not_a_conflict_and_stays_enabled(self):
        self.store.save_habit("reminder_start", "정산", "3", priority=5)

        def script(box, seen):
            match, _, days, *_ = self.parts(box)
            match.setText("정산")
            seen["enabled"] = days.isEnabled()
        _, seen = self.run_dialog(script)
        self.assertTrue(seen["enabled"])

    def test_saving_creates_three_habits_in_one_transaction(self):
        def script(box, seen):
            match, *_, save, _ = self.parts(box)
            match.setText("  연말 정산 ")
            save.click()
        ids, _ = self.run_dialog(script)
        self.assertEqual(len(ids), 3)
        rows = {row["id"]: row for row in self.store.work_habits()}
        self.assertEqual({(rows[i]["kind"], rows[i]["match_text"], rows[i]["effect"], rows[i]["enabled"]) for i in ids},
                         {("category", "연말 정산", self.ids[self.name], 1), ("reminder_start", "연말 정산", "14", 1),
                          ("default_clock", "연말 정산", "08:30", 1)})

    def test_unchecked_items_are_not_saved(self):
        def script(box, seen):
            _, cat, days, clock, save, _ = self.parts(box)
            cat.setChecked(False)
            days.setChecked(False)
            seen["label"] = save.text()
            save.click()
        ids, seen = self.run_dialog(script)
        self.assertEqual(seen["label"], "습관 1개 저장")
        self.assertEqual([row["kind"] for row in self.store.work_habits()], ["default_clock"])
        self.assertEqual(len(ids), 1)

    def test_failure_on_the_third_leaves_nothing_and_keeps_the_dialog_open(self):
        from schedule_helper import workspace_metadata as wm

        real, calls = wm.save_habit_in_transaction, []

        def flaky(*args, **kwargs):
            calls.append(args[1])
            if len(calls) == 3:
                raise ValueError("세 번째 저장 실패")
            return real(*args, **kwargs)

        def script(box, seen):
            *_, save, _ = self.parts(box)
            save.click()
            seen["open"] = box.isVisible()
            seen["error"] = box.findChild(QLabel, "habitFromTask.error").text()
        with patch.object(wm, "save_habit_in_transaction", flaky):
            ids, seen = self.run_dialog(script)
        self.assertEqual(ids, [])
        self.assertTrue(seen["open"])
        self.assertEqual(seen["error"], "세 번째 저장 실패")
        self.assertEqual(self.store.work_habits(), [])

    def test_undo_created_habits_stops_them_and_skips_edited_ones(self):
        from schedule_helper.qt_workspace_metadata import undo_created_habits

        def script(box, seen):
            self.parts(box)[4].click()
        ids, _ = self.run_dialog(script)
        row = next(r for r in self.store.work_habits() if r["id"] == ids[0])
        self.store.save_habit(row["kind"], row["match_text"], row["effect"], priority=3, habit_id=row["id"],
                              expected_revision=row["revision"])
        undo_created_habits(self.store, ids)
        state = {r["id"]: r["enabled"] for r in self.store.work_habits()}
        self.assertEqual(state[ids[0]], 1)  # edited since: left alone
        self.assertEqual([state[i] for i in ids[1:]], [0, 0])
        undo_created_habits(self.store, ids)  # twice is harmless


class RepeatedMakeAndUndoTests(unittest.TestCase):
    """RC 실기: 같은 문구로 만들기·취소를 반복해도 중지된 습관이 쌓이지 않는다."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication(["habit-repeat", "-platform", "offscreen"])

    def make(self, store, **values):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QDialog, QPushButton
        from schedule_helper.qt_workspace_metadata import habit_from_task

        def press():
            dialog = next(w for w in QApplication.topLevelWidgets()
                          if isinstance(w, QDialog) and w.isVisible() and w.windowTitle() == "이 업무로 습관 만들기")
            dialog.findChild(QPushButton, "habitFromTask.save").click()

        QTimer.singleShot(0, press)
        return habit_from_task(None, store, **values)

    def test_making_again_reuses_the_stopped_rule_and_undo_still_works(self):
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.qt_workspace_metadata import undo_created_habits

        with TemporaryDirectory() as directory, DesktopStore(Path(directory) / "repeat.sqlite") as store:
            values = dict(title="연말 정산", category_name=None, start_days=3, clock="08:30")
            first = self.make(store, **values)
            self.assertEqual(len(first), 2)
            for _ in range(3):
                undo_created_habits(store, first)
                self.assertEqual([h["enabled"] for h in store.work_habits()], [0, 0])
                again = self.make(store, **values)
                self.assertEqual(sorted(again), sorted(first))
                self.assertEqual(len(store.work_habits()), 2)
                self.assertTrue(all(h["enabled"] for h in store.work_habits()))
            undo_created_habits(store, first)
            self.assertEqual([h["enabled"] for h in store.work_habits()], [0, 0])

    def test_undo_skips_a_rule_edited_since(self):
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.qt_workspace_metadata import undo_created_habits

        with TemporaryDirectory() as directory, DesktopStore(Path(directory) / "edited.sqlite") as store:
            ids = self.make(store, title="연말 정산", category_name=None, start_days=None, clock="08:30")
            row = store.work_habits()[0]
            store.save_habit("default_clock", "연말 정산", "09:00", habit_id=row["id"], expected_revision=row["revision"])
            undo_created_habits(store, ids)
            self.assertEqual((store.work_habits()[0]["effect"], store.work_habits()[0]["enabled"]), ("09:00", 1))


class SettingsListFollowsTests(unittest.TestCase):
    """실기 RC 지적: 업무 상세에서 만든 습관이 열려 있는 설정 › 업무 습관 목록에 바로 나타나야 한다."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication(["habit-follow", "-platform", "offscreen"])

    def test_open_settings_list_follows_habits_made_elsewhere(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.metadata_bus import notify
        from schedule_helper.qt_workspace_metadata import WorkspaceMetadataPanel

        with TemporaryDirectory() as directory, DesktopStore(Path(directory) / "follow.sqlite") as store:
            panel = WorkspaceMetadataPanel(store, lambda: None)
            try:
                panel.show()
                self.app.processEvents()
                self.assertEqual(panel.habit_rows.count(), 0)
                store.apply_habit_changes(add=[{"kind": "default_clock", "match_text": "연말 정산", "effect": "08:30",
                                                "priority": 0}], actor="manual")
                notify()
                self.app.processEvents()
                self.assertEqual(panel.habit_rows.count(), 1)
                self.assertIn("연말 정산", panel.habit_rows.item(0).text())
                self.assertIs(panel.habit_rows.currentItem(), panel.habit_rows.item(0))  # the new rule is selected
                store.apply_habit_changes(add=[{"kind": "default_clock", "match_text": "학습 안내", "effect": "09:00",
                                                "priority": 0}], actor="manual")
                first = store.work_habits()[0]
                store.apply_habit_changes(disable=[first["id"]], actor="manual")
                notify()
                self.app.processEvents()
                panel.habit_rows.setCurrentItem(panel.habit_rows.item(1))
                store.apply_habit_changes(update=[{"id": first["id"], "enabled": True}], actor="manual")
                notify()
                self.app.processEvents()
                self.assertIs(panel.habit_rows.currentItem(), panel.habit_rows.item(0))  # turned back on: selected again
            finally:
                panel.close()
                panel.deleteLater()
