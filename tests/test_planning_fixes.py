"""PL-01..PL-12 of docs/qa/PLANNING-FIXES.md: annual forecasts, repeat rules, academic changes, log import, learning."""

import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipIf
from unittest.mock import patch

from schedule_helper import academic_impact, claude, confirmations
from schedule_helper.display_text import current_day, day_label
from schedule_helper.claude import ClaudeError
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.historical_log import draft_history, draft_to_tsv
from schedule_helper.operations import calendar_entries
from schedule_helper.planning import KST, PlanningStore
from schedule_helper.recurrence_schedule import RecurrenceRule

try:
    from PySide6.QtCore import QDate, QTimer
    from PySide6.QtWidgets import (
        QApplication, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QMessageBox, QPushButton,
    )
except ImportError:  # pragma: no cover
    QApplication = None

NOON = datetime(2026, 12, 7, 12, tzinfo=KST)


class _Base(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "planning-fixes.sqlite3")
        self.addCleanup(self.store.close)
        self.planning = PlanningStore(self.store)
        claude._SESSION._reason = None
        self.addCleanup(setattr, claude._SESSION, "_reason", None)


@skipIf(QApplication is None, "PySide6가 필요합니다.")
class QtBase(_Base):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def click_modal(self, caption, record=None, start=True):
        """Press the button whose text starts with `caption` on the next modal box/dialog."""
        def press():
            box = self.app.activeModalWidget()
            if box is None:
                QTimer.singleShot(20, press)
                return
            if record is not None:
                record.append(box)
                record.append([b.text() for b in box.findChildren(QPushButton)])
                record.append(getattr(box, "informativeText", lambda: "")() if isinstance(box, QMessageBox) else "")
            button = next((b for b in box.findChildren(QPushButton) if b.text().replace("&", "").startswith(caption)), None)
            if button is None:
                box.reject()
            else:
                button.click()
        if start:
            QTimer.singleShot(0, press)
        return press


class AnnualPanelTests(QtBase):
    def panel(self):
        from schedule_helper.planning_ui import PlanningPanel
        panel = PlanningPanel(self.store, lambda: None)
        self.addCleanup(panel.close)
        return panel

    def test_pl01_panel_opens_on_saved_year_basis(self):
        for saved, text, start in ((None, "달력 연도", 1), ("calendar", "달력 연도", 1),
                                   ("academic", "학사 연도", 3), ("fiscal", "회계 연도", 3)):
            with self.subTest(saved=saved):
                if saved:
                    self.store.set_setting("annual_year_basis", saved)
                panel = self.panel()
                self.assertEqual(panel.year_basis.currentText(), text)
                self.assertEqual(panel.year_start.value(), start)
                year = panel.year.value()
                first, last = panel.planning.annual_period(year, saved or "calendar")
                self.assertEqual(first, date(year, start, 1))
                self.assertEqual(panel.year_period.text(), f"{day_label(first, current_day())} – "
                                 f"{day_label(last - timedelta(days=1), current_day())}")
                self.assertEqual(panel.year_basis.currentData(), saved or "calendar")

    def test_pl01_table_and_inbox_show_the_same_period(self):
        self.planning.import_annual("신학기 준비\t2025-01-20\t학사\t")
        year, basis = self.planning.current_annual_selection(date(2027, 1, 15))
        panel = self.panel()
        panel.year.setValue(year)
        self.assertEqual(panel.year_basis.currentData(), basis)
        self.assertEqual([r["title"] for r in self.planning.annual_period_candidates(year, basis)],
                         [panel.annual.item(i, 0).text() for i in range(panel.annual.rowCount())])

    def test_pl02_decision_buttons_say_what_they_do(self):
        panel = self.panel()
        texts = [b.text() for b in panel.findChildren(QPushButton)]
        self.assertIn("나중에", texts)
        self.assertNotIn("아직 모름", texts)
        later = next(b for b in panel.findChildren(QPushButton) if b.text() == "나중에")
        self.assertIn("2주 전", later.toolTip())


