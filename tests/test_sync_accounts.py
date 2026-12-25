"""아이디·비밀번호 계정 (docs/qa/SYNC-PHASE2.md '로그인' L1~L5): 서버, 관리 명령, PC 클라이언트."""
import io
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import fastapi  # noqa: F401
    import httpx  # noqa: F401
    from fastapi.testclient import TestClient
    HAVE_FASTAPI = True
except ImportError:  # Windows 앱 회귀 환경에는 서버가 없다
    HAVE_FASTAPI = False

from schedule_helper import sync_client
from schedule_helper.desktop_store import DesktopStore

SETUP = "setup-token-" + "x" * 40
URL = "http://testserver"
PASSWORD = "correct-horse-1"


def auth(token):
    return {"Authorization": f"Bearer {token}"}


class Transport:
    def __init__(self, client):
        self.client = client

    def __call__(self, method, url, headers, body):
        response = self.client.request(method, url, headers=headers or {}, json=body)
        try:
            return response.status_code, response.json()
        except ValueError:
            return response.status_code, None


@unittest.skipUnless(HAVE_FASTAPI, "fastapi/httpx not installed")
class Base(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.data = self.root / "data"
        self.http = self.start()
        self.net = Transport(self.http)

    def start(self):
        from server.app import create_app

        client = TestClient(create_app(self.data, SETUP))
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        return client

    def server_store(self):
        from server.store import ServerStore

        return ServerStore(self.data)

    def invite(self, **body):
        response = self.http.post("/v1/invites", json=body, headers=auth(SETUP))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["code"]

    def signup(self, username="hong", password=PASSWORD, invite=None):
        return self.http.post("/v1/signup", json={"invite": invite or self.invite(), "username": username,
                                                  "password": password, "device_name": "PC A"})

    def login(self, username="hong", password=PASSWORD):
        return self.http.post("/v1/login", json={"username": username, "password": password, "device_name": "PC B"})

    def legacy(self):
        return self.http.post("/v1/accounts", json={"name": "PC"}, headers=auth(SETUP)).json()

    def credentials(self, token, **body):
        return self.http.post("/v1/account/credentials", json=body, headers=auth(token))


class InviteAndSignup(Base):
    def test_invite_needs_setup_token(self):
        self.assertEqual(self.http.post("/v1/invites", json={}).status_code, 401)
        self.assertEqual(self.http.post("/v1/invites", json={}, headers=auth("wrong")).status_code, 401)
        self.assertEqual(self.http.post("/v1/invites", json={}, headers=auth(self.legacy()["token"])).status_code, 401)
        for days in (0, 366, "7", True):
            self.assertEqual(self.http.post("/v1/invites", json={"days": days}, headers=auth(SETUP)).status_code, 422)
        reply = self.http.post("/v1/invites", json={"note": "홍"}, headers=auth(SETUP)).json()
        self.assertRegex(reply["code"], r"^[A-HJ-NP-Z2-9]{10}$")
        self.assertIn("expires_utc", reply)

    def test_signup_uses_invite_once_and_stores_only_hash(self):
        code = self.invite()
        spaced = f" {code[:5].lower()}-{code[5:]} "
        first = self.signup(invite=spaced)
        self.assertEqual(first.status_code, 200, first.text)
        body = first.json()
        self.assertEqual(body["username"], "hong")
        devices = self.http.get("/v1/devices", headers=auth(body["token"])).json()["devices"]
        self.assertEqual([(d["name"], d["kind"]) for d in devices], [("PC A", "pc")])
        self.assertEqual(self.signup(username="kim", invite=code).status_code, 410)
        with self.server_store().connect() as db:
            stored = db.execute("SELECT password_hash FROM users").fetchone()[0]
        self.assertRegex(stored, r"^scrypt\$16384\$8\$1\$[^$]+\$[^$]+$")
        self.assertNotIn(PASSWORD, stored)

    def test_bad_invite_name_and_password(self):
        self.assertEqual(self.signup(invite="ZZZZZZZZZZ").status_code, 403)
        store = self.server_store()
        expired, _ = store.create_invite(days=-1)
        self.assertEqual(self.signup(invite=expired).status_code, 410)
        code = self.invite()
        for username, password in (("ab", PASSWORD), ("a" * 33, PASSWORD), ("홍길동", PASSWORD), ("has space", PASSWORD),
                                   ("hong\n", PASSWORD), ("hong", "short"), ("hong", "x" * 257)):
            self.assertEqual(self.signup(username, password, code).status_code, 422, (username, password))
        self.assertEqual(self.signup(invite=code).status_code, 200)  # 거절된 시도는 코드를 쓰지 않는다
        other = self.invite()
        self.assertEqual(self.signup("HONG", invite=other).status_code, 409)
        self.assertEqual(self.signup("kim", invite=other).status_code, 200)


class Login(Base):
    def test_login_adds_pc_device(self):
        first = self.signup().json()
        second = self.login("HONG")
        self.assertEqual(second.status_code, 200, second.text)
        body = second.json()
        self.assertEqual((body["account_id"], body["username"], body["new_device"]), (first["account_id"], "hong", True))
        self.assertNotEqual(body["device_id"], first["device_id"])
        self.assertEqual(len(self.http.get("/v1/devices", headers=auth(body["token"])).json()["devices"]), 2)
        store = self.server_store()
        self.assertEqual(store.verify_password("hong", PASSWORD), first["account_id"])
        self.assertIsNone(store.verify_password("hong", "nope-nope"))
        self.assertIsNone(store.verify_password("nobody", PASSWORD))
        self.assertEqual(store.account_username(first["account_id"]), "hong")
        self.assertIsNone(store.account_username("none"))

    def test_wrong_name_and_password_look_the_same(self):
        self.signup()
        wrong, unknown = self.login(password="nope-nope"), self.login("nobody")
        self.assertEqual((wrong.status_code, unknown.status_code), (401, 401))
        self.assertEqual(wrong.json(), unknown.json())

    def test_rate_limit_per_name_then_recovers(self):
        self.signup()
        for _ in range(3):
            self.assertEqual(self.login().status_code, 200)  # 성공은 세지 않는다
        for _ in range(10):
            self.assertEqual(self.login(password="nope-nope").status_code, 401)
        self.assertEqual(self.login().status_code, 429)
        self.assertEqual(self.login("HONG").status_code, 429)
        self.assertEqual(self.login("kim").status_code, 401)  # 다른 아이디는 아직 주소 한도 안
        import time as real
        later = real.time() + 601
        with mock.patch("server.app.time.time", return_value=later):
            self.assertEqual(self.login().status_code, 200)

    def test_rate_limit_per_address(self):
        for number in range(30):
            self.assertEqual(self.login(f"user{number}").status_code, 401)
        self.assertEqual(self.login("another").status_code, 429)

    def test_invite_guessing_is_limited(self):
        for _ in range(30):
            self.assertEqual(self.signup(invite="ZZZZZZZZZZ").status_code, 403)
        self.assertEqual(self.signup(invite="ZZZZZZZZZZ").status_code, 429)


class Credentials(Base):
    def test_legacy_account_gets_login_then_needs_current_password(self):
        old = self.legacy()
        token = old["token"]
        self.assertEqual(self.http.get("/v1/account", headers=auth(token)).json(),
                         {"account_id": old["account_id"], "username": None})
        made = self.credentials(token, username="hong", password=PASSWORD)
        self.assertEqual(made.status_code, 200, made.text)
        self.assertEqual(self.login().json()["account_id"], old["account_id"])
        self.assertEqual(self.credentials(token, username="hong2", password="new-password-1").status_code, 403)
        self.assertEqual(self.credentials(token, username="hong2", password="new-password-1",
                                          current_password="nope-nope").status_code, 403)
        changed = self.credentials(token, username="hong2", password="new-password-1", current_password=PASSWORD)
        self.assertEqual(changed.json()["username"], "hong2")
        self.assertEqual(self.login().status_code, 401)
        self.assertEqual(self.login("hong2", "new-password-1").status_code, 200)

    def test_taken_name_and_non_pc_tokens(self):
        self.signup()
        token = self.legacy()["token"]
        self.assertEqual(self.credentials(token, username="Hong", password=PASSWORD).status_code, 409)
        self.assertEqual(self.credentials(token, username="x", password=PASSWORD).status_code, 422)
        mcp = self.http.post("/v1/devices", json={"name": "AI"}, headers=auth(token)).json()["token"]
        self.assertEqual(self.http.get("/v1/account", headers=auth(mcp)).status_code, 403)
        self.assertEqual(self.credentials(mcp, username="kim", password=PASSWORD).status_code, 403)
        self.assertEqual(self.http.get("/v1/account").status_code, 401)


class Migration(Base):
    def test_old_database_gets_new_tables_and_keeps_devices(self):
        old = self.legacy()
        with self.server_store().connect() as db:
            db.execute("DROP TABLE users")
            db.execute("DROP TABLE invites")
        self.http = self.start()
        self.assertEqual(self.http.get("/v1/account", headers=auth(old["token"])).json()["username"], None)
        self.assertEqual(self.signup().status_code, 200)
        with self.server_store().connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM accounts").fetchone()[0], 2)


class AdminCli(Base):
    def run_admin(self, *argv, passwords=()):
        from server import admin

        out, err, answers = io.StringIO(), io.StringIO(), iter(passwords)
        code = admin.main(list(argv), data_dir=self.data, prompt=lambda _: next(answers), out=out, err=err)
        return code, out.getvalue(), err.getvalue()

    def test_invite_users_reset_password(self):
        self.assertIn("아이디가 없습니다", self.run_admin("users")[1])
        code, out, _ = self.run_admin("invite", "--days", "2", "--note", "새 PC")
        self.assertEqual(code, 0)
        invite = out.split("초대 코드: ")[1].split()[0]
        self.assertEqual(self.signup(invite=invite).status_code, 200)
        self.assertIn("hong\t", self.run_admin("users")[1])
        self.assertEqual(self.run_admin("reset-password", "nobody")[0], 1)
        self.assertEqual(self.run_admin("reset-password", "hong", passwords=("abcdefgh1", "abcdefgh2"))[0], 1)
        self.assertEqual(self.run_admin("reset-password", "hong", passwords=("short", "short"))[0], 1)
        self.assertEqual(self.login().status_code, 200)
        self.assertEqual(self.run_admin("reset-password", "HONG", passwords=("fresh-password", "fresh-password"))[0], 0)
        self.assertEqual(self.login().status_code, 401)
        self.assertEqual(self.login(password="fresh-password").status_code, 200)

    def test_wrong_folder_is_not_created_and_env_is_used(self):
        from server import admin

        missing = self.root / "nowhere"
        err = io.StringIO()
        with mock.patch.dict("os.environ", {"SH_DATA_DIR": str(missing)}):
            self.assertEqual(admin.main(["invite"], out=io.StringIO(), err=err), 1)
        self.assertFalse(missing.exists())
        out = io.StringIO()
        with mock.patch.dict("os.environ", {"SH_DATA_DIR": str(self.data)}):
            self.assertEqual(admin.main(["invite"], out=out), 0)
        self.assertIn("초대 코드", out.getvalue())


class Client(Base):
    def open(self, name):
        store = DesktopStore(self.root / f"{name}.sqlite3", product_profile=True)
        self.addCleanup(store.close)
        return store

    def test_signup_then_login_on_second_pc_pulls_first(self):
        a, b = self.open("a"), self.open("b")
        with mock.patch.object(sync_client, "_on_new_connection") as hook:
            sync_client.signup(a, URL, self.invite(), " hong ", PASSWORD, transport=self.net)
            hook.assert_called_once_with(a)
        self.assertIsNone(a.get_setting(sync_client.K_SNAPSHOT))
        self.assertEqual(sync_client.status(a)["username"], "hong")
        a.add_manual("업무 하나", "2030-05-01")
        self.assertTrue(sync_client.sync_once(a, transport=self.net)["ok"])
        with mock.patch.object(sync_client, "_on_new_connection") as hook:
            sync_client.login(b, URL, "hong", PASSWORD, transport=self.net)
            hook.assert_called_once_with(b)
        self.assertEqual(b.get_setting(sync_client.K_SNAPSHOT), "1")
        result = sync_client.sync_once(b, transport=self.net)
        self.assertTrue(result["ok"], result)
        self.assertEqual([r[0] for r in b._connection.execute("SELECT title FROM tasks")], ["업무 하나"])
        for store in (a, b):
            self.assertNotIn(PASSWORD, "\n".join(store._connection.iterdump()))
        sync_client.disconnect(b)
        self.assertIsNone(sync_client.status(b)["username"])

    def test_errors_show_server_reason_and_save_nothing(self):
        a = self.open("a")
        self.signup()
        for call, text in (
                (lambda: sync_client.login(a, URL, "hong", "nope-nope", transport=self.net), "아이디 또는 비밀번호"),
                (lambda: sync_client.signup(a, URL, "ZZZZZZZZZZ", "kim", PASSWORD, transport=self.net), "초대 코드"),
                (lambda: sync_client.signup(a, URL, self.invite(), "hong", PASSWORD, transport=self.net), "이미 쓰는"),
                (lambda: sync_client.login(a, URL, "", PASSWORD, transport=self.net), "아이디를 입력"),
                (lambda: sync_client.login(a, URL, "hong", "", transport=self.net), "비밀번호를 입력"),
                (lambda: sync_client.login(a, URL, "hong", PASSWORD, transport=lambda *_: (404, None)), "업데이트")):
            with self.assertRaises(sync_client.SyncError) as caught:
                call()
            self.assertIn(text, str(caught.exception))
        self.assertFalse(sync_client.is_connected(a))

    def test_legacy_connection_sets_credentials(self):
        a = self.open("a")
        sync_client.connect(a, URL, SETUP, transport=self.net)
        self.assertIsNone(sync_client.account_info(a, transport=self.net)["username"])
        sync_client.set_credentials(a, "hong", PASSWORD, transport=self.net)
        self.assertEqual(sync_client.account_info(a, transport=self.net)["username"], "hong")
        self.assertEqual(sync_client.status(a)["username"], "hong")
        with self.assertRaises(sync_client.SyncError) as caught:
            sync_client.set_credentials(a, "hong", "new-password-1", "nope-nope", transport=self.net)
        self.assertIn("지금 비밀번호", str(caught.exception))
        sync_client.set_credentials(a, "hong", "new-password-1", PASSWORD, transport=self.net)
        self.assertEqual(self.login(password="new-password-1").status_code, 200)


if __name__ == "__main__":
    unittest.main()
