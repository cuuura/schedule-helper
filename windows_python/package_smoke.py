"""Exercise the shipping Windows installer and ZIP from fresh user profiles."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import runpy
import sqlite3
import subprocess
import sys
import tempfile
import time
import zipfile


def wait_for_intro(process):
    user = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows.argtypes = (callback_type, wintypes.LPARAM)
    user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user.IsWindowVisible.argtypes = (wintypes.HWND,)
    seen = set()

    @callback_type
    def inspect(hwnd, unused):
        pid = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == process.pid and user.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(256)
            user.GetWindowTextW(hwnd, title, len(title))
            seen.add(title.value)
        return True

    until = time.monotonic() + 45
    while time.monotonic() < until and process.poll() is None:
        user.EnumWindows(inspect, 0)
        if "첫 실행 · 자료 처리 안내" in seen:
            return
        time.sleep(0.2)
    raise RuntimeError(f"First-run notice missing. Exit={process.poll()}, windows={seen!r}")


def verify(executable, profile, pdf):
    profile.mkdir()
    env = dict(os.environ, LOCALAPPDATA=str(profile))
    result = subprocess.run([executable, "--local-pdf-worker"], input=pdf, capture_output=True,
                            env=env, cwd=profile, check=True, timeout=45)
    assert json.loads(result.stdout) == {"text": "Packaged 2028-05-12", "partial": False}, result.stdout
    child = subprocess.Popen([executable], env=env, cwd=profile)
    try:
        wait_for_intro(child)
        db = profile / "ScheduleHelperSample" / "tasks.sqlite3"
        with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True) as connection:
            assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
            assert connection.execute("SELECT COUNT(*) FROM tasks").fetchone() == (0,)
    finally:
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=15)
    print(f"Clean start, first-run notice, fresh database and packaged PDF worker passed: {executable}", flush=True)


def main(release):
    root = Path(tempfile.mkdtemp(prefix="ScheduleHelper 패키지 "))
    builder = runpy.run_path(str(Path(__file__).resolve().parents[1] / "tests/test_documents.py"))["pdf"]
    pdf = builder(b"BT /F1 14 Tf 45 155 Td (Packaged 2028-05-12) Tj ET")
    install = root / "설치 폴더"
    silent = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]
    subprocess.run([release / "ScheduleHelper-Python-Setup.exe", *silent, "/SP-", f"/DIR={install}"],
                   check=True, timeout=180)
    try:
        verify(install / "ScheduleHelper.exe", root / "설치 사용자", pdf)
    finally:
        subprocess.run([install / "unins000.exe", *silent], check=True, timeout=120)
    portable = root / "압축 해제"
    with zipfile.ZipFile(release / "ScheduleHelper-Python-Portable.zip") as archive:
        archive.extractall(portable)
    verify(portable / "ScheduleHelper" / "ScheduleHelper.exe", root / "포터블 사용자", pdf)


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
