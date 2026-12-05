from datetime import date
from unittest import TestCase
from schedule_helper.desktop_timing import WorkdayCalendar


class KoreanHolidayRangeTests(TestCase):
    def test_public_holidays_across_historical_and_future_planning_years(self):
        work = WorkdayCalendar(None,{})
        for day in (date(2024,3,1), date(2031,1,1)):
            self.assertFalse(work.working(day))
        self.assertTrue(work.working(date(2031,1,2)))
