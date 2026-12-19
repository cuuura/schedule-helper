"""MCP 두 경로: PC 직접 연결(local)과 서버 경유(remote=True), 그리고 PC 직접 연결 끄기 스위치."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from schedule_helper import mcp_server
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.mcp_server import INSTRUCTIONS, TOOLS, McpServer, local_enabled, set_local_enabled

HIDDEN = {"list_inbox", "read_inbox_item", "file_inbox_item", "add_annual_observations"}
INIT = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}


def rpc(server, method, params=None, ident=1):
    return server.handle({"jsonrpc": "2.0", "id": ident, "method": method, "params": params or {}})["result"]


class Base(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name).resolve() / "schedule.db"
        DesktopStore(self.path, product_profile=True).close()

    def setting(self, key, value):
        store = DesktopStore(self.path, product_profile=True)
        with store:
            store.set_setting(key, value)

    def read(self, key):
        store = DesktopStore(self.path, product_profile=True)
        with store:
            return store.get_setting(key)

    def server(self, **kw):
        return McpServer(self.path, notify=lambda: None, **kw)


class RemoteMode(Base):
    def test_tools_hide_inbox_and_keep_the_rest(self):
        names = {t["name"] for t in rpc(self.server(remote=True), "tools/list")["tools"]}
        self.assertFalse(names & HIDDEN)
        self.assertEqual(names, {t["name"] for t in TOOLS} - HIDDEN)

    def test_hidden_tool_call_is_a_tool_error(self):
        for name in HIDDEN:
            result = rpc(self.server(remote=True), "tools/call", {"name": name, "arguments": {}})
            self.assertTrue(result["isError"], name)
            self.assertIn("PC 직접 연결에서만", result["content"][0]["text"])

    def test_initialize(self):
        result = rpc(self.server(remote=True), "initialize", INIT)
        self.assertEqual(result["serverInfo"]["name"], "schedule-helper-server")
        text = result["instructions"]
        self.assertIn("이 연결은 서버를 거칩니다. undo_last는 이 연결에서 한 AI 변경만 되돌립니다.", text)
        for name in HIDDEN:
            self.assertNotIn(name, text)
        self.assertIn("add_academic_events", text)

    def test_undo_description(self):
        tools = {t["name"]: t for t in rpc(self.server(remote=True), "tools/list")["tools"]}
        self.assertIn("이 연결에서 한 AI 변경만", tools["undo_last"]["description"])
        self.assertNotIn("이 연결에서 한 AI 변경만", {t["name"]: t for t in TOOLS}["undo_last"]["description"])

    def test_remote_does_not_write_client_settings(self):
        server = self.server(remote=True)
        rpc(server, "initialize", INIT)
        rpc(server, "tools/call", {"name": "today_briefing", "arguments": {}})
        self.assertIsNone(self.read("agent.last_client"))
        self.assertIsNone(self.read("agent.last_tool_call"))
        local = self.server()
        rpc(local, "initialize", INIT)
        self.assertIsNotNone(self.read("agent.last_client"))


class LocalMode(Base):
    def test_unchanged_without_sync(self):
        server = self.server()
        init = rpc(server, "initialize", INIT)
        self.assertEqual(init["instructions"], INSTRUCTIONS)
        self.assertEqual(init["serverInfo"]["name"], "schedule-helper")
        self.assertEqual(rpc(server, "tools/list")["tools"], TOOLS)

    def test_sync_addendum(self):
        self.setting("sync_server_url", "https://example.test")
        init = rpc(self.server(), "initialize", INIT)
        self.assertEqual(init["instructions"], INSTRUCTIONS + mcp_server.LOCAL_SYNC_NOTE)
        self.assertIn("이 PC의 AI 앱은 이 연결을 쓰세요.", init["instructions"])

    def test_missing_db_never_fails_handshake(self):
        server = McpServer(self.path.parent / "none.db", notify=lambda: None)
        self.assertEqual(rpc(server, "initialize", INIT)["instructions"], INSTRUCTIONS)

    def test_switch_off(self):
        store = DesktopStore(self.path, product_profile=True)
        with store:
            self.assertTrue(local_enabled(store))
            set_local_enabled(store, False)
            self.assertFalse(local_enabled(store))
        server = self.server()
        init = rpc(server, "initialize", INIT)
        self.assertIn("PC 직접 연결이 꺼져 있습니다", init["instructions"])
        self.assertEqual(rpc(server, "tools/list")["tools"], [])
        result = rpc(server, "tools/call", {"name": "today_briefing", "arguments": {}})
        self.assertTrue(result["isError"])
        self.assertIn("꺼져 있습니다", result["content"][0]["text"])
        # remote ignores the switch
        remote = self.server(remote=True)
        self.assertTrue(rpc(remote, "tools/list")["tools"])
        self.assertFalse(rpc(remote, "tools/call", {"name": "today_briefing", "arguments": {}}).get("isError"))
        with DesktopStore(self.path, product_profile=True) as store:
            set_local_enabled(store, True)
        self.assertEqual(rpc(self.server(), "tools/list")["tools"], TOOLS)

    def test_switch_values(self):
        for value, expected in (("0", False), ("false", False), ("1", True), ("true", True)):
            self.setting("agent.local_mcp_enabled", value)
            with DesktopStore(self.path, product_profile=True) as store:
                self.assertEqual(local_enabled(store), expected, value)


try:
    from fastapi.testclient import TestClient  # noqa: F401
    import test_sync_server as ts
    HAVE_SERVER = True
except ImportError:
    HAVE_SERVER = False


@unittest.skipUnless(HAVE_SERVER, "fastapi not installed")
class ServerPath(unittest.TestCase):
    def test_http_mcp_is_remote(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        client = ts.make_client(self, Path(directory.name) / "data")
        _, token = ts.create_account(client)
        mcp = ts.mcp_token(client, token)
        names = {t["name"] for t in ts.mcp_call(client, mcp, "tools/list", ident=2)["result"]["tools"]}
        self.assertIn("list_tasks", names)
        self.assertFalse(names & HIDDEN)
        info = ts.mcp_call(client, mcp, "initialize", INIT)["result"]
        self.assertEqual(info["serverInfo"]["name"], "schedule-helper-server")


if __name__ == "__main__":
    unittest.main()
