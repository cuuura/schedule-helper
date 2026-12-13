"""MCP server (docs/qa/MCP-SERVER.md): protocol, every tool, agent history and undo, refresh notice, stdout cleanliness."""
from contextlib import closing
from datetime import date
import base64
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from unittest import TestCase, mock, skipIf

import legacy_ai_fixtures
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.mcp_server import McpServer, TOOLS

try:
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover
    QApplication = None

REPO = Path(__file__).resolve().parents[1]
PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 64
TODAY = date(2026, 12, 8)  # a Tuesday


class Base(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.path = self.root / "schedule.db"
        DesktopStore(self.path, product_profile=True).close()
        self.refreshes = []
        self.server = McpServer(self.path, today=lambda: TODAY, notify=lambda: self.refreshes.append(1))
        self._ids = 0

    def rpc(self, method, params=None, *, server=None):
        self._ids += 1
        return (server or self.server).handle({"jsonrpc": "2.0", "id": self._ids, "method": method, "params": params or {}})

    def call(self, name, **arguments):
        response = self.rpc("tools/call", {"name": name, "arguments": arguments})
        return response["result"]

    def text(self, name, **arguments):
        result = self.call(name, **arguments)
        return result["content"][0]["text"], bool(result.get("isError"))

    def ok(self, name, **arguments):
        text, error = self.text(name, **arguments)
        self.assertFalse(error, text)
        return text

    def fails(self, name, expected, **arguments):
        text, error = self.text(name, **arguments)
        self.assertTrue(error, text)
        self.assertIn(expected, text)
        return text

    def data(self, name, **arguments):
        return json.loads(self.ok(name, **arguments))

    def tasks(self):
        with DesktopStore(self.path, product_profile=True) as store:
            return store.tasks()

    def actors(self):
        with closing(sqlite3.connect(self.path)) as db:
            return [row[0] for row in db.execute("SELECT actor FROM change_transactions ORDER BY id")]


class ProtocolTests(Base):
    def test_initialize_echoes_a_supported_version_and_describes_the_server(self):
        result = self.rpc("initialize", {"protocolVersion": "2025-03-26", "clientInfo": {"name": "claude-ai", "version": "9"}})["result"]
        self.assertEqual(result["protocolVersion"], "2025-03-26")
        self.assertEqual(result["capabilities"], {"tools": {}})
        self.assertEqual(result["serverInfo"]["name"], "schedule-helper")
        self.assertIn("today_briefing", result["instructions"])
        self.assertIn("YYYY-MM-DD", result["instructions"])
        self.assertEqual(self.rpc("initialize", {"protocolVersion": "1999-01-01"})["result"]["protocolVersion"], "2025-06-18")

    def test_initialize_records_the_last_connected_client(self):
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "clientInfo": {"name": "codex-mcp-client", "version": "0.174"}})
        with DesktopStore(self.path, product_profile=True) as store:
            saved = json.loads(store.get_setting("agent.last_client"))
        self.assertEqual((saved["name"], saved["version"]), ("codex-mcp-client", "0.174"))
        self.assertTrue(saved["at"])

    def test_a_tool_call_records_last_tool_call_but_initialize_alone_does_not(self):
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "clientInfo": {"name": "codex-mcp-client", "version": "0.174"}})
        with DesktopStore(self.path, product_profile=True) as store:
            self.assertIsNone(store.get_setting("agent.last_tool_call"))
            self.assertTrue(store.get_setting("agent.last_client"))
        self.ok("today_briefing")
        with DesktopStore(self.path, product_profile=True) as store:
            saved = json.loads(store.get_setting("agent.last_tool_call"))
        self.assertEqual((saved["name"], saved["version"], saved["tool"]), ("codex-mcp-client", "0.174", "today_briefing"))
        from datetime import datetime
        self.assertEqual(datetime.fromisoformat(saved["at"]).utcoffset().total_seconds(), 0)
        self.ok("list_tasks")
        with DesktopStore(self.path, product_profile=True) as store:
            self.assertEqual(json.loads(store.get_setting("agent.last_tool_call"))["tool"], "list_tasks")

    def test_self_check_client_never_records_a_tool_call_and_tools_list_is_not_a_call(self):
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "clientInfo": {"name": "schedule-helper-selfcheck", "version": "1"}})
        self.rpc("tools/list")
        self.ok("today_briefing")
        with DesktopStore(self.path, product_profile=True) as store:
            self.assertIsNone(store.get_setting("agent.last_tool_call"))
            self.assertIsNone(store.get_setting("agent.last_client"))
        server = McpServer(self.path, today=lambda: TODAY, notify=lambda: None)
        self.rpc("tools/list", server=server)
        self.rpc("tools/call", {"name": "today_briefing", "arguments": {}}, server=server)  # no initialize at all
        with DesktopStore(self.path, product_profile=True) as store:
            self.assertEqual(json.loads(store.get_setting("agent.last_tool_call"))["name"], "")

    def test_failed_calls_and_unknown_tools_do_not_record_a_tool_call(self):
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "clientInfo": {"name": "claude-ai", "version": "1"}})
        self.fails("get_task", "찾을 수 없습니다", task_id=999)
        self.assertIn("error", self.rpc("tools/call", {"name": "nope", "arguments": {}}))
        with DesktopStore(self.path, product_profile=True) as store:
            self.assertIsNone(store.get_setting("agent.last_tool_call"))

    def test_tool_call_without_a_database_creates_nothing(self):
        missing = self.root / "never" / "schedule.db"
        server = McpServer(missing, notify=lambda: None)
        server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"clientInfo": {"name": "claude-ai"}}})
        server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "today_briefing", "arguments": {}}})
        self.assertFalse(missing.exists() or missing.parent.exists())

    def test_initialize_without_a_database_creates_nothing(self):
        missing = self.root / "never" / "schedule.db"
        server = McpServer(missing, notify=lambda: None)
        self.assertEqual(server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})["result"]["serverInfo"]["name"],
                         "schedule-helper")
        self.assertFalse(missing.exists() or missing.parent.exists())

    def test_notifications_get_no_reply_and_unknown_methods_get_32601(self):
        self.assertIsNone(self.server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertIsNone(self.server.handle({"jsonrpc": "2.0", "method": "notifications/whatever", "params": {"a": 1}}))
        self.assertEqual(self.rpc("server/discover")["error"]["code"], -32601)
        self.assertEqual(self.rpc("resources/list")["error"]["code"], -32601)
        self.assertEqual(self.rpc("ping")["result"], {})

    def test_bad_json_and_bad_requests_keep_the_loop_alive(self):
        self.assertEqual(self.server.handle_line("{not json")["error"]["code"], -32700)
        self.assertIsNone(self.server.handle_line("   "))
        self.assertEqual(self.server.handle_line("[1]")[0]["error"]["code"], -32600)
        self.assertEqual(self.server.handle_line('"text"')["error"]["code"], -32600)
        self.assertEqual(self.rpc("tools/call", {"name": "no_such_tool"})["error"]["code"], -32602)

    def test_tool_list_is_strict_and_in_korean(self):
        tools = {tool["name"]: tool for tool in self.rpc("tools/list")["result"]["tools"]}
        self.assertEqual(set(tools), {"today_briefing", "list_tasks", "get_task", "add_task", "add_tasks", "update_task", "set_status",
                                      "list_categories", "set_categories", "list_habits", "set_habits", "undo_last", "list_inbox",
                                      "read_inbox_item", "file_inbox_item", "list_academic_events", "add_academic_events",
                                      "update_academic_event", "delete_academic_events", "add_annual_observations"})
        self.assertEqual(len(TOOLS), 20)
        # The connection self-check and the .mcpb manifest count agent_registration.MCP_TOOLS: keep both lists equal.
        from schedule_helper.agent_registration import MCP_TOOLS
        self.assertEqual(sorted(name for name, _ in MCP_TOOLS), sorted(tool["name"] for tool in TOOLS))
        self.assertNotIn("delete_task", tools)
        self.assertNotIn("delete_category", tools)

        def strict(schema):
            if schema.get("type") == "object":
                self.assertIs(schema["additionalProperties"], False)
                [strict(value) for value in schema["properties"].values()]
            if schema.get("type") == "array":
                strict(schema["items"])

        for tool in TOOLS:
            strict(tool["inputSchema"])
            self.assertTrue(any("가" <= char <= "힣" for char in tool["description"]), tool["name"])

    def test_wrong_arguments_are_tool_errors_with_korean_hints(self):
        self.fails("get_task", "task_id", task_id="1")
        self.fails("get_task", "task_id")  # missing
        self.fails("add_task", "알 수 없는 항목", title="a", color="red")
        self.fails("set_status", "다음 중 하나", task_id=1, status="done")
        self.fails("add_tasks", "최소 1건", tasks=[])

    def test_null_options_are_treated_as_absent(self):
        self.ok("add_task", title="null 허용", due=None, due_time=None, category=None, note=None)
        self.assertEqual(self.tasks()[0]["due"], None)


class SubprocessTests(Base):
    def run_server(self, lines, *, args=None, env=None):
        process = subprocess.Popen([sys.executable, "-m", "schedule_helper.mcp_server", *(["--db", str(self.path)] if args is None else args)],
                                   cwd=REPO, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   env={**os.environ, **(env or {})})
        out, err = process.communicate(b"".join(line if isinstance(line, bytes) else line.encode("utf-8") for line in lines), timeout=60)
        return process.returncode, [json.loads(line) for line in out.decode("utf-8").splitlines()], err.decode("utf-8", "replace")

    def test_stdout_carries_only_protocol_messages_and_the_loop_survives_bad_input(self):
        request = lambda i, m, p=None: json.dumps({"jsonrpc": "2.0", "id": i, "method": m, "params": p or {}}, ensure_ascii=False) + "\n"  # noqa: E731
        code, replies, _ = self.run_server([
            request(1, "initialize", {"protocolVersion": "2025-06-18", "clientInfo": {"name": "t"}}),
            '{"jsonrpc":"2.0","method":"notifications/initialized"}\n', "not json\n", b"\xff\xfe\n",
            request(2, "server/discover"), "\n",
            request(3, "tools/call", {"name": "add_task", "arguments": {"title": "한글 제목", "due": "2026-12-18", "due_time": "17:00"}}),
            request(4, "tools/call", {"name": "list_tasks", "arguments": {}}),
        ])
        self.assertEqual(code, 0)
        self.assertEqual([reply.get("id") for reply in replies], [1, None, None, 2, 3, 4])
        self.assertEqual(replies[1]["error"]["code"], -32700)
        self.assertEqual(replies[3]["error"]["code"], -32601)
        self.assertIn("한글 제목", replies[5]["result"]["content"][0]["text"])
        self.assertEqual([t["title"] for t in self.tasks()], ["한글 제목"])

    def test_stray_prints_never_reach_stdout_and_qt_is_not_imported(self):
        code = ("import sys,io,json;from schedule_helper import mcp_server as m;"
                "r=io.BytesIO(json.dumps({'jsonrpc':'2.0','id':1,'method':'ping'}).encode()+b'\\n');w=io.BytesIO();"
                "print('STRAY');m.serve(m.McpServer(sys.argv[1]),r,w);print('qt' if 'PySide6' in sys.modules else 'noqt',file=sys.stderr);"
                "sys.stdout.write(w.getvalue().decode())")
        done = subprocess.run([sys.executable, "-c", code, str(self.path)], cwd=REPO, capture_output=True, timeout=60)
        self.assertEqual(done.stdout.decode().splitlines()[1:], ['{"jsonrpc":"2.0","id":1,"result":{}}'])
        self.assertIn("noqt", done.stderr.decode())
        main = subprocess.run([sys.executable, "-c",
                               "import sys;sys.argv=['x','--mcp','--db',sys.argv[1]];from schedule_helper_app import run;"
                               "code=run();sys.stderr.write('qt' if 'PySide6' in sys.modules else 'noqt')", str(self.path)],
                              cwd=REPO, input=b"", capture_output=True, timeout=60)
        self.assertEqual(main.stdout, b"")
        self.assertTrue(main.stderr.decode().endswith("noqt"))

    def test_missing_database_is_a_clear_tool_error_and_no_file_appears(self):
        missing = self.root / "none" / "x.db"
        code, replies, _ = self.run_server([json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                         "params": {"name": "list_tasks", "arguments": {}}}) + "\n"],
                                           args=["--db", str(missing)])
        self.assertTrue(replies[0]["result"]["isError"])
        self.assertIn("업무 비서를 한 번 실행해 주세요", replies[0]["result"]["content"][0]["text"])
        self.assertFalse(missing.parent.exists())

    def test_default_location_follows_the_app_without_creating_anything(self):
        profile = self.root / "appdata"
        code, replies, _ = self.run_server([json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                         "params": {"name": "list_tasks", "arguments": {}}}) + "\n"],
                                           args=[], env={"LOCALAPPDATA": str(profile)})
        self.assertIn("업무 비서를 한 번 실행해 주세요", replies[0]["result"]["content"][0]["text"])
        self.assertFalse(profile.exists())
        default = profile / "ScheduleHelper" / "data" / "schedule.db"
        default.parent.mkdir(parents=True)
        DesktopStore(default, product_profile=True).close()
        _, replies, _ = self.run_server([json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                      "params": {"name": "add_task", "arguments": {"title": "기본 위치"}}}) + "\n"],
                                        args=[], env={"LOCALAPPDATA": str(profile)})
        self.assertNotIn("isError", replies[0]["result"])
        with DesktopStore(default, product_profile=True) as store:
            self.assertEqual([t["title"] for t in store.tasks()], ["기본 위치"])


