"""VW-03/04/05/06/13/14/17: calendar (docs/qa/VIEWS-FIXES.md)."""
from views_support import *  # noqa: F401,F403
from PySide6.QtGui import QColor



class CalendarTests(QtBase):
    def test_vw03_recurrence_is_the_same_in_every_view(self):
        self.plan.add_recurrence("주간 점검", date(2026, 12, 7), 7)
        window = self.workspace()
        window.navigate("달력")

        def chips(day):
            return [(k, t) for k, t, _ in self.cells(window)[day].events]
        december = chips(date(2026, 12, 28))
        self.assertIn(("반복 예정", "주간 점검"), december)
        window.view_month = date(2027, 1, 1)
        window.refresh()
        self.assertEqual(chips(date(2026, 12, 28)), december)
        self.assertIn(("반복 예정", "주간 점검"), chips(date(2027, 1, 4)) if date(2027, 1, 4) in self.cells(window) else december)
        window.calendar_period.setCurrentIndex(1)
        window.week_anchor = date(2027, 1, 1)
        window.refresh()
        self.assertEqual(chips(date(2026, 12, 28)), december)
        self.assertEqual([k for k, _ in chips(date(2027, 1, 1))].count("반복 예정"), 0)

    def test_vw03_entries_span(self):
        self.plan.add_recurrence("주간 점검", date(2026, 12, 7), 7)
        entries = operations.calendar_entries(self.store, self.plan, 2027, self.store.tasks(), date(2026, 12, 7),
                                              span=(date(2026, 12, 28), date(2027, 2, 7)))
        self.assertIn(("반복 예정", "주간 점검", None), entries["2026-12-28"])
        self.assertIn(("반복 예정", "주간 점검", None), entries["2027-02-01"])

    def test_vw04_finished_work_is_marked_finished(self):
        open_id = self.add("진행 업무", "2026-12-09")
        done_id = self.add("끝낸 업무", "2026-12-09")
        self.store.set_status(done_id, "완료")
        window = self.workspace()
        window.navigate("달력")
        cell = self.cells(window)[date(2026, 12, 9)]
        self.assertEqual(cell._kind_text("마감", done_id), "끝남")
        self.assertNotEqual(cell._kind_text("마감", open_id), "끝남")
        self.assertIn("끝남 · 끝낸 업무", cell.accessibleDescription())
        window.day(date(2026, 12, 9))
        texts = {item.data(Qt.UserRole): self.row_text(item) for item in self.rows(window)}
        self.assertIn("끝남", texts[done_id])
        self.assertNotIn("끝남", texts[open_id])

    def test_vw04_default_day_list_hides_past_wording_for_finished_work(self):
        done_id = self.add("끝낸 업무", "2026-12-05")
        self.store.set_status(done_id, "완료")
        self.add("오늘 업무", "2026-12-07")
        window = self.workspace()
        window.navigate("일자별 업무")
        self.assertEqual(window.title.text(), "12/7(월) 업무")
        text = " ".join(self.row_text(i) for i in self.rows(window))
        self.assertNotRegex(text, r"일\s지남")
        self.assertNotIn("끝낸 업무", text)

    def test_vw05_holidays_show_name_and_colour(self):
        self.store.set_setting("workday_override:2026-12-10", "holiday")
        window = self.workspace()
        window.navigate("달력")
        cells = self.cells(window)
        self.assertEqual(cells[date(2026, 12, 25)].holiday, "기독탄신일")
        self.assertIn("기독탄신일", cells[date(2026, 12, 25)].accessibleDescription())
        self.assertIn("기독탄신일", cells[date(2026, 12, 25)].toolTip())
        self.assertEqual(cells[date(2026, 12, 10)].holiday, "휴무일")
        self.assertEqual(cells[date(2026, 12, 11)].holiday, "")
        self.assertEqual(cells[date(2026, 12, 8)].holiday, "")

    def test_vw06_roving_focus_and_edges(self):
        window = self.workspace()
        window.navigate("달력")
        window.activateWindow()
        cells = self.cells(window)
        stops = [c for c in cells.values() if c.focusPolicy() & Qt.FocusPolicy.TabFocus]
        self.assertEqual(len(stops), 1)
        first = cells[date(2026, 11, 30)]
        first.setFocus()
        self.app.processEvents()
        QTest.keyClick(first, Qt.Key.Key_Left)
        self.app.processEvents()
        self.assertEqual(window.view_month, date(2026, 11, 1))
        focused = window.focusWidget()
        self.assertIsInstance(focused, CalendarDay)
        self.assertEqual(focused.day, date(2026, 11, 29))
        stops = [c for c in self.cells(window).values() if c.focusPolicy() & Qt.FocusPolicy.TabFocus]
        self.assertEqual([c.day for c in stops], [date(2026, 11, 29)])
        QTest.keyClick(focused, Qt.Key.Key_PageDown)
        self.app.processEvents()
        self.assertEqual(window.view_month, date(2026, 12, 1))
        QTest.keyClick(window.focusWidget(), Qt.Key.Key_PageUp)
        self.assertEqual(window.view_month, date(2026, 11, 1))
        QTest.keyClick(window.focusWidget(), Qt.Key.Key_Home)
        self.app.processEvents()
        self.assertEqual(window.view_month, date(2026, 12, 1))
        self.assertEqual(window.focusWidget().day, date(2026, 12, 7))
        # Down off the last row continues into the next month.
        last = self.cells(window)[date(2027, 1, 3)]
        last.setFocus()
        QTest.keyClick(last, Qt.Key.Key_Down)
        self.app.processEvents()
        self.assertEqual(window.view_month, date(2027, 1, 1))
        self.assertEqual(window.focusWidget().day, date(2027, 1, 10))

    def test_vw13_recheck_colour_differs_from_imminent(self):
        from schedule_helper.qt_board import _EVENT_STYLES
        fill, ink, prefix = _EVENT_STYLES["재확인"]
        self.assertGreaterEqual(delta_e(fill, display_text.SOON_FILL), 20)
        self.assertGreaterEqual(delta_e(ink, display_text.SOON_INK), 20)
        self.assertTrue(prefix.startswith("◎"), prefix)
        window = self.workspace()
        window.navigate("업무 진행판")
        from schedule_helper import qt_board
        self.assertGreaterEqual(delta_e(qt_board._LANE_COLORS[2], "#B87122"), 20)

    def test_vw14_narrow_cells_keep_the_title(self):
        task = {"7": "마감 초과 · 근무 종료 지남"}
        cell = CalendarDay(date(2026, 12, 4), [("마감", "보고서 제출", 7)], current=False, selected=False, outside=False,
                           overdue={7: "마감 초과"}, today=date(2026, 12, 7))
        del task
        cell.resize(80, 60)
        fill, ink, caption, icon = cell.chip("마감", "보고서 제출", 7, 70)
        self.assertEqual(caption, "보고서 제출")
        self.assertTrue(icon)
        wide = cell.chip("마감", "보고서 제출", 7, 150)
        self.assertTrue(wide[2].startswith("초과 · "))

    def test_vw14_overflow_tooltip_names_hidden_kinds(self):
        events = [("마감", f"업무 {i}", i) for i in range(5)] + [("학사", "종강", None), ("재확인", "회신", 9)]
        cell = CalendarDay(date(2026, 12, 9), events, current=False, selected=False, outside=False,
                           overdue={}, today=date(2026, 12, 7))
        cell.resize(90, 55)
        cell.show()
        self.app.processEvents()
        self.addCleanup(cell.close)
        tooltip = cell.toolTip()
        self.assertIn("숨은 일정", tooltip)
        self.assertRegex(tooltip, r"숨은 일정 \d+건")
        self.assertIn("마감", tooltip.split("숨은 일정")[1])

    def test_vw14_period_fills_the_days_between(self):
        from schedule_helper.task_recommendations import adopt_schedule
        ident = self.add("기간 업무", None)
        with self.store._write() as db:
            adopt_schedule(db, ident, None, {"schedule": {"period_start": "2026-12-29", "period_end": "2027-01-05",
                                                           "period_evidence": "x"}}, None)
        window = self.workspace()
        window.navigate("달력")
        cells = self.cells(window)
        for day in (date(2026, 12, 30), date(2026, 12, 31), date(2027, 1, 1), date(2027, 1, 2)):
            self.assertIn("기간 중", [k for k, _, _ in cells[day].events], day)
        window.day(date(2026, 12, 31))
        self.assertTrue(any("기간 업무" in self.row_text(i) for i in self.rows(window)))