class AnnualLaterTests(_Base):
    def setUp(self):
        super().setUp()
        self.planning.import_annual("교재 신청\t2025-03-04\t학사\t")
        confirmations.install(self.store)

    def later(self, today):
        with patch("schedule_helper.planning.today", return_value=today):
            candidate = self.planning.annual_candidates(2026)[0]
            self.planning.decide_annual(candidate, "아직 모름")

    def annual_rows(self, day):
        current = datetime.combine(day, datetime.min.time(), KST)
        return [r["title"] for r in confirmations.entries(self.store, current=current) if r["kind"] == "annual"]

    def calendar_titles(self, day):
        entries = calendar_entries(self.store, self.planning, 2026, [], day)
        return [item[1] for items in entries.values() for item in items if item[0] == "예상"]

    def test_pl02_later_returns_two_weeks_before_the_expected_date(self):
        self.later(date(2026, 1, 10))
        self.assertEqual(self.planning.annual_candidates(2026)[0]["state"], "아직 모름")
        self.assertEqual(self.planning.annual_candidates(2026)[0]["later_until"], "2026-02-18")
        for day, shown in ((date(2026, 1, 11), False), (date(2026, 2, 17), False), (date(2026, 2, 18), True),
                           (date(2026, 3, 1), True)):
            with self.subTest(day=day):
                self.assertEqual(self.annual_rows(day) == ["교재 신청"], shown)
                self.assertEqual(self.calendar_titles(day) == ["교재 신청"], shown)

    def test_pl02_later_after_the_expected_date_returns_in_a_week(self):
        self.later(date(2026, 12, 7))
        self.assertEqual(self.planning.annual_candidates(2026)[0]["later_until"], "2026-12-14")
        self.assertEqual(self.annual_rows(date(2026, 12, 13)), [])
        self.assertEqual(self.annual_rows(date(2026, 12, 14)), ["교재 신청"])

    def test_pl02_returned_item_can_be_decided_again_and_other_states_never_return(self):
        self.later(date(2026, 1, 10))
        candidate = self.planning.annual_candidates(2026)[0]
        task = self.planning.decide_annual(candidate, "올해도 진행")
        self.assertIsNotNone(task)
        self.assertEqual(self.annual_rows(date(2026, 3, 1)), [])
        self.assertIsNone(self.planning.annual_candidates(2026)[0]["later_until"])
        with patch("schedule_helper.planning.today", return_value=date(2026, 1, 10)):
            self.planning.import_annual("방과후 정산\t2025-06-01\t행정\t")
            other = next(c for c in self.planning.annual_candidates(2026) if c["title"] == "방과후 정산")
            self.planning.decide_annual(other, "올해 해당 없음")
        self.assertEqual(self.annual_rows(date(2026, 12, 1)), [])