class ReadToolTests(Base):
    def setUp(self):
        super().setUp()
        with DesktopStore(self.path, product_profile=True) as store:
            store.add_manual("지난 업무", "2026-12-04")
            store.add_manual("오늘 업무", "2026-12-08", due_time="15:00")
            store.add_manual("금요일 업무", "2026-12-11")
            store.add_manual("다음 주 업무", "2026-12-15")
            store.add_manual("마감 없음")
            done = store.add_manual("끝난 업무", "2026-12-01")
            store.set_status(done, "완료")

    def test_today_briefing_groups_open_tasks_by_the_seoul_date(self):
        briefing = self.data("today_briefing")
        self.assertEqual((briefing["today"], briefing["weekday"], briefing["timezone"]), ("2026-12-08", "화요일", "Asia/Seoul"))
        self.assertEqual([t["title"] for t in briefing["overdue"]], ["지난 업무"])
        self.assertEqual([(t["title"], t["due_time"]) for t in briefing["due_today"]], [("오늘 업무", "15:00")])
        self.assertEqual([t["title"] for t in briefing["due_this_week"]], ["금요일 업무"])
        self.assertEqual(briefing["this_week_ends"], "2026-12-13")
        self.assertEqual(briefing["open_without_due_count"], 1)
        self.assertTrue(briefing["categories"])

    def test_list_tasks_filters(self):
        titles = lambda **a: [t["title"] for t in self.data("list_tasks", **a)["tasks"]]  # noqa: E731
        self.assertEqual(titles(), ["지난 업무", "오늘 업무", "금요일 업무", "다음 주 업무", "마감 없음"])
        self.assertEqual(titles(status="완료"), ["끝난 업무"])
        self.assertEqual(len(titles(status="전체")), 6)
        self.assertEqual(titles(due_from="2026-12-08", due_to="2026-12-11"), ["오늘 업무", "금요일 업무"])
        self.assertEqual(titles(query="금요"), ["금요일 업무"])
        self.assertEqual(titles(status="기다리는 중"), [])
        self.fails("list_tasks", "YYYY-MM-DD", due_from="12/8")

    def test_get_task_shows_the_linked_source_text(self):
        self.ok("add_task", title="공문 업무", due="2026-12-18", source_text="붙임 공문 원문입니다.", note="메모")
        task = next(t for t in self.tasks() if t["title"] == "공문 업무")
        info = self.data("get_task", task_id=task["id"])
        self.assertEqual(info["due"], "2026-12-18")
        self.assertEqual(info["note"], "메모")
        self.assertEqual(info["linked_sources"][0]["text"], "붙임 공문 원문입니다.")
        self.fails("get_task", "찾을 수 없습니다", task_id=9999)

    def test_finished_tasks_carry_their_seoul_completion_minute(self):
        with DesktopStore(self.path, product_profile=True) as store:
            done = next(t for t in store.tasks() if t["title"] == "끝난 업무")
            store._connection.execute("UPDATE tasks SET completed_at=? WHERE id=?", ("2026-12-07T23:30:00+00:00", done["id"]))
            store._connection.commit()
        self.assertEqual(self.data("get_task", task_id=done["id"])["completed_at"], "2026-12-08 08:30")
        self.assertEqual(self.data("list_tasks", status="완료")["tasks"][0]["completed_at"], "2026-12-08 08:30")
        self.assertNotIn("completed_at", self.data("list_tasks")["tasks"][0])
        self.assertNotIn("earlier_completions", self.data("get_task", task_id=done["id"]))
        self.ok("set_status", task_id=done["id"], status="할 일")  # reopened: the old minute stays visible to the AI
        info = self.data("get_task", task_id=done["id"])
        self.assertNotIn("completed_at", info)
        self.assertEqual(info["earlier_completions"], ["2026-12-08 08:30"])


