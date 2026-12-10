"""P6 of docs/design/ACADEMIC-EVENTS.md: tasks made from events, following a moved event, end-day anchors, 근무일 예외 (AE-90..AE-105).
"""
from academic_support import *  # noqa: F401,F403
from academic_support import Base, event, TODAY, S1, YES, WINTER, MIDTERM, CLOSURE, ENROLL


# ------------------------------------------------------------------------------------------------------------- P6
class PlanTests(Base):
    def test_ae90_default_is_three_calendar_days_before_the_start_with_the_working_day_before(self):
        self.seed(MIDTERM, WINTER)
        service = AcademicEvents(self.store)
        midterm = service.get(self.event_id("중간고사"))  # Mon 2027-04-19
        plan = ae.preparation_plan(self.store, midterm)
        self.assertEqual((plan["plain"], plan["due"], plan["adjusted"], plan["lead"]), (date(2027, 4, 16), date(2027, 4, 16), False, 1))
        winter = service.get(self.event_id("동기방학"))  # Mon 2026-12-21 → Fri 12-18
        plan = ae.preparation_plan(self.store, winter)
        self.assertEqual((plan["plain"], plan["due"]), (date(2026, 12, 18), date(2026, 12, 18)))
        sunday = event(9, "행사", "2027-04-21", None)  # Wed; 3 days before is Sunday -> Friday
        plan = ae.preparation_plan(self.store, sunday)
        self.assertEqual((plan["plain"], plan["due"], plan["adjusted"]), (date(2027, 4, 18), date(2027, 4, 16), True))

    def test_ae91_work_days_the_end_day_basis_and_after(self):
        midterm = event(1, "중간고사", "2027-04-19", "2027-04-23", "성적·시험")
        by_work = ae.preparation_plan(self.store, midterm, days=3, units="workday")
        self.assertEqual((by_work["plain"], by_work["due"]), (None, date(2027, 4, 14)))  # Mon -3 working days = Wed 4/14
        by_end = ae.preparation_plan(self.store, midterm, days=2, edge="end")
        self.assertEqual((by_end["base"], by_end["due"]), (date(2027, 4, 23), date(2027, 4, 21)))
        after = ae.preparation_plan(self.store, midterm, days=2, direction="after", edge="end")
        self.assertEqual((after["due"], after["lead"]), (date(2027, 4, 26), 0))  # Fri + 2 = Sun -> Fri? after moves forward
        one_day = event(2, "개강", "2027-03-02", None)
        self.assertEqual(ae.preparation_plan(self.store, one_day, days=1, edge="end")["base"], date(2027, 3, 2))  # no end: the start
        for bad in (dict(days=-1), dict(days=400), dict(units="week"), dict(edge="middle"), dict(direction="up")):
            with self.assertRaises(ValueError):
                ae.preparation_plan(self.store, midterm, **bad)

    def test_ae92_creating_a_task_ties_it_to_the_event_with_memo_source_category_and_importance(self):
        self.store.save_category("출제")
        self.seed(dict(MIDTERM, source_url="https://example.edu/exam"))
        ident = self.event_id("중간고사")
        task_id = ae.create_preparation_task(self.store, ident, title="중간고사 문제 출제", days=1, units="workday",
                                             category="출제", importance=2, memo="외부 위원", actor="manual")
        task = next(t for t in self.store.tasks() if t["id"] == task_id)
        self.assertEqual((task["title"], task["due"], task["category"]), ("중간고사 문제 출제", "2027-04-16", "출제"))
        self.assertEqual(task["memo"], "학사 일정 중간고사(4/19~4/23) 준비\nhttps://example.edu/exam\n외부 위원")
        anchor = self.store._connection.execute("SELECT event_id FROM task_academic_anchors WHERE task_id=?", (task_id,)).fetchone()
        self.assertEqual(anchor[0], ident)
        self.assertEqual(self.store._connection.execute("SELECT lead_days FROM task_plan WHERE task_id=?", (task_id,)).fetchone()[0], 1)
        with self.assertRaisesRegex(ValueError, "찾을 수 없습니다"):
            ae.create_preparation_task(self.store, 999)

    def test_ae93_every_entry_point_opens_the_dialog_and_makes_the_same_kind_of_task(self):
        self.seed()
        ident = self.event_id("중간고사")
        window = self.workspace()
        # 1: the tab's button
        panel = self.tab(window)
        panel.year.setCurrentIndex(0)
        panel.select_event(ident)
        with self.fill_prep_dialog():
            panel.task_button.click()
        self.assertIn("2027-04-16(금) · 일정 시작일 2027-04-19(월) 기준", self.seen_preview)
        # 2: the day popup's menu (a click on the row, then the menu action)
        window.navigate("달력")
        window.view_month = date(2027, 4, 1)
        window.refresh()
        window.show_day_tasks(date(2027, 4, 21))
        popup = window.day_popup
        row = next(i for i in range(popup.rows.count()) if popup.rows.item(i).text().startswith("중간고사"))
        shown = []
        from schedule_helper import qt_task_menu as menus
        with mock.patch.object(menus, "_run", lambda menu, point: shown.append(menu)):
            popup.rows.setCurrentRow(row)
            index = popup.rows.indexFromItem(popup.rows.item(row))
            controller = popup.findChild(menus.TaskMenuController)
            self.assertTrue(controller._show(index, QPoint(1, 1)))
        menu = shown[0]
        self.assertEqual(menu.objectName(), "academic.menu")
        self.assertEqual([a.objectName() for a in menu.actions() if a.objectName()],
                         ["academic.menu.edit", "academic.menu.task", "academic.menu.delete"])
        with self.fill_prep_dialog(title="중간고사 시험지 인쇄", days=2):
            next(a for a in menu.actions() if a.objectName() == "academic.menu.task").trigger()
        # 3: a calendar band / chip right click
        cells = self.cells(window)
        cell = cells[date(2027, 4, 21)]
        self.assertTrue(cell.bands)
        seen = []
        cell.academic_menu = lambda number, point: seen.append(number)
        from PySide6.QtGui import QContextMenuEvent
        band = cell.bands[0]
        point = cell.band_rect(band.lane).center()
        cell.contextMenuEvent(QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, cell.mapToGlobal(point)))
        self.assertEqual(seen, [ident])
        with mock.patch.object(menus, "_run", lambda menu, point: shown.append(menu)):
            window.show_academic_menu(ident, QPoint(0, 0))
        with self.fill_prep_dialog(title="중간고사 감독 배정", edge="end", days=1):
            next(a for a in shown[-1].actions() if a.objectName() == "academic.menu.task").trigger()
        # an empty part of the cell opens no menu
        seen.clear()
        empty = QPoint(2, cell.height() - 3)
        cell.contextMenuEvent(QContextMenuEvent(QContextMenuEvent.Reason.Mouse, empty, cell.mapToGlobal(empty)))
        self.assertEqual(seen, [])
        tasks = {t["title"]: t for t in self.store.tasks()}
        self.assertEqual({k: v["due"] for k, v in tasks.items()},
                         {"중간고사 준비": "2027-04-16", "중간고사 시험지 인쇄": "2027-04-16", "중간고사 감독 배정": "2027-04-22"})
        self.assertEqual(self.store._connection.execute("SELECT COUNT(*) FROM task_academic_anchors WHERE event_id=?", (ident,)).fetchone()[0], 3)

    def test_ae94_the_dialog_previews_and_validates(self):
        self.seed(MIDTERM, CLOSURE)
        window = self.workspace()
        one = AcademicEvents(self.store).get(self.event_id("개교기념일"))
        dialog = PreparationDialog(window, self.store, one)
        self.assertEqual(dialog.title_edit.text(), "개교기념일 준비")
        self.assertEqual(dialog.edge.count(), 1)  # no end day: only the start
        self.assertEqual((dialog.days.value(), dialog.units.currentData(), dialog.direction.currentData()), (3, "calendar", "before"))
        self.assertIn("2027-05-21(금)", dialog.preview.text())
        dialog.title_edit.setText("  ")
        dialog.accept()
        self.assertEqual(dialog.error.text(), "업무 이름을 입력하세요.")
        self.assertEqual(dialog.result(), 0)
        dialog.deleteLater()
        period = AcademicEvents(self.store).get(self.event_id("중간고사"))
        dialog = PreparationDialog(window, self.store, period)
        self.assertEqual(dialog.edge.count(), 2)
        dialog.days.setValue(1)
        dialog.edge.setCurrentIndex(1)
        self.assertEqual(dialog.options()["edge"], "end")
        self.assertIn("종료일 2027-04-23(금)", dialog.preview.text())
        dialog.units.setCurrentIndex(1)
        dialog.direction.setCurrentIndex(1)
        self.assertIn("2027-04-26(월)", dialog.preview.text())
        dialog.deleteLater()

    def test_ae95_moving_the_event_moves_the_recommended_start_and_proposes_the_deadline(self):
        self.seed(MIDTERM)
        ident = self.event_id("중간고사")
        task_id = ae.create_preparation_task(self.store, ident, days=3, actor="manual")  # due Fri 4/16, lead 1 work day
        window = self.workspace()
        starts = lambda: [d for d, entries in operations.calendar_entries(  # noqa: F405
            self.store, self.plan, 2027, self.store.tasks(), TODAY).items() for kind, _, i in entries if kind == "권장 착수" and i == task_id]
        self.assertEqual(starts(), ["2027-04-16"])
        AcademicEvents(self.store).update(ident, start="2027-04-26", end="2027-04-30", actor="app")
        self.assertEqual(starts(), ["2027-04-23"])  # the start follows by itself
        task = next(t for t in self.store.tasks() if t["id"] == task_id)
        self.assertEqual(task["due"], "2027-04-16")  # the deadline is the user's: not moved
        pending = academic_impact.pending(self.store)
        self.assertEqual([item["task_id"] for item in pending], [task_id])
        review = academic_impact.review(self.store, pending[0]["id"])
        self.assertEqual((review["due"], review["proposed_due"]), ("2027-04-16", "2027-04-23"))
        self.assertIn("권장 착수일은 일정을 따라 옮겨졌고", review["reason"])
        window.refresh()
        self.assertTrue(any(row["kind"] == "academic_impact" and row["task_id"] == task_id for row in window.review_items))
        self.assertEqual(academic_impact.apply_proposal(self.store, pending[0]["id"]), "2027-04-23")
        self.assertEqual(next(t for t in self.store.tasks() if t["id"] == task_id)["due"], "2027-04-23")
        self.assertEqual(academic_impact.pending(self.store), [])
        history = [row[0] for row in self.store._connection.execute("SELECT event FROM task_history WHERE task_id=?", (task_id,))]
        self.assertTrue(any("학사 일정 변경에 맞춰 마감 이동 · 2027-04-16 → 2027-04-23" in line for line in history))

    def test_ae96_the_review_row_opens_with_the_move_button_and_acknowledge_keeps_the_deadline(self):
        self.seed(MIDTERM)
        ident = self.event_id("중간고사")
        task_id = ae.create_preparation_task(self.store, ident, actor="manual")
        AcademicEvents(self.store).update(ident, start="2027-04-26", end="2027-04-30", actor="app")
        window = self.workspace()
        pending = academic_impact.pending(self.store)
        buttons = []

        def run(box):
            buttons.append([b.text() for b in box.buttons()])
            return 0
        with mock.patch.object(QMessageBox, "exec", run):
            window.open_academic_impact(pending[0]["id"])
        self.assertTrue(any(text.startswith("마감을 ") and "4/23" in text and text.endswith("옮기기") for text in buttons[0]), buttons[0])
        self.assertTrue(academic_impact.acknowledge(self.store, pending[0]["id"]))
        self.assertEqual(next(t for t in self.store.tasks() if t["id"] == task_id)["due"], "2027-04-16")

    def test_ae97_an_end_day_task_follows_the_end_and_ignores_a_start_only_move(self):
        self.seed(MIDTERM)
        ident = self.event_id("중간고사")
        task_id = ae.create_preparation_task(self.store, ident, days=1, edge="end", actor="manual")  # due Thu 4/22
        self.assertEqual(self.store.get_setting(f"academic_edge:{task_id}"), "end")
        start = lambda: [d for d, entries in operations.calendar_entries(  # noqa: F405
            self.store, self.plan, 2027, self.store.tasks(), TODAY).items() for kind, _, i in entries if kind == "권장 착수" and i == task_id]
        self.assertEqual(start(), ["2027-04-22"])
        AcademicEvents(self.store).update(ident, start="2027-04-20", actor="app")  # the start moves, the end stays
        self.assertEqual(academic_impact.pending(self.store), [])
        self.assertEqual(start(), ["2027-04-22"])
        AcademicEvents(self.store).update(ident, end="2027-04-30", actor="app")  # the end moves a week
        self.assertEqual(start(), ["2027-04-29"])
        pending = academic_impact.pending(self.store)
        self.assertEqual([i["task_id"] for i in pending], [task_id])
        self.assertEqual(academic_impact.review(self.store, pending[0]["id"])["proposed_due"], "2027-04-29")

    def test_ae98_undoing_the_registration_forgets_the_end_day_choice(self):
        from schedule_helper.command_store import CommandService

        self.seed(MIDTERM)
        task_id = ae.create_preparation_task(self.store, self.event_id("중간고사"), edge="end", actor="manual")
        change = CommandService(self.store).recent_task_change(task_id)
        CommandService(self.store).restore_transaction(change["transaction"])
        self.assertEqual([t["id"] for t in self.store.tasks()], [])
        self.assertIsNone(self.store.get_setting(f"academic_edge:{task_id}"))

    def test_ae99_a_repeat_rule_can_anchor_to_the_end_and_old_rules_still_read(self):
        from schedule_helper.recurrence_schedule import RecurrenceRule, project

        self.seed(MIDTERM)
        ident = self.event_id("중간고사")
        old = RecurrenceRule(date(2027, 1, 1), "academic", academic_event=ident, academic_offset=-1)
        self.assertNotIn("academic_anchor", old.encode())  # the stored form of a rule without the choice is unchanged
        self.assertEqual(RecurrenceRule.decode(old.encode()).academic_anchor, "start")
        legacy = '{"academic_event":%d,"academic_offset":-1,"end":null,"first":"2027-01-01","frequency":"academic","holiday":"keep",' \
                 '"lead_days":0,"ordinal":1,"reminder_clock":null,"selector":"date","units":"calendar","weekday":0}' % ident
        self.assertEqual(RecurrenceRule.decode(legacy), old)
        rule = RecurrenceRule(date(2027, 1, 1), "academic", academic_event=ident, academic_offset=-1, academic_anchor="end")
        self.assertIn('"academic_anchor":"end"', rule.encode())
        self.assertEqual(RecurrenceRule.decode(rule.encode()), rule)
        from schedule_helper import recurrence_schedule as repeats
        calendar = read_workday_calendar(self.store)  # noqa: F405
        for chosen, due in ((old, date(2027, 4, 18)), (rule, date(2027, 4, 22))):
            base = repeats._academic_day(self.store._connection, chosen)
            found = next(iter(project(1, "x", chosen, calendar, date(2027, 1, 1), date(2027, 12, 31), base)))
            self.assertEqual(found.nominal, due)
        with self.assertRaises(ValueError):
            RecurrenceRule(date(2027, 1, 1), "monthly", academic_anchor="end")
        with self.assertRaises(ValueError):
            RecurrenceRule(date(2027, 1, 1), "academic", academic_anchor="middle")

    def test_ae100_the_repeat_dialog_lists_events_with_period_and_kind_and_saves_the_anchor(self):
        from schedule_helper.qt_recurrence import RepeatRuleDialog

        self.seed(MIDTERM)
        window = self.workspace()
        events = self.plan.repeat_academic_events()
        dialog = RepeatRuleDialog(window, events)
        labels = [box.itemText(i) for box in dialog.findChildren(type(dialog.findChildren(__import__("PySide6.QtWidgets", fromlist=["QComboBox"]).QComboBox)[0]))
                  for i in range(box.count()) if "중간고사" in box.itemText(i)]
        self.assertEqual(labels, ["2027-04-19~2027-04-23 · 중간고사 · 성적·시험"])
        anchor = dialog.findChild(type(dialog.findChildren(__import__("PySide6.QtWidgets", fromlist=["QComboBox"]).QComboBox)[0]), "repeat.academicAnchor")
        self.assertFalse(anchor.isEnabled())  # only for a 학사 일정 기준 rule
        dialog.deleteLater()

    def test_ae101_end_anchored_repeat_occurrence_gets_a_review_when_the_end_moves(self):
        from schedule_helper.recurrence_schedule import RecurrenceRule

        self.seed({"title": "기말고사", "start": "2026-12-14", "end": "2026-12-18", "kind": "성적·시험"})
        ident = self.event_id("기말고사")
        rule = RecurrenceRule(date(2026, 12, 1), "academic", academic_event=ident, academic_offset=-1, academic_anchor="end",
                              lead_days=10)
        with mock.patch("schedule_helper.planning.today", lambda: TODAY):
            self.plan.add_repeat("성적 입력 안내", rule)
        occurrence = self.store._connection.execute("SELECT task_id FROM recurrence_occurrences").fetchone()
        task = next(t for t in self.store.tasks() if t["id"] == occurrence[0])
        self.assertEqual(task["due"], "2026-12-17")  # the day before the LAST day
        AcademicEvents(self.store).update(ident, start="2026-12-15", actor="app")
        self.assertEqual(academic_impact.pending(self.store), [])  # the end did not move: nothing to review
        AcademicEvents(self.store).update(ident, end="2026-12-23", actor="app")
        pending = academic_impact.pending(self.store)
        self.assertEqual([i["task_id"] for i in pending], [occurrence[0]])
        self.assertEqual(academic_impact.review(self.store, pending[0]["id"])["proposed_due"], "2026-12-22")

    def test_ae102_workday_exception_applies_only_to_closures_clears_exactly_what_it_set_and_never_touches_breaks(self):
        self.seed(WINTER, {"title": "임시 휴업", "start": "2027-06-02", "end": "2027-06-04", "kind": "공휴일·휴업"})
        winter, closure = self.event_id("동기방학"), self.event_id("임시 휴업")
        with self.assertRaisesRegex(ValueError, "방학과 학기는 근무일 계산에 영향을 주지 않습니다"):
            ae.apply_workday_exception(self.store, winter)
        self.store.set_setting("workday_override:2027-06-03", "workday")  # the user's own choice for one day
        result = ae.apply_workday_exception(self.store, closure)
        self.assertEqual((result["days"], result["skipped"]), (["2027-06-02", "2027-06-04"], 1))
        calendar = read_workday_calendar(self.store)  # noqa: F405
        self.assertEqual([calendar.working(date(2027, 6, d)) for d in (2, 3, 4)], [False, True, False])
        self.assertEqual(ae.workday_exception(self.store, closure), ["2027-06-02", "2027-06-04"])
        window = self.workspace()
        panel = self.tab(window)
        panel.year.setCurrentIndex(0)
        panel.select_event(closure)
        self.assertEqual(panel.exception_button.text(), "근무일 예외 해제")
        with self.yes():
            panel.exception_button.click()
        self.assertEqual(ae.workday_exception(self.store, closure), [])
        self.assertEqual(self.store.get_setting("workday_override:2027-06-03"), "workday")  # not ours: kept
        self.assertIsNone(self.store.get_setting("workday_override:2027-06-02"))
        self.assertIn("해제했습니다", panel.feedback.text())
        panel.select_event(winter)
        self.assertFalse(panel.exception_button.isEnabled())
        panel.select_event(closure)
        with self.yes():
            panel.exception_button.click()
        self.assertIn("근무일 예외 2일을 적용했습니다", panel.feedback.text())

    def test_ae103_a_long_closure_is_refused_and_a_weekend_only_closure_changes_nothing(self):
        self.seed({"title": "긴 휴업", "start": "2027-07-01", "end": "2027-08-15", "kind": "공휴일·휴업"},
                  {"title": "주말 행사 휴업", "start": "2027-06-05", "end": "2027-06-06", "kind": "공휴일·휴업"})
        with self.assertRaisesRegex(ValueError, "최대 31일"):
            ae.apply_workday_exception(self.store, self.event_id("긴 휴업"))
        result = ae.apply_workday_exception(self.store, self.event_id("주말 행사 휴업"))
        self.assertEqual(result, {"days": [], "skipped": 0})
        self.assertEqual(ae.workday_exception(self.store, self.event_id("주말 행사 휴업")), [])

    def test_ae104_context_menu_offers_the_exception_only_for_closures(self):
        self.seed()
        window = self.workspace()
        menu = qt_academic.event_menu(window, self.event_id("개교기념일"))
        self.assertIn("academic.menu.exception", [a.objectName() for a in menu.actions()])
        menu.deleteLater()
        menu = qt_academic.event_menu(window, self.event_id("동기방학"))
        self.assertNotIn("academic.menu.exception", [a.objectName() for a in menu.actions()])
        menu.deleteLater()

    def test_ae105_reset_clears_the_new_settings_keys(self):
        from schedule_helper import workspace_reset

        patterns = workspace_reset._KEY_PATTERNS
        for key in ("academic_edge:*", "academic_workday:*"):
            self.assertIn(key, patterns)
