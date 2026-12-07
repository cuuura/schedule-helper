"""VW-07/11/12/16/17: date wording, ordering, notices, overdue reasons (docs/qa/VIEWS-FIXES.md)."""
from views_support import *  # noqa: F401,F403


class DateWordingTests(TestCase):
    TODAY = date(2026, 12, 7)

    def test_vw12_far_dates_show_the_date_not_a_day_count(self):
        far = display_text.relative_day
        self.assertEqual(far(self.TODAY + timedelta(days=60), self.TODAY), "60일 남음")
        self.assertEqual(far(self.TODAY - timedelta(days=60), self.TODAY), "60일 지남")
        self.assertIn("2032-03-10", far(date(2032, 3, 10), self.TODAY))
        self.assertIn("2020-01-01", far(date(2020, 1, 1), self.TODAY))
        self.assertTrue(far(date(2026, 12, 7) + timedelta(days=61), self.TODAY).startswith("2027-02-0"))
        # Same year and far: month/day with weekday only.
        self.assertEqual(far(date(2026, 1, 5), date(2026, 12, 7)), "1/5(월)")
        self.assertEqual(far(date(2027, 2, 5), date(2027, 12, 7)), "2/5(금)")
        shown = display_text.schedule_with_relative("2032-03-10", self.TODAY)
        self.assertNotRegex(shown, r"일\s남음")
        self.assertIn("2032", shown)
        self.assertNotRegex(display_text.schedule_with_relative("2020-01-01", self.TODAY), r"일\s지남")
        self.assertEqual(display_text.schedule_with_relative("2026-12-30", self.TODAY), "12/30(수) · 23일 남음")

    def test_vw17_one_day_format(self):
        label = display_text.day_label
        self.assertEqual(label(date(2026, 12, 8), self.TODAY), "12/8(화)")
        self.assertEqual(label("2027-01-05", self.TODAY), "2027-01-05(화)")
        self.assertEqual(label("2026-12-08T09:00:00", self.TODAY), "12/8(화)")
        self.assertEqual(label("not a date", self.TODAY), "not a date")

    def test_vw17_check_time_is_korean_time(self):
        utc = datetime(2026, 12, 7, 1, 5, tzinfo=timezone.utc)
        self.assertEqual(display_text.check_time_text(utc), "10:05 (한국 시각)")
        source = (Path(__file__).parent.parent / "schedule_helper" / "qt_ai_settings.py").read_text(encoding="utf-8")
        self.assertNotIn("datetime.now():%H:%M", source)

    def test_vw07_units_break_only_at_separators(self):
        wrapped = display_text.unit_wrap("마감 초과 · 12/4(금) 15:30 · 3일 지남")
        self.assertEqual(wrapped.replace(" ", " "), "마감 초과 · 12/4(금) 15:30 · 3일 지남")
        for unit in wrapped.split("· "):
            self.assertNotIn(" ", unit.rstrip(" "), unit)
        self.assertNotIn(" ·", wrapped)


class UrgencyOrderTests(TestCase):
    def test_vw02_order_function(self):
        from schedule_helper.task_semantics import board_order
        today = date(2026, 12, 7)
        tasks = [dict(id=1, due="2026-12-09"), dict(id=2, due=None), dict(id=3, due="2026-12-04"),
                 dict(id=4, due="2026-12-07", due_time="15:30"), dict(id=5, due="2026-12-07"),
                 dict(id=6, due="2020-01-01"), dict(id=7, due="2026-12-08"), dict(id=8, due="2032-03-10")]
        ordered = [t["id"] for t in board_order(tasks, {6, 3}, today)]
        self.assertEqual(ordered, [6, 3, 4, 5, 7, 1, 8, 2])