class WriteToolTests(Base):
    def test_add_task_stores_every_field_and_logs_actor_agent(self):
        text = self.ok("add_task", title="연구비 영수증 제출", due="2026-12-11", due_time="17:00", category="사업/예산", importance=2,
                       note="원본 영수증 지참")
        task = self.tasks()[0]
        self.assertIn(f"#{task['id']}", text)
        self.assertIn(f"task_ids: [{task['id']}]", text)
        self.assertEqual((task["title"], task["due"], task["due_time"], task["category"], task["importance"], task["memo"]),
                         ("연구비 영수증 제출", "2026-12-11", "17:00", "사업/예산", 2, "원본 영수증 지참"))
        self.assertEqual(self.actors(), ["agent"])
        self.assertEqual(self.refreshes, [1])

    def test_add_task_without_a_date_leaves_it_empty(self):
        self.ok("add_task", title="날짜 없는 업무")
        self.assertIsNone(self.tasks()[0]["due"])

    def test_validation_errors_tell_the_ai_what_to_fix(self):
        self.fails("add_task", "YYYY-MM-DD 형식이어야 합니다", title="a", due="2026. 12. 18.")
        self.fails("add_task", "달력에 없는 날짜", title="a", due="2026-02-30")
        self.fails("add_task", "HH:MM", title="a", due="2026-12-18", due_time="5pm")
        self.fails("add_task", "HH:MM", title="a", due="2026-12-18", due_time="25:00")
        self.fails("add_task", "due(날짜)도 필요", title="a", due_time="17:00")
        self.fails("add_task", "없는 분류", title="a", category="없는 분류")
        self.fails("add_task", "title이 비어", title="   ")
        self.fails("add_task", "200자", title="가" * 201)
        self.fails("add_task", "다음 중 하나", title="a", importance=7)
        self.assertEqual(self.tasks(), [])
        self.assertEqual(self.refreshes, [])

    def test_duplicates_are_not_inserted_and_report_the_existing_task(self):
        self.ok("add_task", title="회의 자료 준비", due="2026-12-10")
        text = self.ok("add_task", title="회의  자료 준비", due="2026-12-10")
        self.assertIn("이미 있어 등록하지 않음", text)
        self.assertIn(f"task_ids: [{self.tasks()[0]['id']}]", text)
        self.assertEqual(len(self.tasks()), 1)
        self.assertEqual(self.actors(), ["agent"])
        self.assertEqual(self.refreshes, [1])  # the duplicate call wrote nothing
        self.ok("add_task", title="회의 자료 준비", due="2026-12-11")  # another day is another task
        self.assertEqual(len(self.tasks()), 2)

    def test_add_tasks_is_checked_as_a_whole_and_one_undo_reverts_all(self):
        self.fails("add_tasks", "tasks[1]", tasks=[{"title": "하나", "due": "2026-12-12"}, {"title": "둘", "due": "내일"}])
        self.assertEqual(self.tasks(), [])
        text = self.ok("add_tasks", tasks=[{"title": "하나", "due": "2026-12-12"}, {"title": "둘", "due": "2026-12-14", "due_time": "09:30"},
                                            {"title": "하나", "due": "2026-12-12"}])
        self.assertIn("등록함 2건", text)
        self.assertIn("이미 있어 등록하지 않음", text)
        self.assertEqual(len(self.tasks()), 2)
        self.assertIn("업무 2건 등록", self.ok("undo_last"))
        self.assertEqual(self.tasks(), [])

    def test_source_text_links_the_original_to_every_task_of_the_call(self):
        self.ok("add_tasks", tasks=[{"title": "제출", "due": "2026-12-18", "source_text": "공문 A"},
                                    {"title": "보고", "due": "2026-12-19", "source_text": "공문 B"}])
        with DesktopStore(self.path, product_profile=True) as store:
            linked = {t["title"]: [s["input"] for s in store.linked_sources(t["id"])] for t in store.tasks()}
        self.assertEqual(linked, {"제출": ["공문 A"], "보고": ["공문 B"]})

    def test_update_task_changes_fields_through_the_details_path(self):
        self.ok("add_task", title="원래 제목", due="2026-12-10", due_time="10:00", category="사업/예산")
        task_id = self.tasks()[0]["id"]
        text = self.ok("update_task", task_id=task_id, title="새 제목", due="2026-12-12", note="바뀐 메모", category="시설/서무")
        self.assertIn("수정함", text)
        task = self.tasks()[0]
        self.assertEqual((task["title"], task["due"], task["due_time"], task["category"], task["memo"]),
                         ("새 제목", "2026-12-12", "10:00", "시설/서무", "바뀐 메모"))
        self.assertEqual(self.actors(), ["agent", "agent"])
        self.assertIn("변경할 내용이 없습니다", self.ok("update_task", task_id=task_id, title="새 제목"))
        self.ok("update_task", task_id=task_id, due="")
        task = self.tasks()[0]
        self.assertEqual((task["due"], task["due_time"]), (None, None))
        self.fails("update_task", "YYYY-MM-DD", task_id=task_id, due="soon")
        self.fails("update_task", "due(날짜)도 필요", task_id=task_id, due_time="09:00")
        self.fails("update_task", "찾을 수 없습니다", task_id=999, title="x")
        self.fails("update_task", "없는 분류", task_id=task_id, category="nope")

    def test_set_status_covers_every_state(self):
        self.ok("add_task", title="상태 업무", due="2026-12-10")
        task_id = self.tasks()[0]["id"]
        for status, stored in (("하는 중", "하는 중"), ("기다리는 중", "기다리는 중"), ("완료", "끝남"), ("할 일", "할 일")):
            self.ok("set_status", task_id=task_id, status=status)
            self.assertEqual(self.tasks()[0]["status"], stored)
        self.assertIn("이미 '할 일' 상태", self.ok("set_status", task_id=task_id, status="할 일"))
        self.fails("set_status", "찾을 수 없습니다", task_id=999, status="완료")
        self.assertEqual(set(self.actors()), {"agent"})

    def test_undo_last_reverts_only_agent_batches(self):
        self.ok("add_task", title="에이전트 업무", due="2026-12-10")
        with DesktopStore(self.path, product_profile=True) as store:
            mine = store.add_manual("내가 만든 업무", "2026-12-09")
            store.set_status(mine, "하는 중")  # a user change after the agent's, recorded with the app's own actor
        self.assertIn("되돌림", self.ok("undo_last"))
        self.assertEqual([t["title"] for t in self.tasks()], ["내가 만든 업무"])
        self.assertEqual(self.tasks()[0]["status"], "하는 중")
        self.fails("undo_last", "되돌릴 AI 변경이 없습니다")

    def test_undo_last_walks_back_one_call_at_a_time(self):
        self.ok("add_task", title="업무", due="2026-12-10")
        task_id = self.tasks()[0]["id"]
        self.ok("update_task", task_id=task_id, due="2026-12-20")
        self.ok("set_status", task_id=task_id, status="완료")
        self.ok("undo_last")
        self.assertEqual((self.tasks()[0]["status"], self.tasks()[0]["due"]), ("할 일", "2026-12-20"))
        self.ok("undo_last")
        self.assertEqual(self.tasks()[0]["due"], "2026-12-10")
        self.ok("undo_last")
        self.assertEqual(self.tasks(), [])
        self.fails("undo_last", "되돌릴 AI 변경이 없습니다")

    def test_undo_last_refuses_when_the_task_changed_since(self):
        self.ok("add_task", title="업무", due="2026-12-10")
        task_id = self.tasks()[0]["id"]
        self.ok("set_status", task_id=task_id, status="하는 중")
        with DesktopStore(self.path, product_profile=True) as store:
            store.set_status(task_id, "완료")  # the user finished it in the app afterwards
        self.fails("undo_last", "되돌리지 못했습니다")
        self.assertEqual(self.tasks()[0]["status"], "끝남")

    def test_changes_appear_in_the_apps_history(self):
        from schedule_helper.command_store import CommandService

        self.ok("add_task", title="기록 업무", due="2026-12-10")
        self.ok("set_status", task_id=self.tasks()[0]["id"], status="완료")
        with DesktopStore(self.path, product_profile=True) as store:
            history = CommandService(store).task_change_history()
            self.assertEqual([row["event"] for row in history], ["AI 앱: 업무 #1 완료", "AI 앱: 업무 1건 등록"])
            self.assertEqual(CommandService(store).last_applied()["summary"], "AI 앱: 업무 #1 완료")

    def test_refresh_notice_goes_out_after_writes_and_a_failure_is_ignored(self):
        self.ok("today_briefing")
        self.ok("list_tasks")
        self.assertEqual(self.refreshes, [])
        self.ok("add_task", title="알림 업무")
        self.assertEqual(self.refreshes, [1])
        server = McpServer(self.path, today=lambda: TODAY, notify=mock.Mock(side_effect=OSError("pipe closed")))
        self.assertFalse(server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                        "params": {"name": "add_task", "arguments": {"title": "실패해도 등록"}}})["result"].get("isError"))
        self.assertEqual(len(self.tasks()), 2)

    def test_default_notifier_survives_a_missing_app(self):
        server = McpServer(self.path, today=lambda: TODAY)
        with mock.patch("schedule_helper.instance_pipe.send_message", return_value=False) as send:
            server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "add_task", "arguments": {"title": "앱 없음"}}})
        send.assert_called_once()
        self.assertEqual(send.call_args.args[1], b"refresh\n")
        self.assertTrue(send.call_args.args[0].startswith("ScheduleHelper-"))


