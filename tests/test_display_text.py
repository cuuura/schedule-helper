"""P10 SN-34 / SN-36: shared date wording, overdue label, colour contrast, retired wording guard."""
import re
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import TestCase

from schedule_helper import display_text as dt

TODAY = date(2026, 12, 6)  # a Sunday


def _luminance(colour):
    channels = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(first, second):
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


class ScheduleDateTests(TestCase):
    def test_today_tomorrow_and_counts(self):
        self.assertEqual(dt.schedule_with_relative(date(2026, 12, 6), TODAY), "12/6(일) · 오늘")
        self.assertEqual(dt.schedule_with_relative("2026-12-07", TODAY), "12/7(월) · 내일")
        self.assertEqual(dt.schedule_with_relative("2026-12-09", TODAY), "12/9(수) · 3일 남음")
        self.assertEqual(dt.schedule_with_relative("2026-12-04", TODAY), "12/4(금) · 2일 지남")
        self.assertEqual(dt.relative_day("2026-12-05", TODAY), "1일 지남")

    def test_other_year_carries_the_year_both_ways(self):
        self.assertEqual(dt.schedule_date("2027-01-02", TODAY), "2027/1/2(토)")
        self.assertEqual(dt.schedule_with_relative("2027-01-02", TODAY), "2027/1/2(토) · 27일 남음")
        self.assertEqual(dt.schedule_date("2026-12-31", TODAY), "12/31(목)")
        # Reference day just after New Year: last year's date is a past date of another year.
        self.assertEqual(dt.schedule_with_relative("2026-12-30", date(2027, 1, 2)), "2026/12/30(수) · 3일 지남")
        self.assertEqual(dt.schedule_date("2027-01-01", date(2026, 12, 31)), "2027/1/1(금)")

    def test_time_is_optional(self):
        self.assertEqual(dt.schedule_date("2026-12-08", TODAY, "18:00"), "12/8(화) 18:00")
        self.assertEqual(dt.schedule_date("2026-12-08", TODAY, "18:00:30"), "12/8(화) 18:00")
        self.assertEqual(dt.schedule_from_iso("2026-12-08T09:05:00", TODAY), "12/8(화) 09:05 · 2일 남음")
        self.assertEqual(dt.schedule_from_iso("2026-12-08", TODAY, relative=False), "12/8(화)")
        self.assertEqual(dt.schedule_from_iso("", TODAY), "")
        self.assertEqual(dt.schedule_from_iso("not a date", TODAY), "not a date")

    def test_record_time_uses_korean_time_across_midnight(self):
        self.assertEqual(dt.record_time("2026-12-06T15:00:00Z"), "2026-12-07 00:00")
        self.assertEqual(dt.record_time("2026-12-06T14:59:59.999Z"), "2026-12-06 23:59")
        self.assertEqual(dt.record_time(datetime(2026, 12, 31, 15, 30, tzinfo=timezone.utc)), "2027-01-01 00:30")
        self.assertEqual(dt.record_time("2026-12-06T09:54:00"), "2026-12-06 18:54")  # naive means UTC
        self.assertEqual(dt.record_time("garbage"), "garbage")
        self.assertEqual(dt.record_time(None), "")

    def test_overdue_label_and_reasons(self):
        self.assertEqual(dt.overdue_label(), "마감 초과")
        self.assertEqual(dt.overdue_reason(exact_time=True, work_end_known=True, working_day=True), "")
        self.assertEqual(dt.overdue_reason(exact_time=False, work_end_known=True, working_day=True), "근무 종료 지남")
        self.assertEqual(dt.overdue_reason(exact_time=False, work_end_known=False, working_day=True), "")
        self.assertEqual(dt.overdue_reason(exact_time=False, work_end_known=True, working_day=False), "휴무일 마감")
        self.assertEqual(dt.split_overdue("마감 초과 · 휴무일"), ("마감 초과", "휴무일"))
        self.assertTrue(dt.is_overdue_label("마감 초과 · 근무 종료 지남"))
        self.assertFalse(dt.is_overdue_label("24시간 이내"))

    def test_change_summary_rewrites_only_before_after_lines(self):
        text = "안전표 · 마감 변경\n2028-03-01 (시각 미지정) → 2028-03-16 (시각 미지정)\n마감 2026-12-08 18:00 → 2026-12-09 18:00"
        shown = dt.format_change_summary(text, TODAY)
        self.assertIn("2028/3/1(수) (시각 미지정) → 2028/3/16(목) (시각 미지정)", shown)
        self.assertIn("마감 12/8(화) 18:00 → 12/9(수) 18:00", shown)
        self.assertEqual(dt.format_change_summary("업무명 2027-01-01 보고서 → 2027-02-02 보고서", TODAY),
                         "업무명 2027-01-01 보고서 → 2027-02-02 보고서")

    def test_history_event_dates_are_localized(self):
        self.assertEqual(dt.localize_dates("대기 재확인 설정 · 2026-12-05 09:00", TODAY), "대기 재확인 설정 · 12/5(토) 09:00")
        self.assertEqual(dt.localize_dates("편집", TODAY), "편집")

    def test_relative_part_cannot_wrap_between_number_and_word(self):
        for day in ("2026-12-01", "2026-12-09", "2027-01-20"):
            text = dt.relative_day(day, TODAY)
            self.assertNotIn(" ", text)
            self.assertRegex(text, r"^\d+일 (남음|지남)$")

    def test_tone(self):
        self.assertEqual(dt.deadline_tone("2026-12-06", TODAY), "soon")
        self.assertEqual(dt.deadline_tone("2026-12-07", TODAY), "soon")
        self.assertEqual(dt.deadline_tone("2026-12-08", TODAY), "normal")
        self.assertEqual(dt.deadline_tone("2026-12-01", TODAY, overdue=True), "late")