class NoticeTests(Base):
    def test_vw11_notice_follows_a_moved_academic_event(self):
        from schedule_helper.reference_notices import claim_notices, notice_clock, set_notice
        self.plan.import_annual("종강\t2027-12-17", academic=True)
        set_notice(self.store, "학사", "종강", "2027-12-17", "08:30")
        event = [r for r in self.plan.repeat_academic_events() if r["day"] == "2027-12-17"][0]
        self.assertTrue(self.plan.move_academic_event(event["id"], date(2027, 12, 17), date(2027, 12, 22)))
        self.assertEqual(notice_clock(self.store, "학사", "종강", "2027-12-22"), "08:30")
        self.assertIsNone(notice_clock(self.store, "학사", "종강", "2027-12-17"))
        self.assertEqual(claim_notices(self.store, datetime(2027, 12, 17, 9, 0, tzinfo=KST)), [])
        self.assertEqual(claim_notices(self.store, datetime(2027, 12, 22, 9, 0, tzinfo=KST)), [("학사", "종강", "2027-12-22")])

    def test_vw16_briefing_only_on_workdays(self):
        from schedule_helper.reference_notices import claim_notices, set_notice
        set_notice(self.store, "브리핑", "", "", "09:00")
        at = lambda d: datetime(2026, 12, d, 9, 0, tzinfo=KST)  # noqa: E731
        self.assertEqual(claim_notices(self.store, at(19)), [])  # Saturday
        self.assertEqual(claim_notices(self.store, at(25)), [])  # Christmas
        self.assertEqual(len(claim_notices(self.store, at(18))), 1)  # Friday
        self.store.set_setting("workday_override:2026-12-21", "holiday")
        self.assertEqual(claim_notices(self.store, at(21)), [])
        self.store.set_setting("workday_override:2026-12-26", "workday")
        self.assertEqual(len(claim_notices(self.store, at(26))), 1)

    def test_vw16_academic_notice_still_fires_on_a_holiday(self):
        from schedule_helper.reference_notices import claim_notices, set_notice
        self.plan.import_annual("성탄 행사\t2026-12-25", academic=True)
        set_notice(self.store, "학사", "성탄 행사", "2026-12-25", "08:30")
        self.assertEqual(len(claim_notices(self.store, datetime(2026, 12, 25, 9, 0, tzinfo=KST))), 1)

    def test_vw16_choices_put_past_events_last(self):
        from schedule_helper.reference_notices import academic_choices
        rows = [("지난학기행사", "2025-03-02"), ("종강", "2026-12-18"), ("개강", "2027-03-02"), ("종강", "2027-12-17")]
        choices = academic_choices(rows, date(2026, 12, 7))
        self.assertEqual([c[1:] for c in choices], [("종강", "2026-12-18"), ("개강", "2027-03-02"),
                                                    ("종강", "2027-12-17"), ("지난학기행사", "2025-03-02")])
        self.assertTrue(choices[-1][0].startswith("지난 일정"))
        self.assertNotIn("지난 일정", choices[0][0])

    def test_vw16_toast_carries_the_day_and_counts(self):
        from schedule_helper.reference_notices import toast_text
        today = date(2026, 12, 7)
        self.assertEqual(toast_text([("학사", "종강", "2026-12-07")], today), "오늘 · 종강")
        self.assertEqual(toast_text([("브리핑", "", "")], today, {"overdue": 2, "today": 1}),
                         "오늘 브리핑 · 마감 초과 2 · 오늘 마감 1")
        self.assertEqual(toast_text([("브리핑", "", "")], today), "오늘 브리핑")


class OverdueReasonTests(Base):
    def test_vw17_no_work_end_means_no_reason(self):
        ident = self.add("평일 마감", "2026-12-28")
        self.clock = datetime(2026, 12, 29, 9, 0, tzinfo=KST)
        self.assertEqual(self.decorated()[ident]["deadline_status"], "마감 초과")
        self.store.set_setting("work_end", "18:00")
        self.assertEqual(self.decorated()[ident]["deadline_status"], "마감 초과 · 근무 종료 지남")

    def test_vw17_holiday_deadline_is_late_after_that_day(self):
        saturday = self.add("토요일 마감", "2026-12-26")
        christmas = self.add("성탄절 마감", "2026-12-25")
        self.clock = datetime(2026, 12, 26, 9, 0, tzinfo=KST)
        self.assertFalse(self.decorated()[saturday]["deadline_overdue"])
        self.assertEqual(self.decorated()[christmas]["deadline_status"], "마감 초과 · 휴무일 마감")
        self.clock = datetime(2026, 12, 27, 9, 0, tzinfo=KST)
        self.assertEqual(self.decorated()[saturday]["deadline_status"], "마감 초과 · 휴무일 마감")
        self.assertEqual(display_text.overdue_reason(exact_time=False, work_end_known=True, working_day=False), "휴무일 마감")