class InboxToolTests(Base):
    def source(self, text="공문 본문", images=()):
        with DesktopStore(self.path, product_profile=True) as store:
            return store.create_source(text, images)

    def test_list_and_read_the_inbox_with_images(self):
        first = self.source("첫 번째 원문", [("image/png", PNG)])
        second = self.source("두 번째 원문")
        listed = self.data("list_inbox")
        self.assertEqual([item["source_id"] for item in listed["items"]], [second, first])
        self.assertEqual(listed["items"][1]["images"], 1)
        result = self.call("read_inbox_item", source_id=first)
        self.assertEqual(json.loads(result["content"][0]["text"])["text"], "첫 번째 원문")
        image = result["content"][1]
        self.assertEqual((image["type"], image["mimeType"], base64.b64decode(image["data"])), ("image", "image/png", PNG))
        self.fails("read_inbox_item", "찾을 수 없습니다", source_id=999)

    def test_image_bytes_are_capped(self):
        big = b"\x89PNG\r\n\x1a\n" + b"y" * (3 * 1024 * 1024)
        with mock.patch("schedule_helper.desktop_store.MAX_IMAGE_BYTES", 10**9, create=True):
            source = self.source("큰 이미지", [("image/png", big), ("image/png", big)])
        result = self.call("read_inbox_item", source_id=source)
        self.assertEqual(len([c for c in result["content"] if c["type"] == "image"]), 1)
        self.assertIn("생략", result["content"][0]["text"])

    def test_file_inbox_item_links_tasks_and_marks_the_source_handled(self):
        source = self.source("공문: 12. 18.까지 제출, 12. 20.까지 보고")
        text = self.ok("file_inbox_item", source_id=source, tasks=[{"title": "제출", "due": "2026-12-18", "due_time": "17:00"},
                                                                    {"title": "보고", "due": "2026-12-20"}])
        self.assertIn("업무 2건 등록", text)
        self.assertEqual(self.data("list_inbox")["count"], 0)
        with DesktopStore(self.path, product_profile=True) as store:
            tasks = store.tasks()
            self.assertEqual([[s["id"] for s in store.linked_sources(t["id"])] for t in tasks], [[source], [source]])
            self.assertEqual(store.source(source)["state"], "approved")
        self.assertEqual(self.actors(), ["agent", "agent"])
        self.fails("file_inbox_item", "정리할 수 없습니다", source_id=source, tasks=[{"title": "또"}])
        self.fails("file_inbox_item", "tasks[0]", source_id=self.source("다른 원문"), tasks=[{"title": "x", "due": "bad"}])
        self.assertEqual(self.data("list_inbox")["count"], 1)

    def test_undo_returns_the_original_text_to_the_inbox(self):
        source = self.source("되돌릴 원문")
        self.ok("file_inbox_item", source_id=source, tasks=[{"title": "정리 업무", "due": "2026-12-18"}])
        self.ok("undo_last")
        self.assertEqual(self.tasks(), [])
        self.assertEqual([item["source_id"] for item in self.data("list_inbox")["items"]], [source])


@skipIf(QApplication is None or sys.platform != "win32", "the app's local socket needs PySide6 on Windows")
class RefreshSocketTests(Base):
    def test_refresh_reaches_a_running_instance_over_the_named_pipe_without_touching_show(self):
        from schedule_helper.instance_pipe import notify_refresh, send_message
        from schedule_helper.single_instance import InstanceServer

        QApplication.instance() or QApplication(["mcp", "-platform", "offscreen"])
        calls = []
        name = "ScheduleHelper-mcp-test-%d" % os.getpid()
        server = InstanceServer(name, lambda: calls.append("show"), refresh=lambda: calls.append("refresh"))
        self.addCleanup(server.close)
        self.assertTrue(server.listening)
        results = []
        import threading
        worker = threading.Thread(target=lambda: results.append((notify_refresh(name), send_message(name, b"show\n"),
                                                                  send_message(name, b"bogus\n", timeout=0.5))))
        worker.start()
        end = time.monotonic() + 15
        while worker.is_alive() and time.monotonic() < end:
            QCoreApplication.processEvents()
            time.sleep(0.01)
        self.assertEqual(results, [(True, True, False)])
        self.assertEqual(calls, ["refresh", "show"])

    def test_no_running_app_is_not_an_error(self):
        from schedule_helper.instance_pipe import notify_refresh

        self.assertFalse(notify_refresh("ScheduleHelper-nobody-listens", timeout=0.5))


class HabitTests(Base):
    """Habits (work_habits) are applied to agent registrations for the fields the AI left out, and undo reverts all of it."""

    def setUp(self):
        super().setUp()
        with DesktopStore(self.path, product_profile=True) as store:
            self.academic = next(c["id"] for c in store.categories() if c["name"] == "학사/학생/교무")
            self.other = next(c["id"] for c in store.categories() if c["name"] != "학사/학생/교무")
            store.save_habit("category", "공문", str(self.academic))
            store.save_habit("reminder_start", "공문", "3")
            store.save_habit("default_clock", "공문", "09:00")

    def defaults(self):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute("SELECT task_id,start_days,clock FROM work_habit_task_defaults ORDER BY task_id").fetchall()

    def test_habits_are_listed_by_list_habits_and_the_briefing_stays_small(self):
        self.assertNotIn("habits", self.data("today_briefing"))
        habits = self.data("list_habits")["habits"]
        self.assertEqual({(h["kind"], h["contains"], h["value"], h["priority"], h["enabled"]) for h in habits},
                         {("category", "공문", "학사/학생/교무", 0, True), ("reminder_start", "공문", "3", 0, True),
                          ("default_clock", "공문", "09:00", 0, True)})
        self.assertTrue(all(isinstance(h["id"], int) for h in habits))
        self.assertIn("list_habits", self.rpc("initialize")["result"]["instructions"])

    def test_omitted_fields_get_the_habit_and_the_result_says_which(self):
        text = self.ok("add_task", title="공문 회신", due="2026-12-18")
        self.assertIn("습관 '공문' → 분류 학사/학생/교무 적용", text)
        self.assertIn("알림 시작 마감 3일 전", text)
        self.assertIn("기본 알림 시각 09:00", text)
        task = self.tasks()[0]
        self.assertEqual(task["category"], "학사/학생/교무")
        self.assertEqual((task["habit_start_days"], task["habit_clock"]), (3, "09:00"))

    def test_the_ai_choice_wins_over_the_category_habit(self):
        with DesktopStore(self.path, product_profile=True) as store:
            name = next(c["name"] for c in store.categories() if c["id"] == self.other)
        text = self.ok("add_task", title="공문 회신", due="2026-12-18", category=name)
        self.assertNotIn("분류 학사/학생/교무", text)
        self.assertEqual(self.tasks()[0]["category"], name)

    def test_source_text_counts_as_habit_material_and_no_match_means_no_habit(self):
        text = self.ok("add_task", title="회신", due="2026-12-18", source_text="공문 제3호 회신 바람")
        self.assertIn("습관 '공문'", text)
        plain = self.ok("add_task", title="점심 약속", due="2026-12-19")
        self.assertNotIn("습관", plain)
        self.assertEqual(len(self.defaults()), 1)

    def test_no_due_date_means_no_reminder_defaults(self):
        text = self.ok("add_task", title="공문 정리")
        self.assertIn("분류 학사/학생/교무", text)
        self.assertNotIn("알림", text)
        self.assertEqual(self.defaults(), [])

    def test_add_tasks_and_inbox_filing_apply_habits_per_task(self):
        text = self.ok("add_tasks", tasks=[{"title": "공문 A", "due": "2026-12-18"}, {"title": "점심", "due": "2026-12-18"}])
        self.assertEqual(text.count("습관 '공문' → 분류"), 1)
        with DesktopStore(self.path, product_profile=True) as store:
            source = store.create_source("공문 제5호: 제출")
        filed = self.ok("file_inbox_item", source_id=source, tasks=[{"title": "제출", "due": "2026-12-20"}])
        self.assertIn("습관 '공문' → 분류 학사/학생/교무 적용", filed)  # the single task is matched against the whole original text

    def test_undo_last_reverts_the_habit_applied_task_completely(self):
        self.ok("add_task", title="공문 회신", due="2026-12-18")
        self.assertEqual(len(self.defaults()), 1)
        self.ok("undo_last")
        self.assertEqual(self.tasks(), [])
        self.assertEqual(self.defaults(), [])