class TodayFrameTests(QtBase):
    """User ask 2026-12-11: today's calendar cell gets a border so it stands out; selection stays visible inside it."""

    def _image(self, cell):
        cell.resize(120, 80)
        return cell.grab().toImage()

    def test_today_cell_has_an_accent_frame(self):
        from schedule_helper.qt_board import _ACCENT, TODAY_BORDER
        today = date(2026, 12, 7)
        current = CalendarDay(today, [], current=True, selected=False, outside=False, overdue={})
        other = CalendarDay(date(2026, 12, 8), [], current=False, selected=False, outside=False, overdue={}, today=today)
        accent = QColor(_ACCENT).rgb()
        image = self._image(current)
        for x, y in ((0, 40), (TODAY_BORDER - 1, 40), (60, 0), (60, 79), (119, 40)):
            self.assertEqual(image.pixel(x, y), accent, (x, y))
        self.assertNotEqual(image.pixel(TODAY_BORDER + 1, 60), accent)
        image = self._image(other)
        for x, y in ((0, 40), (60, 0)):
            self.assertNotEqual(image.pixel(x, y), accent, (x, y))

    def test_selected_today_keeps_the_frame_clear_of_its_text(self):
        from schedule_helper.qt_board import _ACCENT, TODAY_BORDER
        plain = self._image(CalendarDay(date(2026, 12, 7), [], current=True, selected=False, outside=False, overdue={}))
        chosen = self._image(CalendarDay(date(2026, 12, 7), [], current=True, selected=True, outside=False, overdue={}))
        self.assertEqual(plain, chosen)  # no second ring over the date number and the 오늘 label
        self.assertEqual(chosen.pixel(0, 40), QColor(_ACCENT).rgb())

    def test_focused_today_shows_a_dotted_line_on_the_frame(self):
        from schedule_helper.qt_board import TODAY_BORDER
        cell = CalendarDay(date(2026, 12, 7), [], current=True, selected=True, outside=False, overdue={})
        cell.resize(120, 80)
        cell.show()
        cell.setFocus()
        self.app.processEvents()
        if not cell.hasFocus():
            self.skipTest("offscreen platform did not give focus")
        image = cell.grab().toImage()
        self.assertIn(QColor("#FFFFFF").rgb(), {image.pixel(x, 1) for x in range(10, 110)})

    def test_workspace_frames_only_today(self):
        window = self.workspace()
        window.navigate("달력")
        framed = [day for day, cell in self.cells(window).items() if cell.current]
        self.assertEqual(framed, [date(2026, 12, 7)])


