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


def verify(executable, profile, pdf, expected_tasks=(), *, legacy=False):
    profile.mkdir(exist_ok=True)
    log = profile / "startup.log"
    env = dict(os.environ, LOCALAPPDATA=str(profile), SCHEDULEHELPER_SNAPSHOT_LOG=str(log))
    result = subprocess.run([executable, "--local-pdf-worker"], input=pdf, capture_output=True,
                            env=env, cwd=profile, check=True, timeout=45)
    assert json.loads(result.stdout) == {"text": "Packaged 2028-05-12", "partial": False}, result.stdout
    if not legacy:
        spreadsheet = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "legacy-schedule.xls"
        decoded = subprocess.run([executable, "--local-document-worker", ".xls"], input=spreadsheet.read_bytes(),
                                capture_output=True, env=env, cwd=profile, check=True, timeout=45)
        assert "구형 표 제출\t2028-05-12" in json.loads(decoded.stdout)["text"], decoded.stdout
    child = subprocess.Popen([executable], env=env, cwd=profile)
    try:
        wait_for_intro(child)
        db = (profile / "ScheduleHelperSample" / "tasks.sqlite3" if legacy
              else profile / "ScheduleHelper" / "data" / "schedule.db")
        with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True) as connection:
            assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
            assert connection.execute("SELECT id,title FROM tasks ORDER BY id").fetchall() == list(expected_tasks)
            if not legacy:
                assert connection.execute("SELECT COUNT(*) FROM workspace_settings").fetchone() is not None
            if expected_tasks and not legacy:
                ident = expected_tasks[0][0]
                assert connection.execute("SELECT due_date FROM task_deadlines WHERE task_id=?",(ident,)).fetchone() == ("2029-03-02",)
                assert connection.execute("SELECT value FROM workspace_settings WHERE key='work_end'").fetchone() == ("16:45",)

    finally:
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=15)
        if log.exists():
            print(log.read_text(encoding="utf-8"), flush=True)
    print(f"Clean start, first-run notice, fresh database and packaged PDF worker passed: {executable}", flush=True)


def check_installed_upgrade(previous, current, install, profile, expected, pdf, silent):
    import winreg
    registration = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{65966A63-A51F-479C-80A3-FE004E6D025F}_is1"

    def registered_version():
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, registration, 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return winreg.QueryValueEx(key, "DisplayVersion")[0]

    subprocess.run([previous, *silent, "/SP-", f"/DIR={install}"], check=True, timeout=180)
    try:
        assert registered_version() == "0.8.5"
        # Let the installed 0.8.5 executable create its real desktop schema before upgrading.
        verify(install / "ScheduleHelper.exe", profile, pdf, expected_tasks=expected, legacy=True)
        legacy_db = profile / "ScheduleHelperSample" / "tasks.sqlite3"
        with sqlite3.connect(legacy_db) as old:
            old.execute("INSERT INTO task_deadlines(task_id,due_date) VALUES (?,?)", (expected[0][0], "2029-03-02"))
            old.execute("INSERT OR REPLACE INTO sample_settings(key,value) VALUES ('work_end','16:45')")
        # Inno should recover the previous installation path from the shared AppId.
        subprocess.run([current, *silent, "/SP-"], check=True, timeout=180)
        from schedule_helper import __version__
        assert registered_version() == __version__
        verify(install / "ScheduleHelper.exe", profile, pdf, expected_tasks=expected)
        print("Existing installation upgraded in place and legacy task preserved", flush=True)
    finally:
        subprocess.run([install / "unins000.exe", *silent], check=True, timeout=120)


def main(release, previous):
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
    profile = root / "이전 사용자"
    legacy = profile / "ScheduleHelperSample" / "tasks.sqlite3"
    legacy.parent.mkdir(parents=True)
    from schedule_helper.store import TaskStore
    with TaskStore(legacy) as previous_store:
        item = previous_store.add("기존 업무 보존")
    check_installed_upgrade(previous, release / "ScheduleHelper-Python-Setup.exe", root / "이전 설치 폴더",
                            profile, [(item.id, item.title)], pdf, silent)
    portable = root / "압축 해제"
    with zipfile.ZipFile(release / "ScheduleHelper-Python-Portable.zip") as archive:
        archive.extractall(portable)
    verify(portable / "ScheduleHelper" / "ScheduleHelper.exe", root / "포터블 사용자", pdf)


if __name__ == "__main__":
    main(*(Path(arg).resolve() for arg in sys.argv[1:]))