class HabitToolTests(Base):
    """list_habits / set_habits: the AI manages habits like categories; one call is one batch that undo_last reverts."""

    def habits(self):
        return self.data("list_habits")["habits"]

    def test_create_apply_and_undo_a_habit_from_one_sentence(self):
        text = self.ok("set_habits", add=[{"kind": "category", "contains": "공문", "value": "시설/서무"}])
        self.assertIn("추가", text)
        self.assertIn("분류 시설/서무", text)
        self.assertEqual(self.refreshes, [1])
        self.assertEqual([(h["contains"], h["value"]) for h in self.habits()], [("공문", "시설/서무")])
        self.assertIn("분류 시설/서무 적용", self.ok("add_task", title="[공문] 서버 점검 안내"))
        self.assertEqual(self.tasks()[0]["category"], "시설/서무")
        self.ok("undo_last")  # reverts the task registration first
        self.assertEqual(self.tasks(), [])
        self.assertIn("습관", self.ok("undo_last"))
        self.assertFalse(self.habits()[0]["enabled"])  # a habit just created is stopped again
        self.assertNotIn("습관 '", self.ok("add_task", title="[공문] 다음 안내"))

    def test_one_call_is_one_batch_for_add_update_and_disable(self):
        self.ok("set_habits", add=[{"kind": "category", "contains": "공문", "value": "시설/서무"},
                                   {"kind": "reminder_start", "contains": "공문", "value": "3"},
                                   {"kind": "default_clock", "contains": "공문", "value": "09:00", "priority": 5}])
        first, second, third = self.habits()
        self.assertEqual(third["priority"], 5)
        text = self.ok("set_habits", update=[{"id": first["id"], "value": "사업/예산"}, {"id": second["id"], "value": "7", "priority": 2}],
                       disable=[third["id"]])
        self.assertIn("수정", text)
        self.assertIn("사용 중지", text)
        now = {h["id"]: h for h in self.habits()}
        self.assertEqual((now[first["id"]]["value"], now[second["id"]]["value"], now[second["id"]]["priority"],
                          now[third["id"]]["enabled"]), ("사업/예산", "7", 2, False))
        self.ok("undo_last")
        back = {h["id"]: h for h in self.habits()}
        self.assertEqual((back[first["id"]]["value"], back[second["id"]]["value"], back[second["id"]]["priority"],
                          back[third["id"]]["enabled"]), ("시설/서무", "3", 0, True))
        self.ok("undo_last")
        self.assertEqual([h["enabled"] for h in self.habits()], [False, False, False])

    def test_invalid_input_changes_nothing_and_explains(self):
        self.ok("set_habits", add=[{"kind": "category", "contains": "공문", "value": "시설/서무"}])
        self.refreshes.clear()
        self.fails("set_habits", "없는 업무 구분", add=[{"kind": "category", "contains": "x", "value": "없는 구분"}])
        self.fails("set_habits", "0~366", add=[{"kind": "reminder_start", "contains": "x", "value": "400"}])
        self.fails("set_habits", "HH:MM", add=[{"kind": "default_clock", "contains": "x", "value": "9시"}])
        self.fails("set_habits", "contains가 비어", add=[{"kind": "category", "contains": "  ", "value": "시설/서무"}])
        self.fails("set_habits", "다른 값의 습관", add=[{"kind": "category", "contains": "공문", "value": "사업/예산"}])
        self.fails("set_habits", "이미 사용하고 있습니다", add=[{"kind": "category", "contains": "공문", "value": "시설/서무"}])
        self.fails("set_habits", "없는 습관", update=[{"id": 99, "value": "1"}])
        self.fails("set_habits", "list_habits", disable=[99])
        self.fails("set_habits", "add, update, disable 중 하나")
        self.fails("set_habits", "다음 중 하나여야", add=[{"kind": "split", "contains": "x", "value": "combine"}])
        # a failing item rolls the whole call back
        self.fails("set_habits", "없는 업무 구분", add=[{"kind": "reminder_start", "contains": "정산", "value": "2"},
                                                     {"kind": "category", "contains": "정산", "value": "없는 구분"}])
        self.assertEqual(len(self.habits()), 1)
        self.assertEqual(self.refreshes, [])
        self.ok("undo_last")
        self.fails("set_habits", "이미 사용하지 않는", disable=[self.habits()[0]["id"]])

    def test_equal_priority_conflict_is_not_applied_and_higher_priority_wins(self):
        self.ok("set_habits", add=[{"kind": "category", "contains": "공문", "value": "시설/서무"},
                                   {"kind": "category", "contains": "점검", "value": "사업/예산"}])
        self.assertNotIn("습관 '", self.ok("add_task", title="공문 점검"))  # same priority, different effects
        self.ok("set_habits", update=[{"id": self.habits()[1]["id"], "priority": 10}])
        self.assertIn("분류 사업/예산", self.ok("add_task", title="공문 점검 2"))

    def test_legacy_split_rows_are_listed_but_only_stoppable(self):
        with DesktopStore(self.path, product_profile=True) as store:
            old = store.save_habit("split", "정산", "combine")
        listed = self.habits()[0]
        self.assertEqual((listed["kind"], listed["legacy"]), ("split", "업무 분리 (현재 사용 안 함)"))
        self.fails("set_habits", "사용 중지", update=[{"id": old, "value": "separate"}])
        self.ok("set_habits", disable=[old])
        self.assertFalse(self.habits()[0]["enabled"])


