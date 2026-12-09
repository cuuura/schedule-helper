"""RC59 업무 습관: habit rules fill the manual registration (직접 등록 · 입력함 직접 등록), 업무 분리 is retired, and the
settings page names its two sections (자동 채움 규칙 · 정기 준비 알림) with empty-state guidance."""
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from schedule_helper.desktop_store import DesktopStore

try:
    from PySide6.QtCore import QCoreApplication, QEvent, QTimer
    from PySide6.QtWidgets import QApplication, QComboBox, QDialogButtonBox, QLabel, QLineEdit, QPushButton, QSpinBox
except ImportError:  # pragma: no cover
    QApplication = None


class HabitStoreBase(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "habits.sqlite"
        self.store = DesktopStore(self.path, product_profile=True)
        self.addCleanup(self.store.close)
        self.ids = {row["name"]: str(row["id"]) for row in self.store.categories()}

    def defaults(self):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT task_id,start_days,clock FROM work_habit_task_defaults ORDER BY task_id").fetchall()


class HabitPlanTests(HabitStoreBase):
    def test_plan_matches_title_and_source_text_with_the_ai_path_rules(self):
        self.store.save_habit("category", "공문", self.ids["학사/학생/교무"])
        self.store.save_habit("reminder_start", "공문", "3")
        self.store.save_habit("default_clock", "공문", "09:00")
        plan = self.store.habit_plan("[공문] 서버 점검 안내")
        self.assertEqual(plan, {"category": {"value": "학사/학생/교무", "pattern": "공문"},
                                "reminder_start": {"value": 3, "pattern": "공문"},
                                "default_clock": {"value": "09:00", "pattern": "공문"}})
        self.assertEqual(self.store.habit_plan("점심 약속"), {})
        self.assertIn("category", self.store.habit_plan("회신\n공문 제3호 원문"))

    def test_higher_priority_wins_and_equal_priority_conflicts_apply_nothing(self):
        self.store.save_habit("category", "공문", self.ids["학사/학생/교무"])
        self.store.save_habit("category", "점검", self.ids["사업/예산"], priority=5)
        self.assertEqual(self.store.habit_plan("공문 점검")["category"]["value"], "사업/예산")
        other = DesktopStore(Path(self.path).with_name("c.sqlite"), product_profile=True)
        self.addCleanup(other.close)
        ids = {row["name"]: str(row["id"]) for row in other.categories()}
        other.save_habit("category", "공문", ids["학사/학생/교무"])
        other.save_habit("category", "점검", ids["사업/예산"])  # same priority, different effect, different phrase
        self.assertNotIn("category", other.habit_plan("공문 점검"))
        self.assertEqual(other.habit_plan("공문")["category"]["value"], "학사/학생/교무")

    def test_the_retired_split_kind_is_never_planned(self):
        self.store.save_habit("split", "정산", "combine")
        self.assertEqual(self.store.habit_plan("정산 자료"), {})


class ManualRegistrationStoreTests(HabitStoreBase):
    def test_manual_registration_writes_the_reminder_default_rows_like_the_mcp_path(self):
        task = self.store.add_manual("공문 회신", "2026-12-18", habit_start_days=3, habit_clock="09:00")
        task_row = next(row for row in self.store.tasks() if row["id"] == task)
        self.assertEqual((task_row["habit_start_days"], task_row["habit_clock"]), (3, "09:00"))
        self.assertEqual(self.defaults(), [(task, 3, "09:00")])
        partial = self.store.add_manual("공문 둘", "2026-12-19", habit_clock="10:30")
        self.assertEqual(self.defaults()[-1], (partial, None, "10:30"))

    def test_reminder_defaults_need_a_deadline_and_are_validated(self):
        self.store.add_manual("마감 없음", None, habit_start_days=3, habit_clock="09:00")
        self.assertEqual(self.defaults(), [])
        with self.assertRaises(ValueError):
            self.store.add_manual("나쁜 값", "2026-12-18", habit_clock="9시")
        with self.assertRaises(ValueError):
            self.store.add_manual("나쁜 값", "2026-12-18", habit_start_days=400)
        self.assertEqual([task["title"] for task in self.store.tasks()], ["마감 없음"])  # the refused ones were not registered

    def test_inbox_manual_registration_writes_the_defaults_too(self):
        source = self.store.create_source("공문 제5호: 12월 18일까지 제출")
        self.assertTrue(self.store.register_source_manually(source, "제출", "2026-12-18", habit_start_days=2, habit_clock="08:30"))
        task = self.store.tasks()[0]
        self.assertEqual(self.defaults(), [(task["id"], 2, "08:30")])


@unittest.skipIf(QApplication is None, "Qt needs PySide6")
class ManualDialogTests(HabitStoreBase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["manual-habits", "-platform", "offscreen"])

    def setUp(self):
        super().setUp()
        self.parent = type("Parent", (), {})()
        self.store.save_habit("category", "공문", self.ids["학사/학생/교무"])
        self.store.save_habit("reminder_start", "공문", "3")
        self.store.save_habit("default_clock", "공문", "09:00")

    def run_dialog(self, script, *, title="", due="", source_text=""):
        from schedule_helper.qt_common import manual_fields
        from PySide6.QtWidgets import QWidget

        parent = QWidget()
        parent.store = self.store
        self.addCleanup(parent.deleteLater)
        seen = {}

        def drive():
            box = QApplication.activeModalWidget()
            seen["box"] = box
            script(box, seen)
            if box.isVisible():
                seen["errors"] = [label.text() for label in box.findChildren(QLabel) if label.text() and "습관" not in label.text()]
                box.reject()

        QTimer.singleShot(0, drive)
        seen["result"] = manual_fields(parent, title, due, source_text)
        return seen

    @staticmethod
    def parts(box):
        return (box.findChild(QComboBox, "manual.category"), box.findChild(QSpinBox, "manual.habitStartDays"),
                box.findChild(QLineEdit, "manual.habitClock"))

    @staticmethod
    def save(box):
        box.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()

    def test_matching_habits_prefill_the_fields_with_a_note_and_they_are_saved(self):
        def script(box, seen):
            category, days, clock = self.parts(box)
            seen["filled"] = (category.currentData(), days.value(), clock.text())
            seen["notes"] = [box.findChild(QLabel, name).text() for name in
                             ("manual.categoryNote", "manual.habitStartNote", "manual.habitClockNote")]
            box.findChild(QLineEdit, "manual.due").setText("2027-01-05")
            self.save(box)

        seen = self.run_dialog(script, title="[공문] 서버 점검 안내")
        self.assertEqual(seen["filled"], ("학사/학생/교무", 3, "09:00"))
        self.assertEqual(seen["notes"], ["습관 '공문' 적용"] * 3)
        self.assertEqual(seen["result"].extra, {"due_time": None, "category": "학사/학생/교무", "importance": 0,
                                                "habit_start_days": 3, "habit_clock": "09:00"})
        task = self.store.add_manual(*seen["result"][:2], **seen["result"].extra)
        self.assertEqual(self.defaults(), [(task, 3, "09:00")])

    def test_source_text_counts_and_typing_the_title_updates_untouched_fields(self):
        def script(box, seen):
            category, days, clock = self.parts(box)
            seen["before"] = category.currentData()
            box.findChildren(QLineEdit)[0].setText("공문 회신")
            seen["after"] = (category.currentData(), days.value())
            box.findChildren(QLineEdit)[0].setText("점심 약속")
            seen["cleared"] = (category.currentData(), days.value(), clock.text(),
                               box.findChild(QLabel, "manual.categoryNote").text())

        seen = self.run_dialog(script, title="회신", source_text="공문 제3호 회신 바람")
        self.assertEqual(seen["before"], "학사/학생/교무")
        self.assertEqual(seen["after"], ("학사/학생/교무", 3))
        self.assertEqual(seen["cleared"], ("학사/학생/교무", 3, "09:00", "습관 '공문' 적용"))  # the source text still matches

    def test_the_user_can_override_every_prefilled_field_and_it_stays(self):
        def script(box, seen):
            category, days, clock = self.parts(box)
            category.setCurrentIndex(category.findData("사업/예산"))
            category.activated.emit(category.currentIndex())
            clock.setText("14:00")
            clock.textEdited.emit("14:00")
            box.findChildren(QLineEdit)[0].setText("공문 점검")  # the habits are consulted again; the edited fields stay
            seen["notes"] = [box.findChild(QLabel, name).text() for name in
                             ("manual.categoryNote", "manual.habitStartNote", "manual.habitClockNote")]
            box.findChild(QLineEdit, "manual.due").setText("2027-01-05")
            self.save(box)

        seen = self.run_dialog(script, title="공문 회신")
        self.assertEqual(seen["notes"], ["", "습관 '공문' 적용", ""])  # the untouched 알림 시작일 still follows its habit
        self.assertEqual(seen["result"].extra["category"], "사업/예산")
        self.assertEqual(seen["result"].extra["habit_clock"], "14:00")

    def test_a_habit_conflict_or_no_match_prefills_nothing_and_without_deadline_no_defaults_are_returned(self):
        self.store.save_habit("category", "점검", self.ids["사업/예산"])
        seen = self.run_dialog(lambda box, seen: (seen.update(filled=self.parts(box)[0].currentData()), self.save(box)),
                               title="공문 점검")
        self.assertEqual(seen["filled"], "")  # 공문 and 점검 both match, equal priority, different categories: not applied
        self.assertEqual(seen["result"].extra.get("habit_start_days"), None)  # no deadline typed: reminder defaults are dropped
        self.assertNotIn("habit_clock", seen["result"].extra)

    def test_a_bad_default_clock_is_refused_below_the_field(self):
        def script(box, seen):
            box.findChild(QLineEdit, "manual.due").setText("2027-01-05")
            clock = box.findChild(QLineEdit, "manual.habitClock")
            clock.setText("9시")
            clock.textEdited.emit("9시")
            self.save(box)

        seen = self.run_dialog(script, title="간단")
        self.assertIsNone(seen["result"])
        self.assertTrue(any("HH:MM" in text for text in seen["errors"]), seen["errors"])


@unittest.skipIf(QApplication is None, "Qt needs PySide6")
class HabitSettingsTests(HabitStoreBase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["habit-settings", "-platform", "offscreen"])

    def panel(self):
        from schedule_helper.qt_workspace_metadata import WorkspaceMetadataPanel

        panel = WorkspaceMetadataPanel(self.store, lambda: None)
        self.addCleanup(lambda: (panel.close(), panel.deleteLater(), QCoreApplication.sendPostedEvents(panel, QEvent.Type.DeferredDelete)))
        panel.show()
        return panel

    def test_two_named_sections_and_empty_state_guidance(self):
        from PySide6.QtWidgets import QCheckBox, QGroupBox

        panel = self.panel()
        titles = [group.title() for group in panel.habits_section.findChildren(QGroupBox)]
        self.assertEqual(titles, ["자동 채움 규칙", "정기 준비 알림"])
        rules, routine = panel.habits_section.findChildren(QGroupBox)
        self.assertIsNotNone(rules.findChild(QCheckBox, "meta.autoLearning"))
        self.assertIsNone(rules.findChild(QCheckBox, "meta.completionLearning"))
        self.assertIsNotNone(routine.findChild(QCheckBox, "meta.completionLearning"))
        self.assertTrue(panel.habit_empty.isVisible())
        self.assertIn("예:", panel.habit_empty.text())
        self.assertIn("공문", panel.habit_empty.text())
        self.assertEqual(panel.habits_section.findChild(QLabel, "meta.suggestionHeading").text(), "반복 수정 제안")
        self.assertIn("없습니다", panel.suggestion_rows.item(0).text())
        self.store.save_habit("category", "공문", self.ids["사업/예산"])
        panel.refresh()
        self.assertFalse(panel.habit_empty.isVisible())

    def test_suggestion_buttons_are_disabled_until_there_is_something_to_act_on(self):
        panel = self.panel()
        enabled = lambda: {name: button.isEnabled() for name, button in panel.suggestion_buttons.items()}  # noqa: E731
        self.assertEqual(enabled(), {"meta.suggestionScan": True, "meta.suggestionApprove": False,
                                     "meta.suggestionDismiss": False, "meta.suggestionUndo": False})
        panel.suggestion_rows.setCurrentRow(0)  # the placeholder row
        self.assertFalse(panel.suggestion_buttons["meta.suggestionApprove"].isEnabled())
        from schedule_helper.operations import save_details

        self.store.set_setting("rule_auto_learning", "1")
        details = dict(condition="", completion_check="", priority=0, lead_days=0, habit_clock="09:15")
        for _ in range(3):
            task_id = self.store.add_manual("정산 근거 검토", "2030-12-31")
            task = next(row for row in self.store.tasks() if row["id"] == task_id)
            save_details(self.store, task, "정산 근거 검토", task["due"], details, "")
        panel.refresh()
        panel.suggestion_rows.setCurrentRow(0)
        self.assertTrue(panel.suggestion_buttons["meta.suggestionApprove"].isEnabled())
        self.assertTrue(panel.suggestion_buttons["meta.suggestionDismiss"].isEnabled())
        self.assertFalse(panel.suggestion_buttons["meta.suggestionUndo"].isEnabled())

    def test_the_editor_does_not_offer_split_and_a_legacy_row_is_shown_as_unused_and_can_be_stopped(self):
        from schedule_helper.qt_workspace_metadata import _habit_editor, habit_sentence

        seen = {}

        def new_editor():
            box = QApplication.activeModalWidget()
            combo = next(c for c in box.findChildren(QComboBox) if c.findData("category") >= 0)
            seen["kinds"] = [combo.itemText(i) for i in range(combo.count())]
            box.reject()

        QTimer.singleShot(0, new_editor)
        _habit_editor(None, self.store, {})
        self.assertEqual(seen["kinds"], ["업무 구분", "알림 시작일", "기본 알림 시각"])
        legacy = self.store.save_habit("split", "정산", "combine")
        row = next(item for item in self.store.work_habits() if item["id"] == legacy)
        self.assertIn("업무 분리 (현재 사용 안 함)", habit_sentence(row, {}))
        panel = self.panel()
        self.assertTrue(any("업무 분리 (현재 사용 안 함)" in panel.habit_rows.item(i).text() for i in range(panel.habit_rows.count())))
        panel.habit_rows.setCurrentRow(0)
        next(b for b in panel.findChildren(QPushButton) if b.objectName() == "meta.habitStop").click()
        self.assertFalse(next(item for item in self.store.work_habits() if item["id"] == legacy)["enabled"])

    def test_split_is_not_learned_or_suggested_any_more(self):
        from schedule_helper.operations import save_details

        details = dict(condition="", completion_check="", priority=0, lead_days=0, habit_split="separate")
        for _ in range(3):
            task_id = self.store.add_manual("동일 분리 업무", "2030-12-31")
            task = next(row for row in self.store.tasks() if row["id"] == task_id)
            save_details(self.store, task, "동일 분리 업무", task["due"], details, "")
        self.store.refresh_habit_suggestions()
        self.assertEqual([row for row in self.store.habit_suggestions() if row["kind"] == "split"], [])


if __name__ == "__main__":
    unittest.main()
