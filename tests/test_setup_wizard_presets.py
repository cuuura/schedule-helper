"""First-run setup window with role presets (docs/qa/ROLE-PRESETS.md RP-01, 02, 04, 05, 09, 10 through the UI)."""
import os
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QDate
from PySide6.QtWidgets import QApplication, QWizard

from schedule_helper import onboarding
from schedule_helper.desktop import Workspace
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.onboarding import (
    PAGE_AGENT, PAGE_BASIC, PAGE_IMPORT, PAGE_INTRO, PAGE_LAST, PAGE_ROLE, PAGE_ROUTINES, SetupWizard, setup_needed,
)
from schedule_helper.workspace_settings import write_setting

TODAY = date(2026, 12, 13)


class SetupWizardPresetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "test.db"
        self.store = DesktopStore(self.path, product_profile=True)
        self.addCleanup(self.store.close)
        self.window = Workspace(self.store)
        self.addCleanup(self.window.close)
        self.window.clock.stop()

    def wizard(self, *, reopened=False, show=False):
        wizard = SetupWizard(self.window, reopened=reopened)
        wizard._today = lambda: TODAY
        self.addCleanup(wizard.deleteLater)
        if show:
            wizard.show()
            self.app.processEvents()
        return wizard

    def walk(self, wizard):
        seen = [wizard.currentId()]
        while wizard.nextId() != -1:
            wizard.next()
            seen.append(wizard.currentId())
        return seen

    def names(self):
        return [row[0] for row in self.store._connection.execute(
            "SELECT name FROM work_categories WHERE archived=0 ORDER BY sort_order,id")]

    def add_academic(self, name, day):
        with self.store._write() as db:
            db.execute("INSERT INTO academic_events(name,day) VALUES (?,?)", (name, day))
            db.execute("INSERT OR IGNORE INTO academic_event_ids(name,day) VALUES (?,?)", (name, day))

    def rules(self):
        return self.store._connection.execute("SELECT count(*) FROM recurrence_rules WHERE is_active=1").fetchone()[0]

    def row(self, wizard, key):
        return next(item for item in wizard._routine_rows if item.routine.key == key)

    # -- page order and buttons ----------------------------------------------------------------------------------------
    def test_page_order_and_routines_are_skipped_when_the_preset_has_none(self):
        wizard = self.wizard(show=True)
        self.assertEqual(list(wizard.pageIds()), [0, 1, 3, 4, 5, 6, 7])
        self.assertFalse(wizard.page(PAGE_ROLE).isComplete())  # nothing preselected
        self.assertTrue(all(not card.isChecked() for card in wizard.role_cards.values()))
        self.assertEqual(self.walk(wizard), [PAGE_INTRO, PAGE_ROLE, PAGE_BASIC, PAGE_AGENT, PAGE_IMPORT, PAGE_LAST])  # no role: no routines
        wizard.restart()
        wizard.role_cards["teacher"].click()
        self.assertTrue(wizard.page(PAGE_ROLE).isComplete())
        self.assertEqual(self.walk(wizard), [PAGE_INTRO, PAGE_ROLE, PAGE_BASIC, PAGE_ROUTINES, PAGE_AGENT, PAGE_IMPORT, PAGE_LAST])
        wizard.restart()
        wizard.role_cards["custom"].click()
        self.assertEqual(self.walk(wizard), [PAGE_INTRO, PAGE_ROLE, PAGE_BASIC, PAGE_AGENT, PAGE_IMPORT, PAGE_LAST])
        wizard.back()
        self.assertEqual(wizard.currentId(), PAGE_IMPORT)

    def test_button_texts(self):
        first, reopened = self.wizard(), self.wizard(reopened=True)
        for wizard, finish, cancel in ((first, "시작하기", "나중에 계속"), (reopened, "적용", "닫기")):
            self.assertEqual(wizard.buttonText(QWizard.WizardButton.FinishButton), finish)
            self.assertEqual(wizard.buttonText(QWizard.WizardButton.CancelButton), cancel)
            self.assertEqual(wizard.buttonText(QWizard.WizardButton.BackButton), "이전")
            self.assertEqual(wizard.buttonText(QWizard.WizardButton.NextButton), "다음")

    def test_choosing_a_role_fills_the_basic_page_and_marks_the_defaults(self):
        wizard = self.wizard(show=True)
        wizard.role_cards["teacher"].click()
        self.assertEqual((wizard.end_time.text(), wizard.intensity.currentIndex(), wizard.placement.currentIndex()), ("16:40", 1, 1))
        self.assertEqual(wizard.tags["end"].text(), "초·중·고 교사 기본값")
        self.assertFalse(wizard.tags["end"].isHidden())
        wizard.end_time.setText("17:00")
        self.assertTrue(wizard.tags["end"].isHidden())
        self.assertFalse(wizard.tags["alert"].isHidden())
        wizard.role_cards["dev"].click()  # picking again resets the three values
        self.assertEqual((wizard.end_time.text(), wizard.intensity.currentIndex(), wizard.placement.currentIndex()), ("18:00", 0, 1))
        self.assertFalse(wizard.tags["end"].isHidden())

    # -- RP-01 ---------------------------------------------------------------------------------------------------------
    def test_rp01_teacher_ticks_one_routine_and_starts(self):
        before = [row[0] for row in self.store._connection.execute("SELECT id FROM work_categories ORDER BY sort_order,id")]
        wizard = self.wizard(show=True)
        wizard.role_cards["teacher"].click()
        wizard.next()
        wizard.next()
        wizard.next()
        self.assertEqual(wizard.currentId(), PAGE_ROUTINES)
        self.assertTrue(all(not item.check.isChecked() for item in wizard._routine_rows))
        self.row(wizard, "attendance_close").check.setChecked(True)
        while wizard.nextId() != -1:
            wizard.next()
        self.assertTrue(wizard.finish_setup())
        self.assertEqual(self.names(), ["수업·평가", "담임·학생", "업무분장·공문"])
        self.assertEqual([row[0] for row in self.store._connection.execute("SELECT id FROM work_categories ORDER BY sort_order,id")], before)
        self.assertEqual(self.rules(), 1)
        self.assertEqual(self.store._connection.execute("SELECT count(*) FROM tasks").fetchone()[0], 0)
        for key, value in (("work_end", "16:40"), ("overlay_placement", "1"), ("notification_mode", "1"),
                           ("setup_preset", "teacher"), ("show_academic", "1"), ("setup_completed_version", "1"), ("setup_step", "0")):
            self.assertEqual(self.store.get_setting(key), value, key)
        self.assertIsNone(self.store.get_setting("setup_draft"))
        self.assertFalse(setup_needed(self.store))
        self.assertEqual(self.window.section, "통합 현황")

    # -- RP-02 ---------------------------------------------------------------------------------------------------------
    def test_rp02_closing_on_the_basic_page_saves_only_a_draft_and_resumes_there(self):
        names = self.names()
        wizard = self.wizard(show=True)
        wizard.role_cards["teacher"].click()
        wizard.next()
        wizard.next()
        self.assertEqual(wizard.currentId(), PAGE_BASIC)
        wizard.end_time.setText("17:15")
        wizard.reject()
        self.assertEqual(self.names(), names)
        self.assertEqual(self.rules(), 0)
        self.assertIsNone(self.store.get_setting("setup_preset"))
        self.assertIsNone(self.store.get_setting("work_end"))
        self.assertEqual(self.store.get_setting("setup_step"), "6")
        self.assertIn("teacher", self.store.get_setting("setup_draft"))
        self.assertTrue(setup_needed(self.store))
        again = self.wizard(show=True)
        self.assertEqual(again.currentId(), PAGE_BASIC)
        self.assertTrue(again.role_cards["teacher"].isChecked())
        self.assertEqual(again.end_time.text(), "17:15")
        again.back()
        self.assertEqual(again.currentId(), PAGE_ROLE)

    def test_a_draft_is_not_restored_when_the_setup_is_reopened(self):
        write_setting(self.store._connection, "setup_draft", '{"role": "dev", "end": "09:00"}')
        self.store.set_setting("setup_step", "6")
        wizard = self.wizard(reopened=True, show=True)
        self.assertEqual(wizard.currentId(), PAGE_INTRO)
        self.assertIsNone(wizard._role)
        self.assertEqual(wizard.end_time.text(), "18:00")

    # -- RP-05 ---------------------------------------------------------------------------------------------------------
    def test_rp05_academic_routines_are_disabled_without_academic_events(self):
        wizard = self.wizard(show=True)
        wizard.role_cards["univ"].click()
        wizard.next()
        wizard.next()
        wizard.next()
        self.assertEqual(wizard.currentId(), PAGE_ROUTINES)
        for key in ("enrolment_notice", "grade_deadline"):
            row = self.row(wizard, key)
            self.assertFalse(row.check.isEnabled(), key)
            self.assertEqual(row.note.text(), "학사일정을 가져온 뒤 연간 업무 › 반복 규칙에서 만들 수 있습니다")
        self.assertTrue(self.row(wizard, "budget_check").check.isEnabled())
        self.assertFalse(wizard.routine_note.isHidden())

    def test_academic_routine_with_a_matching_event_names_it_and_keeps_its_lead_days(self):
        self.add_academic("2027학년도 1학기 수강신청", "2027-02-15")
        wizard = self.wizard(show=True)
        wizard.role_cards["univ"].click()
        wizard.next()
        wizard.next()
        wizard.next()
        row = self.row(wizard, "enrolment_notice")
        self.assertTrue(row.check.isEnabled())
        self.assertEqual(row.note.text(), "기준: 2027학년도 1학기 수강신청")
        self.assertIsNone(row.first_edit)
        row.check.setChecked(True)
        row.lead.setValue(10)
        wizard.next()  # a later page, then back: the ticked state survives
        wizard.back()
        row = self.row(wizard, "enrolment_notice")
        self.assertTrue(row.check.isChecked())
        self.assertEqual(row.lead.value(), 10)
        while wizard.nextId() != -1:
            wizard.next()
        self.assertTrue(wizard.finish_setup())
        schedule = self.store._connection.execute("SELECT schedule FROM recurrence_schedules").fetchone()[0]
        self.assertIn("-10", schedule)

    def test_a_routine_that_needs_a_date_blocks_until_one_is_set(self):
        wizard = self.wizard(show=True)
        wizard.role_cards["public"].click()
        wizard.next()
        wizard.next()
        wizard.next()
        row = self.row(wizard, "budget_request")
        self.assertIsNone(row.first())
        row.check.setChecked(True)
        self.assertFalse(wizard.page(PAGE_ROUTINES).isComplete())
        self.assertFalse(row.hint.isHidden())
        self.assertFalse(wizard.finish_setup())
        self.assertIn("첫 날짜", wizard.error.text())
        self.assertTrue(setup_needed(self.store))
        self.assertEqual(self.rules(), 0)
        row.first_edit.setDate(QDate(2027, 3, 1))
        self.assertTrue(wizard.page(PAGE_ROUTINES).isComplete())
        self.assertTrue(wizard.finish_setup())
        self.assertEqual(self.rules(), 1)

    # -- RP-09 ---------------------------------------------------------------------------------------------------------
    def test_rp09_an_invalid_end_time_saves_nothing(self):
        names = self.names()
        wizard = self.wizard(show=True)
        wizard.role_cards["teacher"].click()
        wizard.end_time.setText("26:00")
        self.assertFalse(wizard.page(PAGE_BASIC).isComplete())
        self.assertFalse(wizard.finish_setup())
        self.assertIn("HH:MM", wizard.error.text())
        self.assertIn("HH:MM", wizard.final_error.text())
        self.assertEqual(self.names(), names)
        self.assertTrue(setup_needed(self.store))
        self.assertIsNone(self.store.get_setting("setup_preset"))
        self.assertIsNone(self.store.get_setting("work_end"))

    def test_a_failure_while_saving_rolls_everything_back(self):
        names = self.names()
        wizard = self.wizard(show=True)
        wizard.role_cards["teacher"].click()

        def half_done(db, *args, **kwargs):
            write_setting(db, "setup_preset", "half")
            db.execute("UPDATE work_categories SET name='절반만' WHERE id=(SELECT min(id) FROM work_categories)")
            raise ValueError("저장할 수 없습니다.")

        with mock.patch.object(onboarding.role_presets, "apply_preset", side_effect=half_done):
            self.assertFalse(wizard.finish_setup())
        self.assertEqual(wizard.final_error.text(), "저장할 수 없습니다.")
        self.assertEqual(self.names(), names)
        self.assertIsNone(self.store.get_setting("setup_preset"))
        self.assertIsNone(self.store.get_setting("work_end"))
        self.assertTrue(setup_needed(self.store))
        self.assertFalse(self.store._connection.in_transaction)

    # -- RP-10 ---------------------------------------------------------------------------------------------------------
    def test_rp10_a_stored_voice_step_resumes_on_the_import_page(self):
        self.store.set_setting("setup_step", "2")
        wizard = self.wizard(show=True)
        self.assertEqual(wizard.currentId(), PAGE_IMPORT)
        wizard.back()
        self.assertEqual(wizard.currentId(), PAGE_AGENT)

    def test_finishing_without_a_role_keeps_the_categories(self):
        names = self.names()
        self.store.set_setting("setup_step", "4")
        wizard = self.wizard(show=True)
        self.assertEqual(wizard.currentId(), PAGE_LAST)
        self.assertTrue(wizard.finish_setup())
        self.assertEqual(self.names(), names)
        self.assertIsNone(self.store.get_setting("setup_preset"))
        self.assertFalse(setup_needed(self.store))

    # -- RP-04 ---------------------------------------------------------------------------------------------------------
    def test_rp04_reopening_with_another_role_only_adds(self):
        first = self.wizard(show=True)
        first.role_cards["univ"].click()
        self.assertTrue(first.finish_setup())
        univ = self.names()
        self.assertEqual(univ, ["학사/학생/교무", "사업/예산", "시설/서무"])
        wizard = self.wizard(reopened=True, show=True)
        wizard.role_cards["dev"].click()
        self.assertEqual(self.walk(wizard)[-1], PAGE_LAST)
        texts = " ".join(label.text() for label in wizard.page(PAGE_LAST).findChildren(onboarding.QLabel))
        self.assertIn("추가될 구분", texts)
        self.assertIn("개발·배포", texts)
        self.assertTrue(wizard.finish_setup())
        self.assertEqual(self.names(), univ + ["개발·배포", "리뷰·회의", "운영·문서"])
        self.assertEqual(self.store.get_setting("show_academic"), "1")  # a reopened apply keeps the tab setting
        again = self.wizard(reopened=True, show=True)
        again.role_cards["dev"].click()
        self.assertTrue(again.finish_setup())
        self.assertEqual(len(self.names()), 6)

    def test_reopened_summary_says_unchanged_for_a_role_that_adds_nothing(self):
        first = self.wizard(show=True)
        first.role_cards["univ"].click()
        self.assertTrue(first.finish_setup())
        wizard = self.wizard(reopened=True, show=True)
        wizard.role_cards["univ"].click()
        self.walk(wizard)
        texts = [label.text() for label in wizard.page(PAGE_LAST).findChildren(onboarding.QLabel)]
        self.assertIn("바뀌지 않음", texts)

    # -- other pages ---------------------------------------------------------------------------------------------------
    def test_import_page_puts_the_academic_import_first_for_school_roles(self):
        wizard = self.wizard(show=True)

        def order():
            wizard.page(PAGE_IMPORT).on_show()
            texts = [wizard.import_layout.itemAt(i).widget() for i in range(3)]
            return [item.findChild(onboarding.QPushButton).text() for item in texts]

        wizard.role_cards["teacher"].click()
        self.assertEqual(order()[0], "학사일정 가져오기")
        self.assertFalse(wizard.import_rows["academic"][1].isHidden())
        wizard.role_cards["dev"].click()
        self.assertEqual(order()[-1], "학사일정 가져오기")
        self.assertTrue(wizard.import_rows["academic"][1].isHidden())

    def test_the_ai_page_embeds_the_connection_screen_once(self):
        self.store.set_setting("setup_step", "1")
        with mock.patch("schedule_helper.qt_agent_connection.AgentConnectionPage.showEvent"):
            wizard = self.wizard(show=True)
            self.assertEqual(wizard.currentId(), PAGE_AGENT)
            embedded = wizard._agent_page
            self.assertIsNotNone(embedded)
            self.assertTrue(wizard.agent_button.isHidden())
            wizard.next()
            wizard.back()
            self.assertIs(wizard._agent_page, embedded)

    def test_the_ai_page_falls_back_to_the_guide_button(self):
        self.store.set_setting("setup_step", "1")
        with mock.patch("schedule_helper.qt_agent_connection.AgentConnectionPage", side_effect=TypeError("x")):
            wizard = self.wizard(show=True)
        self.assertIsNone(wizard._agent_page)
        self.assertFalse(wizard.agent_button.isHidden())

    def test_autostart_is_unavailable_off_windows_and_never_written(self):
        wizard = self.wizard(show=True)
        self.assertFalse(wizard.autostart.isEnabled())
        self.assertFalse(wizard.autostart.isChecked())
        with mock.patch.object(onboarding, "_autostart_write") as write:
            self.assertTrue(wizard.finish_setup())
        write.assert_not_called()

    def test_autostart_is_written_only_when_changed(self):
        with mock.patch.object(onboarding, "_autostart_supported", return_value=True), \
                mock.patch.object(onboarding, "_autostart_read", return_value=False), \
                mock.patch.object(onboarding, "_autostart_write") as write:
            unchanged = self.wizard(show=True)
            self.assertTrue(unchanged.finish_setup())
            write.assert_not_called()
            changed = self.wizard(show=True)
            changed.autostart.setChecked(True)
            self.assertTrue(changed.finish_setup())
            write.assert_called_once_with(True)


    def test_role_cards_keep_their_height_under_the_app_style_sheet(self):
        # tpl-win11 field check: the app sheet's QPushButton{min-height:18px} squashed the cards to 32px tall.
        from schedule_helper import theme
        from schedule_helper.desktop import STYLE, _arrow_style
        previous = self.app.styleSheet()
        self.addCleanup(self.app.setStyleSheet, previous)
        self.app.setStyleSheet(_arrow_style(theme.css(STYLE)))
        wizard = self.wizard(show=True)
        wizard.next()
        self.app.processEvents()
        self.assertEqual(wizard.currentId(), PAGE_ROLE)
        cards = [card for card in wizard.findChildren(onboarding._RoleCard)]
        self.assertEqual(len(cards), 7)
        for card in cards:
            self.assertGreaterEqual(card.height(), 70, card.role.id)
            for label in card.findChildren(__import__("PySide6.QtWidgets", fromlist=["QLabel"]).QLabel):
                self.assertGreaterEqual(label.height(), label.fontMetrics().height(), (card.role.id, label.text()))


if __name__ == "__main__":
    unittest.main()