class LegacyMigrationTests(Base):
    """Sources only the removed AI analysis could handle become ordinary pending inbox items (store open, idempotent)."""
    QUOTE = "12월 18일까지 제출"

    def legacy(self):
        """One source per legacy state, written without the product profile so nothing is migrated yet."""
        proposal = {"title": "제출 서류 준비", "due_date": "2026-12-18", "date_status": "explicit", "date_evidence": self.QUOTE}
        raw = json.dumps({"tasks": [{"title": "수신 확인 보고", "due_date": "2026-12-20", "date_status": "explicit",
                                     "date_evidence": "12월 20일"}]}, ensure_ascii=False)
        with DesktopStore(self.path) as store:
            ready = store.create_source("공문 " + self.QUOTE)
            self.assertTrue(store.save_proposals(ready, [proposal]))
            partial = store.create_source("공문 두 건 " + self.QUOTE)
            self.assertTrue(store.save_proposals(partial, [proposal, dict(proposal, title="제출 서류 점검", due_date="2026-12-19")]))
            self.assertTrue(store.register_source_manually(partial, "제출 서류 준비", "2026-12-18", position=0))
            failed = store.create_source("실패한 분석")
            self.assertTrue(legacy_ai_fixtures.mark_analysis_failed(store, failed))
            receipt = store.create_source("응답만 저장됨 12월 20일")
            self.assertTrue(legacy_ai_fixtures.save_receipt(store, receipt, raw, review_mode=1))
            broken = store.create_source("깨진 응답")
            self.assertTrue(legacy_ai_fixtures.save_receipt(store, broken, "not json at all", review_mode=1))
            plain = store.create_source("그냥 입력함")
            return dict(ready=ready, partial=partial, failed=failed, receipt=receipt, broken=broken, plain=plain)

    def test_every_legacy_state_becomes_pending_and_listed(self):
        ids = self.legacy()
        with DesktopStore(self.path) as store:
            self.assertEqual(store.source(ids["ready"])["state"], "ready")
        listed = {item["source_id"]: item for item in self.data("list_inbox")["items"]}  # the MCP open migrates
        for name in ids:
            self.assertIn(ids[name], listed, name)
        with DesktopStore(self.path, product_profile=True) as store:
            for name in ids:
                source = store.source(ids[name])
                self.assertEqual((source["state"], source["failed"], source["has_receipt"]), ("pending", 0, 0), name)
            self.assertIsNone(store.legacy_ai_note(ids["plain"]))
            self.assertEqual(len(store._proposals(store._connection, ids["ready"])), 1)  # proposal rows are kept
        self.assertTrue(listed[ids["ready"]]["has_previous_ai_proposals"])
        self.assertNotIn("has_previous_ai_proposals", listed[ids["plain"]])

    def test_read_inbox_item_shows_the_previous_proposals(self):
        ids = self.legacy()
        read = lambda key: json.loads(self.call("read_inbox_item", source_id=ids[key])["content"][0]["text"])  # noqa: E731
        self.assertIn("- 제출 서류 준비 (마감 2026-12-18)", read("ready")["previous_ai_proposals"])
        partial = read("partial")["previous_ai_proposals"]
        self.assertIn("제출 서류 준비 (마감 2026-12-18) · 이미 등록함", partial)
        self.assertIn("제출 서류 점검 (마감 2026-12-19)", partial)
        self.assertIn("수신 확인 보고 (마감 2026-12-20)", read("receipt")["previous_ai_proposals"])
        self.assertIn("not json at all", read("broken")["previous_ai_proposals"])
        self.assertIn("실패", read("failed")["previous_ai_proposals"])
        self.assertNotIn("previous_ai_proposals", read("plain"))

    def test_migrated_items_can_be_filed_and_the_migration_is_idempotent(self):
        ids = self.legacy()
        text = self.ok("file_inbox_item", source_id=ids["partial"], tasks=[{"title": "점검 제출", "due": "2026-12-19"}])
        self.assertIn("업무 1건 등록", text)
        with DesktopStore(self.path, product_profile=True) as store:
            self.assertEqual(store.source(ids["partial"])["state"], "approved")
            self.assertEqual(store.migrate_legacy_analysis(), 0)
            note = store.legacy_ai_note(ids["ready"])
        with DesktopStore(self.path, product_profile=True) as store:
            self.assertEqual(store.legacy_ai_note(ids["ready"]), note)
            self.assertEqual(store.source(ids["ready"])["state"], "pending")
        self.ok("file_inbox_item", source_id=ids["ready"], tasks=[{"title": "제출 서류 준비", "due": "2026-12-18"}])

    def test_a_snapshot_is_taken_before_the_migration_changes_anything(self):
        self.legacy()
        with DesktopStore(self.path, product_profile=True) as store:
            backup = store.migration_backup
            self.assertIsNotNone(backup)
            with closing(sqlite3.connect(backup)) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM ai_registration_requests WHERE state='ready'").fetchone()[0], 2)
        with DesktopStore(self.path, product_profile=True) as store:
            self.assertIsNone(store.migration_backup)


class CrossProcessUndoTests(SubprocessTests):
    """undo_last / the panel's [되돌리기] must not depend on which server process made the change (a new process per chat)."""

    def calls(self, *calls):
        lines = [json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "clientInfo": {"name": "t"}}}) + "\n"]
        for number, (name, arguments) in enumerate(calls, 2):
            lines.append(json.dumps({"jsonrpc": "2.0", "id": number, "method": "tools/call", "params": {"name": name, "arguments": arguments}}) + "\n")
        code, replies, err = self.run_server(lines)
        self.assertEqual(code, 0, err)
        return [reply["result"] for reply in replies[1:]]

    def test_a_new_server_process_undoes_the_batch_an_earlier_process_wrote(self):
        self.calls(("add_task", {"title": "하나", "due": "2026-12-10"}), ("add_task", {"title": "둘", "due": "2026-12-11"}))
        task_id = next(t["id"] for t in self.tasks() if t["title"] == "둘")
        self.calls(("set_status", {"task_id": task_id, "status": "완료"}))
        (result,) = self.calls(("undo_last", {}))
        self.assertFalse(result.get("isError"), result)
        self.assertEqual({t["title"]: t["status"] for t in self.tasks()}, {"하나": "할 일", "둘": "할 일"})
        (result,) = self.calls(("undo_last", {}))
        self.assertFalse(result.get("isError"), result)
        self.assertEqual([t["title"] for t in self.tasks()], ["하나"])

    def test_two_server_instances_share_the_undo_history_in_both_directions(self):
        other = McpServer(self.path, today=lambda: TODAY, notify=lambda: None)
        self.ok("add_task", title="첫째", due="2026-12-10")
        self.assertIn("되돌림", json.dumps(self.rpc("tools/call", {"name": "undo_last", "arguments": {}}, server=other)["result"], ensure_ascii=False))
        self.assertEqual(self.tasks(), [])
        self.rpc("tools/call", {"name": "add_task", "arguments": {"title": "둘째", "due": "2026-12-10"}}, server=other)
        self.assertIn("되돌림", self.ok("undo_last"))

    def test_a_later_user_change_still_blocks_the_undo_across_processes(self):
        self.calls(("add_task", {"title": "업무", "due": "2026-12-10"}))
        with DesktopStore(self.path, product_profile=True) as store:
            store.set_status(store.tasks()[0]["id"], "하는 중")
        (result,) = self.calls(("undo_last", {}))
        self.assertTrue(result.get("isError"), result)
        self.assertEqual(self.tasks()[0]["status"], "하는 중")

    def test_the_panel_undo_reverts_a_batch_written_by_another_process(self):
        from schedule_helper import agent_notice

        self.calls(("add_tasks", {"tasks": [{"title": "하나", "due": "2026-12-10"}, {"title": "둘", "due": "2026-12-11"}]}))
        with DesktopStore(self.path, product_profile=True) as store:  # the app opens its own connection afterwards
            batch = store._connection.execute("SELECT id FROM command_batches WHERE state='applied'").fetchone()[0]
            agent_notice.undo_batch(store, batch)
            self.assertEqual(store.tasks(), [])
        self.calls(("add_task", {"title": "셋", "due": "2026-12-12"}))


