"""AR-01..AR-12 (docs/qa/AI-AUTO-REGISTRATION.md): "AI에 대충 넣으면 알아서 일정 규격화해서 등록".

Fixed Codex responses of the 2026-12-07 live run (tests/fixtures/live_receipts_20261207.json) are replayed through the
real save_receipt -> replay_receipt -> apply_auto path; the reference day of that run was 2026-12-07 KST.
"""
import json
import os
import re
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QEvent, QTimer
    from PySide6.QtWidgets import QApplication, QDialog, QLabel, QMessageBox
    from PySide6.QtTest import QTest  # noqa: F401
except ModuleNotFoundError:
    QApplication = None

from schedule_helper import claude
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.operations import apply_auto, matches, task_plan, undo_auto

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "live_receipts_20261207.json").read_text(encoding="utf-8"))
CASES = {row["case"]: row for row in FIXTURE["cases"]}
REFERENCE = "2026-12-07T01:00:00Z"  # 10:00 KST on the reference day
DROPPED = "일부 응답을 확인할 수 없어 제외했습니다"


def task(title, due="2026-12-20", evidence=None, status="explicit", **extra):
    if due is None:
        status = "none"
    return dict(title=title, due_date=due, date_status=status, date_evidence=evidence if due else None, **extra)


class Harness(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "ar.sqlite3")
        self.addCleanup(self.store.close)
        claude._SESSION._reason = None
        self.addCleanup(setattr, claude._SESSION, "_reason", None)

    def run_raw(self, text, raw, *, mode=1, reference=REFERENCE, memo="", images=(), wire=False):
        source = self.store.create_source(text, images, memo)
        with self.store._write() as db:
            db.execute("UPDATE ai_registration_requests SET created_utc=? WHERE id=?", (reference, source))
        raw = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
        self.assertTrue(self.store.save_receipt(source, raw, review_mode=mode, codex_wire=wire))
        status = self.store.replay_receipt(source)
        added = apply_auto(self.store, source) if status == "applied" else 0
        return source, status, added

    def live(self, name, **kwargs):
        """The recorded Codex wire receipt, replayed the way the app saves it."""
        row = CASES[name]
        return self.run_raw(row["input"], row["raw"], wire=True, **kwargs)

    def titles(self):
        return {item["title"]: item["due"] for item in self.store.tasks()}

    def pending(self, source):
        return [p["title"] for p in self.store.source(source)["proposals"] if not p["approved"]]