class WeekTitleTests(QtBase):
    def test_vw17_week_title_uses_the_shared_day_format(self):
        window = self.workspace()
        window.navigate("달력")
        window.calendar_period.setCurrentIndex(1)
        window.week_anchor = date(2026, 12, 30)
        window.refresh()
        self.assertEqual(window.month_title.text(), "12/28(월) – 2027-01-03(일) · 12월 5주차")

    def test_week_label_rule_is_the_month_of_the_thursday(self):
        from schedule_helper.display_text import week_of_month_label
        for monday, expected in ((date(2026, 12, 14), "12월 3주차"), (date(2026, 12, 7), "12월 2주차"),
                                 (date(2026, 11, 30), "12월 1주차"),   # Mon 11/30 .. Sun 12/6: Thursday is 12/3
                                 (date(2026, 12, 28), "12월 5주차"),   # Thursday is 12/31
                                 (date(2027, 1, 4), "1월 1주차"), (date(2026, 10, 26), "10월 5주차")):
            self.assertEqual(week_of_month_label(monday), expected)

    def test_week_title_appends_the_week_of_month_only_in_weekly_view(self):
        window = self.workspace()
        window.navigate("달력")
        window.calendar_period.setCurrentIndex(1)
        window.week_anchor = date(2026, 12, 16)
        window.refresh()
        self.assertEqual(window.month_title.text(), "12/14(월) – 12/20(일) · 12월 3주차")
        window.calendar_period.setCurrentIndex(0)
        window.refresh()
        self.assertEqual(window.month_title.text(), "2026년 12월")


class PeriodTooltipTests(QtBase):
    def tips(self, window):
        return window.prev.toolTip(), window.nxt.toolTip(), window.current.toolTip()

    def test_month_view_tooltips_name_the_calendar_keys(self):
        window = self.workspace()
        window.navigate("달력")
        self.assertEqual(self.tips(window), ("이전 달 (달력 날짜에서 PageUp)", "다음 달 (달력 날짜에서 PageDown)",
                                             "오늘로 이동 (달력 날짜에서 Home)"))
        self.assertEqual((window.prev.accessibleName(), window.nxt.accessibleName()), ("이전 달", "다음 달"))

    def test_week_view_tooltips_have_no_invented_shortcut(self):
        window = self.workspace()
        window.navigate("달력")
        window.calendar_period.setCurrentIndex(1)
        self.assertEqual(self.tips(window)[:2], ("이전 주", "다음 주"))
        self.assertEqual((window.prev.accessibleName(), window.nxt.accessibleName()), ("이전 주", "다음 주"))

    def test_day_list_tooltips_name_alt_arrows_and_the_shortcut_works(self):
        window = self.workspace()
        window.day(date(2026, 12, 9))
        self.assertEqual(self.tips(window), ("이전 날 (Alt+←)", "다음 날 (Alt+→)", "오늘로 이동"))
        self.assertEqual((window.prev.accessibleName(), window.nxt.accessibleName()), ("이전 날", "다음 날"))
        QTest.keyClick(window.entries, Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(window.selected_day, date(2026, 12, 10))


class FilterMarkTests(QtBase):
    def test_filter_icon_travels_with_the_filters(self):
        window = self.workspace()
        window.navigate("통합 현황")
        mark = window._filter_mark
        self.assertEqual((mark.accessibleName(), mark.toolTip()), ("업무 필터", "업무 필터"))
        self.assertIs(mark.parentWidget(), window._filters)
        self.assertFalse(mark.pixmap().isNull())
        self.assertLess(window._filters.layout().indexOf(mark), window._filters.layout().indexOf(window.category))
        window.navigate("브리핑")  # the filters move into the title row; the mark moves with them
        self.assertIs(mark.parentWidget(), window._filters)
        self.assertTrue(window._filters_in_title)
