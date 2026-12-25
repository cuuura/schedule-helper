"""T13 (docs/qa/SYNC-PHASE2.md): 설정 › 서버·휴대폰 연결 화면 — 연결 → QR → 기기 목록 → 연결 해제 (offscreen Qt, 가짜 전송)."""
import os
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton, QRadioButton
from schedule_helper import sync_client
from schedule_helper.desktop import Workspace
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.qt_sync_settings import SyncController, SyncSettings, qr_pixmap

from ui_ids import nav_action, settings_category, show_settings_category

NOW = datetime(2026, 12, 17, 3, 0, tzinfo=timezone.utc)


class FakeServer:
    def __init__(self):
        self.username = None  # 설치 토큰으로 만든 계정은 로그인 정보가 없다
        self.calls = []
        self.devices = [dict(id="d-pc", name="PC", kind="pc", current=True), dict(id="d-ph", name="내 휴대폰", kind="phone")]

    def __call__(self, method, url, headers, body):
        path = url.split("://", 1)[1].partition("/")[2]
        self.calls.append((method, "/" + path, headers.get("Authorization"), body))
        if method == "POST" and path == "v1/accounts":
            if body.get("setup_token") != "good-setup":
                return 401, {"detail": "bad token"}
            return 200, {"account_id": "acc1", "device_id": "d-pc", "token": "pc-token"}
        if method == "POST" and path == "v1/signup":
            if body.get("invite") != "INVITE2345":
                return 403, {"detail": "초대 코드가 맞지 않습니다."}
            self.username = body["username"]
            return 200, {"account_id": "acc1", "device_id": "d-pc", "token": "pc-token", "username": self.username}
        if method == "POST" and path == "v1/login":
            if (body.get("username"), body.get("password")) != ("hong", "password-1"):
                return 401, {"detail": "아이디 또는 비밀번호가 맞지 않습니다."}
            self.username = "hong"
            return 200, {"account_id": "acc1", "device_id": "d-pc", "token": "pc-token", "username": "hong",
                         "new_device": True}
        if headers.get("Authorization") != "Bearer pc-token":
            return 401, {"detail": "no"}
        if method == "GET" and path == "v1/account":
            return 200, {"account_id": "acc1", "username": self.username}
        if method == "POST" and path == "v1/account/credentials":
            self.username = body["username"]
            return 200, {"account_id": "acc1", "username": self.username}
        if method == "GET" and path == "v1/snapshot":
            return 200, {"bundle": {"format": 1, "device": "server", "generation": "g", "changes": []}, "server_seq": 0}
        if method == "POST" and path == "v1/pairings":
            return 200, {"code": "ABCD-2345", "expires_utc": (NOW + timedelta(minutes=10)).isoformat()}
        if method == "POST" and path == "v1/devices":
            return 200, {"token": "mcp-secret-token", "device_id": "d-mcp"}
        if method == "GET" and path == "v1/devices":
            return 200, {"devices": self.devices}
        if method == "DELETE" and path.startswith("v1/devices/"):
            gone = path.rsplit("/", 1)[1]
            self.devices = [item for item in self.devices if item["id"] != gone]
            return 200, {}
        if method == "POST" and path == "v1/changes":
            return 200, {"accepted_through": max([c["seq"] for c in body["changes"]] or [0]), "server_seq": 1}
        if method == "GET" and path.startswith("v1/changes"):
            return 200, {"bundles": [], "server_seq": 0}
        return 404, None