class AutoRegistrationScope(Harness):
    def test_ar01_live_responses_register_when_grounded(self):
        source, status, added = self.live("multi-relative")
        self.assertEqual((status, added), ("applied", 2))
        self.assertEqual(self.titles(), {"교무처에 강의계획서 제출": "2026-12-08", "성적 입력": "2026-12-20"})
        self.assertEqual(self.pending(source), ["학과회의"])

    def test_ar01_official_notice_keeps_category_time_and_condition(self):
        source, status, added = self.live("gongmun-noise")
        self.assertEqual((status, added), ("applied", 1))
        row = self.store.tasks()[0]
        self.assertEqual(row["due"][:10], "2026-12-18")
        self.assertEqual(row["category"], "학사/학생/교무")
        plan = task_plan(self.store, row["id"])
        self.assertEqual(plan["due_time"], "17:00")
        self.assertEqual(plan["condition"], "학사시스템 입력 후 공문 회신")
        self.assertEqual(self.store.source(source)["state"], "approved")

    def test_ar01_relative_friday_registers_with_condition(self):
        source, status, added = self.live("chat-style")
        self.assertEqual((status, added), ("applied", 1))
        row = self.store.tasks()[0]
        self.assertEqual(row["due"][:10], "2026-12-11")
        self.assertEqual(task_plan(self.store, row["id"])["condition"], "이번주 금요일까지")

    def test_ar01_without_a_date_the_proposal_waits_for_review(self):
        for name in ("conditional", "vague"):
            with self.subTest(name):
                source, status, added = self.live(name)
                self.assertEqual((status, added), ("applied", 0))
                self.assertEqual(len(self.pending(source)), 1)
        self.assertFalse(self.store.tasks())

    def test_ar01_undo_of_a_task_with_category_time_and_condition(self):
        source, _, added = self.live("gongmun-noise")
        self.assertEqual(added, 1)
        self.assertEqual(undo_auto(self.store, source), 1)
        self.assertFalse(self.store.tasks())
        self.assertEqual(self.store.source(source)["state"], "ready")

    def test_ar02_inferred_date_is_marked_in_the_task(self):
        from schedule_helper.task_semantics import deadline_note
        self.live("chat-style")
        row = self.store.tasks()[0]
        note = deadline_note(row)
        self.assertIn("추론한 날짜", note)
        self.assertIn("근거", note)
        self.assertIn("이번 주 금요일", note)

    def test_ar02_explicit_date_is_not_marked_inferred(self):
        from schedule_helper.task_semantics import deadline_note
        self.live("gongmun-noise")
        self.assertNotIn("추론한 날짜", deadline_note(self.store.tasks()[0]))

    def test_ar03_hold_cases_stay_in_the_inbox(self):
        text = "교무처 공문\n성적 점검표 제출 기한 2026-12-30까지"
        good = task("성적 점검표 제출", "2026-12-30", "기한 2026-12-30까지")
        cases = {
            "unreadable": (text, dict(tasks=[task("성적 점검표 제출", None) | dict(date_status="unreadable")]), 1),
            "evidence not in the source": (text, dict(tasks=[task("성적 점검표 제출", "2026-12-30", "기한 2026-12-31까지")]), 1),
            "date differs from evidence": (text, dict(tasks=[task("성적 점검표 제출", "2026-12-29", "기한 2026-12-30까지")]), 1),
            "hold phrase": (text + "\n아직 등록하지 마세요", dict(tasks=[good]), 1),
            "always confirm": (text, dict(tasks=[good]), 0),
        }
        for name, (body, raw, mode) in cases.items():
            with self.subTest(name):
                folder = TemporaryDirectory()
                self.addCleanup(folder.cleanup)
                self.store = DesktopStore(Path(folder.name) / "hold.sqlite3")
                self.addCleanup(self.store.close)
                _, status, added = self.run_raw(body, raw, mode=mode)
                self.assertEqual((status, added), ("applied", 0))
                self.assertFalse(self.store.tasks())

    def test_ar03_the_plain_explicit_notice_registers(self):
        _, status, added = self.run_raw("교무처 공문\n성적 점검표 제출 기한 2026-12-30까지",
                                        dict(tasks=[task("성적 점검표 제출", "2026-12-30", "기한 2026-12-30까지")]))
        self.assertEqual((status, added), ("applied", 1))

    def test_ar03_ungrounded_inferred_dates_are_held(self):
        past = dict(tasks=[task("자료 제출", "2026-12-06", "기준일의 어제", status="inferred")])
        _, _, added = self.run_raw("어제까지 자료 제출", past)
        self.assertEqual(added, 0)
        wrong = dict(tasks=[task("자료 제출", "2026-12-09", "기준일의 내일", status="inferred")])
        _, _, added = self.run_raw("내일까지 자료 제출", wrong)
        self.assertEqual(added, 0)
        nothing = dict(tasks=[task("자료 제출", "2026-12-08", "기준일의 내일", status="inferred")])
        _, _, added = self.run_raw("자료 제출해야 함", nothing)
        self.assertEqual(added, 0)