class RepeatScopeTests(_Base):
    def titles(self):
        return sorted((t["due"], t["status"]) for t in self.store.tasks())

    def test_pl03_whole_scope_weekday_change_creates_no_past_occurrences(self):
        rule_id = self.planning.add_repeat("주간 보고", RecurrenceRule(date(2027, 1, 4), "weekly", selector="weekday", weekday=0),
                                           through=date(2027, 1, 25))
        revision = self.planning.recurrences()[0]["revision"]
        self.store.set_status(self.store.tasks()[0]["id"], "끝남")
        self.assertTrue(self.planning.update_repeat(
            rule_id, revision, "주간 보고", RecurrenceRule(date(2027, 1, 4), "weekly", selector="weekday", weekday=1),
            through=date(2027, 1, 25), scope="whole"))
        self.planning.refresh_today(datetime(2027, 1, 25))
        self.assertEqual([d for d, _ in self.titles()], ["2027-01-04", "2027-01-11", "2027-01-18", "2027-01-25"])
        self.assertEqual(self.titles()[0][1], "끝남")
        self.planning.refresh_today(datetime(2027, 2, 9))
        self.assertEqual([d for d, _ in self.titles()][4:], ["2027-01-26", "2027-02-02", "2027-02-09"])

    def test_pl03_monthly_and_yearly_whole_scope_keep_the_same_rule(self):
        rule_id = self.planning.add_repeat("월 정산", RecurrenceRule(date(2027, 1, 15), "monthly"), through=date(2027, 3, 20))
        revision = self.planning.recurrences()[0]["revision"]
        self.planning.update_repeat(rule_id, revision, "월 정산", RecurrenceRule(date(2027, 1, 20), "monthly"),
                                    through=date(2027, 3, 20), scope="whole")
        self.planning.refresh_today(datetime(2027, 5, 1))
        self.assertEqual([d for d, _ in self.titles()], ["2027-01-15", "2027-02-15", "2027-03-15", "2027-04-20"])
        yearly = self.planning.add_repeat("연간 점검", RecurrenceRule(date(2025, 6, 10), "yearly"), through=date(2027, 7, 1))
        self.planning.refresh_today(datetime(2027, 7, 1))
        before = len(self.store.tasks())
        revision = next(r for r in self.planning.recurrences() if r["id"] == yearly)["revision"]
        self.planning.update_repeat(yearly, revision, "연간 점검", RecurrenceRule(date(2025, 6, 12), "yearly"),
                                    through=date(2027, 7, 1), scope="whole")
        self.planning.refresh_today(datetime(2027, 7, 1))
        self.assertEqual(len(self.store.tasks()), before)

    def test_pl03_dialog_explains_that_past_occurrences_are_not_recreated(self):
        if QApplication is None:
            self.skipTest("PySide6가 필요합니다.")
        from PySide6.QtWidgets import QLabel
        from schedule_helper.qt_recurrence import RepeatRuleDialog
        app = QApplication.instance() or QApplication([])
        dialog = RepeatRuleDialog(None, [], title="x", initial=RecurrenceRule(date(2027, 1, 4), "weekly"))
        text = " ".join(label.text() for label in dialog.findChildren(QLabel))
        self.assertIn("지난 회차는 새로 만들지 않습니다", text)
        dialog.close()


