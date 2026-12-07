"""P10 SN-35 / SN-36: one date wording and one overdue colour rule on every read-only screen (fixed clock)."""
import json
import os
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QLabel

from schedule_helper import display_text as dt
from schedule_helper.desktop import Workspace
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.desktop_timing import KST
from schedule_helper.qt_board import CalendarDay, _task_caption
from schedule_helper.qt_overlay import OverlayController

from ui_ids import nav_action

TODAY = date(2026, 12, 6)


class _Clock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        for target, value in (("schedule_helper.display_text._override", lambda: TODAY),
                              ("schedule_helper.planning.today", lambda: TODAY),
                              ("schedule_helper.planning_ui.today", lambda: TODAY),
                              ("schedule_helper.qt_review_actions.today", lambda: TODAY),
                              ("schedule_helper.desktop.today", lambda: TODAY)):
            patch = mock.patch(target, value)
            patch.start()
            self.addCleanup(patch.stop)


class OverlayAndBoardTests(_Clock):
    def test_panel_shows_remaining_days_overdue_reason_and_tone(self):
        overlay = OverlayController(lambda: None, lambda: None, lambda _: None)
        self.addCleanup(overlay.close)
        overlay.update([
            dict(id=1, title="지난 보고", due="2026-12-04", status="마감 초과 · 근무 종료 지남", importance=0),
            dict(id=2, title="휴무일 마감", due="2026-12-05", status="마감 초과 · 휴무일", importance=0),
            dict(id=3, title="내일 제출", due="2026-12-07T15:00:00", status="24시간 이내", importance=0),
            dict(id=4, title="미리 챙길 보고", due="2026-12-20", status="할 일", importance=0),
        ])
        labels = [label.text().replace(chr(160), " ") for label in overlay.body.findChildren(QLabel)]
        self.assertIn("마감 초과 · 12/4(금) · 2일 지남", labels)
        self.assertIn("마감 초과 · 12/5(토) · 1일 지남", labels)
        self.assertIn("근무 종료 지남", labels)
        self.assertIn("휴무일", labels)
        self.assertIn("마감 12/7(월) 15:00 · 내일", labels)
        self.assertIn("마감 12/20(일) · 14일 남음", labels)
        tones = {label.text().replace(chr(160), " "): label.property("tone") for label in overlay.body.findChildren(QLabel, "taskMeta")}
        self.assertEqual(tones["마감 초과 · 12/4(금) · 2일 지남"], "late")
        self.assertEqual(tones["마감 12/7(월) 15:00 · 내일"], "soon")
        self.assertEqual(tones["마감 12/20(일) · 14일 남음"], "normal")
        self.assertFalse([text for text in labels if "기한 날짜 지남" in text or "날짜 경과" in text])

    def test_panel_does_not_repeat_the_relative_day_as_a_status_label(self):
        overlay = OverlayController(lambda: None, lambda: None, lambda _: None)
        self.addCleanup(overlay.close)
        overlay.update([
            dict(id=1, title="내일 것", due="2026-12-07", status="내일 마감", importance=0),
            dict(id=2, title="오늘 것", due="2026-12-06", status="오늘 마감 · 시각 미명시", importance=0),
        ])
        labels = [label.text().replace(chr(160), " ") for label in overlay.body.findChildren(QLabel)]
        self.assertIn("마감 12/7(월) · 내일", labels)
        self.assertIn("마감 12/6(일) · 오늘", labels)
        self.assertNotIn("내일 마감", labels)
        self.assertNotIn("오늘 마감", labels)
        self.assertIn("시각 미명시", labels)

    def test_completed_tasks_never_get_imminent_or_overdue_style(self):
        overdue = {1: "마감 초과 · 근무 종료 지남"}
        closed = frozenset({1, 2})

        def cell(day, ident):
            return CalendarDay(day, [("마감", "끝난 일", ident)], current=False, selected=False, outside=False,
                               overdue=overdue, today=TODAY, closed=closed)

        def colours(widget):
            widget.resize(160, 90)
            image = QImage(160, 90, QImage.Format.Format_RGB32)
            widget.render(image)
            return {image.pixelColor(x, y).name().upper() for x in range(0, 160, 2) for y in range(0, 90, 2)}

        due_today, due_yesterday = cell(TODAY, 2), cell(TODAY - timedelta(days=1), 1)
        self.assertIn("끝남 · 끝난 일", due_today.accessibleDescription())
        self.assertIn("끝남 · 끝난 일", due_yesterday.accessibleDescription())
        for widget in (due_today, due_yesterday):
            found = colours(widget)
            self.assertNotIn(dt.SOON_FILL, found)
            self.assertNotIn(dt.OVERDUE_FILL, found)

    def test_board_caption_names_overdue_and_gives_relative_days(self):
        def caption(due, overdue=None, **extra):
            return _task_caption(dict(due=due, title="x", **extra), "할 일", TODAY, KST, overdue)

        text, accent, ink = caption("2026-12-04", "마감 초과 · 휴무일")
        self.assertEqual(text, "마감 초과 · 12/4(금) · 2일 지남 · 휴무일")
        self.assertEqual((accent, ink), (dt.OVERDUE_INK, dt.OVERDUE_INK))
        text, _, ink = caption("2026-12-06", "마감 초과 · 근무 종료 지남", due_time="09:30")
        self.assertEqual(text, "마감 초과 · 12/6(일) 09:30 · 오늘 · 근무 종료 지남")
        text, _, ink = caption("2026-12-07")
        self.assertEqual((text, ink), ("마감 12/7(월) · 내일", dt.SOON_INK))
        text, _, ink = caption("2026-12-09")
        self.assertEqual((text, ink), ("마감 12/9(수) · 3일 남음", None))
        text, _, _ = caption("2027-01-04")
        self.assertEqual(text, "마감 2027/1/4(월) · 29일 남음")
        text, _, _ = _task_caption(dict(due=None, title="x", recheck_date="2026-12-08", recheck_time="09:00"),
                                   "기다리는 중", TODAY, KST, None)
        self.assertIn("재확인 12/8(화) 09:00 · 2일 남음", text)

    def test_calendar_chip_text_and_colour_follow_the_same_rule(self):
        overdue = {1: "마감 초과 · 근무 종료 지남"}

        def cell(day, title, ident):
            return CalendarDay(day, [("마감", title, ident)], current=False, selected=False, outside=False,
                               overdue=overdue, today=TODAY)

        late, soon, later = cell(date(2026, 12, 4), "지난 보고", 1), cell(TODAY + timedelta(days=1), "내일 제출", 2), \
            cell(date(2026, 12, 9), "나중 제출", 3)
        self.assertIn("마감 초과 · 근무 종료 지남 · 지난 보고", late.accessibleDescription())
        self.assertIn("마감 내일 · 내일 제출", soon.accessibleDescription())
        self.assertIn("마감 · 나중 제출", later.accessibleDescription())

        def colours(widget):
            widget.resize(160, 90)
            image = QImage(160, 90, QImage.Format.Format_RGB32)
            widget.render(image)
            return {image.pixelColor(x, y).name().upper() for x in range(0, 160, 2) for y in range(0, 90, 2)}

        self.assertIn(dt.OVERDUE_FILL, colours(late))
        self.assertIn(dt.SOON_FILL, colours(soon))
        self.assertNotIn(dt.OVERDUE_FILL, colours(later))
        self.assertNotIn(dt.SOON_FILL, colours(later))