class PartialRejection(Harness):
    def test_ar04_period_without_dates_keeps_the_other_tasks(self):
        raw = dict(tasks=[
            task("성적 입력", "2026-12-20", "12/20 성적입력 마감"),
            task("다음 학기 준비", None, schedule=dict(period_evidence="다음 학기 내내")),
        ])
        source, status, _ = self.run_raw("12/20 성적입력 마감\n다음 학기 내내 준비", raw)
        self.assertEqual(status, "applied")
        record = self.store.source(source)
        self.assertEqual(len(record["proposals"]), 2 if self.pending(source) else 1)
        self.assertIn(DROPPED, record["dropped_notice"])
        self.assertIsNone(claude.session_block_reason())

    def test_ar04_more_than_twenty_tasks_keeps_twenty(self):
        rows = [task(f"업무 {i}", f"2027-03-{i % 28 + 1:02d}", f"2027-03-{i % 28 + 1:02d}까지") for i in range(21)]
        source, status, _ = self.run_raw("\n".join(f"업무 {i} 2027-03-{i % 28 + 1:02d}까지" for i in range(21)),
                                         dict(tasks=rows), mode=0)
        self.assertEqual(status, "applied")
        self.assertEqual(len(self.store.source(source)["proposals"]), 20)
        self.assertIn(DROPPED, self.store.source(source)["dropped_notice"])

    def test_ar04_duplicate_title_and_date_is_merged(self):
        row = task("서식 제출", "2027-03-15", "2027-03-15까지")
        source, status, _ = self.run_raw("서식 제출 2027-03-15까지", dict(tasks=[row, dict(row)]), mode=0)
        self.assertEqual(status, "applied")
        self.assertEqual(len(self.store.source(source)["proposals"]), 1)
        self.assertIn(DROPPED, self.store.source(source)["dropped_notice"])

    def test_ar04_category_without_evidence_is_dropped_but_the_task_stays(self):
        row = task("서식 제출", "2027-03-15", "2027-03-15까지", category="학사/학생/교무")
        source, status, _ = self.run_raw("서식 제출 2027-03-15까지", dict(tasks=[row]), mode=0)
        self.assertEqual(status, "applied")
        proposals = self.store.source(source)["proposals"]
        self.assertEqual(len(proposals), 1)
        self.assertNotIn("category", proposals[0])
        self.assertIn(DROPPED, self.store.source(source)["dropped_notice"])

    def test_ar04_one_bad_task_does_not_cost_the_others(self):
        rows = [task("서식 제출", "2027-03-15", "2027-03-15까지"),
                dict(title="근거 없는 업무", due_date="2027-03-16", date_status="explicit", date_evidence=None)]
        source, status, _ = self.run_raw("서식 제출 2027-03-15까지", dict(tasks=rows), mode=0)
        self.assertEqual(status, "applied")
        self.assertEqual([p["title"] for p in self.store.source(source)["proposals"]], ["서식 제출"])
        self.assertIn(DROPPED, self.store.source(source)["dropped_notice"])

    def test_ar04_a_clean_response_has_no_notice(self):
        source, _, _ = self.live("gongmun-noise")
        self.assertIsNone(self.store.source(source)["dropped_notice"])

    def test_ar04_wrong_top_level_shape_is_still_rejected(self):
        for raw in ('{"tasks":"x"}', "not json", '{"tasks":[],"extra":1}'):
            with self.subTest(raw):
                _, status, _ = self.run_raw("공문", raw)
                self.assertEqual(status, "rejected")

    def test_ar04_the_period_fixture_is_no_longer_rejected(self):
        _, status, _ = self.live("period")
        self.assertEqual(status, "applied")

    def test_ar04_codex_wire_accepts_more_than_twenty_and_old_schedules(self):
        from schedule_helper.codex_registration import _receipt_schema, parse_saved_receipt
        schedule_keys = _receipt_schema()["properties"]["tasks"]["items"]["properties"]["schedule"]["anyOf"][0]["properties"]
        self.assertIn("start_time", schedule_keys)
        self.assertIn("start_time_evidence", schedule_keys)

        def wire(title, due, schedule=None, count=1):
            row = dict(title=title, due_date=due, date_status="explicit", date_evidence=f"{due}까지", due_time=None,
                       due_time_evidence=None, condition=None, category=None, category_evidence=None,
                       group_label=None, group_evidence=None, schedule=schedule)
            return row

        old_schedule = dict(period_start=None, period_end=None, period_evidence="12.21~12.23",
                            recommended_start=None, recommended_finish=None)
        old = json.dumps(dict(tasks=[wire("접수", "2026-12-20", old_schedule)], document=None, no_action_required=None))
        self.assertEqual(len(parse_saved_receipt(old, lenient=True)["tasks"]), 1)
        many = json.dumps(dict(tasks=[wire(f"업무 {i}", f"2027-03-{i % 28 + 1:02d}") for i in range(21)],
                               document=None, no_action_required=None))
        parsed = parse_saved_receipt(many, lenient=True)
        self.assertEqual(len(parsed["tasks"]), 20)
        self.assertTrue(parsed["dropped"])


class YearlessPeriods(Harness):
    def schedule(self, proposal):
        return proposal.get("schedule") or {}

    def test_ar05_live_period_fills_the_year_from_the_reference_day(self):
        source, status, added = self.live("period")
        self.assertEqual((status, added), ("applied", 0))
        first, second = self.store.source(source)["proposals"]
        self.assertEqual((self.schedule(first).get("period_start"), self.schedule(first).get("period_end")),
                         ("2026-12-21", "2026-12-23"))
        self.assertEqual((self.schedule(second).get("period_start"), self.schedule(second).get("period_end")),
                         ("2026-12-28", "2026-12-28"))

    def test_ar05_year_end_range_rolls_into_january(self):
        raw = dict(tasks=[task("동계 특강", None, schedule=dict(period_evidence="12.28~1.3"))])
        source, status, _ = self.run_raw("동계 특강 12.28~1.3", raw)
        self.assertEqual(status, "applied")
        schedule = self.schedule(self.store.source(source)["proposals"][0])
        self.assertEqual((schedule.get("period_start"), schedule.get("period_end")), ("2026-12-28", "2027-01-03"))

    def test_ar05_a_past_range_is_not_moved_to_next_year(self):
        row = CASES["period"]
        source, status, _ = self.run_raw(row["input"], row["raw"], reference="2026-12-30T01:00:00Z", wire=True)
        self.assertEqual(status, "applied")
        for proposal in self.store.source(source)["proposals"]:
            self.assertFalse(self.schedule(proposal).get("period_start"))
        self.assertTrue(self.store.source(source)["proposals"])

    def test_ar05_january_reference_uses_the_same_year(self):
        raw = dict(tasks=[task("개강 준비", None, schedule=dict(period_evidence="1.5~1.9"))])
        source, _, _ = self.run_raw("개강 준비 1.5~1.9", raw, reference="2027-01-02T01:00:00Z")
        schedule = self.schedule(self.store.source(source)["proposals"][0])
        self.assertEqual((schedule.get("period_start"), schedule.get("period_end")), ("2027-01-05", "2027-01-09"))