class AcademicImpactTests(_Base):
    def events(self, *rows):
        self.planning.import_annual("\n".join(f"{name}\t{day}" for name, day in rows), academic=True)
        return {(e["name"], e["day"]): e for e in self.planning.repeat_academic_events()}

    def test_pl04_created_occurrence_of_an_academic_rule_is_reviewed_and_moved(self):
        ev = self.events(("개강", "2027-03-02"))[("개강", "2027-03-02")]
        self.planning.add_repeat("개강 준비", RecurrenceRule(date(2027, 1, 1), "academic", academic_event=ev["id"],
                                                             academic_offset=-3), through=date(2027, 3, 1))
        self.assertEqual([t["due"] for t in self.store.tasks()], ["2027-02-27"])
        self.assertTrue(self.planning.move_academic_event(ev["id"], date(2027, 3, 2), date(2027, 3, 16)))
        queue = academic_impact.pending(self.store)
        self.assertEqual([(r["title"], r["due"]) for r in queue], [("개강 준비", "2027-02-27")])
        review = academic_impact.review(self.store, queue[0]["id"])
        self.assertEqual(review["proposed_due"], "2027-03-13")
        self.assertIn("반복", review["reason"])
        self.assertEqual(academic_impact.apply_proposal(self.store, queue[0]["id"]), "2027-03-13")
        self.assertEqual([t["due"] for t in self.store.tasks()], ["2027-03-13"])
        self.assertEqual(academic_impact.pending(self.store), [])
        self.planning.refresh_today(datetime(2027, 3, 14))
        self.assertEqual(len(self.store.tasks()), 1)  # no second occurrence for the same event
        self.assertIn("학사 일정", self.planning.history()[0]["event"])

    def test_pl04_completed_occurrence_is_not_reviewed(self):
        ev = self.events(("개강", "2027-03-02"))[("개강", "2027-03-02")]
        self.planning.add_repeat("개강 준비", RecurrenceRule(date(2027, 1, 1), "academic", academic_event=ev["id"]),
                                 through=date(2027, 3, 2))
        self.store.set_status(self.store.tasks()[0]["id"], "끝남")
        self.planning.move_academic_event(ev["id"], date(2027, 3, 2), date(2027, 3, 9))
        self.assertEqual(academic_impact.pending(self.store), [])

    def test_pl05_only_tasks_of_the_moved_event_are_reviewed(self):
        ev = self.events(("학기 시작", "2027-03-02"), ("학기 시작", "2027-09-01"))
        march, september = ev[("학기 시작", "2027-03-02")], ev[("학기 시작", "2027-09-01")]
        self.store.add_manual("학기 시작 준비물 점검", "2027-02-26")
        self.store.add_manual("학기 시작 안내문", "2027-08-27")
        self.assertTrue(self.planning.move_academic_event(september["id"], date(2027, 9, 1), date(2027, 9, 8)))
        self.assertEqual([r["title"] for r in academic_impact.pending(self.store)], ["학기 시작 안내문"])
        self.assertTrue(self.planning.move_academic_event(march["id"], date(2027, 3, 2), date(2027, 3, 9)))
        self.assertEqual(sorted((r["title"], r["new_day"]) for r in academic_impact.pending(self.store)),
                         [("학기 시작 안내문", "2027-09-08"), ("학기 시작 준비물 점검", "2027-03-09")])

    def test_pl06_reimporting_the_original_calendar_does_not_resurrect_a_moved_event(self):
        ev = self.events(("개강", "2027-03-02"))[("개강", "2027-03-02")]
        self.planning.move_academic_event(ev["id"], date(2027, 3, 2), date(2027, 3, 9))
        self.planning.import_annual("개강\t2027-03-02", academic=True)
        self.assertEqual([r["day"] for r in self.planning.rows("SELECT * FROM academic_events")], ["2027-03-09"])
        self.assertEqual(len(self.planning.repeat_academic_events()), 1)
        self.assertTrue(any("이미 변경" in line for line in self.planning.import_notes))

    def test_pl06_a_different_date_for_a_known_name_is_reported_as_a_change(self):
        self.events(("개강", "2027-03-02"))
        self.planning.import_annual("개강\t2027-03-16", academic=True)
        self.assertTrue(any("개강" in line and "2027-03-02" in line and "2027-03-16" in line
                            for line in self.planning.import_notes), self.planning.import_notes)

    def test_pl07_move_onto_an_existing_same_name_date_is_refused_in_korean(self):
        ev = self.events(("방학", "2027-07-20"), ("방학", "2027-12-20"))
        july = ev[("방학", "2027-07-20")]
        with self.assertRaisesRegex(ValueError, "이미 있습니다"):
            self.planning.move_academic_event(july["id"], date(2027, 7, 20), date(2027, 12, 20))
        self.assertEqual(sorted(r["day"] for r in self.planning.rows("SELECT * FROM academic_events")),
                         ["2027-07-20", "2027-12-20"])