class ColourTests(TestCase):
    def test_overdue_red_and_imminent_orange_keep_readable_contrast(self):
        for name, ink, fill in (("late", dt.OVERDUE_INK, dt.OVERDUE_FILL), ("soon", dt.SOON_INK, dt.SOON_FILL)):
            self.assertGreaterEqual(contrast(ink, fill), 4.5, name)
            self.assertGreaterEqual(contrast(ink, "#FFFFFF"), 4.5, name)
        for hexcode in (dt.OVERDUE_INK, dt.SOON_INK):
            self.assertRegex(hexcode, r"^#[0-9A-F]{6}$")

    def test_panel_card_colours_match_the_shared_families(self):
        # qt_overlay.STYLE: late/soon cards and their meta text.
        for ink, fill in (("#962E28", "#FFF6F4"), ("#794710", "#FFFBF1")):
            self.assertGreaterEqual(contrast(ink, fill), 4.5, (ink, fill))
        self.assertEqual((dt.OVERDUE_INK, dt.SOON_INK), ("#962E28", "#794710"))
        from schedule_helper import qt_overlay, theme
        style = theme.css(qt_overlay._STYLE)  # Standard light, the look before themes existed
        self.assertIn('QLabel#taskMeta[tone="late"] { color: #962e28; }', style)
        self.assertIn('QLabel#taskMeta[tone="soon"] { color: #794710; }', style)

    def test_families_are_distinct_hues(self):
        def hue(colour):
            import colorsys
            r, g, b = (int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
            return colorsys.rgb_to_hsv(r, g, b)[0] * 360
        self.assertTrue(hue(dt.OVERDUE_INK) < 15 or hue(dt.OVERDUE_INK) > 345)
        self.assertTrue(20 <= hue(dt.SOON_INK) <= 45)


class RetiredWordingTests(TestCase):
    RETIRED = ("기한 날짜 지남", "마감 날짜 경과", "날짜 경과", "새로 기한 지남")

    def test_no_user_string_uses_a_retired_overdue_name(self):
        root = Path(__file__).resolve().parents[1] / "schedule_helper"
        offenders = [f"{path.name}: {word}" for path in sorted(root.glob("*.py"))
                     for word in self.RETIRED if word in path.read_text(encoding="utf-8")]
        self.assertEqual(offenders, [])

    def test_no_screen_formats_dates_with_the_old_kst_suffix(self):
        root = Path(__file__).resolve().parents[1] / "schedule_helper"
        pattern = re.compile(r"%Y\.%m\.%d[^\"']*KST")
        self.assertEqual([p.name for p in root.glob("*.py") if pattern.search(p.read_text(encoding="utf-8"))], [])