class MeetingTime(Harness):
    def meeting(self, time="15:00", evidence="3시", text="담주 수요일 3시 학과회의"):
        when = "담주 수요일 " + evidence if evidence in text else "담주 수요일"
        schedule = dict(period_start="2026-12-16", period_end="2026-12-16", period_evidence=when,
                        start_time=time, start_time_evidence=evidence)
        return self.run_raw(text, dict(tasks=[task("학과회의", None, schedule=schedule)]))

    def test_ar06_time_is_kept_on_the_schedule_and_shown(self):
        from schedule_helper.operations import calendar_entries
        from schedule_helper.planning import PlanningStore
        from schedule_helper.task_recommendations import schedule_labels
        source, status, _ = self.meeting()
        self.assertEqual(status, "applied")
        schedule = self.store.source(source)["proposals"][0]["schedule"]
        self.assertEqual((schedule["period_start"], schedule["start_time"]), ("2026-12-16", "15:00"))
        self.assertEqual(self.store.approve(source, [0], {0: None}), 1)
        row = self.store.tasks()[0]
        self.assertEqual(row["period_start"], "2026-12-16")
        self.assertEqual(row["start_time"], "15:00")
        self.assertTrue(any("15:00" in line for line in schedule_labels(row)))
        entries = calendar_entries(self.store, PlanningStore(self.store), 2026, self.store.tasks(), date(2026, 12, 7))
        self.assertTrue(any("15:00" in caption for _, caption, _ in entries["2026-12-16"]))

    def test_ar06_an_ambiguous_hour_follows_the_working_day_rule(self):
        source, _, _ = self.meeting(time="03:00")
        self.assertEqual(self.store.source(source)["proposals"][0]["schedule"]["start_time"], "15:00")

    def test_ar06_an_explicit_morning_marker_is_kept(self):
        source, _, _ = self.meeting(time="10:00", evidence="오전 10시", text="담주 수요일 오전 10시 학과회의")
        self.assertEqual(self.store.source(source)["proposals"][0]["schedule"]["start_time"], "10:00")

    def test_ar06_a_time_missing_from_the_source_is_dropped(self):
        source, status, _ = self.meeting(time="15:00", evidence="3시", text="담주 수요일 학과회의")
        self.assertEqual(status, "applied")
        self.assertNotIn("start_time", self.store.source(source)["proposals"][0].get("schedule") or {})

    def test_ar06_older_schedule_tables_gain_the_column(self):
        source, _, _ = self.meeting()
        db = self.store._connection
        with self.store._write() as write:  # a task_recommendations table as the previous release created it
            write.execute("CREATE TABLE task_recommendations (task_id INTEGER PRIMARY KEY REFERENCES tasks(id) "
                          "ON DELETE CASCADE, source_id INTEGER REFERENCES ai_registration_requests(id), period_start TEXT, "
                          "period_end TEXT, period_evidence TEXT, recommended_start TEXT, recommended_finish TEXT)")
        self.assertEqual(self.store.approve(source, [0], {0: None}), 1)
        self.assertIn("start_time", {row[1] for row in db.execute("PRAGMA table_info(task_recommendations)")})
        self.assertEqual(self.store.tasks()[0]["start_time"], "15:00")


class DuplicateNotices(Harness):
    def test_ar07_same_notice_twice_registers_once(self):
        text = "교무처 공문\n성적 입력 점검표 제출 기한 2027-03-15까지"
        raw = dict(tasks=[task("성적 입력 점검표 제출", "2027-03-15", "기한 2027-03-15까지")])
        _, _, first = self.run_raw(text, raw)
        second_source, status, second = self.run_raw(text, raw)
        self.assertEqual((first, second), (1, 0))
        self.assertEqual(len(self.store.tasks()), 1)
        self.assertEqual(self.store.source(second_source)["state"], "ready")

    def test_ar07_same_title_with_another_deadline_still_registers(self):
        raw = lambda due: dict(tasks=[task("성적 입력 점검표 제출", due, f"기한 {due}까지")])
        self.run_raw("성적 입력 점검표 제출 기한 2027-03-15까지", raw("2027-03-15"))
        _, _, added = self.run_raw("성적 입력 점검표 제출 기한 2027-04-15까지", raw("2027-04-15"))
        self.assertEqual(added, 1)

    def test_ar07_two_live_pastes_of_the_relative_task(self):
        self.live("chat-style")
        _, _, added = self.live("chat-style")
        self.assertEqual(added, 0)
        self.assertEqual(len(self.store.tasks()), 1)


