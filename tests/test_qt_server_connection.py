"""설정 › AI 연결: 서버 경유 연결 카드와 PC 직접 연결 스위치 (offscreen Qt, 가짜 전송)."""
import os
import sqlite3
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QLineEdit, QPushButton
from schedule_helper import sync_client
from schedule_helper.desktop import Workspace
from schedule_helper.desktop_store import DesktopStore

from ui_ids import nav_action, settings_category, show_settings_category


class FakeServer:
    def __init__(self):
        self.calls = []
        self.devices = [dict(id="d-pc", name="PC", kind="pc", current=True), dict(id="d-ph", name="내 휴대폰", kind="phone"),
                        dict(id="d-ai1", name="AI 연결", kind="mcp"), dict(id="d-ai2", name="Claude 앱", kind="mcp")]

    def __call__(self, method, url, headers, body):
        path = url.split("://", 1)[1].partition("/")[2]
        self.calls.append((method, "/" + path, headers.get("Authorization"), body))
        if method == "POST" and path == "v1/accounts":
            return 200, {"account_id": "acc1", "device_id": "d-pc", "token": "pc-token"}
        if headers.get("Authorization") != "Bearer pc-token":
            return 401, {"detail": "no"}
        if method == "POST" and path == "v1/devices":
            self.devices.append(dict(id="d-ai3", name="AI 연결", kind="mcp"))
            return 200, {"token": "mcp-secret-token", "device_id": "d-ai3"}
        if method == "GET" and path == "v1/devices":
            return 200, {"devices": list(self.devices)}
        if method == "DELETE" and path.startswith("v1/devices/"):
            gone = path.rsplit("/", 1)[1]
            self.devices = [item for item in self.devices if item["id"] != gone]
            return 200, {}
        if method == "POST" and path == "v1/changes":
            return 200, {"accepted_through": 0, "server_seq": 1}
        if method == "GET" and path.startswith("v1/changes"):
            return 200, {"bundles": [], "server_seq": 0}
        return 404, None


class ServerConnectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = DesktopStore(Path(directory.name) / "work.db", product_profile=True)
        self.addCleanup(self.store.close)
        self.server = FakeServer()
        self.window = Workspace(self.store)
        self.addCleanup(self.window.close)
        self.window.sync_controller.transport = self.server
        self.page = self.window.agent_page
        self.card = self.page.server_card
        self.card.transport = self.server
        nav_action(self.window, "settings").trigger()
        show_settings_category(self.window, "ai")
        self.app.processEvents()

    def child(self, name, kind=QPushButton):
        found = self.window.findChildren(kind, name)
        self.assertEqual(len(found), 1, name)
        return found[0]

    def wait_idle(self, seconds=5):
        end = time.time() + seconds
        while time.time() < end:
            self.app.processEvents()
            if not self.card.busy:
                break
            time.sleep(0.01)
        self.app.processEvents()
        self.assertFalse(self.card.busy)

    def connect(self):
        sync_client.connect(self.store, "http://192.168.0.5:8080/", "good-setup", transport=self.server)
        self.window.sync_settings.refresh_status()
        self.card.refresh()
        self.wait_idle()

    def test_not_connected_shows_guide_and_opens_sync_category(self):
        self.assertEqual(settings_category(self.window), "ai")
        self.assertIn("먼저 연결하세요", self.child("serverConn.notConnected", QLabel).text())
        self.assertFalse(self.child("serverConn.makeToken").isVisibleTo(self.page))
        self.child("serverConn.openSync").click()
        self.assertEqual(settings_category(self.window), "sync")

    def test_connected_shows_mcp_url(self):
        self.connect()
        self.assertEqual(self.child("serverConn.url", QLineEdit).text(), "http://192.168.0.5:8080/mcp")
        self.assertFalse(self.child("serverConn.notConnected", QLabel).isVisibleTo(self.page))
        self.assertTrue(self.child("serverConn.makeToken").isVisibleTo(self.page))
        guide = self.child("serverConn.guide", QLabel).text()
        self.assertIn("아이디·비밀번호로 승인", guide)
        self.assertIn("Authorization", guide)

    def test_token_shown_once_after_creation(self):
        self.connect()
        token = self.child("serverConn.token", QLineEdit)
        self.assertFalse(token.isVisibleTo(self.page))
        self.child("serverConn.makeToken").click()
        self.wait_idle()
        self.assertTrue(token.isVisibleTo(self.page))
        self.assertEqual(token.text(), "mcp-secret-token")
        self.assertTrue(token.isReadOnly())
        self.child("serverConn.tokenCopy").click()
        self.assertEqual(QApplication.clipboard().text(), "mcp-secret-token")
        self.assertEqual(len(self.window.findChildren(QPushButton, "serverConn.remove.d-ai3")), 1)

    def test_only_mcp_devices_listed_and_removable(self):
        self.connect()
        self.assertEqual(sorted(self.card.remove_buttons), ["d-ai1", "d-ai2"])
        self.assertEqual(self.window.findChildren(QPushButton, "serverConn.remove.d-ph"), [])
        self.assertEqual(self.window.findChildren(QPushButton, "serverConn.remove.d-pc"), [])
        self.child("serverConn.remove.d-ai1").click()
        self.wait_idle()
        self.assertEqual(sorted(self.card.remove_buttons), ["d-ai2"])
        self.assertIn(("DELETE", "/v1/devices/d-ai1", "Bearer pc-token", None), self.server.calls)

    def test_token_list_loads_while_ui_connection_holds_a_write_lock(self):
        self.connect()
        self.store._connection.execute("BEGIN IMMEDIATE")
        try:
            self.card.load_tokens()
            self.wait_idle()
        finally:
            self.store._connection.rollback()
        self.assertFalse(self.child("serverConn.message", QLabel).isVisibleTo(self.page))
        self.assertEqual(sorted(self.card.remove_buttons), ["d-ai1", "d-ai2"])

    def test_locked_database_is_retried_once(self):
        self.connect()
        calls = []

        def locked_first(store):
            calls.append(1)
            if len(calls) == 1:
                raise sqlite3.OperationalError("database is locked")
            return sync_client.server_url(store)

        self.assertEqual(sync_client.run_reading(self.store.path, locked_first), "http://192.168.0.5:8080")
        self.assertEqual(len(calls), 2)

    def test_toggle_off_writes_setting_and_disables_register_buttons(self):
        from schedule_helper import qt_agent_connection as m

        toggle = self.child("localConn.enabled", QCheckBox)
        self.assertTrue(toggle.isChecked())
        self.assertFalse(self.child("localConn.offNote", QLabel).isVisibleTo(self.page))
        self.page.set_detection(m.make_detection())
        self.app.processEvents()
        buttons = [card.primary for card in self.page.cards.values() if card.primary.isVisibleTo(self.page)]
        self.assertTrue(buttons)
        self.assertTrue(all(button.isEnabled() for button in buttons))
        toggle.setChecked(False)
        self.assertNotEqual(self.store.get_setting("agent.local_mcp_enabled"), "1")
        self.assertEqual(m.local_mcp_enabled(self.store), False)
        self.assertTrue(self.child("localConn.offNote", QLabel).isVisibleTo(self.page))
        self.assertFalse(any(button.isEnabled() for button in buttons))
        toggle.setChecked(True)
        self.assertTrue(m.local_mcp_enabled(self.store))
        self.assertTrue(all(button.isEnabled() for button in buttons))


if __name__ == "__main__":
    unittest.main()
