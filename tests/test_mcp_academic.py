"""P2 of docs/design/ACADEMIC-EVENTS.md: the MCP tools for academic events (학사 일정), the instructions and the bulk-task guard."""
from contextlib import closing
import json
import sqlite3

from schedule_helper.academic_events import AcademicEvents
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.mcp_server import INSTRUCTIONS

from test_mcp_server import Base, TODAY

PAGE = "https://plus.cnu.ac.kr/_prog/academic_calendar/?site_dvs_cd=kr&menu_dvs_cd=05020101"
CNU = [
    {"title": "동기방학", "start": "2026-12-21", "end": "2027-02-28", "kind": "학기·방학"},
    {"title": "동계 계절학기", "start": "2026-12-22", "end": "2027-01-14", "kind": "학기·방학"},
    {"title": "기독탄신일", "start": "2026-12-25", "kind": "공휴일·휴업"},
    {"title": "신정", "start": "2027-01-01", "kind": "공휴일·휴업"},
    {"title": "수강신청", "start": "2027-02-09", "end": "2027-02-12", "kind": "수강·등록"},
    {"title": "1학기 개강", "start": "2027-03-02", "kind": "학기·방학"},
]


class AcademicToolBase(Base):
    def events(self):
        with DesktopStore(self.path, product_profile=True) as store:
            return AcademicEvents(store).events()

    def batches(self):
        with closing(sqlite3.connect(self.path)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='command_batches'").fetchone():
                return []
            return db.execute("SELECT summary FROM command_batches ORDER BY id").fetchall()


class InstructionTests(AcademicToolBase):
    def test_ac50_the_instructions_teach_events_versus_tasks(self):
        for phrase in ("업무로 등록하지 말고 add_academic_events", "start와 end를 모두", "법정 공휴일은 앱 달력에 이미", "academic_event_id와 offset_days",
                       "연도가 없는 날짜는 지어내지 말고"):
            self.assertIn(phrase, INSTRUCTIONS)
        initialize = self.rpc("initialize", {"protocolVersion": "2025-06-18", "clientInfo": {"name": "t"}})
        self.assertIn("add_academic_events", initialize["result"]["instructions"])
        tools = {tool["name"]: tool for tool in self.rpc("tools/list")["result"]["tools"]}
        self.assertIn("add_academic_events", tools["add_task"]["description"])
        self.assertIn("add_academic_events", tools["add_tasks"]["description"])
        self.assertIn("한 호출에 함께 보내면 별개의 일정이라 충돌이 아니니", tools["add_academic_events"]["description"])  # a live AI renamed repeats without it
        self.assertEqual(tools["add_academic_events"]["inputSchema"]["properties"]["events"]["maxItems"], 120)
        self.assertEqual(tools["add_academic_events"]["inputSchema"]["properties"]["events"]["items"]["properties"]["kind"]["enum"],
                         ["학기·방학", "공휴일·휴업", "수강·등록", "성적·시험", "행사", "기타"])


class AddEventsTests(AcademicToolBase):
    def test_ac51_a_school_calendar_page_becomes_events_not_tasks(self):
        text = self.ok("add_academic_events", events=CNU, source_url=PAGE)
        self.assertIn("추가 4건 · 갱신 0건 · 변화 없음 0건 · 건너뜀 2건 · 충돌 0건", text)
        self.assertIn("건너뜀: 기독탄신일", text)
        self.assertIn("건너뜀: 신정", text)
        self.assertIn("되돌리려면 undo_last", text)
        rows = self.events()
        self.assertEqual([(e["title"], e["start"], e["end"], e["kind"]) for e in rows],
                         [("동기방학", "2026-12-21", "2027-02-28", "학기·방학"), ("동계 계절학기", "2026-12-22", "2027-01-14", "학기·방학"),
                          ("수강신청", "2027-02-09", "2027-02-12", "수강·등록"), ("1학기 개강", "2027-03-02", None, "학기·방학")])
        self.assertTrue(all(e["source_url"] == PAGE and e["origin"] == "agent" for e in rows))
        self.assertEqual(self.tasks(), [])  # no task was created
        self.assertEqual(len(self.batches()), 1)  # one call, one batch

    def test_ac52_undo_last_takes_the_whole_call_back(self):
        self.ok("add_task", title="기존 업무", due="2026-12-20")
        self.ok("add_academic_events", events=CNU, source_url=PAGE)
        text = self.ok("undo_last")
        self.assertIn("되돌림: 학사 일정 4건 등록", text)
        self.assertIn("되돌린 학사 일정", text)
        self.assertIn("동기방학 12/21~2/28: 등록 취소", text)
        self.assertIn("앱의 학사 일정은 지금 모두 0건", text)
        self.assertEqual(self.events(), [])
        self.assertEqual([t["title"] for t in self.tasks()], ["기존 업무"])
        self.assertIn("되돌림: 업무 1건 등록", self.ok("undo_last"))

    def test_ac53_the_same_page_again_changes_nothing_and_writes_no_batch(self):
        self.ok("add_academic_events", events=CNU)
        count = len(self.batches())
        text = self.ok("add_academic_events", events=CNU)
        self.assertIn("추가 0건 · 갱신 0건 · 변화 없음 4건 · 건너뜀 2건", text)
        self.assertIn("바뀐 것이 없습니다", text)
        self.assertEqual(len(self.batches()), count)
        self.assertEqual(len(self.events()), 4)

    def test_ac54_updates_conflicts_and_the_users_own_edits(self):
        self.ok("add_academic_events", events=[CNU[0], CNU[4]])
        changed = self.ok("add_academic_events", events=[{**CNU[0], "end": "2027-03-01"}])
        self.assertIn("갱신 1건", changed)
        self.assertEqual(self.events()[0]["end"], "2027-03-01")
        conflict = self.ok("add_academic_events", events=[{**CNU[0], "start": "2026-12-22"}])
        self.assertIn("충돌 1건", conflict)
        self.assertIn("update_academic_event", conflict)
        self.assertEqual(len(self.events()), 2)
        with DesktopStore(self.path, product_profile=True) as store:  # the user edits it in the app
            AcademicEvents(store).update(self.events()[0]["id"], memo="사용자 메모")
        kept = self.ok("add_academic_events", events=[{**CNU[0], "end": "2027-02-28"}])
        self.assertIn("덮어쓰지 않음", kept)
        self.assertEqual(self.events()[0]["end"], "2027-03-01")

    def test_ac55_validation_messages_are_short_korean_and_nothing_is_half_written(self):
        self.fails("add_academic_events", "events[1]: 종료일", events=[CNU[0], {"title": "역순", "start": "2027-01-10", "end": "2027-01-01"}])
        self.fails("add_academic_events", "events[0].start", events=[{"title": "연도 이상", "start": "2099-01-01"}])
        self.fails("add_academic_events", "YYYY-MM-DD", events=[{"title": "형식", "start": "12월 21일"}])
        self.fails("add_academic_events", "kind", events=[{"title": "종류", "start": "2027-01-01", "kind": "휴가"}])
        self.fails("add_academic_events", "한 번에 120건", events=[{"title": f"일정 {i}", "start": "2027-01-01"} for i in range(121)])
        self.fails("add_academic_events", "최대 366일", events=[{"title": "길다", "start": "2027-01-01", "end": "2028-01-05"}])
        self.assertEqual(self.events(), [])
        self.assertEqual(self.batches(), [])

    def test_ac56_a_hundred_and_twenty_in_one_call_and_dry_run(self):
        events = [{"title": f"학사 행사 {i}", "start": "2027-04-01" if i % 2 else "2027-04-02", "kind": "행사"} for i in range(120)]
        events = [{**event, "start": f"2027-{1 + i // 28 % 12:02d}-{1 + i % 28:02d}"} for i, event in enumerate(events)]
        preview = self.ok("add_academic_events", events=events, dry_run=True)
        self.assertIn("미리보기(저장하지 않음) · 추가 120건", preview)
        self.assertEqual(self.events(), [])
        self.assertEqual(self.batches(), [])
        self.assertIn("추가 120건", self.ok("add_academic_events", events=events))
        self.assertEqual(len(self.events()), 120)
        self.ok("undo_last")
        self.assertEqual(self.events(), [])

    def test_ac57_a_closure_on_a_working_day_is_kept_and_a_holiday_week_is_skipped(self):
        text = self.ok("add_academic_events", events=[
            {"title": "개교기념일", "start": "2027-05-20", "kind": "공휴일·휴업"},
            {"title": "설날 연휴", "start": "2027-02-06", "end": "2027-02-09", "kind": "공휴일·휴업"},
        ])
        self.assertIn("추가 1건", text)
        self.assertIn("건너뜀: 설날 연휴", text)
        self.assertEqual([e["title"] for e in self.events()], ["개교기념일"])


class ReadAndEditTests(AcademicToolBase):
    def setUp(self):
        super().setUp()
        self.ok("add_academic_events", events=[
            *CNU[:2], CNU[4], {"title": "겨울 특강", "start": "2026-12-01", "end": "2026-12-31", "kind": "행사"},
            {"title": "기말고사", "start": "2026-12-14", "end": "2026-12-18", "kind": "성적·시험"}])

    def test_ac60_list_defaults_to_the_next_year_and_marks_what_is_running(self):
        data = self.data("list_academic_events")
        self.assertEqual((data["from"], data["to"]), ("2026-12-08", "2027-12-08"))
        by_title = {e["title"]: e for e in data["events"]}
        self.assertEqual(by_title["겨울 특강"]["ongoing"], True)
        self.assertEqual(by_title["겨울 특강"]["days_left"], 23)
        self.assertEqual(by_title["동기방학"]["starts_in_days"], 13)
        self.assertEqual(by_title["동기방학"]["days"], 70)
        self.assertEqual(by_title["동기방학"]["end"], "2027-02-28")
        self.assertEqual(data["count"], 5)
        self.assertEqual([e["title"] for e in data["events"]][:2], ["겨울 특강", "기말고사"])

    def test_ac61_filters(self):
        self.assertEqual([e["title"] for e in self.data("list_academic_events", **{"from": "2027-02-10", "to": "2027-02-10"})["events"]],
                         ["동기방학", "수강신청"])
        self.assertEqual([e["title"] for e in self.data("list_academic_events", kind="성적·시험")["events"]], ["기말고사"])
        self.assertEqual([e["title"] for e in self.data("list_academic_events", query="계절")["events"]], ["동계 계절학기"])
        self.assertEqual(self.data("list_academic_events", limit=2)["count"], 5)
        self.assertEqual(len(self.data("list_academic_events", limit=2)["events"]), 2)
        self.fails("list_academic_events", "범위가 거꾸로", **{"from": "2027-03-01", "to": "2027-01-01"})

    def test_ac62_today_briefing_lists_running_and_starting_events(self):
        briefing = self.data("today_briefing")
        self.assertEqual([e["title"] for e in briefing["academic_today"]], ["겨울 특강"])
        self.assertEqual([e["title"] for e in briefing["academic_this_week"]], ["기말고사"])
        self.ok("add_academic_events", events=[{"title": "종강", "start": "2026-12-12", "kind": "학기·방학"}])
        self.assertEqual([e["title"] for e in self.data("today_briefing")["academic_this_week"]], ["종강", "기말고사"])

    def test_ac63_update_moves_the_start_and_reports_the_review(self):
        ident = next(e["id"] for e in self.events() if e["title"] == "기말고사")
        task = self.ok("add_task", title="기말고사 감독 배정표 제출", due="2026-12-10")
        self.assertIn("기말고사", task)
        text = self.ok("update_academic_event", event_id=ident, start="2026-12-15", end="2026-12-19")
        self.assertIn("수정함: #", text)
        self.assertIn("12/15~12/19", text)
        self.assertIn("확인함에서", text)
        self.assertIn("검토 대기 1건", text)
        self.ok("update_academic_event", event_id=ident, end="")
        self.assertIsNone(next(e for e in self.events() if e["id"] == ident)["end"])
        self.assertIn("바뀐 것이 없습니다", self.ok("update_academic_event", event_id=ident, end=""))
        self.fails("update_academic_event", "하나 이상", event_id=ident)
        self.fails("update_academic_event", "찾을 수 없습니다", event_id=9999, memo="x")
        self.ok("undo_last")  # the call that cleared the period
        self.assertEqual(next(e for e in self.events() if e["id"] == ident)["end"], "2026-12-19")
        self.ok("undo_last")  # the move
        self.assertEqual(next((e["start"], e["end"]) for e in self.events() if e["id"] == ident), ("2026-12-14", "2026-12-18"))

    def test_ac64_delete_keeps_dependents_and_undo_restores_the_same_numbers(self):
        events = {e["title"]: e["id"] for e in self.events()}
        task = self.ok("add_task", title="수강신청 안내", academic_event_id=events["수강신청"], offset_days=-3)
        self.assertIn("학사 일정", task)
        text = self.ok("delete_academic_events", event_ids=[events["겨울 특강"], events["수강신청"], 9999])
        self.assertIn("삭제 1건 · 삭제하지 않음 1건 · 없는 번호 1건", text)
        self.assertIn("기준으로 삼은 업무 1건", text)
        self.assertEqual("겨울 특강" in [e["title"] for e in self.events()], False)
        restored = self.ok("undo_last")
        self.assertIn("삭제 취소(다시 살아남)", restored)
        self.assertEqual({e["title"]: e["id"] for e in self.events()}, events)


class PreparationTaskTests(AcademicToolBase):
    def setUp(self):
        super().setUp()
        self.ok("add_academic_events", events=[
            {"title": "1학기 개강", "start": "2027-03-02", "kind": "학기·방학"},
            {"title": "동기방학", "start": "2026-12-21", "end": "2027-02-28", "kind": "학기·방학"}])
        self.opening = next(e["id"] for e in self.events() if e["title"] == "1학기 개강")
        self.winter = next(e["id"] for e in self.events() if e["title"] == "동기방학")

    def task(self, title):
        return next(t for t in self.tasks() if t["title"] == title)

    def link(self, task_id):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT event_id FROM task_academic_anchors WHERE task_id=?", (task_id,)).fetchone(), db.execute(
                "SELECT lead_days FROM task_plan WHERE task_id=?", (task_id,)).fetchone()

    def test_ac70_default_is_three_calendar_days_before_the_start_and_a_holiday_moves_it_earlier(self):
        text = self.ok("add_task", title="개강 안내 발송", academic_event_id=self.opening)
        task = self.task("개강 안내 발송")
        self.assertEqual(task["due"], "2027-02-26")  # 02-27 is a Saturday: the working day before
        self.assertIn("마감 2027-02-26", text)
        self.assertEqual(self.link(task["id"]), ((self.opening,), (1,)))
        self.assertIn("준비", task["memo"])
        self.assertIn("1학기 개강", task["memo"])

    def test_ac71_workday_units_and_the_end_day_basis(self):
        self.ok("add_task", title="근무일 기준", academic_event_id=self.opening, offset_days=-3, offset_units="workday")
        self.assertEqual(self.task("근무일 기준")["due"], "2027-02-24")  # 3 working days before Tue 03-02 (03-01 is a holiday)
        self.ok("add_task", title="방학 끝나기 전", academic_event_id=self.winter, offset_days=-7, offset_from="end")
        self.assertEqual(self.task("방학 끝나기 전")["due"], "2027-02-19")  # 02-21 is a Sunday... 7 days before 02-28 is Sunday 02-21
        self.ok("add_task", title="방학 시작 후 점검", academic_event_id=self.winter, offset_days=2)
        self.assertEqual(self.task("방학 시작 후 점검")["due"], "2026-12-23")

    def test_ac72_an_explicit_due_wins_and_the_event_link_stays(self):
        self.ok("add_task", title="직접 마감", due="2027-02-15", academic_event_id=self.opening)
        task = self.task("직접 마감")
        self.assertEqual(task["due"], "2027-02-15")
        self.assertEqual(self.link(task["id"])[0], (self.opening,))

    def test_ac73_errors(self):
        self.fails("add_task", "찾을 수 없습니다", title="없는 일정", academic_event_id=999)
        self.fails("add_task", "academic_event_id와 함께", title="오프셋만", offset_days=-3)
        self.fails("add_task", "offset_days는 -366", title="너무 멀다", academic_event_id=self.opening, offset_days=400)
        self.assertEqual(self.tasks(), [])

    def test_ac74_undo_removes_the_task_and_its_link(self):
        self.ok("add_task", title="개강 안내 발송", academic_event_id=self.opening)
        self.assertIn("등록 취소", self.ok("undo_last"))
        self.assertEqual(self.tasks(), [])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM task_academic_anchors").fetchone()[0], 0)
        self.assertEqual(len(self.events()), 2)

    def test_ac76_a_preparation_task_with_a_source_text_is_tied_to_the_event_too(self):
        self.ok("add_task", title="공문 근거 업무", academic_event_id=self.opening, source_text="개강 준비 공문 본문")
        task = self.task("공문 근거 업무")
        self.assertEqual(task["due"], "2027-02-26")
        self.assertEqual(self.link(task["id"]), ((self.opening,), (1,)))
        self.ok("undo_last")
        self.assertEqual(self.tasks(), [])

    def test_ac75_the_calendar_shows_the_recommended_start_on_the_due_day(self):
        from datetime import date

        from schedule_helper.operations import calendar_entries
        from schedule_helper.planning import PlanningStore

        self.ok("add_task", title="개강 안내 발송", academic_event_id=self.opening)
        with DesktopStore(self.path, product_profile=True) as store:
            entries = calendar_entries(store, PlanningStore(store), 2027, store.tasks(), date(2026, 12, 10),
                                       span=(date(2027, 2, 1), date(2027, 3, 31)))
        self.assertIn(("권장 착수", "개강 안내 발송"), [(kind, caption) for kind, caption, _ in entries["2027-02-26"]])


    def test_ac77_an_end_day_basis_task_follows_the_events_last_day_and_the_registration_undo_forgets_it(self):
        from datetime import date

        from schedule_helper.operations import calendar_entries
        from schedule_helper.planning import PlanningStore

        self.ok("add_task", title="방학 끝나기 전", academic_event_id=self.winter, offset_days=-7, offset_from="end")
        task = self.task("방학 끝나기 전")
        with DesktopStore(self.path, product_profile=True) as store:
            self.assertEqual(store.get_setting(f"academic_edge:{task['id']}"), "end")
            entries = calendar_entries(store, PlanningStore(store), 2027, store.tasks(), date(2026, 12, 10),
                                       span=(date(2027, 1, 1), date(2027, 3, 31)))
            starts = [day for day, rows in entries.items() for kind, _, ident in rows if kind == "권장 착수" and ident == task["id"]]
            self.assertEqual(starts, ["2027-02-19"])  # counted from the last day, not the first
        self.ok("add_task", title="방학 시작 전 점검", academic_event_id=self.winter, offset_days=-2)
        with DesktopStore(self.path, product_profile=True) as store:
            self.assertIsNone(store.get_setting(f"academic_edge:{self.task('방학 시작 전 점검')['id']}"))  # start basis: no setting
        self.ok("undo_last")
        self.ok("undo_last")
        with DesktopStore(self.path, product_profile=True) as store:
            self.assertIsNone(store.get_setting(f"academic_edge:{task['id']}"))


