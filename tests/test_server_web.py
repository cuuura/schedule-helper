"""서버 웹 페이지: 초대 코드 회원 가입, 로그인, 회원 전용 앱 내려받기."""

import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from fastapi.testclient import TestClient
    HAVE_FASTAPI = True
except ImportError:  # Windows 앱 회귀 환경: 서버 시험은 건너뜀
    HAVE_FASTAPI = False

SETUP = "setup-token-" + "x" * 40
PASSWORD = "correct horse 1"


@unittest.skipUnless(HAVE_FASTAPI, "fastapi not installed")
class WebTest(unittest.TestCase):
    def setUp(self):
        from server.app import create_app

        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.app = create_app(self.root, SETUP, "http://testserver")
        self.client = TestClient(self.app)
        folder = self.root / "downloads"
        folder.mkdir()
        (folder / "ScheduleHelper-Python-Setup.exe").write_bytes(b"MZ-setup")
        (folder / "ScheduleHelper-Python-Portable-Chorong.zip").write_bytes(b"PK-chorong")
        (folder / "ScheduleHelper-Android.apk").write_bytes(b"PK-apk")
        (folder / "notes.txt").write_text("secret")

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def invite(self):
        reply = self.client.post("/v1/invites", headers={"Authorization": f"Bearer {SETUP}"}, json={})
        return reply.json()["code"]

    def csrf(self, path):
        page = self.client.get(path)
        return re.search(r'name="csrf" value="([0-9a-f]{64})"', page.text).group(1)

    def signup(self, username="member", password=PASSWORD, invite=None, confirm=None):
        csrf = self.csrf("/signup")
        return self.client.post("/signup", data={"csrf": csrf, "invite": invite or self.invite(), "username": username,
                                                 "password": password, "password2": confirm or password},
                                follow_redirects=False)

    def login(self, username="member", password=PASSWORD):
        csrf = self.csrf("/login")
        return self.client.post("/login", data={"csrf": csrf, "username": username, "password": password},
                                follow_redirects=False)

    def test_visitor_sees_login_and_cannot_download(self):
        page = self.client.get("/download")
        self.assertEqual(page.status_code, 200)
        self.assertIn("업무 비서 로그인", page.text)
        self.assertNotIn("ScheduleHelper-Python-Setup.exe", page.text)
        self.assertNotIn("github.com", page.text)
        for name in ("ScheduleHelper-Python-Setup.exe", "ScheduleHelper-Android.apk", "ScheduleHelper-Android/apk"):
            reply = self.client.get(f"/download/{name}", follow_redirects=False)
            self.assertEqual(reply.status_code, 303)
            self.assertEqual(reply.headers["location"], "/login")

    def test_signup_with_invite_then_download(self):
        reply = self.signup()
        self.assertEqual(reply.status_code, 200)
        page = self.client.get("/").text
        self.assertIn('href="/download/ScheduleHelper-Python-Setup/exe"', page)
        self.assertIn('href="/download/ScheduleHelper-Python-Portable-Chorong/zip"', page)
        self.assertIn('href="/download/ScheduleHelper-Android/apk"', page)
        self.assertNotIn('.exe"', page)  # 주소 끝이 .exe·.apk면 막는 프록시가 있다
        self.assertNotIn('.apk"', page)
        reply = self.client.get("/download/ScheduleHelper-Python-Setup/exe")
        self.assertEqual(reply.content, b"MZ-setup")
        self.assertIn('filename="ScheduleHelper-Python-Setup.exe"', reply.headers["content-disposition"])
        self.assertIn("암호 필요", page)
        self.assertNotIn("notes.txt", page)
        self.assertNotIn("github.com", page)
        reply = self.client.get("/download/ScheduleHelper-Android.apk")
        self.assertEqual(reply.content, b"PK-apk")
        self.assertEqual(reply.headers["content-type"], "application/vnd.android.package-archive")
        self.assertIn("attachment", reply.headers["content-disposition"])
        self.assertEqual(self.client.get("/download/ScheduleHelper-Python-Setup.exe").content, b"MZ-setup")
        # 웹 가입은 기기를 만들지 않고, 같은 아이디로 PC 앱 로그인이 된다
        token = self.client.post("/v1/login", json={"username": "member", "password": PASSWORD}).json()["token"]
        devices = self.client.get("/v1/devices", headers={"Authorization": f"Bearer {token}"}).json()
        devices = devices["devices"] if isinstance(devices, dict) else devices
        self.assertEqual(len(devices), 1)

    def test_signup_errors(self):
        self.assertIn("초대 코드가 맞지 않습니다", self.signup(invite="WRONGCODE1").text)
        self.assertIn("비밀번호 확인이 다릅니다", self.signup(confirm="different pass").text)
        code = self.invite()
        self.assertEqual(self.signup(invite=code).status_code, 200)
        self.client.cookies.clear()
        self.assertIn("이미 쓴 초대 코드입니다", self.signup("other", invite=code).text)

    def test_login_logout_and_password_change(self):
        self.signup()
        self.client.cookies.clear()
        self.assertIn("아이디 또는 비밀번호가 맞지 않습니다", self.login(password="wrong password").text)
        self.assertEqual(self.login().status_code, 200)
        self.assertIn("로그아웃", self.client.get("/").text)
        csrf = self.csrf("/")
        self.client.post("/logout", data={"csrf": csrf}, follow_redirects=False)
        self.assertIn("업무 비서 로그인", self.client.get("/").text)
        # 비밀번호가 바뀌면 그 전 로그인 쿠키는 무효
        self.login()
        from server.store import ServerStore
        ServerStore(self.root).reset_password("member", "brand new pass")
        self.assertIn("업무 비서 로그인", self.client.get("/").text)

    def test_forms_need_csrf_and_cookie_is_signed(self):
        self.signup()
        cookie = self.client.cookies.get("sh_web")
        self.client.cookies.clear()
        reply = self.client.post("/login", data={"csrf": "0" * 64, "username": "member", "password": PASSWORD},
                                 follow_redirects=False)
        self.assertEqual(reply.status_code, 400)
        account, expires, signature = cookie.split(".")
        self.client.cookies.set("sh_web", f"{account}.{int(expires) + 1}.{signature}")
        self.assertIn("업무 비서 로그인", self.client.get("/").text)

    def test_only_listed_files_can_be_downloaded(self):
        self.signup()
        for name in ("notes.txt", "server.sqlite3", "web_session.key", "..%2Fserver.sqlite3", "missing.apk", "notes/txt", "web_session/key", "server/sqlite3"):
            self.assertEqual(self.client.get(f"/download/{name}").status_code, 404, name)

    def test_empty_folder_message(self):
        self.signup()
        for path in (self.root / "downloads").iterdir():
            path.unlink()
        page = self.client.get("/").text
        self.assertIn("아직 올려 둔 PC 설치 파일이 없습니다", page)
        self.assertIn("아직 올려 둔 안드로이드 설치 파일이 없습니다", page)

    def test_admin_upload_replace_list_and_remove(self):
        auth = {"Authorization": f"Bearer {SETUP}"}
        self.assertEqual(self.client.put("/v1/admin/downloads/ScheduleHelper-Android-Chorong.apk", content=b"x").status_code, 401)
        self.assertEqual(self.client.put("/v1/admin/downloads/ScheduleHelper-Android-Chorong.apk", content=b"x",
                                         headers={"Authorization": "Bearer wrong-token-xxxx"}).status_code, 401)
        for bad in ("notes.txt", ".hidden.apk", "a%2Fb.apk"):
            self.assertIn(self.client.put(f"/v1/admin/downloads/{bad}", content=b"x", headers=auth).status_code, (404, 422), bad)
        self.assertEqual(self.client.put("/v1/admin/downloads/empty.apk", content=b"", headers=auth).status_code, 422)
        reply = self.client.put("/v1/admin/downloads/ScheduleHelper-Android-Chorong.apk", content=b"PK-new" * 1000, headers=auth)
        self.assertEqual(reply.json(), {"name": "ScheduleHelper-Android-Chorong.apk", "bytes": 6000, "complete": True})
        self.client.put("/v1/admin/downloads/ScheduleHelper-Android.apk", content=b"PK-v2", headers=auth)
        names = [f["name"] for f in self.client.get("/v1/admin/downloads", headers=auth).json()["files"]]
        self.assertIn("ScheduleHelper-Android-Chorong.apk", names)
        self.assertEqual([p.name for p in (self.root / "downloads").iterdir() if p.name.endswith(".part")], [])
        self.signup()
        self.assertEqual(self.client.get("/download/ScheduleHelper-Android.apk").content, b"PK-v2")
        self.assertEqual(self.client.delete("/v1/admin/downloads/ScheduleHelper-Android.apk", headers=auth).status_code, 200)
        self.assertEqual(self.client.get("/download/ScheduleHelper-Android.apk").status_code, 404)

    def test_admin_upload_in_parts(self):
        auth = {"Authorization": f"Bearer {SETUP}"}
        url = "/v1/admin/downloads/ScheduleHelper-Android.apk"
        data = bytes(range(256)) * 40  # 10240
        reply = self.client.put(f"{url}?offset=0&total={len(data)}", content=data[:4000], headers=auth)
        self.assertEqual(reply.json(), {"name": "ScheduleHelper-Android.apk", "bytes": 4000, "complete": False})
        self.assertEqual(self.client.put(f"{url}?offset=3000&total={len(data)}", content=data[3000:], headers=auth).status_code, 409)
        self.assertEqual(self.client.put(f"{url}?offset=4000", content=data[4000:], headers=auth).status_code, 422)
        self.signup()
        self.assertEqual(self.client.get("/download/ScheduleHelper-Android.apk").content, b"PK-apk")  # 다 받기 전에는 그대로
        self.assertNotIn(".upload", self.client.get("/").text)
        self.client.put(url, content=data[4000:8000], headers={**auth, "X-Upload-Offset": "4000", "X-Upload-Total": str(len(data))})
        self.assertEqual(self.client.put(f"{url}?offset=8000&total={len(data)}", content=data[8000:] + b"x", headers=auth).status_code, 413)
        reply = self.client.put(f"{url}?offset=8000&total={len(data)}", content=data[8000:], headers=auth)
        self.assertEqual(reply.json()["complete"], True)
        self.assertEqual(self.client.get("/download/ScheduleHelper-Android.apk").content, data)
        self.assertEqual([p.name for p in (self.root / "downloads").iterdir() if p.name.startswith(".")], [])

    def test_admin_upload_name_in_header(self):
        auth = {"Authorization": f"Bearer {SETUP}"}
        reply = self.client.put("/v1/admin/downloads/", content=b"MZ-v2",
                                headers={**auth, "X-Upload-Name": "ScheduleHelper-Python-Setup.exe", "X-Upload-Offset": "0", "X-Upload-Total": "5"})
        self.assertEqual(reply.json(), {"name": "ScheduleHelper-Python-Setup.exe", "bytes": 5, "complete": True})
        self.assertEqual(self.client.put("/v1/admin/downloads/", content=b"x", headers={**auth, "X-Upload-Name": "../x.exe"}).status_code, 422)
        self.assertEqual(self.client.put("/v1/admin/downloads/", content=b"x", headers=auth).status_code, 422)
        self.assertEqual(self.client.put("/v1/admin/downloads/", content=b"x", headers={"X-Upload-Name": "a.exe"}).status_code, 401)
        self.signup()
        self.assertEqual(self.client.get("/download/ScheduleHelper-Python-Setup.exe").content, b"MZ-v2")

    def test_android_and_setup_zips_are_grouped_and_labelled(self):
        folder = self.root / "downloads"
        for path in folder.iterdir():
            path.unlink()
        for name in ("ScheduleHelper-Python-Setup.zip", "ScheduleHelper-Python-Portable.zip", "ScheduleHelper-Android-Chorong.zip"):
            (folder / name).write_bytes(b"PK")
        self.signup()
        page = self.client.get("/").text
        pc, android = page.split("안드로이드 (Android 10 이상)")
        self.assertIn("업무 비서 설치 파일(zip)", pc)
        self.assertIn("업무 비서 포터블(zip)", pc)
        self.assertLess(pc.index("Setup"), pc.index("Portable"))
        self.assertIn("업무 비서 초롱 (zip 안에 APK)", android)
        self.assertNotIn("Android", pc)

    def test_lost_session_after_login_is_explained(self):
        self.signup()
        reply = self.login()
        self.assertEqual(reply.status_code, 200)  # 리디렉션 없이 바로 내려받기 화면
        self.assertIn("로그아웃", reply.text)
        self.assertIn("sh_web=", reply.headers["set-cookie"])
        self.client.cookies.delete("sh_web")
        self.assertIn("브라우저에 로그인 상태가 저장되지 않았습니다", self.client.get("/download?login=1").text)
        self.client.cookies.set("sh_web", "0" * 32 + ".9999999999.bad")
        self.assertIn("로그인 상태를 확인하지 못했습니다", self.client.get("/download?login=1").text)
        self.assertNotIn("class=\"error\"", self.client.get("/download").text)

    def test_download_page_with_and_without_slash_does_not_redirect(self):
        # 사용자 프록시가 /download를 /download/로 301 보내고 서버가 다시 /download로 307 보내 고리가 생겼다(2026-12-28)
        for path in ("/download", "/download/", "/download/?login=1"):
            reply = self.client.get(path, follow_redirects=False)
            self.assertEqual(reply.status_code, 200, path)

    def test_api_routes_still_work(self):
        self.assertEqual(self.client.get("/v1/health").json()["status"], "ok")


if __name__ == "__main__":
    unittest.main()