class UndoHistory(Harness):
    def history(self):
        return [tuple(row) for row in self.store._connection.execute("SELECT task_id,title,event FROM task_history")]

    def notice(self):
        return self.run_raw("교무처 공문\n성적 입력 점검표 제출 기한 2027-03-15까지",
                            dict(tasks=[task("성적 입력 점검표 제출", "2027-03-15", "기한 2027-03-15까지")]))

    def test_ar08_undo_removes_the_registration_line(self):
        source, _, added = self.notice()
        self.assertEqual(added, 1)
        self.assertEqual(len(self.history()), 1)
        undo_auto(self.store, source)
        self.assertEqual(self.history(), [])

    def test_ar08_registering_again_leaves_a_single_line(self):
        source, _, _ = self.notice()
        undo_auto(self.store, source)
        self.assertEqual(self.store.approve(source, [0]), 1)
        self.assertEqual([event for _, _, event in self.history()], ["등록"])

    def test_ar08_other_tasks_keep_their_history(self):
        other = self.store.add_manual("다른 업무", "2027-01-05")
        source, _, _ = self.notice()
        undo_auto(self.store, source)
        self.assertEqual([title for _, title, _ in self.history()], ["다른 업무"])
        self.assertTrue(other)


class CapturedNotices(Harness):
    def test_ar09_same_capture_notice_is_a_duplicate_from_the_second_time(self):
        png = (Path(__file__).parent / "fixtures" / "synthetic-sensitive-capture.png").read_bytes()
        raw = dict(tasks=[task("교육 신청 접수", None)],
                   document=dict(number="교무-137", sender="교무처", issued="2026-12-01", evidence="교무-137 교무처"))
        found = []
        for index in range(3):
            source = self.store.create_source("", [("image/png", png)])
            self.assertTrue(self.store.save_receipt(source, json.dumps(raw, ensure_ascii=False), review_mode=1))
            self.assertEqual(self.store.replay_receipt(source), "applied")
            found.append(len(matches(self.store, source)))
            self.assertEqual(self.store.approve(source, [0], {0: None}), 1)
        self.assertEqual(found, [0, 1, 2])

    def test_ar09_a_text_notice_still_needs_matching_headings(self):
        raw = dict(tasks=[task("교육 신청 접수", None)],
                   document=dict(number="교무-137", sender="교무처", issued="2026-12-01", evidence="교무-137 교무처"))
        counts = []
        for _ in range(2):
            source = self.store.create_source("교육 신청 안내 접수 바랍니다")
            self.store.save_receipt(source, json.dumps(raw, ensure_ascii=False), review_mode=1)
            self.store.replay_receipt(source)
            counts.append(len(matches(self.store, source)))
            self.store.approve(source, [0], {0: None})
        self.assertEqual(counts, [0, 0])


class DroppedTimeNotice(Harness):
    def test_ar10_a_dropped_time_is_kept_as_a_notice(self):
        raw = dict(tasks=[task("도착분 제출", "2026-12-18", "2026-12-18까지", due_time="17:00",
                               due_time_evidence="17:00까지", condition="도착분만 인정")])
        source, status, added = self.run_raw("2026-12-18까지 제출. 17:00까지 도착분만 인정", raw)
        self.assertEqual((status, added), ("applied", 0))
        proposal = self.store.source(source)["proposals"][0]
        self.assertIsNone(proposal.get("due_time"))
        self.assertEqual(proposal["dropped_time"], "17:00")
        self.assertEqual(proposal["dropped_time_evidence"], "17:00까지")


class Masking(unittest.TestCase):
    def test_ar11_phone_forms_are_masked_in_every_masking_policy(self):
        from schedule_helper.transmission import prepare
        samples = ("+82 10-1234-5678", "(02) 123-4567", "02)123-4567", "010-1234-5678", "070-1234-5678",
                   "010.1234.5678", "+82-2-123-4567")
        for mode in ("mask", "mask_confirm"):
            for sample in samples:
                with self.subTest(mode=mode, sample=sample):
                    payload, _ = prepare(mode, {"materials": [f"담당 {sample} 문의"]}, confirm=lambda *_: True)
                    self.assertNotIn(sample, str(payload))
                    self.assertIn("[민감정보 가림]", str(payload))

    def test_ar11_dates_and_ordinary_numbers_are_not_masked(self):
        from schedule_helper.transmission import prepare
        text = "제출기한 2027-03-15 17:00, 예산 1,234,000원, 02월 12일, 공문 제12-345호"
        payload, _ = prepare("mask", {"materials": [text]})
        self.assertEqual(payload["materials"][0], text)