class RecordScreenTests(_Clock):
    def setUp(self):
        super().setUp()
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = DesktopStore(Path(directory.name) / "p10.db")
        self.addCleanup(self.store.close)
        self.window = Workspace(self.store)
        self.addCleanup(self.window.close)
        self.window.clock.stop()

    def test_records_tables_use_korean_minutes_and_state_it_in_the_header(self):
        self.store.add_manual("보고서 제출", "2030-12-31")
        panel = self.window.plan_panel
        nav_action(self.window, "records").trigger()
        panel.record_kind.setCurrentText("업무 기록")
        panel._refresh_records()
        self.assertEqual(panel.records.horizontalHeaderItem(0).text(), "한국 시각")
        self.assertRegex(panel.records.item(0, 0).text(), r"^\d{4}-\d\d-\d\d \d\d:\d\d$")
        panel.record_kind.setCurrentText("변경 이력")
        panel._refresh_records()
        self.assertEqual(panel.records.horizontalHeaderItem(0).text(), "한국 시각")

    def test_materials_row_shows_korean_minutes_without_a_suffix(self):
        source = self.store.create_source("회의 자료 안내 공문")
        created = self.store.source(source)["created_utc"]
        self.window.navigate("미처리 자료함")
        self.window.show()
        self.app.processEvents()
        text = self.window.inbox.rows.item(0).text()
        self.assertIn(dt.record_time(created), text)
        self.assertNotIn("KST", text)

    def test_review_action_panel_and_confirmation_caption_use_schedule_format(self):
        ident = self.store.add_manual("결재 확인")
        with mock.patch("schedule_helper.planning_ui.ask_wait_settings", return_value=("2026-12-05 09:00", False)):
            self.window.wait_task(ident)
        self.window.navigate("확인함")
        self.app.processEvents()
        review = self.window.review_items[0]
        self.assertEqual(review["caption"], "대기 재확인 · 12/5(토) 09:00 · 1일 지남")
        self.window.entries.setCurrentRow(0)
        self.app.processEvents()
        detail = self.window.review_actions.detail.text()
        self.assertIn("현재 재확인  12/5(토) 09:00 · 1일 지남", detail)
        self.assertRegex(detail, r"대기 시작  \d{4}-\d\d-\d\d \d\d:\d\d\n")

    def test_chat_change_text_uses_schedule_format(self):
        from schedule_helper.qt_chat import TaskChat

        row = dict(action="DEADLINE", title="시설 안전 점검", original_due="2028-05-11", new_due="2028-05-12")
        self.assertEqual(TaskChat._change_text(row), "시설 안전 점검\n마감일 변경: 2028/5/11(목) → 2028/5/12(금)")


class ReviewCardTests(_Clock):
    def test_registration_review_card_shows_the_deadline_in_schedule_format(self):
        from schedule_helper.qt_input import QuickInput

        quote = "최종본 제출 마감 2030-12-31"
        with TemporaryDirectory() as directory, DesktopStore(Path(directory) / "p10.sqlite") as store:
            store.set_setting("ai_review_mode", "1")
            source = store.create_source(quote)
            store.save_receipt(source, json.dumps({"tasks": [{
                "title": "최종본 제출", "due_date": "2030-12-31", "date_status": "explicit", "date_evidence": quote}]},
                ensure_ascii=False), review_mode=1)
            store.replay_receipt(source)
            dialog = QuickInput(store, source_id=source)
            try:
                dialog.show()
                self.app.processEvents()
                self.assertEqual(dialog.results.count(), 1)
                days = (date(2030, 12, 31) - TODAY).days
                self.assertIn(f"마감 2030/12/31(화) · 원문 명시", dialog.results.item(0).text())
            finally:
                dialog.close()