class BulkGuardTests(AcademicToolBase):
    def titles(self, count, words=("방학", "개강", "종강", "수강신청", "휴업", "공휴일", "고사", "졸업식", "성적입력", "휴학")):
        return [words[i % len(words)] + f" {i}" for i in range(count)]

    def test_ac80_eight_or_more_school_calendar_items_with_a_source_page_are_refused(self):
        tasks = [{"title": title, "due": f"2027-01-{i + 1:02d}", "note": PAGE} for i, title in enumerate(self.titles(9))]
        text = self.fails("add_tasks", "add_academic_events로 등록하세요", tasks=tasks)
        self.assertIn("학사일정으로 보이는 항목 9건", text)
        self.assertIn("confirm_tasks=true", text)
        self.assertEqual(self.tasks(), [])

    def test_ac81_distinct_due_days_alone_also_trip_the_guard_and_confirm_goes_through(self):
        tasks = [{"title": title, "due": f"2027-01-{i + 1:02d}"} for i, title in enumerate(self.titles(8))]
        self.fails("add_tasks", "학사일정으로 보이는 항목 8건", tasks=tasks)
        self.assertIn("등록함 8건", self.ok("add_tasks", tasks=tasks, confirm_tasks=True))
        self.assertEqual(len(self.tasks()), 8)

    def test_ac82_ordinary_bulk_registrations_are_not_blocked(self):
        seven = [{"title": title, "due": f"2027-01-{i + 1:02d}", "note": PAGE} for i, title in enumerate(self.titles(7))]
        self.assertIn("등록함 7건", self.ok("add_tasks", tasks=seven))  # fewer than eight
        work = [{"title": f"보고서 {i}번 작성", "due": f"2027-02-{i + 1:02d}"} for i in range(10)]
        self.assertIn("등록함 10건", self.ok("add_tasks", tasks=work))  # not calendar words
        same_day = [{"title": title, "due": "2027-03-05"} for title in self.titles(8, ("수강신청 안내문 발송", "개강 준비 점검"))]
        self.assertIn("등록함", self.ok("add_tasks", tasks=same_day))  # calendar words, but neither a source page nor distinct days

    def test_ac83_known_event_names_count_as_calendar_words(self):
        self.ok("add_academic_events", events=[{"title": f"학교 고유 일정{i}", "start": f"2027-05-{i + 1:02d}"} for i in range(8)])
        tasks = [{"title": f"학교 고유 일정{i}", "due": f"2027-06-{i + 1:02d}"} for i in range(8)]
        self.fails("add_tasks", "학사일정으로 보이는 항목 8건", tasks=tasks)


class CrossProcessTests(AcademicToolBase):
    def test_ac90_a_real_server_process_registers_and_undoes_events(self):
        from test_mcp_server import SubprocessTests

        runner = SubprocessTests("run_server")
        runner.path = self.path
        request = lambda i, name, arguments: json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call",  # noqa: E731
                                                          "params": {"name": name, "arguments": arguments}}, ensure_ascii=False) + "\n"
        code, replies, _ = runner.run_server([request(1, "add_academic_events", {"events": CNU, "source_url": PAGE}),
                                              request(2, "list_academic_events", {"from": "2026-12-01", "to": "2027-12-31"}),
                                              request(3, "undo_last", {})])
        self.assertEqual(code, 0)
        self.assertIn("추가 4건", replies[0]["result"]["content"][0]["text"])
        self.assertEqual(json.loads(replies[1]["result"]["content"][0]["text"])["count"], 4)
        self.assertIn("되돌림", replies[2]["result"]["content"][0]["text"])
        self.assertEqual(self.events(), [])