class SyncSettingsScreenTests(unittest.TestCase):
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
        self.card = self.window.agent_page.server_card  # 연결되면 AI 연결 카드도 스레드에서 서버를 부른다
        self.card.transport = self.server
        self.addCleanup(self.wait_card)  # 그 스레드가 업무 DB를 닫은 뒤에 임시 폴더를 지운다
        self.screen = self.window.sync_settings
        self.screen._now = lambda: NOW
        nav_action(self.window, "settings").trigger()
        show_settings_category(self.window, "sync")
        self.app.processEvents()

    def child(self, name, kind=QPushButton):
        found = self.window.findChildren(kind, name)
        self.assertEqual(len(found), 1, name)
        return found[0]

    def type(self, name, text):
        self.child(name, QLineEdit).setText(text)

    def open_legacy(self):
        self.child("sync.legacyToggle").click()

    def connect(self):
        self.type("sync.serverUrl", "http://192.168.0.5:8080/")
        self.open_legacy()
        self.type("sync.setupToken", "good-setup")
        self.child("sync.connect").click()

    def test_page_is_second_category_and_starts_unconnected(self):
        self.assertEqual(settings_category(self.window), "sync")
        self.assertEqual(self.window.settings_bar.keys[:2], ("general", "sync"))
        self.assertEqual(self.window.settings_bar.buttons["sync"].text(), "서버·휴대폰 연결")
        self.assertEqual(self.window.settings_bar.buttons["sync"].status_label.text(), "연결 안 됨")
        self.assertTrue(self.child("sync.loginButton").isVisibleTo(self.screen))
        self.assertFalse(self.child("sync.connect").isVisibleTo(self.screen))
        self.assertFalse(self.child("sync.setupToken", QLineEdit).isVisibleTo(self.screen))
        self.assertFalse(self.child("sync.pair").isVisibleTo(self.screen))
        self.assertFalse(sync_client.is_connected(self.store))

    def test_private_http_has_no_warning_but_public_http_does(self):
        edit, warning = self.child("sync.serverUrl", QLineEdit), self.child("sync.urlWarning", QLabel)
        for text, shown in (("http://192.168.0.5:8080", False), ("http://localhost:8000", False),
                            ("http://my-server.example.com", True), ("https://my-server.example.com", False)):
            edit.setText(text)
            self.assertEqual(warning.isVisibleTo(self.screen), shown, text)

    def test_wrong_setup_token_shows_error_and_saves_nothing(self):
        self.child("sync.serverUrl", QLineEdit).setText("http://127.0.0.1:8000")
        self.open_legacy()
        self.child("sync.setupToken", QLineEdit).setText("wrong")
        self.child("sync.connect").click()
        self.assertTrue(self.child("sync.message", QLabel).isVisibleTo(self.screen))
        self.assertIn("거부", self.child("sync.message", QLabel).text())
        self.assertIsNone(self.store.get_setting("sync_token"))
        self.assertTrue(self.child("sync.connect").isVisibleTo(self.screen))

    def test_connect_pair_token_devices_and_disconnect(self):
        self.connect()
        self.assertTrue(sync_client.is_connected(self.store))
        stored = self.store.get_setting("sync_token")
        self.assertNotIn("pc-token", stored)  # 보호된 형태로 저장
        self.assertEqual(sync_client.unprotect_token(stored), "pc-token")
        self.assertEqual(self.store.get_setting("sync_server_url"), "http://192.168.0.5:8080")
        self.assertFalse(self.child("sync.connect").isVisibleTo(self.screen))
        self.assertEqual(self.window.settings_bar.buttons["sync"].status_label.text(), "연결됨")
        self.assertIn("http://192.168.0.5:8080", self.child("sync.server", QLabel).text())
        self.assertIn("아직 없음", self.child("sync.lastSync", QLabel).text())
        # 이 키들은 PC 전용: 동기화 변경 기록에 오르지 않는다
        from schedule_helper import sync_journal
        keys = {key for change in sync_journal.export_bundle(self.store._connection)["changes"] for key in change["fields"]}
        self.assertFalse([key for key in keys if "sync_" in str(key)])
        self.wait_idle()

        # 휴대폰 연결: 코드를 만들기 전에는 빈 QR 자리·빈 줄이 없다, 만든 뒤 QR + 코드 + 남은 시간
        for name in ("sync.qr", "sync.code", "sync.remaining"):
            self.assertFalse(self.child(name, QLabel).isVisibleTo(self.screen), name)
        self.child("sync.pair").click()
        qr = self.child("sync.qr", QLabel)
        for name in ("sync.qr", "sync.code", "sync.remaining"):
            self.assertTrue(self.child(name, QLabel).isVisibleTo(self.screen), name)
        self.assertFalse(qr.pixmap().isNull())
        self.assertGreater(qr.pixmap().width(), 100)
        self.assertEqual(self.child("sync.code", QLabel).text(), "ABCD-2345")
        self.assertEqual(self.child("sync.remaining", QLabel).text(), "남은 시간 10분 00초")
        self.assertIn("schedulehelper://pair?server=http%3A%2F%2F192.168.0.5%3A8080&code=ABCD-2345", qr.toolTip())
        self.screen._now = lambda: NOW + timedelta(minutes=10, seconds=1)
        self.screen._update_remaining()
        self.assertEqual(self.child("sync.code", QLabel).text(), "")
        self.assertTrue(qr.pixmap() is None or qr.pixmap().isNull())
        self.assertIn("만료", self.child("sync.remaining", QLabel).text())
        self.assertTrue(self.child("sync.remaining", QLabel).isVisibleTo(self.screen))
        self.assertFalse(qr.isVisibleTo(self.screen))

        # AI 연결 토큰 관리는 AI 연결 카테고리로 옮겼다: 안내 한 줄과 이동 버튼만 남는다
        self.assertEqual(self.window.findChildren(QPushButton, "sync.mcp"), [])
        self.assertEqual(self.window.findChildren(QLineEdit, "sync.mcpToken"), [])
        self.child("sync.openAi").click()
        self.assertEqual(settings_category(self.window), "ai")
        show_settings_category(self.window, "sync")
        self.assertIsNone(self.store.get_setting("mcp_token"))

        # 기기 목록: 이 PC에는 해제 버튼이 없고, 휴대폰은 해제할 수 있다
        self.app.processEvents()
        self.assertEqual(len(self.window.findChildren(QLabel, "sync.deviceName.d-pc")), 1)
        self.assertEqual(self.window.findChildren(QPushButton, "sync.remove.d-pc"), [])
        self.child("sync.remove.d-ph").click()
        self.app.processEvents()
        self.assertEqual(self.window.findChildren(QPushButton, "sync.remove.d-ph"), [])
        self.assertIn(("DELETE", "/v1/devices/d-ph", "Bearer pc-token", None), self.server.calls)

        # 이 PC 연결 끊기: 설정이 모두 지워지고 처음 화면으로
        self.child("sync.disconnect").click()
        for key in ("sync_server_url", "sync_token", "sync_account_id", "sync_last_server_seq"):
            self.assertIsNone(self.store.get_setting(key), key)
        self.assertTrue(self.child("sync.loginButton").isVisibleTo(self.screen))
        self.assertEqual(self.window.settings_bar.buttons["sync"].status_label.text(), "연결 안 됨")

    def test_modes_show_their_own_fields(self):
        only_signup = ("sync.invite", "sync.password2")
        self.assertTrue(self.child("sync.mode.login", QRadioButton).isChecked())
        self.assertEqual(self.child("sync.modeHint", QLabel).text(), "다른 PC에서 만든 계정으로 이어 쓰기")
        for name in only_signup:
            self.assertFalse(self.child(name, QLineEdit).isVisibleTo(self.screen), name)
        self.assertFalse(self.child("sync.signupButton").isVisibleTo(self.screen))
        self.child("sync.mode.signup", QRadioButton).click()
        self.assertEqual(self.child("sync.modeHint", QLabel).text(), "서버 관리자에게 받은 초대 코드가 필요합니다")
        for name in only_signup:
            self.assertTrue(self.child(name, QLineEdit).isVisibleTo(self.screen), name)
        self.assertTrue(self.child("sync.signupButton").isVisibleTo(self.screen))
        self.assertFalse(self.child("sync.loginButton").isVisibleTo(self.screen))
        for name in ("sync.password", "sync.password2", "sync.setupToken", "sync.newPassword", "sync.newPassword2"):
            self.assertEqual(self.child(name, QLineEdit).echoMode(), QLineEdit.EchoMode.Password, name)

    def test_signup_checks_confirmation_then_connects(self):
        self.type("sync.serverUrl", "http://192.168.0.5:8080")
        self.child("sync.mode.signup", QRadioButton).click()
        self.type("sync.invite", "INVITE2345")
        self.type("sync.username", "hong")
        self.type("sync.password", "password-1")
        self.type("sync.password2", "password-2")
        self.child("sync.signupButton").click()
        self.assertIn("확인이 다릅니다", self.child("sync.message", QLabel).text())
        self.assertEqual(self.server.calls, [])
        self.type("sync.password2", "password-1")
        self.child("sync.signupButton").click()
        self.wait_idle()
        self.assertTrue(sync_client.is_connected(self.store))
        self.assertEqual(self.child("sync.account", QLabel).text(), "계정: hong")
        self.assertFalse(self.child("sync.credButton").isVisibleTo(self.screen))
        self.assertEqual(self.child("sync.password", QLineEdit).text(), "")
        self.assertNoPasswordStored()

    def test_wrong_password_then_login(self):
        self.type("sync.serverUrl", "http://192.168.0.5:8080")
        self.type("sync.username", "hong")
        self.type("sync.password", "wrong-password")
        self.child("sync.loginButton").click()
        self.assertIn("아이디 또는 비밀번호", self.child("sync.message", QLabel).text())
        self.assertFalse(sync_client.is_connected(self.store))
        self.assertEqual(self.child("sync.password", QLineEdit).text(), "")  # 틀린 비밀번호만 비운다
        self.assertEqual(self.child("sync.username", QLineEdit).text(), "hong")
        self.assertIs(self.child("sync.message", QLabel).parentWidget(), self.screen.before)
        self.child("sync.mode.signup", QRadioButton).click()
        self.assertFalse(self.child("sync.message", QLabel).isVisibleTo(self.screen))
        self.child("sync.mode.login", QRadioButton).click()
        self.type("sync.password", "password-1")
        self.child("sync.loginButton").click()
        self.wait_idle()
        self.assertEqual(self.child("sync.account", QLabel).text(), "계정: hong")
        self.assertIn(("GET", "/v1/snapshot", "Bearer pc-token", None), self.server.calls)
        self.assertNoPasswordStored()

    def test_fields_have_labels_and_legacy_hides_login(self):
        for name, text in (("sync.serverUrl", "서버 주소"), ("sync.invite", "초대 코드"), ("sync.username", "아이디"),
                           ("sync.password", "비밀번호"), ("sync.password2", "비밀번호 확인"),
                           ("sync.setupToken", "설치 토큰"), ("sync.newUsername", "아이디"),
                           ("sync.newPassword", "비밀번호"), ("sync.newPassword2", "비밀번호 확인")):
            caption = self.child(f"{name}.label", QLabel)
            self.assertEqual(caption.text(), text)
            self.assertIs(caption.buddy(), self.child(name, QLineEdit))
        self.open_legacy()
        self.assertEqual(self.child("sync.legacyToggle").text(), "아이디로 로그인하기")
        for name, kind in (("sync.serverUrl", QLineEdit), ("sync.setupToken", QLineEdit), ("sync.connect", QPushButton)):
            self.assertTrue(self.child(name, kind).isVisibleTo(self.screen), name)
        for name, kind in (("sync.username", QLineEdit), ("sync.password", QLineEdit), ("sync.loginButton", QPushButton),
                           ("sync.signupButton", QPushButton), ("sync.mode.login", QRadioButton)):
            self.assertFalse(self.child(name, kind).isVisibleTo(self.screen), name)
        self.open_legacy()
        self.assertTrue(self.child("sync.loginButton").isVisibleTo(self.screen))
        self.assertFalse(self.child("sync.connect").isVisibleTo(self.screen))

    def test_login_reports_how_many_tasks_arrived_under_the_card(self):
        real = sync_client.sync_path

        def pulled(path, **kw):
            return dict(real(path, **kw), tasks=3)

        self.type("sync.serverUrl", "http://192.168.0.5:8080")
        self.type("sync.username", "hong")
        self.type("sync.password", "password-1")
        with mock.patch.object(sync_client, "sync_path", pulled):
            self.child("sync.loginButton").click()
            message = self.child("sync.message", QLabel)
            self.assertIn("받아 옵니다", message.text())
            self.wait_idle()
        self.assertEqual(message.text(), "서버에서 업무 3건을 받았습니다.")
        self.assertIs(message.parentWidget(), self.screen.state_card)

    def test_login_pull_failure_replaces_the_waiting_message(self):
        def refuse(path, **_):
            return dict(ok=False, sent=0, received=0, applied=0, tasks=0, error="서버에 연결할 수 없습니다.")

        self.type("sync.serverUrl", "http://192.168.0.5:8080")
        self.type("sync.username", "hong")
        self.type("sync.password", "password-1")
        with mock.patch.object(sync_client, "sync_path", refuse):
            self.child("sync.loginButton").click()
            self.wait_idle()
        self.assertEqual(self.child("sync.message", QLabel).text(),
                         "서버의 업무를 받지 못했습니다. 서버에 연결할 수 없습니다.")

    def test_pc_name_is_sent_and_ai_rows_named_alike(self):
        self.server.devices += [dict(id="aaaa1111", name="Claude", kind="mcp"), dict(id="bbbb2222", name="Claude", kind="mcp"),
                                dict(id="cccc3333", name="ChatGPT", kind="mcp")]
        self.type("sync.serverUrl", "http://192.168.0.5:8080")
        self.type("sync.username", "hong")
        self.type("sync.password", "password-1")
        with mock.patch("platform.node", return_value="DESKTOP-HOME" + "x" * 40):
            self.child("sync.loginButton").click()
        body = next(call[3] for call in self.server.calls if call[1] == "/v1/login")
        self.assertEqual(body["device_name"], ("DESKTOP-HOME" + "x" * 40)[:40])
        self.wait_idle()
        self.card.refresh()
        self.wait_card()
        for identifier, text in (("aaaa1111", "Claude · AI 연결 · aaaa"), ("bbbb2222", "Claude · AI 연결 · bbbb"),
                                 ("cccc3333", "ChatGPT · AI 연결")):
            self.assertEqual(self.child(f"sync.deviceName.{identifier}", QLabel).text(), text)
            self.assertEqual(self.child(f"serverConn.tokenName.{identifier}", QLabel).text(), text)

    def test_legacy_account_makes_login_information(self):
        self.connect()
        self.wait_idle()
        self.assertEqual(self.child("sync.account", QLabel).text(), "계정: 로그인 정보 없음")
        self.assertTrue(self.child("sync.credButton").isVisibleTo(self.screen))
        self.type("sync.newUsername", "hong")
        self.type("sync.newPassword", "password-1")
        self.type("sync.newPassword2", "password-1")
        self.child("sync.credButton").click()
        self.assertEqual(self.child("sync.account", QLabel).text(), "계정: hong")
        self.assertFalse(self.child("sync.credButton").isVisibleTo(self.screen))
        self.assertNoPasswordStored()

    def assertNoPasswordStored(self):
        self.assertNotIn("password-1", "\n".join(self.store._connection.iterdump()))

    def test_server_down_records_error_without_raising(self):
        self.connect()
        self.wait_idle()

        def refuse(*_):
            raise sync_client.SyncError("서버에 연결할 수 없습니다. 주소와 네트워크를 확인하세요.")

        self.window.sync_controller.transport = refuse
        self.child("sync.syncNow").click()
        self.wait_idle()
        self.assertIn("서버에 연결할 수 없습니다", self.child("sync.state", QLabel).text())
        self.assertEqual(self.window.settings_bar.buttons["sync"].status_label.text(), "오류")
        self.assertIn("서버에 연결할 수 없습니다", self.store.get_setting("sync_last_error"))

    def test_sync_now_records_last_success(self):
        self.connect()
        self.wait_idle()
        self.child("sync.syncNow").click()
        self.wait_idle()
        self.assertIsNotNone(self.store.get_setting("sync_last_ok_utc"))
        self.assertNotIn("아직 없음", self.child("sync.lastSync", QLabel).text())
        self.assertIn("정상", self.child("sync.state", QLabel).text())

    def test_upload_line_counts_down_and_reports_completion(self):
        self.store.add_manual("기존 업무", "2030-05-01")
        self.connect()
        line = self.child("sync.upload", QLabel)
        self.assertIn("서버로 올리는 중", line.text())
        self.wait_idle()
        self.assertIn("기존 데이터를 모두 서버에 올렸습니다", line.text())

        def refuse(*_):
            raise sync_client.SyncError("서버에 연결할 수 없습니다. 주소와 네트워크를 확인하세요.")

        self.window.sync_controller.transport = refuse
        self.store.add_manual("새 업무", "2030-05-02")
        from schedule_helper import sync_journal
        sync_journal.flush(self.store._connection)
        self.child("sync.syncNow").click()
        self.wait_idle()
        self.assertIn("서버로 올릴 변경", line.text())
        self.assertTrue(line.isVisibleTo(self.screen))

    def test_qr_pixmap_is_square_and_nonblank(self):
        pixmap = qr_pixmap("schedulehelper://pair?server=http%3A%2F%2Fx&code=ABC")
        self.assertEqual(pixmap.width(), pixmap.height())
        image = pixmap.toImage()
        module = image.width() / 41  # version 4 (33 modules) + 4-module quiet zone on each side
        corner = int(module * 4.5)  # inside the top-left finder pattern, always dark
        self.assertNotEqual(image.pixelColor(0, 0), image.pixelColor(corner, corner))

    def wait_idle(self, seconds=5):
        controller = self.window.sync_controller
        end = time.time() + seconds
        while time.time() < end:
            self.app.processEvents()
            if not controller.running:
                break
            time.sleep(0.01)
        self.app.processEvents()
        self.assertFalse(controller.running)

    def wait_card(self, seconds=5):
        end = time.time() + seconds
        while (self.card.busy or self.screen.devices_busy) and time.time() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertFalse(self.card.busy or self.screen.devices_busy)


if __name__ == "__main__":
    unittest.main()