@skipIf(QApplication is None, "PySide6가 필요합니다.")
class AcademicUiTests(QtBase):
    def test_pl04_review_box_offers_to_move_the_deadline(self):
        from schedule_helper.desktop import Workspace
        planning = PlanningStore(self.store)
        planning.import_annual("개강\t2027-03-02", academic=True)
        event = planning.repeat_academic_events()[0]
        planning.add_repeat("개강 준비", RecurrenceRule(date(2027, 1, 1), "academic", academic_event=event["id"],
                                                        academic_offset=-3), through=date(2027, 3, 1))
        planning.move_academic_event(event["id"], date(2027, 3, 2), date(2027, 3, 16))
        window = Workspace(self.store)
        self.addCleanup(window.close)
        identifier = academic_impact.pending(self.store)[0]["id"]
        seen = []
        self.click_modal("마감을", seen)
        window.open_academic_impact(identifier)
        self.assertTrue(any("마감을" in text and "3/13" in text for text in seen[1]), seen[1])
        self.assertEqual(self.store.tasks()[0]["due"], "2027-03-13")
        self.assertEqual(academic_impact.pending(self.store), [])

    def test_pl07_panel_shows_korean_reason_and_keeps_the_event(self):
        from schedule_helper.planning_ui import PlanningPanel
        planning = PlanningStore(self.store)
        planning.import_annual("방학\t2027-07-20\n방학\t2027-12-20", academic=True)
        panel = PlanningPanel(self.store, lambda: None)
        self.addCleanup(panel.close)

        def fill():
            dialog = self.app.activeModalWidget()
            combo = dialog.findChild(QComboBox)
            combo.setCurrentIndex(combo.findText("2027-07-20 · 방학"))
            dialog.findChild(QDateEdit).setDate(QDate(2027, 12, 20))
            dialog.findChild(QDialogButtonBox).accepted.emit()
        QTimer.singleShot(0, fill)
        panel._edit_academic_event()
        self.assertIn("이미 있습니다", panel.feedback.text())
        self.assertNotIn("UNIQUE", panel.feedback.text())
        self.assertEqual(sorted(r["day"] for r in planning.rows("SELECT * FROM academic_events")),
                         ["2027-07-20", "2027-12-20"])


LOG = """2025학년도 업무일지
3월 4일 (화) 교재 신청 안내 공문 발송
2025. 3. 5. 학부모 총회 안내문 배포
2025-03-06 방과후학교 수강료 정산
"""
GOOD = [dict(title="학부모 총회 안내", observed="2025-03-05", category="", anchor="", evidence="학부모 총회 안내문 배포"),
        dict(title="수강료 정산", observed="2025-03-06", category="", anchor="", evidence="방과후학교 수강료 정산")]
BAD = dict(title="교재 신청 안내", observed="2025-03-04", category="학사", anchor="", evidence="교재 신청 안내 공문 발송")


class LogImportTests(_Base):
    def test_pl09_bad_rows_are_left_out_and_counted(self):
        response = json.dumps({"observations": [BAD, *GOOD]}, ensure_ascii=False)
        text = draft_to_tsv(LOG, response)
        rows = [line.split("\t")[:2] for line in text.splitlines()[1:]]
        self.assertEqual(rows, [["학부모 총회 안내", "2025-03-05"], ["수강료 정산", "2025-03-06"]])
        self.assertEqual(len(text.skipped), 1)
        self.assertIn("교재 신청 안내", text.skipped[0])
        self.assertIn("연도", text.skipped[0])

    def test_pl09_other_row_problems_are_skipped_but_a_wrong_shape_is_still_refused(self):
        rows = [dict(GOOD[0]), dict(GOOD[0]), dict(GOOD[1], evidence="없는 본문"), dict(GOOD[1], observed="2999-01-01"),
                dict(GOOD[1], title="")]
        text = draft_to_tsv(LOG, json.dumps({"observations": rows}, ensure_ascii=False))
        self.assertEqual(len(text.splitlines()), 2)
        self.assertEqual(len(text.skipped), 4)
        for shape in ({"observations": [dict(GOOD[0], action="COMPLETE")]}, {"observations": ["x"]},
                      {"observations": [], "extra": 1}):
            with self.subTest(shape=shape), self.assertRaises(ClaudeError):
                draft_to_tsv(LOG, json.dumps(shape))

    def test_pl09_the_next_analysis_still_runs(self):
        response = json.dumps({"observations": [BAD, *GOOD]}, ensure_ascii=False)
        with patch("schedule_helper.historical_log._run_request", return_value=response):
            text = draft_history(LOG)
        self.assertEqual(len(text.skipped), 1)
        self.assertIsNone(claude.session_block_reason())
        with patch("schedule_helper.historical_log._run_request", return_value='{"tasks":[]}'):
            with self.assertRaises(ClaudeError):
                draft_history(LOG)
        self.assertIsNone(claude.session_block_reason())  # a malformed reply fails only its own request