class EvidenceOnlyDates(Harness):
    """AR-14: the real model sends date expressions only as quotations; the app computes the dates."""

    def test_ar14_each_grounded_sibling_registers_on_its_own(self):
        from schedule_helper.task_semantics import deadline_note
        source, status, added = self.live("multi-relative-v2")
        self.assertEqual((status, added), ("applied", 2))
        self.assertEqual(self.titles(), {"교무처에 강의계획서 올리기": "2026-12-08", "성적 입력": "2026-12-20"})
        self.assertEqual(self.pending(source), ["학과회의"])
        for row in self.store.tasks():
            self.assertIn("추론한 날짜", deadline_note(row))

    def test_ar14_the_meeting_becomes_a_dated_one_day_schedule_at_15(self):
        source, _, _ = self.live("multi-relative-v2")
        meeting = [p for p in self.store.source(source)["proposals"] if p["title"] == "학과회의"][0]["schedule"]
        self.assertEqual((meeting["period_start"], meeting["period_end"], meeting["start_time"]),
                         ("2026-12-16", "2026-12-16", "15:00"))

    def test_ar14_period_quotes_become_periods(self):
        source, status, added = self.live("period-v2")
        self.assertEqual((status, added), ("applied", 0))
        first, second = self.store.source(source)["proposals"]
        self.assertEqual((first["schedule"]["period_start"], first["schedule"]["period_end"]), ("2026-12-21", "2026-12-23"))
        self.assertEqual((second["schedule"]["period_start"], second["schedule"]["period_end"]), ("2026-12-28", "2026-12-28"))

    def test_ar14_a_single_grounded_period_registers_by_itself(self):
        raw = dict(tasks=[task("동계 계절학기 수강신청", None, schedule=dict(period_evidence="12.21~12.23"))])
        _, status, added = self.run_raw("동계 계절학기 수강신청 12.21~12.23", raw)
        self.assertEqual((status, added), ("applied", 1))
        row = self.store.tasks()[0]
        self.assertEqual((row["period_start"], row["period_end"]), ("2026-12-21", "2026-12-23"))

    def test_ar14_a_single_day_and_slash_range(self):
        for text, title, quote, expected in (("추가 접수 12.28 하루만", "추가 접수", "12.28 하루만", ("2026-12-28", "2026-12-28")),
                                             ("특강 12/21~12/23", "특강", "12/21~12/23", ("2026-12-21", "2026-12-23"))):
            with self.subTest(quote):
                folder = TemporaryDirectory()
                self.addCleanup(folder.cleanup)
                self.store = DesktopStore(Path(folder.name) / "one.sqlite3")
                self.addCleanup(self.store.close)
                self.run_raw(text, dict(tasks=[task(title, None, schedule=dict(period_evidence=quote))]))
                row = self.store.tasks()[0]
                self.assertEqual((row["period_start"], row["period_end"]), expected)

    def test_ar14_relative_weekday_phrases(self):
        from schedule_helper.relative_dates import resolve_relative_period
        today = date(2026, 12, 7)  # Monday
        for quote, expected in (("내일", date(2026, 12, 8)), ("모레", date(2026, 12, 9)),
                                ("이번 주 금요일", date(2026, 12, 11)), ("금주 금요일", date(2026, 12, 11)),
                                ("다음 주 수요일", date(2026, 12, 16)), ("담주 수요일", date(2026, 12, 16)),
                                ("차주 수요일", date(2026, 12, 16))):
            with self.subTest(quote):
                self.assertEqual(resolve_relative_period(quote, today), (expected, expected))

    def test_ar15_a_date_only_in_the_condition_quote_is_computed_by_the_app(self):
        from schedule_helper.task_semantics import deadline_note
        source, status, added = self.live("multi-relative-v3")
        self.assertEqual((status, added), ("applied", 2))
        self.assertEqual(self.titles(), {"교무처에 강의계획서 제출": "2026-12-08", "성적 입력": "2026-12-20"})
        row = [item for item in self.store.tasks() if item["title"] == "성적 입력"][0]
        note = deadline_note(row)
        self.assertIn("추론한 날짜(근거: 12/20 성적입력 마감)", note)
        self.assertEqual(task_plan(self.store, row["id"])["condition"], "")
        self.assertEqual(self.pending(source), ["학과회의"])

    def test_ar15_the_computed_date_is_shown_in_review_when_not_auto_registered(self):
        source, _, added = self.live("multi-relative-v3", mode=0)
        self.assertEqual(added, 0)
        proposal = [p for p in self.store.source(source)["proposals"] if p["title"] == "성적 입력"][0]
        self.assertEqual((proposal["due_date"], proposal["date_status"], proposal["date_evidence"]),
                         ("2026-12-20", "inferred", "12/20 성적입력 마감"))

    def test_ar15_unsafe_condition_quotes_keep_the_condition_and_no_date(self):
        cases = (("12/20 성적입력 마감", "12/20 성적 입력 마감 취소", "성적 입력"),   # not an exact clause of the source
                 ("12/20 성적입력", "12/20 성적입력 마감", "성적 입력"),                  # no deadline cue in the quote
                 ("12/20 12/22 성적입력 마감", "12/20 12/22 성적입력 마감", "성적 입력"),   # two dates
                 ("12/20 회의 마감", "12/20 회의 마감", "성적 입력"),                       # another task
                 ("12/01 성적입력 마감", "12/01 성적입력 마감", "성적 입력"))               # before the reference day
        for text, quote, title in cases:
            with self.subTest(quote):
                folder = TemporaryDirectory()
                self.addCleanup(folder.cleanup)
                self.store = DesktopStore(Path(folder.name) / "q.sqlite3")
                self.addCleanup(self.store.close)
                raw = dict(tasks=[dict(title=title, due_date=None, date_status="none", date_evidence=None, condition=quote)])
                source, _, added = self.run_raw(text, raw)
                proposal = self.store.source(source)["proposals"][0]
                self.assertEqual((added, proposal["due_date"], proposal["date_status"]), (0, None, "none"))

    def test_ar16_an_unreadable_date_whose_evidence_is_the_deadline_clause_is_computed(self):
        from schedule_helper.task_semantics import deadline_note
        source, status, added = self.live("multi-relative-v4")
        self.assertEqual((status, added), ("applied", 2))
        self.assertEqual(self.titles(), {"교무처에 강의계획서 올리기": "2026-12-08", "성적 입력": "2026-12-20"})
        row = [item for item in self.store.tasks() if item["title"] == "성적 입력"][0]
        self.assertIn("추론한 날짜(근거: 12/20 성적입력 마감)", deadline_note(row))
        self.assertEqual(self.pending(source), ["학과회의"])

    def test_ar16_any_undated_status_with_a_clause_quote_gets_the_date_in_review(self):
        for index, (status, field) in enumerate((("none", "condition"), ("unreadable", "date_evidence"),
                                                  ("unreadable", "condition"))):
            with self.subTest(status=status, field=field):
                folder = TemporaryDirectory()
                self.addCleanup(folder.cleanup)
                self.store = DesktopStore(Path(folder.name) / f"u{index}.sqlite3")
                self.addCleanup(self.store.close)
                row = dict(title="성적 입력", due_date=None, date_status=status, date_evidence=None)
                row[field] = "12/20 성적입력 마감"
                source, _, added = self.run_raw("12/20 성적입력 마감이래", dict(tasks=[row]), mode=0)
                proposal = self.store.source(source)["proposals"][0]
                self.assertEqual((added, proposal["due_date"], proposal["date_status"]), (0, "2026-12-20", "inferred"))

    def test_ar16_an_unreadable_date_without_a_computable_clause_stays_unreadable(self):
        row = dict(title="성적 입력", due_date=None, date_status="unreadable", date_evidence="성적입력 마감 즈음")
        source, _, _ = self.run_raw("성적입력 마감 즈음", dict(tasks=[row]), mode=0)
        proposal = self.store.source(source)["proposals"][0]
        self.assertEqual((proposal["due_date"], proposal["date_status"]), (None, "unreadable"))

    def test_ar14_a_quotation_that_is_not_in_the_source_gets_no_dates(self):
        raw = dict(tasks=[task("학과회의", None, schedule=dict(period_evidence="담주 목요일"))])
        source, _, _ = self.run_raw("담주 수요일 3시 학과회의", raw)
        self.assertNotIn("period_start", self.store.source(source)["proposals"][0].get("schedule") or {})


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class QuickInputFlows(Harness):
    @classmethod
    def setUpClass(cls):
        from schedule_helper.desktop import apply_theme
        cls.app = QApplication.instance() or QApplication(["ar", "-platform", "offscreen"])
        apply_theme(cls.app)

    def setUp(self):
        super().setUp()
        self.store.set_setting("ai_engine", "claude-code")

    def analyze(self, text, payload, *, reference=REFERENCE):
        from schedule_helper.qt_input import QuickInput
        ui = QuickInput(self.store)
        self.addCleanup(ui.close)
        ui.show()
        ui.add(text)
        with self.store._write() as db:
            db.execute("UPDATE ai_registration_requests SET created_utc=? WHERE id=?", (reference, ui.source_id))
        raw = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        ui.engine = lambda body, images, cancel=None: raw
        ui.start()
        end = monotonic() + 10
        while (ui.cancel or ui.attempt) and monotonic() < end:
            self.app.processEvents()
            sleep(.01)
        self.app.processEvents()
        return ui

    def test_ar02_result_names_the_task_and_the_inferred_date_and_undo_works(self):
        row = CASES["chat-style"]
        reply = json.loads(row["raw"])  # the Claude Code engine answers without the wire's null placeholders
        reply = dict(tasks=[{key: value for key, value in item.items() if value is not None} for item in reply["tasks"]])
        ui = self.analyze(row["input"], reply)
        self.assertEqual(ui.message.text(), "자동 등록 1건")
        detail = ui.auto_detail.text()
        self.assertIn("연구비 정산 영수증 제출", detail)
        self.assertIn("추론한 날짜", detail)
        self.assertIn("근거", detail)
        self.assertTrue(ui.undo_button.isVisible())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes) as ask:
            ui.undo_registration()
        self.assertIn("연구비 정산 영수증 제출", ask.call_args.args[2])
        self.assertFalse(self.store.tasks())
        self.assertIn("취소했습니다", ui.message.text())

    def test_ar04_partial_response_keeps_ai_working_and_shows_the_notice(self):
        from schedule_helper.command_store import set_review_mode
        set_review_mode(self.store, "confirm")
        rows = [task(f"업무 {i}", f"2027-03-{i % 28 + 1:02d}", f"2027-03-{i % 28 + 1:02d}까지") for i in range(21)]
        ui = self.analyze("\n".join(f"업무 {i} 2027-03-{i % 28 + 1:02d}까지" for i in range(21)), dict(tasks=rows))
        self.assertEqual(ui.results.count(), 20)
        self.assertIn(DROPPED, ui.dropped_notice.text())
        self.assertIsNone(claude.session_block_reason())
        again = self.analyze("서식 제출 2027-03-15까지", dict(tasks=[task("서식 제출", "2027-03-15", "2027-03-15까지")]))
        self.assertIsNone(claude.session_block_reason())
        self.assertEqual(again.results.count(), 1)

    def test_ar04_a_wrong_shape_still_stops_the_session(self):
        self.analyze("공문", '{"tasks":"x"}')
        self.assertIsNotNone(claude.session_block_reason())

    def test_ar10_review_dialog_shows_the_dropped_time_and_its_evidence(self):
        raw = dict(tasks=[task("도착분 제출", "2026-12-18", "2026-12-18까지", due_time="17:00",
                               due_time_evidence="17:00까지", condition="도착분만 인정")])
        ui = self.analyze("2026-12-18까지 제출. 17:00까지 도착분만 인정", raw)
        proposal = self.store.source(ui.source_id)["proposals"][0]
        seen = []

        def close():
            dialog = self.app.activeModalWidget()
            if dialog is None:
                QTimer.singleShot(30, close)
                return
            seen.extend(label.text() for label in dialog.findChildren(QLabel))
            dialog.reject()

        QTimer.singleShot(30, close)
        ui.review_details(proposal, "2026-12-18")
        joined = "\n".join(seen)
        self.assertIn("17:00", joined)
        self.assertIn("17:00까지", joined)
        self.assertIn("제외", joined)

    def test_ar12_closed_quick_inputs_are_released(self):
        from schedule_helper.desktop import Workspace
        from schedule_helper.qt_input import QuickInput
        window = Workspace(self.store)
        self.addCleanup(window.close)
        window.clock.stop()
        for _ in range(4):
            window.open_input()
            self.assertTrue(window.dialog.isVisible())
            window.dialog.reject()
            self.app.processEvents()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.assertLessEqual(len(window.findChildren(QuickInput)), 1)

    def test_ar12_voice_state_connections_do_not_pile_up(self):
        import sys
        import tempfile
        from schedule_helper import qt_voice
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            alias = root / "Microsoft" / "WindowsApps" / "ScheduleHelperKoreanVoice.exe"
            alias.parent.mkdir(parents=True)
            alias.touch()
            executable = root / "ScheduleHelper.exe"
            executable.touch()
            with patch.dict(os.environ, {"LOCALAPPDATA": folder}), patch.object(sys, "platform", "win32"), \
                    patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", str(executable)), \
                    patch.object(qt_voice, "_registered_executable", return_value=str(executable)), \
                    patch.object(qt_voice, "_windows_api", return_value=(object(), object(), object())):
                voice = qt_voice.VoiceInputController(lambda: None)
                self.addCleanup(voice.close)
                dialogs = [QDialog() for _ in range(3)]
                labels = []
                for dialog in dialogs:
                    labels.append(voice.controls(lambda _: None, lambda: True, dialog).findChild(QLabel))
                voice.state.emit("A")
                self.assertEqual([label.text() for label in labels], ["A", "A", "A"])
                dialogs[0].finished.emit(0)
                dialogs[1].finished.emit(0)
                voice.state.emit("B")
                self.assertEqual([label.text() for label in labels], ["A", "A", "B"])


if __name__ == "__main__":
    unittest.main()