class CategoryToolTests(Base):
    """list_categories / set_categories: the 업무 구분 list through the same rules as the settings page, undoable as one batch."""

    SEEDS = ["학사/학생/교무", "사업/예산", "시설/서무"]
    WISHED = ["공통개발/유지보수", "사내인프라", "배재대학교프로젝트"]

    def names(self, archived=False):
        with DesktopStore(self.path, product_profile=True) as store:
            return [row["name"] for row in store.categories(include_archived=True) if archived or not row["archived"]]

    def rows(self):
        with DesktopStore(self.path, product_profile=True) as store:
            return {row["id"]: row for row in store.categories(include_archived=True)}

    def categories_of_tasks(self):
        return {t["title"]: t["category"] for t in self.tasks()}

    def test_list_categories_shows_counts_defaults_and_uncategorized(self):
        self.ok("add_task", title="열린 업무", category="사업/예산")
        self.ok("add_task", title="끝날 업무", category="사업/예산")
        self.ok("add_task", title="구분 없음")
        self.ok("set_status", task_id=next(t["id"] for t in self.tasks() if t["title"] == "끝날 업무"), status="완료")
        data = self.data("list_categories")
        self.assertEqual(data["count"], 3)
        self.assertEqual([c["name"] for c in data["categories"]], self.SEEDS)
        budget = next(c for c in data["categories"] if c["name"] == "사업/예산")
        self.assertEqual((budget["open_tasks"], budget["total_tasks"], budget["default"]), (1, 2, True))
        self.assertEqual(data["open_tasks_without_category"], 1)
        self.assertNotIn("archived", data)
        self.assertEqual(self.refreshes, [1, 1, 1, 1])  # only the writes pinged the app

    def test_the_users_request_replaces_the_list_with_exactly_three_and_pings_the_app(self):
        self.refreshes.clear()
        text = self.ok("set_categories", categories=self.WISHED)
        self.assertEqual(self.names(), self.WISHED)
        self.assertEqual(self.names(archived=True), self.WISHED)  # nothing used the old ones: they are deleted, not left archived
        self.assertIn("새로 만듦: " + ", ".join(self.WISHED), text)
        self.assertIn("삭제(연결된 업무 없음)", text)
        self.assertIn("현재 업무 구분: " + ", ".join(self.WISHED), text)
        self.assertEqual(self.refreshes, [1])
        self.assertEqual([c["name"] for c in self.data("list_categories")["categories"]], self.WISHED)
        self.assertEqual([r["sort_order"] for r in self.rows().values()], [0, 1, 2])
        self.assertTrue(all(len(r["color"]) == 7 and r["color"].startswith("#") for r in self.rows().values()))
        self.assertEqual(set(self.actors()), {"agent"})
        self.assertEqual(self.data("list_categories")["categories"][0]["default"], False)

    def test_saving_a_notification_level_keeps_the_category_row(self):
        """Regression: INSERT OR REPLACE of the setting made the sync trigger replace the category (new id, default color)."""
        with DesktopStore(self.path, product_profile=True) as store:
            old = next(c for c in store.categories() if c["name"] == "시설/서무")
            store.save_category(old["name"], "#00FF00", category_id=old["id"], notification=1)
            store.save_category(old["name"], category_id=old["id"], notification=2)
            self.assertEqual(store.get_setting("notification_category:시설/서무"), "2")
            self.assertEqual(next(c for c in store.categories() if c["name"] == "시설/서무"), {**old, "color": "#00FF00"})

    def test_order_is_kept_and_an_unchanged_list_changes_nothing(self):
        self.ok("set_categories", categories=["시설/서무", "학사/학생/교무", "사업/예산"])
        self.assertEqual(self.names(), ["시설/서무", "학사/학생/교무", "사업/예산"])
        self.refreshes.clear()
        self.assertIn("이미 같은 목록", self.ok("set_categories", categories=["시설/서무", "학사/학생/교무", "사업/예산"]))
        self.assertEqual(self.refreshes, [])

    def test_rename_moves_the_tasks_and_keeps_color_settings_and_habits(self):
        with DesktopStore(self.path, product_profile=True) as store:
            old = next(c for c in store.categories() if c["name"] == "학사/학생/교무")
            store.save_category(old["name"], "#123456", category_id=old["id"], notification=2)
            store.save_habit("category", "공문", str(old["id"]))
        self.ok("add_task", title="학사 업무", category="학사/학생/교무")
        text = self.ok("set_categories", categories=["공통개발/유지보수", "사업/예산", "시설/서무"],
                       rename=[{"from": "학사/학생/교무", "to": "공통개발/유지보수"}])
        self.assertIn("이름 변경: 학사/학생/교무 → 공통개발/유지보수 (업무 1건이 그대로 따라감)", text)
        self.assertEqual(self.categories_of_tasks(), {"학사 업무": "공통개발/유지보수"})
        row = self.rows()[old["id"]]
        self.assertEqual((row["name"], row["color"], row["archived"]), ("공통개발/유지보수", "#123456", 0))
        with DesktopStore(self.path, product_profile=True) as store:
            self.assertEqual(store.get_setting("notification_category:공통개발/유지보수"), "2")
            self.assertIsNone(store.get_setting("notification_category:학사/학생/교무"))
        self.assertEqual(next(h for h in self.data("list_habits")["habits"] if h["kind"] == "category")["value"], "공통개발/유지보수")
        self.assertEqual(next(c for c in self.data("list_categories")["categories"] if c["name"] == "공통개발/유지보수")["open_tasks"], 1)

    def test_a_removed_category_with_open_tasks_is_refused_with_counts_and_changes_nothing(self):
        self.ok("add_task", title="열린 업무 하나", category="사업/예산")
        self.ok("add_task", title="열린 업무 둘", category="사업/예산")
        before = self.rows()
        self.refreshes.clear()
        text = self.fails("set_categories", "미완료 업무 2건", categories=self.WISHED)
        self.assertIn("'사업/예산'", text)
        self.assertIn("열린 업무 하나", text)
        self.assertIn("rename", text)
        self.assertEqual(self.rows(), before)
        self.assertEqual(self.refreshes, [])
        self.assertEqual(self.categories_of_tasks(), {"열린 업무 하나": "사업/예산", "열린 업무 둘": "사업/예산"})

    def test_a_removed_category_with_only_finished_tasks_is_archived_and_comes_back_by_name(self):
        self.ok("add_task", title="끝난 업무", category="시설/서무")
        self.ok("set_status", task_id=self.tasks()[0]["id"], status="완료")
        text = self.ok("set_categories", categories=["학사/학생/교무", "사업/예산"])
        self.assertIn("보관: 시설/서무 (끝난 업무 1건에는 이름이 그대로 남음", text)
        self.assertEqual(self.names(), ["학사/학생/교무", "사업/예산"])
        self.assertEqual(self.names(archived=True), self.SEEDS)
        self.assertEqual(self.data("list_categories")["archived"], ["시설/서무"])
        self.assertEqual(self.categories_of_tasks(), {"끝난 업무": "시설/서무"})
        self.fails("add_task", "앱에 없는 분류", title="새 업무", category="시설/서무")
        text = self.ok("set_categories", categories=["학사/학생/교무", "사업/예산", "시설/서무"])
        self.assertIn("다시 사용: 시설/서무", text)
        self.assertEqual(self.names(), self.SEEDS)
        self.assertNotIn("archived", self.data("list_categories"))

    def test_a_habit_on_a_removed_category_is_reported_not_silently_dropped(self):
        with DesktopStore(self.path, product_profile=True) as store:
            store.save_habit("category", "공문", str(next(c["id"] for c in store.categories() if c["name"] == "시설/서무")))
        text = self.ok("set_categories", categories=["학사/학생/교무", "사업/예산"])
        self.assertIn("업무 습관 1건은 적용되지 않음", text)
        self.assertEqual(self.names(archived=True), self.SEEDS)

    def test_rename_to_an_existing_category_merges_the_tasks_and_undo_moves_them_back(self):
        self.ok("add_task", title="합칠 업무", category="시설/서무")
        self.ok("add_task", title="남을 업무", category="사업/예산")
        text = self.ok("set_categories", categories=["학사/학생/교무", "사업/예산"], rename=[{"from": "시설/서무", "to": "사업/예산"}])
        self.assertIn("합침: 시설/서무 → 사업/예산 (업무 1건 이동, 그중 미완료 1건)", text)
        self.assertEqual(self.categories_of_tasks(), {"합칠 업무": "사업/예산", "남을 업무": "사업/예산"})
        self.assertEqual(self.names(archived=True), ["학사/학생/교무", "사업/예산"])
        self.assertIn("되돌림", self.ok("undo_last"))
        self.assertEqual(self.names(), self.SEEDS)
        self.assertEqual(self.categories_of_tasks(), {"합칠 업무": "시설/서무", "남을 업무": "사업/예산"})

    def test_validation_errors_name_the_problem_and_change_nothing(self):
        before = self.rows()
        self.fails("set_categories", "비어 있습니다", categories=["가", "  "])
        self.fails("set_categories", "같은 이름이 두 번", categories=["가", "나", " 가 "])
        self.fails("set_categories", "같은 이름이 두 번", categories=["Dev", "dev"])
        self.fails("set_categories", "100자까지", categories=["가" * 101])
        self.fails("set_categories", "쓸 수 없습니다", categories=["😀" * 51])  # 102 UTF-16 units, the app's own limit
        self.fails("set_categories", "쓸 수 없습니다", categories=["가\n나"])
        self.fails("set_categories", "최소 1건", categories=[])
        self.fails("set_categories", "30건까지", categories=[f"구분{i}" for i in range(31)])
        self.fails("set_categories", "문자열이어야", categories=["가", 3])
        self.fails("set_categories", "categories가 필요", rename=[])
        self.fails("set_categories", "지금 쓰는 업무 구분이 아닙니다", categories=["가"], rename=[{"from": "없는 구분", "to": "가"}])
        self.fails("set_categories", "categories에도 들어 있어야", categories=["가"], rename=[{"from": "사업/예산", "to": "나"}])
        self.fails("set_categories", "새 목록에도 있어", categories=["사업/예산", "가"], rename=[{"from": "사업/예산", "to": "가"}])
        self.fails("set_categories", "두 번", categories=["가"], rename=[{"from": "사업/예산", "to": "가"}, {"from": "시설/서무", "to": "가"}])
        self.ok("set_categories", categories=["학사/학생/교무", "사업/예산"])  # 시설/서무 is deleted (unused) -> not archived
        self.ok("add_task", title="보관용", category="사업/예산")
        self.ok("set_status", task_id=self.tasks()[0]["id"], status="완료")
        self.ok("set_categories", categories=["학사/학생/교무"])  # 사업/예산 archived (finished task)
        before = self.rows()
        self.refreshes.clear()
        self.fails("set_categories", "보관된 구분이라", categories=["사업/예산"], rename=[{"from": "학사/학생/교무", "to": "사업/예산"}])
        self.fails("set_categories", "알 수 없는 항목", categories=["가"], rename=[{"from": "사업/예산", "to": "가", "x": 1}])
        self.assertEqual(self.rows(), before)
        self.assertEqual(self.refreshes, [])

    def test_a_name_that_only_differs_in_case_or_spacing_is_the_same_category(self):
        self.ok("add_task", title="업무", category="사업/예산")
        self.ok("set_categories", categories=["사업/예산 ", "학사/학생/교무", "시설/서무"])
        self.assertEqual(self.names(), ["사업/예산", "학사/학생/교무", "시설/서무"])
        self.assertEqual(self.categories_of_tasks(), {"업무": "사업/예산"})
        self.ok("set_categories", categories=["Dev Ops", "학사/학생/교무", "시설/서무"], rename=[{"from": "사업/예산", "to": "Dev Ops"}])
        self.ok("set_categories", categories=["dev  ops", "학사/학생/교무", "시설/서무"])  # same name by case/spacing: renamed in place
        self.assertEqual(self.names()[0], "dev  ops")
        self.assertEqual(self.categories_of_tasks(), {"업무": "dev  ops"})
        self.assertEqual(len(self.rows()), 3)

    def test_undo_last_restores_the_list_the_tasks_and_the_deleted_categories(self):
        self.ok("add_task", title="열린 업무", category="학사/학생/교무")
        self.ok("add_task", title="끝난 업무", category="시설/서무")
        self.ok("set_status", task_id=next(t["id"] for t in self.tasks() if t["title"] == "끝난 업무"), status="완료")
        with DesktopStore(self.path, product_profile=True) as store:
            budget = next(c for c in store.categories() if c["name"] == "사업/예산")
            store.save_category(budget["name"], "#ABCDEF", category_id=budget["id"], notification=3)
        before = self.rows()
        self.ok("set_categories", categories=["공통개발/유지보수", "사내인프라", "배재대학교프로젝트"],
                rename=[{"from": "학사/학생/교무", "to": "공통개발/유지보수"}])
        self.assertEqual(self.names(), ["공통개발/유지보수", "사내인프라", "배재대학교프로젝트"])
        self.assertEqual(self.names(archived=True).count("시설/서무"), 1)  # kept archived for its finished task
        self.refreshes.clear()
        text = self.ok("undo_last")
        self.assertIn("되돌림: 업무 구분 변경", text)
        self.assertIn("현재 업무 구분: " + ", ".join(self.SEEDS), text)
        self.assertEqual(self.refreshes, [1])
        self.assertEqual(self.rows(), before)  # same ids, names, colors, order, flags and archived state
        self.assertEqual(self.categories_of_tasks(), {"열린 업무": "학사/학생/교무", "끝난 업무": "시설/서무"})
        with DesktopStore(self.path, product_profile=True) as store:
            self.assertEqual(store.get_setting("notification_category:사업/예산"), "3")
        self.assertEqual(self.data("today_briefing")["categories"], self.SEEDS)
        self.ok("add_task", title="되돌린 뒤 등록", category="시설/서무")

    def test_undo_brings_back_a_deleted_category_with_its_notification_setting(self):
        with DesktopStore(self.path, product_profile=True) as store:
            facility = next(c for c in store.categories() if c["name"] == "시설/서무")
            store.save_category(facility["name"], "#00FF00", category_id=facility["id"], notification=1)
        before = self.rows()
        self.ok("set_categories", categories=["학사/학생/교무", "사업/예산"])
        self.assertNotIn(facility["id"], self.rows())
        self.ok("undo_last")
        self.assertEqual(self.rows(), before)
        with DesktopStore(self.path, product_profile=True) as store:
            self.assertEqual(store.get_setting("notification_category:시설/서무"), "1")

    def test_undo_walks_back_through_task_and_category_batches_in_order(self):
        self.ok("add_task", title="업무", category="학사/학생/교무")
        self.ok("set_categories", categories=["새 구분", "사업/예산", "시설/서무"], rename=[{"from": "학사/학생/교무", "to": "새 구분"}])
        task_id = self.tasks()[0]["id"]
        self.ok("update_task", task_id=task_id, category="새 구분", note="메모")
        self.ok("undo_last")  # the update
        self.assertEqual(self.categories_of_tasks(), {"업무": "새 구분"})
        self.ok("undo_last")  # the category change
        self.assertEqual(self.categories_of_tasks(), {"업무": "학사/학생/교무"})
        self.ok("undo_last")  # the registration
        self.assertEqual(self.tasks(), [])
        self.assertEqual(self.names(), self.SEEDS)
        self.fails("undo_last", "되돌릴 AI 변경이 없습니다")

    def test_undo_is_refused_when_the_user_changed_the_category_in_the_app_afterwards(self):
        self.ok("set_categories", categories=["공통개발/유지보수", "사업/예산", "시설/서무"], rename=[{"from": "학사/학생/교무", "to": "공통개발/유지보수"}])
        with DesktopStore(self.path, product_profile=True) as store:
            changed = next(c for c in store.categories() if c["name"] == "공통개발/유지보수")
            store.save_category("직접 바꾼 이름", category_id=changed["id"])
        self.fails("undo_last", "되돌리지 못했습니다")
        self.assertIn("직접 바꾼 이름", self.names())

    def test_the_apps_batch_undo_also_reverts_a_category_batch(self):
        from schedule_helper import agent_notice

        self.ok("set_categories", categories=self.WISHED)
        with DesktopStore(self.path, product_profile=True) as store:
            batch = store._connection.execute("SELECT id FROM command_batches WHERE state='applied'").fetchone()[0]
            agent_notice.undo_batch(store, batch)
            self.assertEqual([c["name"] for c in store.categories()], self.SEEDS)

    def test_a_category_batch_does_not_show_up_as_a_task_notice(self):
        from schedule_helper import agent_notice

        with DesktopStore(self.path, product_profile=True) as store:
            agent_notice.baseline(store)
        self.ok("set_categories", categories=self.WISHED)
        with DesktopStore(self.path, product_profile=True) as store:
            self.assertEqual(agent_notice.new_batches(store, advance=False), [])

    def test_add_task_only_accepts_listed_categories_and_the_error_lists_them(self):
        text = self.fails("add_task", "앱에 없는 분류", title="새 업무", category="사내인프라")
        self.assertIn("사용할 수 있는 분류: " + ", ".join(self.SEEDS), text)
        self.assertIn("set_categories", text)
        self.assertEqual(self.tasks(), [])
        self.ok("set_categories", categories=self.WISHED)
        self.ok("add_task", title="새 업무", category="사내인프라")
        self.assertEqual(self.categories_of_tasks(), {"새 업무": "사내인프라"})
        self.fails("add_task", "앱에 없는 분류", title="옛 업무", category="사업/예산")

    def test_instructions_point_to_the_category_tools_and_the_apps_menu_not_a_web_address(self):
        text = self.rpc("initialize")["result"]["instructions"]
        for word in ("list_categories", "set_categories", "rename", "웹", "설정 › 업무 구분", "이 PC"):
            self.assertIn(word, text)
        tools = {tool["name"]: tool for tool in TOOLS}
        self.assertIn("undo_last", tools["set_categories"]["description"])
        self.assertIn("미완료", tools["set_categories"]["description"])