@skipIf(QApplication is None, "PySide6가 필요합니다.")
class LogDialogTests(QtBase):
    def dialog(self, original="자유 형식 본문"):
        from schedule_helper.qt_log_import import HistoricalDraftDialog
        ident = self.planning.start_history_draft(original)
        item = next(d for d in self.planning.history_drafts() if d["id"] == ident)
        dialog = HistoricalDraftDialog(self.planning, item)
        self.addCleanup(dialog.close)
        return ident, dialog

    def stored(self, ident):
        return next(d for d in self.planning.history_drafts() if d["id"] == ident)["draft"]

    def test_pl08_closing_with_unsaved_rows_asks_and_can_save(self):
        ident, dialog = self.dialog()
        dialog.editor.setPlainText("업무명\t관측일\t구분\t기준 학사일정\n교재 신청\t2025-03-04\t학사\t\n")
        seen = []
        self.click_modal("초안으로 저장", seen)
        dialog.show()
        dialog.reject()
        self.assertIn("저장하지 않은 행이 있습니다", seen[2] + seen[0].text())
        self.assertEqual(seen[1][:3], ["초안으로 저장", "저장 안 함", "취소"])
        self.assertFalse(dialog.isVisible())
        self.assertIn("교재 신청", self.stored(ident))

    def test_pl08_discard_and_cancel(self):
        ident, dialog = self.dialog()
        dialog.show()
        dialog.editor.setPlainText("교재 신청\t2025-03-04\t학사\t\n")
        self.click_modal("취소")
        dialog.reject()
        self.assertTrue(dialog.isVisible())
        self.assertIsNone(self.stored(ident))
        self.click_modal("저장 안 함")
        dialog.reject()
        self.assertFalse(dialog.isVisible())
        self.assertIsNone(self.stored(ident))

    def test_pl08_no_question_when_nothing_changed(self):
        ident, dialog = self.dialog()
        dialog.show()
        dialog.reject()
        self.assertFalse(dialog.isVisible())
        ident, dialog = self.dialog()
        dialog.show()
        dialog.editor.setPlainText("교재 신청\t2025-03-04\t학사\t\n")
        dialog.save_draft()
        self.assertFalse(dialog.isVisible())

    def test_pl09_dialog_reports_the_excluded_rows(self):
        ident, dialog = self.dialog(LOG)
        text = draft_to_tsv(LOG, json.dumps({"observations": [BAD, *GOOD]}, ensure_ascii=False))
        dialog.attempt = object.__new__(type("E", (), {"is_set": lambda self: False}))
        dialog.attempt_selection = __import__("schedule_helper.ai_selection", fromlist=["x"]).selection_snapshot(self.store)
        dialog.receive(text, None)
        self.assertIn("1행을 확인할 수 없어 제외했습니다", dialog.notice.text())
        self.assertIn("2행", dialog.notice.text())


class HabitSwitchTests(_Base):
    def complete(self, title, days_ago):
        task = self.store.add_manual(title, None)
        self.store.set_status(task, "끝남")
        when = (NOON - timedelta(days=days_ago)).astimezone(timezone.utc).isoformat(timespec="microseconds")
        self.store._connection.execute("UPDATE tasks SET completed_at=? WHERE id=?", (when, task))

    def test_pl10_default_is_off_and_creates_no_suggestion(self):
        for days in (0, 1, 2):
            self.complete("회의 자료 준비", days)
        self.assertEqual(self.store.get_setting("completion_learning", "0"), "0")
        self.assertEqual(self.planning.refresh_habits(), 0)
        self.assertEqual(self.planning.refresh_today(NOON)[1], 0)
        self.assertEqual(self.planning.list_habits(), [])

    def test_pl10_on_creates_and_off_keeps_existing_suggestions(self):
        for days in (0, 1, 2):
            self.complete("회의 자료 준비", days)
        self.store.set_setting("completion_learning", "1")
        self.assertEqual(self.planning.refresh_habits(), 1)
        self.store.set_setting("completion_learning", "0")
        self.complete("주간 보고", 0), self.complete("주간 보고", 7), self.complete("주간 보고", 14)
        self.assertEqual(self.planning.refresh_habits(), 0)
        self.assertEqual([h["title"] for h in self.planning.list_habits()], ["회의 자료 준비"])
        self.assertEqual(self.planning.list_habits()[0]["state"], "pending")


