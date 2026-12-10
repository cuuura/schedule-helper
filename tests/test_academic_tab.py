"""P5 of docs/design/ACADEMIC-EVENTS.md: the 학사 일정 tab (Ctrl+8), its dialogs, filters, import/export and undo (AE-70..AE-89).
"""
from academic_support import *  # noqa: F401,F403
from academic_support import Base, event, TODAY, S1, YES, WINTER, MIDTERM, CLOSURE, ENROLL
from ui_ids import nav_action


# ------------------------------------------------------------------------------------------------------------- P5
class TabTests(Base):
    def test_ae70_the_tab_is_the_third_plan_page_with_ctrl_8_and_a_compact_menu_entry(self):
        from schedule_helper.qt_navigation import PLAN_SECTIONS

        window = self.workspace()
        self.assertEqual(PLAN_SECTIONS, ("연간 업무", "업무 기록", "학사 일정"))
        action = nav_action(window, "academic")
        self.assertEqual(action.objectName(), "nav.academic")
        self.assertEqual(window.navbar.buttons["학사 일정"].toolTip(), "학사 일정 (Ctrl+8)")
        self.assertEqual([window.navbar.buttons[name].toolTip().split("Ctrl+")[1][0] for name in
                          ("연간 업무", "업무 기록", "학사 일정")], ["6", "7", "8"])
        shortcut = next(item for item in window.navbar._shortcuts if item.key().toString() == "Ctrl+8")
        shortcut.activated.emit()
        self.assertEqual(window.section, "학사 일정")
        self.assertTrue(window.academic_panel.isVisible())
        self.assertFalse(window.plan_panel.isVisible())
        self.assertEqual(window.title.text(), "학사 일정")
        self.assertIn("학사 일정", [item.text() for item in window.navbar.plan_menu.menu().actions()])
        window.navigate("업무 기록")
        self.assertFalse(window.academic_panel.isVisible())
        self.assertEqual([n for n in "12345678" if f"Ctrl+{n}" in {s.key().toString() for s in window.navbar._shortcuts}],
                         list("12345678"))

    def test_ae71_filters_by_year_kind_and_search_and_the_day_focus(self):
        self.seed(WINTER, MIDTERM, CLOSURE, ENROLL, {"title": "겨울 특강", "start": "2025-12-01", "end": "2025-12-05", "kind": "행사", "memo": "외부 강사"})
        panel = self.tab(self.workspace())
        self.assertEqual(panel.year.currentData(), 2026)  # this year first
        self.assertEqual(self.titles(panel), ["수강신청", "동기방학"])  # by start day; 동기방학 runs 2026-12-21 → 2027-02-28
        self.assertEqual([panel.year.itemText(i) for i in range(panel.year.count())], ["모든 연도", "2027년", "2026년", "2025년"])
        panel.year.setCurrentIndex(panel.year.findData(2027))
        self.assertEqual(self.titles(panel), ["동기방학", "중간고사", "개교기념일"])
        panel.year.setCurrentIndex(0)
        self.assertEqual(len(self.titles(panel)), 5)
        panel.kind.setCurrentIndex(panel.kind.findData("행사"))
        self.assertEqual(self.titles(panel), ["겨울 특강"])
        panel.kind.setCurrentIndex(0)
        panel.search.setText("외부강사")  # memo text, spacing ignored
        self.assertEqual(self.titles(panel), ["겨울 특강"])
        panel.search.setText("")
        self.assertEqual(panel.count.text(), "5건")
        panel.focus_day(date(2026, 12, 8))
        self.assertEqual(self.titles(panel), ["수강신청"])
        self.assertEqual(panel.count.text(), "1건 / 전체 5건")
        self.assertEqual(panel.day_chip.text(), "12/8(화) 일정만 보는 중 · 모두 보기")

    def test_ae72_rows_show_period_kind_source_reminder_and_linked_tasks(self):
        service = self.seed(dict(WINTER, source_url="https://example.edu/cal"), CLOSURE)
        winter = self.event_id("동기방학")
        ae.create_preparation_task(self.store, winter, actor="manual")
        from schedule_helper.reference_notices import set_notice

        set_notice(self.store, "학사", "개교기념일", "2027-05-25", "09:00")
        panel = self.tab(self.workspace())
        panel.year.setCurrentIndex(0)
        table = panel.table
        row = [table.item(0, c).text() for c in range(6)]
        self.assertEqual(row, ["2026-12-21 ~ 2027-02-28 (70일)", "동기방학", "학기·방학", "링크", "", "1건"])
        self.assertEqual(table.item(0, 3).toolTip(), "https://example.edu/cal")
        self.assertEqual([table.item(1, c).text() for c in range(6)],
                         ["2027-05-25(화)", "개교기념일", "공휴일·휴업", "", "알림", ""])
        self.assertEqual(service.count(), 2)

    def test_ae73_add_validates_and_one_undo_removes_it(self):
        window = self.workspace()
        panel = self.tab(window)
        dialog = EventDialog(window, day=TODAY)
        dialog.title_edit.setText("")
        self.assertEqual(dialog.problem(), "일정 이름을 입력하세요.")
        dialog.title_edit.setText("졸업식")
        dialog.period.setChecked(True)
        dialog.start.setDate(QDate(2027, 2, 20))
        dialog.end.setDate(QDate(2027, 2, 10))
        self.assertIn("종료일이 시작일보다 빠릅니다", dialog.problem())
        dialog.end.setDate(QDate(2028, 6, 1))
        self.assertIn("기간은 최대 366일", dialog.problem())
        dialog.end.setDate(QDate(2027, 2, 20))
        self.assertEqual(dialog.problem(), "")
        dialog.title_edit.setText("")
        dialog.accept()  # the Save button with a bad value keeps the dialog open and says why
        self.assertEqual(dialog.error.text(), "일정 이름을 입력하세요.")
        self.assertEqual(dialog.result(), 0)
        dialog.deleteLater()
        with self.fill_event_dialog(title="2026학년도 학위수여식", start="2027-02-25", memo="강당"):
            panel.add_button.click()
        added = AcademicEvents(self.store).events()
        self.assertEqual([(e["title"], e["start"], e["end"], e["kind"], e["memo"], e["origin"]) for e in added],
                         [("2026학년도 학위수여식", "2027-02-25", None, "기타", "강당", "manual")])  # no keyword in the title: 기타
        self.assertIn("추가했습니다", panel.feedback.text())
        self.assertTrue(panel.undo_button.isEnabled())
        self.assertEqual(window.statusBar().currentMessage(), panel.feedback.text())
        panel.undo_button.click()
        self.assertEqual(AcademicEvents(self.store).events(), [])
        self.assertFalse(panel.undo_button.isEnabled())
        self.assertIn("되돌렸습니다", panel.feedback.text())

    def test_ae74_auto_kind_uses_the_dictionary_and_a_duplicate_is_not_added_twice(self):
        window = self.workspace()
        panel = self.tab(window)
        with self.fill_event_dialog(title="성적 입력 마감", start="2027-06-21", end="2027-06-25"):
            panel.add_button.click()
        self.assertEqual(AcademicEvents(self.store).events()[0]["kind"], "성적·시험")
        with self.fill_event_dialog(title="성적 입력 마감", start="2027-06-21"):
            panel.add_button.click()
        self.assertEqual(len(AcademicEvents(self.store).events()), 1)
        self.assertIn("이미 있어 추가하지 않았습니다", panel.feedback.text())
        self.assertFalse(panel.undo_button.isEnabled())

    def test_ae75_edit_moves_the_start_reports_reviews_and_undo_restores_the_event(self):
        self.seed(MIDTERM)
        ident = self.event_id("중간고사")
        task = self.store.add_manual("중간고사 문제 출제", "2027-04-10")
        window = self.workspace()
        panel = self.tab(window)
        panel.year.setCurrentIndex(0)
        panel.table.selectRow(0)
        with self.fill_event_dialog(start="2027-04-26", end="2027-04-30", memo="일정 변경"):
            panel.edit_button.click()
        moved = AcademicEvents(self.store).get(ident)
        self.assertEqual((moved["start"], moved["end"], moved["memo"], moved["edited"]), ("2027-04-26", "2027-04-30", "일정 변경", True))
        self.assertIn("확인함에서 마감을 옮길지", panel.feedback.text())
        self.assertEqual([item["task_id"] for item in academic_impact.pending(self.store)], [task])
        panel.undo_button.click()
        back = AcademicEvents(self.store).get(ident)
        self.assertEqual((back["start"], back["end"], back["memo"]), ("2027-04-19", "2027-04-23", ""))

    def test_ae76_edit_can_remove_the_period_and_rename_but_not_onto_an_existing_event(self):
        self.seed(WINTER, ENROLL)
        window = self.workspace()
        panel = self.tab(window)
        panel.year.setCurrentIndex(0)
        ident = self.event_id("수강신청")
        self.assertTrue(panel.select_event(ident))
        with self.fill_event_dialog(end="", title="수강신청(1일)"):
            panel.edit_button.click()
        edited = AcademicEvents(self.store).get(ident)
        self.assertEqual((edited["title"], edited["end"], edited["days"]), ("수강신청(1일)", None, 1))
        shown = []
        with mock.patch.object(QMessageBox, "warning", lambda *a: shown.append(a[2])), self.fill_event_dialog(title="동기방학", start="2026-12-21"):
            panel.select_event(ident)
            panel.edit_button.click()
        self.assertEqual(len(shown), 1)
        self.assertIn("이미 있습니다", shown[0])

    def test_ae77_multi_delete_keeps_events_with_linked_tasks_and_undo_brings_back_the_rest(self):
        self.seed()
        ae.create_preparation_task(self.store, self.event_id("중간고사"), actor="manual")
        window = self.workspace()
        panel = self.tab(window)
        panel.year.setCurrentIndex(0)
        self.assertEqual(len(panel.visible_events()), 4)
        panel.table.selectAll()
        self.assertEqual(len(panel.selected_ids()), 4)
        with self.yes():
            panel.delete_button.click()
        left = [e["title"] for e in AcademicEvents(self.store).events()]
        self.assertEqual(left, ["중간고사"])
        self.assertIn("3건을 삭제했습니다", panel.feedback.text())
        self.assertIn("중간고사", panel.feedback.text())
        self.assertIn("묶여 있어", panel.feedback.text())
        panel.undo_button.click()
        self.assertEqual(sorted(e["title"] for e in AcademicEvents(self.store).events()), sorted(["동기방학", "중간고사", "개교기념일", "수강신청"]))
        ids = {e["title"]: e["id"] for e in AcademicEvents(self.store).events()}
        self.assertEqual(ids["동기방학"], self.event_id("동기방학"))

    def test_ae78_delete_asks_first_and_no_changes_nothing(self):
        self.seed(CLOSURE)
        window = self.workspace()
        panel = self.tab(window)
        panel.year.setCurrentIndex(0)
        panel.table.selectRow(0)
        with mock.patch.object(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No):
            panel.delete_button.click()
        self.assertEqual(len(AcademicEvents(self.store).events()), 1)

    def test_ae85_recent_changes_dialog_lists_and_undoes_one_change(self):
        service = self.seed(MIDTERM)
        window = self.workspace()
        panel = self.tab(window)
        panel.year.setCurrentIndex(0)
        panel.select_event(self.event_id("중간고사"))
        with self.fill_event_dialog(kind="행사"):
            panel.edit_button.click()
        dialog = qt_academic.RecentChangesDialog(window, service)
        self.assertEqual(dialog.table.item(0, 2).text(), "중간고사")
        self.assertIn("종류 성적·시험 → 행사", dialog.table.item(0, 3).text())
        self.assertEqual(dialog.table.item(0, 1).text(), "이 앱")
        dialog.table.selectRow(0)
        dialog.undo.click()
        self.assertEqual(AcademicEvents(self.store).events()[0]["kind"], "성적·시험")
        self.assertEqual(dialog.table.item(0, 4).text(), "되돌림")
        dialog.undo.click()
        self.assertEqual(dialog.message.text(), "이미 되돌린 변경입니다.")
        dialog.deleteLater()

    def test_ae86_a_later_change_blocks_an_old_undo_and_says_so(self):
        self.seed(MIDTERM)
        window = self.workspace()
        panel = self.tab(window)
        panel.year.setCurrentIndex(0)
        panel.select_event(self.event_id("중간고사"))
        with self.fill_event_dialog(memo="첫 변경"):
            panel.edit_button.click()
        mark = panel._undo_mark
        AcademicEvents(self.store).update(self.event_id("중간고사"), memo="다른 곳의 변경", actor="agent")
        panel.undo_button.click()
        self.assertIn("되돌리지 못했습니다", panel.feedback.text())
        self.assertEqual(AcademicEvents(self.store).events()[0]["memo"], "다른 곳의 변경")
        self.assertIsNotNone(mark)

    def test_ae87_opening_an_event_from_the_popup_or_a_line_leads_to_the_editor_and_the_tab(self):
        self.seed()
        window = self.workspace()
        window.show_day_tasks(date(2026, 12, 8))
        popup = window.day_popup
        item = popup.rows.item(1)
        self.assertEqual(item.text().splitlines()[0], "수강신청")
        with self.fill_event_dialog(memo="from popup"):
            popup._open(item)
        self.assertEqual(AcademicEvents(self.store).get(self.event_id("수강신청"))["memo"], "from popup")
        window.open_academic_screen(date(2026, 12, 8))
        self.assertEqual((window.section, self.titles(window.academic_panel)), ("학사 일정", ["수강신청"]))
        window.navigate("통합 현황")
        self.assertIn("학사 일정에서 보기", window.academic_line.accessibleDescription())

    def test_ae88_the_old_annual_import_still_works_and_links_to_the_new_tab(self):
        window = self.workspace()
        window.navigate("연간 업무")
        link = window.plan_panel.findChild(type(window.academic_line), "plan.annual.academicLink")
        self.assertIsNotNone(link)
        link.click()
        self.assertEqual(window.section, "학사 일정")
        self.assertIsNotNone(window.plan_panel.findChild(type(window.academic_line), "plan.annual.academicLink"))
        self.plan.import_annual("학기 시작\t2027-03-02", academic=True)
        self.assertEqual([e["title"] for e in AcademicEvents(self.store).events()], ["학기 시작"])
