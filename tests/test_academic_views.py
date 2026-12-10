"""P3 of docs/design/ACADEMIC-EVENTS.md: how academic events (학사 일정) are shown.

Calendar period bands (lane rules, cell heights, overflow into +N), the one-day chips, the 통합 현황 line, the day popup
section, the 일자별 업무 list, the briefing, and that the 검색·구분 filter never hides an event.
"""
from datetime import date
from unittest import TestCase, mock

from views_support import *  # noqa: F401,F403

from schedule_helper import academic_calendar as cal
from schedule_helper.academic_events import AcademicEvents, KIND_COLORS
from schedule_helper.briefing import briefing_groups

TODAY = date(2026, 12, 7)  # the views harness clock (a Monday)


def event(ident, title, start, end=None, kind="학기·방학"):
    days = 1 if not end else (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    return {"id": ident, "title": title, "start": start, "end": end, "kind": kind, "days": days, "source_url": "", "memo": "",
            "origin": "agent", "edited": False}


WEEK = [date(2026, 12, 21 + i) for i in range(7)]
WINTER = event(1, "동기방학", "2026-12-21", "2027-02-28")
SEASON = event(2, "동계 계절학기", "2026-12-22", "2027-01-14")
FAIR = event(3, "취업 박람회", "2026-12-23", "2026-12-24", "행사")
EXAM = event(4, "특별 시험", "2026-12-24", "2026-12-26", "성적·시험")


class BandRuleTests(TestCase):
    def test_ac100_lanes_fill_from_the_top_and_keep_their_lane_all_week(self):
        bands, lanes = cal.week_bands([WINTER, SEASON], WEEK)
        self.assertEqual(lanes, 2)
        self.assertEqual([(b.title, b.lane) for b in bands["2026-12-23"]], [("동기방학", 0), ("동계 계절학기", 1)])
        self.assertEqual([b.lane for d in WEEK for b in bands[d.isoformat()] if b.title == "동계 계절학기"], [1] * 6)
        self.assertEqual(bands["2026-12-21"][0].title, "동기방학")
        self.assertEqual(len(bands["2026-12-21"]), 1)  # the season starts a day later

    def test_ac101_ends_labels_and_the_marks_for_a_period_that_goes_on(self):
        bands, _ = cal.week_bands([WINTER, SEASON], WEEK)
        monday, tuesday, sunday = bands["2026-12-21"][0], bands["2026-12-22"][1], bands["2026-12-27"][0]
        self.assertEqual((monday.first, monday.label, monday.left_open), (True, True, False))
        self.assertEqual((tuesday.first, tuesday.label), (True, True))
        self.assertEqual((sunday.first, sunday.last, sunday.right_open, sunday.label), (False, False, True, False))
        next_week = [date(2026, 12, 28 + i) if i < 4 else date(2027, 1, i - 3) for i in range(7)]
        later, _ = cal.week_bands([WINTER, SEASON], next_week)
        again = later["2026-12-28"][0]
        self.assertEqual((again.left_open, again.label, again.first), (True, True, False))  # the name returns on Monday
        end_week = [date(2027, 1, 11 + i) for i in range(7)]
        final, _ = cal.week_bands([SEASON], end_week)
        self.assertEqual([(d, b[0].last) for d, b in final.items() if b], [("2027-01-11", False), ("2027-01-12", False),
                                                                          ("2027-01-13", False), ("2027-01-14", True)])

    def test_ac102_specific_periods_sit_above_the_background_semester_and_extra_rows_are_hidden(self):
        bands, lanes = cal.week_bands([WINTER, SEASON, FAIR, EXAM], WEEK)
        self.assertEqual(lanes, 2)  # never more than two rows are drawn
        wednesday = {b.title: (b.lane, b.visible) for b in bands["2026-12-23"]}
        self.assertEqual(wednesday["취업 박람회"], (0, True))
        self.assertEqual(wednesday["동기방학"][1], False)
        self.assertEqual(wednesday["동계 계절학기"][1], False)
        thursday = {b.title: b.lane for b in bands["2026-12-24"]}
        self.assertLess(thursday["취업 박람회"], thursday["특별 시험"])  # overlapping periods never share a lane
        self.assertEqual(thursday["특별 시험"], 1)

    def test_ac103_one_day_events_and_other_weeks_make_no_bands(self):
        bands, lanes = cal.week_bands([event(9, "개강", "2027-03-02"), WINTER], [date(2027, 3, 1 + i) for i in range(7)])
        self.assertEqual((lanes, [b for day in bands.values() for b in day]), (0, []))

    def test_ac104_status_line_text(self):
        events = [event(1, "겨울 특강", "2026-12-01", "2026-12-31", "행사"), event(2, "기말고사", "2026-12-14", "2026-12-18", "성적·시험"),
                  WINTER, event(5, "공휴일 대체", "2026-12-07", None, "공휴일·휴업")]
        text, lines = cal.status_line(events, TODAY)
        self.assertEqual(text, "학사 일정 · 오늘 겨울 특강(12/1~12/31, 24일 남음), 공휴일 대체(오늘) · 이번 주 시작 1건")
        self.assertEqual(len(lines), 3)
        self.assertEqual(cal.status_line([WINTER], TODAY), ("", []))  # starts in two weeks: nothing today, nothing this week
        many = [event(i, f"일정{i}", "2026-12-01", "2026-12-31") for i in range(10, 14)]
        self.assertIn("일정10(12/1~12/31, 24일 남음), 일정11(12/1~12/31, 24일 남음) 외 2건", cal.status_line(many, TODAY)[0])

    def test_ac105_briefing_rows_in_order_and_capped(self):
        events = [event(1, "시작일", "2026-12-07", "2026-12-20"), event(2, "끝나는 날", "2026-12-01", "2026-12-07"),
                  event(3, "진행", "2026-11-01", "2027-01-31"), event(4, "다음 주", "2026-12-10", "2026-12-12"),
                  event(5, "하루", "2026-12-07")]
        rows = cal.briefing_rows(events, TODAY, "academic/")
        self.assertEqual([r[1] for r in rows], ["시작일", "하루", "진행", "끝나는 날", "다음 주"])
        self.assertEqual(rows[0][0], "academic/2026-12-07")
        self.assertTrue(rows[3][2].endswith("오늘 종료"))
        many = [event(i, f"행사{i}", "2026-12-08", "2026-12-09", "행사") for i in range(10, 20)]
        capped = cal.briefing_rows(many, TODAY, "academic/")
        self.assertEqual((len(capped), capped[-1][1]), (7, "외 4건"))

    def test_ac106_display_settings_have_defaults_and_ignore_damaged_values(self):
        class Store:
            def __init__(self, value):
                self.value = value

            def get_setting(self, _key, default=None):
                return self.value

        base = cal.display_settings(Store(None))
        self.assertEqual(base["surfaces"]["panel"], ["학기·방학", "수강·등록", "성적·시험", "행사"])
        self.assertEqual(base["surfaces"]["calendar"], list(KIND_COLORS))
        self.assertEqual(cal.display_settings(Store("not json")), base)
        saved = cal.display_settings(Store('{"colors":{"행사":"#112233","없음":"#000000"},"surfaces":{"briefing":["행사","없는 종류"]}}'))
        self.assertEqual((saved["colors"]["행사"], saved["surfaces"]["briefing"]), ("#112233", ["행사"]))

    def test_ac107_old_briefing_callers_that_pass_names_still_work(self):
        groups = briefing_groups([], {}, TODAY, ["신정"])
        self.assertEqual(groups, [("학사 일정", [("academic/2026-12-07", "신정", "학사 일정 · 오늘")])])
        self.assertEqual(briefing_groups([], {}, TODAY, []), [])


class AcademicViewBase(QtBase):  # noqa: F405
    def seed(self, *items):
        service = AcademicEvents(self.store)
        service.add_many(list(items) or [
            {"title": "동기방학", "start": "2026-12-21", "end": "2027-02-28", "kind": "학기·방학"},
            {"title": "동계 계절학기", "start": "2026-12-22", "end": "2027-01-14", "kind": "학기·방학"},
            {"title": "기말고사", "start": "2026-12-14", "end": "2026-12-18", "kind": "성적·시험"},
            {"title": "겨울 특강", "start": "2026-12-01", "end": "2026-12-31", "kind": "행사"},
            {"title": "수강신청 안내", "start": "2026-12-09", "kind": "수강·등록"},
        ], skip_holidays=False)
        return service

    def calendar(self, width=1280, height=860):
        window = self.workspace(width, height)
        window.navigate("달력")
        return window, self.cells(window)


class CalendarTests(AcademicViewBase):  # noqa: F405
    def test_ac110_entries_carry_one_day_events_as_chips_and_leave_periods_to_the_bands(self):
        service = self.seed()
        entries = operations.calendar_entries(self.store, self.plan, 2026, [], TODAY, span=(date(2026, 11, 29), date(2027, 1, 2)))
        single = service.events(query="수강신청 안내")[0]
        self.assertEqual(entries["2026-12-09"], [("학사", "수강신청 안내", f"academic:{single['id']}")])
        self.assertFalse(any(entry[1] == "동기방학" for items in entries.values() for entry in items))

    def test_ac111_a_month_shows_period_bands_over_the_week_and_pushes_the_chips_down(self):
        self.seed()
        self.add("보고서 제출", "2026-12-23")
        window, cells = self.calendar()
        wednesday = cells[date(2026, 12, 23)]
        self.assertEqual(sorted((b.title, b.lane) for b in wednesday.bands),
                         [("겨울 특강", 0), ("동계 계절학기", 2), ("동기방학", 1)])
        self.assertEqual(wednesday.band_lanes, 2)
        self.assertEqual(sum(b.visible for b in wednesday.bands), 2)
        step = 16 if wednesday._thick() else 6
        content = wednesday.rect().adjusted(5, 3, -5, -3)
        self.assertEqual(wednesday.chip_rect(0).y(), content.y() + 18 + 2 * step)
        self.assertEqual(wednesday.band_rect(0).width(), wednesday.width())
        quiet = cells[date(2026, 12, 8)]  # a week the periods do not touch except the long special lecture
        self.assertEqual([b.title for b in quiet.bands], ["겨울 특강"])
        self.assertEqual(quiet.band_lanes, 1)
        after = cells[date(2027, 1, 4)] if date(2027, 1, 4) in cells else None
        self.assertTrue(after is None or after.band_lanes <= 2)

    def test_ac112_the_description_and_tooltip_name_every_period_and_what_is_hidden(self):
        self.seed()
        window, cells = self.calendar()
        wednesday = cells[date(2026, 12, 23)]
        description = wednesday.accessibleDescription()
        for text in ("학사 기간 · 동기방학 12/21~2/28 · 학기·방학", "학사 기간 · 동계 계절학기 12/22~1/14 · 학기·방학", "학사 기간 · 겨울 특강 12/1~12/31 · 행사"):
            self.assertIn(text, description)
        self.assertEqual(sum(1 for b in wednesday.bands if not b.visible), 1)
        self.assertIn("숨은 일정 1건: 학사 기간 1", plain(wednesday.toolTip()))

    def test_ac113_cell_heights_decide_thick_bands_or_thin_colour_lines_and_the_chip_room(self):
        from schedule_helper.qt_board import CalendarDay

        bands, lanes = cal.week_bands([WINTER, SEASON], WEEK)
        for height, thick, band_height, chips in ((80, True, 14, 1), (63, True, 14, 0), (62, False, 4, 1), (56, False, 4, 1), (43, False, 4, 0)):
            cell = CalendarDay(date(2026, 12, 23), [("마감", f"업무{i}", i) for i in range(5)], current=False, selected=False, outside=False,
                               overdue={}, bands=bands["2026-12-23"], lanes=lanes)
            self.addCleanup(cell.close)
            cell.resize(110, height)
            self.assertEqual(cell._thick(), thick, height)
            self.assertEqual(cell.band_rect(0).height(), band_height, height)
            self.assertEqual(cell._layout()[2], chips, height)
            image = cell.grab().toImage()
            self.assertFalse(image.isNull())
            cell._update_tooltip()  # an unshown cell has had no resize event yet
            hidden = 5 - chips
            self.assertIn(f"숨은 일정 {hidden}건", plain(cell.toolTip()))

    def test_ac114_a_third_period_overflows_into_the_plus_count(self):
        from schedule_helper.qt_board import CalendarDay

        bands, lanes = cal.week_bands([WINTER, SEASON, FAIR], WEEK)
        cell = CalendarDay(date(2026, 12, 23), [], current=False, selected=False, outside=False, overdue={},
                           bands=bands["2026-12-23"], lanes=lanes)
        self.addCleanup(cell.close)
        cell.resize(110, 80)
        cell._update_tooltip()
        self.assertEqual(len(cell._hidden_bands()), 1)
        self.assertIn("숨은 일정 1건: 학사 기간 1", plain(cell.toolTip()))
        with_chips = CalendarDay(date(2026, 12, 23), [("마감", "a", 1), ("마감", "b", 2), ("재확인", "c", 3)], current=False, selected=False,
                                 outside=False, overdue={}, bands=bands["2026-12-23"], lanes=lanes)
        self.addCleanup(with_chips.close)
        with_chips.resize(110, 80)
        with_chips._update_tooltip()
        self.assertIn("숨은 일정 3건: 학사 기간 1 · 마감 1 · 재확인 1", plain(with_chips.toolTip()))

    def test_ac115_a_one_day_event_is_a_chip_in_its_kinds_colour_and_short_name(self):
        self.seed()
        window, cells = self.calendar()
        cell = cells[date(2026, 12, 9)]
        kind, title, ident = cell.events[0]
        self.assertEqual((kind, title), ("학사", "수강신청 안내"))
        self.assertEqual(cell.academic[ident][0], "수강·등록")
        fill, ink, caption, _icon = cell.chip(kind, title, ident, 130)
        self.assertEqual(caption, "수강 · 수강신청 안내")
        self.assertNotEqual(ink.upper(), "#475668")  # not the old grey chip
        self.assertIn("학사 일정(수강·등록) · 수강신청 안내", cell.accessibleDescription())

    def test_ac116_search_and_category_filters_never_hide_an_event(self):
        self.seed()
        task = self.add("보고서 제출", "2026-12-23")
        window, cells = self.calendar()
        window.search.setText("존재하지 않는 업무")
        self.app.processEvents()
        cells = self.cells(window)
        self.assertEqual({b.title for b in cells[date(2026, 12, 23)].bands}, {"동기방학", "동계 계절학기", "겨울 특강"})
        self.assertIn("학사", [kind for kind, _, _ in cells[date(2026, 12, 9)].events])
        self.assertNotIn("마감", [kind for kind, _, _ in cells[date(2026, 12, 23)].events])  # the task itself is filtered
        window.search.setText("")
        self.store.save_category("행정")
        window.refresh()
        window.category.setCurrentIndex(window.category.findData("행정"))
        self.app.processEvents()
        cells = self.cells(window)
        self.assertEqual(len(cells[date(2026, 12, 23)].bands), 3)
        self.assertIn("학사", [kind for kind, _, _ in cells[date(2026, 12, 9)].events])
        self.assertNotEqual(task, None)

    def test_ac117_week_view_draws_the_same_bands(self):
        self.seed()
        window, _ = self.calendar()
        window.calendar_period.setCurrentIndex(1)
        window.week_anchor = date(2026, 12, 23)
        window.refresh()
        week = self.cells(window)
        self.assertEqual(len(week), 7)
        self.assertEqual({b.title for b in week[date(2026, 12, 23)].bands}, {"동기방학", "동계 계절학기", "겨울 특강"})
        self.assertEqual(week[date(2026, 12, 23)].band_lanes, 2)

    def test_ac118_clicking_a_band_or_a_one_day_chip_opens_the_day_popup(self):
        self.seed()
        window, cells = self.calendar()
        cells[date(2026, 12, 23)].click()
        self.assertTrue(window.day_popup.isVisible())
        self.assertEqual(window.selected_day, date(2026, 12, 23))
        window.day_popup.close()
        window.open_calendar_task(date(2026, 12, 9), cells[date(2026, 12, 9)].events[0][2])  # an "academic:<n>" chip
        self.assertEqual(window.day_popup.day, date(2026, 12, 9))


class ScreenTests(AcademicViewBase):  # noqa: F405
    def test_ac120_dashboard_line_for_what_runs_today_and_starts_within_a_week(self):
        self.seed()
        window = self.workspace()
        window.navigate("통합 현황")
        line = window.academic_line
        self.assertTrue(line.isVisible())
        self.assertEqual(line.text(), "학사 일정 · 오늘 겨울 특강(12/1~12/31, 24일 남음) · 이번 주 시작 2건")
        self.assertIn("성적·시험 · 기말고사 · 이번 주 시작 · 12/14(월)", line.toolTip())
        self.assertIn("수강·등록 · 수강신청 안내 · 이번 주 시작 · 12/9(수)", line.toolTip())
        self.assertEqual(window.summary.text().count("학사"), 0)  # the task numbers are not touched
        self.assertIn("미완료 0", plain(window.summary.text()))
        window.navigate("달력")
        self.assertFalse(line.isVisible())
        window.navigate("통합 현황")
        line.click()  # P5: the line leads to the 학사 일정 tab, showing today
        self.assertEqual((window.section, window.academic_panel.day_filter), ("학사 일정", TODAY))
        self.assertEqual([event["title"] for event in window.academic_panel.visible_events()], ["겨울 특강"])

    def test_ac121_no_line_when_nothing_is_going_on_and_the_open_task_count_ignores_events(self):
        AcademicEvents(self.store).add_many([{"title": "개강", "start": "2027-03-02"}])
        window = self.workspace()
        window.navigate("통합 현황")
        self.assertFalse(window.academic_line.isVisible())
        self.assertEqual(self.store.tasks(), [])

    def test_ac122_day_popup_has_a_section_for_events_above_the_tasks(self):
        self.seed()
        self.add("보고서 제출", "2026-12-23")
        window, _ = self.calendar()
        window.show_day_tasks(date(2026, 12, 23))
        popup = window.day_popup
        texts = [popup.rows.item(i).text() for i in range(popup.rows.count())]
        self.assertEqual(popup.heading.text(), "12/23(수) 업무·학사 일정")
        self.assertEqual(texts[0], "학사 일정")
        self.assertEqual(set(t.splitlines()[0] for t in texts[1:4]), {"동기방학", "동계 계절학기", "겨울 특강"})
        self.assertEqual(texts[4], "업무")
        self.assertEqual(texts[5].splitlines()[0], "보고서 제출")
        winter = next(t for t in texts if t.startswith("동기방학"))
        self.assertIn("학기·방학 · 12/21~2/28 · 3일째(70일 중)", winter)
        ids = [popup.rows.item(i).data(Qt.ItemDataRole.UserRole) for i in range(popup.rows.count())]  # noqa: F405
        self.assertTrue(all(isinstance(i, str) and i.startswith("academic:") for i in ids[1:4]))
        self.assertIsInstance(ids[5], int)
        self.assertNotIn(popup.rows.currentRow(), (0, 4))  # the cursor never rests on a heading

    def test_ac123_a_day_with_only_tasks_keeps_its_old_title_and_rows(self):
        self.add("보고서 제출", "2026-12-23")
        window, _ = self.calendar()
        window.show_day_tasks(date(2026, 12, 23))
        popup = window.day_popup
        self.assertEqual(popup.heading.text(), "12/23(수) 업무")
        self.assertEqual([popup.rows.item(i).text().splitlines()[0] for i in range(popup.rows.count())], ["보고서 제출"])

    def test_ac124_the_popup_ignores_the_filters_for_events_and_opening_one_shows_its_editor(self):
        from schedule_helper.qt_academic import EventDialog

        self.seed()
        window, _ = self.calendar()
        window.search.setText("없는 업무")
        self.app.processEvents()
        window.show_day_tasks(date(2026, 12, 9))
        popup = window.day_popup
        self.assertEqual([popup.rows.item(i).text().splitlines()[0] for i in range(popup.rows.count())], ["학사 일정", "겨울 특강", "수강신청 안내"])
        self.assertFalse(popup.filter_row.isVisible())  # events are not "hidden by the filter"
        item = popup.rows.item(1)
        shown = []
        with mock.patch.object(EventDialog, "exec", lambda dialog: shown.append((dialog.title_edit.text(), dialog.kind.currentData())) or 0):
            popup._open(item)  # P5: the read-only box became the edit dialog
        self.assertEqual(shown, [("겨울 특강", "행사")])

    def test_ac125_daily_list_shows_a_period_on_its_first_day_last_day_and_today_only(self):
        self.seed()
        window = self.workspace()

        def titles(day):
            window.day(day)
            self.app.processEvents()
            return [item.text().splitlines()[0] for item in self.rows(window)]

        self.assertIn("기말고사", titles(date(2026, 12, 14)))
        self.assertNotIn("기말고사", titles(date(2026, 12, 16)))
        self.assertIn("기말고사", titles(date(2026, 12, 18)))
        self.assertIn("겨울 특강", titles(TODAY))  # in progress today
        self.assertNotIn("겨울 특강", titles(date(2026, 12, 10)))
        self.assertIn("수강신청 안내", titles(date(2026, 12, 9)))
        window.day(date(2026, 12, 14))
        item = next(i for i in self.rows(window) if i.text().startswith("기말고사"))
        self.assertIn("학사 일정 · 성적·시험 · 12/14~12/18 · 시작일", item.text())
        self.assertEqual(item.data(Qt.UserRole), "academic/2026-12-14")  # noqa: F405
        window.open_row(item)  # P5: the 학사 일정 tab on that day
        self.assertEqual((window.section, window.academic_panel.day_filter), ("학사 일정", date(2026, 12, 14)))

    def test_ac126_briefing_group_lists_running_ending_and_coming_events(self):
        self.seed()
        window = self.workspace()
        window.navigate("브리핑")
        self.app.processEvents()
        items = self.rows(window)
        heading = next(i for i in items if i.text().startswith("학사 일정"))
        self.assertEqual(heading.text(), "학사 일정 3건")
        texts = [i.text() for i in items]
        position = texts.index(heading.text())
        self.assertEqual([t.splitlines()[0] for t in texts[position + 1:position + 4]], ["겨울 특강", "수강신청 안내", "기말고사"])
        self.assertIn("행사 · 12/1~12/31 · 진행 중 · 24일 남음", texts[position + 1])
        window.search.setText("없는 검색어")
        self.app.processEvents()
        self.assertTrue(any(i.text().startswith("학사 일정") for i in self.rows(window)))  # the search word keeps events

    def test_ac127_no_academic_group_when_nothing_is_on(self):
        window = self.workspace()
        window.navigate("브리핑")
        self.assertFalse(any(i.text().startswith("학사 일정") for i in self.rows(window)))


class AgentNoticeTests(AcademicViewBase):  # noqa: F405
    def test_ac130_the_notice_of_an_event_only_batch_opens_the_calendar_on_the_first_event(self):
        from schedule_helper.agent_notice import AgentBatch

        window = self.workspace()
        batch = AgentBatch(1, "Claude", "academic_created", [1], ["동기방학 · 12/21~2/28"], "", ["2027-02-09"])
        window.show_agent_batch(batch)
        self.assertEqual((window.section, window.selected_day, window.view_month), ("달력", date(2027, 2, 9), date(2027, 2, 1)))