@skipIf(QApplication is None, "PySide6가 필요합니다.")
class HabitSwitchUiTests(QtBase):
    def test_pl10_settings_switch_is_off_by_default_and_saves(self):
        from PySide6.QtWidgets import QCheckBox
        from schedule_helper.qt_workspace_metadata import WorkspaceMetadataPanel
        panel = WorkspaceMetadataPanel(self.store, lambda: None)
        self.addCleanup(panel.close)
        switch = panel.findChild(QCheckBox, "meta.completionLearning")
        self.assertIsNotNone(switch)
        self.assertFalse(switch.isChecked())
        self.assertIn("준비 알림", switch.text())
        switch.setChecked(True)
        self.assertEqual(self.store.get_setting("completion_learning", "0"), "1")
        switch.setChecked(False)
        self.assertEqual(self.store.get_setting("completion_learning", "0"), "0")

    def test_pl10_manual_recheck_button_explains_when_off(self):
        from schedule_helper.planning_ui import PlanningPanel
        panel = PlanningPanel(self.store, lambda: None)
        self.addCleanup(panel.close)
        panel.findChild(QPushButton, "plan.repeat.refreshHabits").click()
        self.assertIn("설정", panel.feedback.text())


@skipIf(QApplication is None, "PySide6가 필요합니다.")
class KoreanButtonTests(QtBase):
    def test_pl11_standard_buttons_are_korean(self):
        from schedule_helper.desktop import apply_theme
        apply_theme(self.app)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel |
                               QDialogButtonBox.StandardButton.Ok)
        texts = {b.text() for b in box.buttons()}
        self.assertEqual(texts, {"저장", "취소", "확인"})
        message = QMessageBox(QMessageBox.Icon.Question, "t", "x",
                              QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        self.assertEqual({b.text().split("(")[0] for b in message.buttons()}, {"예", "아니요"})

    def test_pl11_fallback_renames_when_no_translation_exists(self):
        from schedule_helper import qt_locale
        for name, english in (("Save", "저장"), ("Cancel", "취소"), ("OK", "확인")):
            self.assertEqual(qt_locale.BUTTONS[name], english)
        filter_ = qt_locale._ButtonNames()
        box = QDialogButtonBox()
        english = QPushButton("&Save"), QPushButton("Cancel"), QPushButton("OK")
        for button, role in zip(english, (QDialogButtonBox.ButtonRole.AcceptRole,) * 3):
            box.addButton(button, role)
        from PySide6.QtCore import QEvent
        filter_.eventFilter(box, QEvent(QEvent.Type.Show))
        self.assertEqual([b.text() for b in english], ["저장", "취소", "확인"])
        custom = QPushButton("공문 정보 확인")
        box.addButton(custom, QDialogButtonBox.ButtonRole.ActionRole)
        filter_.eventFilter(box, QEvent(QEvent.Type.Show))
        self.assertEqual(custom.text(), "공문 정보 확인")

    def test_pl11_repeat_dialog_buttons(self):
        from schedule_helper.qt_recurrence import RepeatRuleDialog
        from schedule_helper.desktop import apply_theme
        apply_theme(self.app)
        dialog = RepeatRuleDialog(None, [])
        self.addCleanup(dialog.close)
        self.assertEqual(sorted(b.text() for b in dialog.findChildren(QPushButton)), ["저장", "취소"])
