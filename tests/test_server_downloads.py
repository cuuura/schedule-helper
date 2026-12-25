"""서버의 앱 내려받기 페이지(/, /download, /download/<apk>)."""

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


@unittest.skipUnless(HAVE_FASTAPI, "fastapi not installed")
class DownloadPageTest(unittest.TestCase):
    def setUp(self):
        from server.app import create_app

        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.client = TestClient(create_app(self.root, SETUP, "https://sync.example.com"))

    def tearDown(self):
        self.client.close()
        self.tmp.cleanup()

    def test_page_links_pc_release_files_without_apks(self):
        for path in ("/", "/download"):
            reply = self.client.get(path)
            self.assertEqual(reply.status_code, 200)
            self.assertIn("text/html", reply.headers["content-type"])
            for name in ("ScheduleHelper-Python-Setup.exe", "ScheduleHelper-Python-Portable.zip",
                         "ScheduleHelper-Python-Setup-Chorong.exe", "ScheduleHelper-Python-Portable-Chorong.zip"):
                self.assertIn(f"https://github.com/cuuura/schedule-helper/releases/latest/download/{name}", reply.text)
            self.assertIn("아직 올려 둔 안드로이드 설치 파일이 없습니다", reply.text)

    def test_apks_in_downloads_folder_are_listed_and_served(self):
        folder = self.root / "downloads"
        folder.mkdir()
        (folder / "ScheduleHelper-Android.apk").write_bytes(b"PK-standard")
        (folder / "ScheduleHelper-Android-Chorong.apk").write_bytes(b"PK-chorong")
        (folder / "notes.txt").write_text("secret")
        page = self.client.get("/").text
        self.assertIn('href="/download/ScheduleHelper-Android.apk"', page)
        self.assertIn('href="/download/ScheduleHelper-Android-Chorong.apk"', page)
        self.assertIn("업무 비서 초롱", page)
        self.assertNotIn("notes.txt", page)
        reply = self.client.get("/download/ScheduleHelper-Android.apk")
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.content, b"PK-standard")
        self.assertEqual(reply.headers["content-type"], "application/vnd.android.package-archive")
        self.assertIn("attachment", reply.headers["content-disposition"])

    def test_only_apks_in_the_folder_can_be_downloaded(self):
        (self.root / "downloads").mkdir()
        (self.root / "downloads" / "notes.txt").write_text("secret")
        for name in ("notes.txt", "server.sqlite3", "..%2Fserver.sqlite3", "missing.apk"):
            self.assertEqual(self.client.get(f"/download/{name}").status_code, 404, name)

    def test_api_routes_still_work(self):
        self.assertEqual(self.client.get("/v1/health").json()["status"], "ok")


if __name__ == "__main__":
    unittest.main()
