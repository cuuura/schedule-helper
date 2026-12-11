"""Exercise the shipping Windows installer and ZIP from fresh user profiles."""
import ctypes
from ctypes import wintypes
from contextlib import closing
import json
import os
from pathlib import Path
import runpy
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import zipfile


FIRST_RUN_TITLE = "첫 실행 · 시작 안내"
LEGACY_FIRST_RUN_TITLE = "첫 실행 · 자료 처리 안내"  # the installed 0.8.5 release this smoke upgrades from


def wait_for_window(process, expected_title):
    user = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows.argtypes = (callback_type, wintypes.LPARAM)
    user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user.IsWindowVisible.argtypes = (wintypes.HWND,)
    seen = {}

    @callback_type
    def inspect(hwnd, unused):
        pid = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == process.pid and user.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(256)
            user.GetWindowTextW(hwnd, title, len(title))
            seen[title.value] = hwnd
        return True

    until = time.monotonic() + 45
    while time.monotonic() < until and process.poll() is None:
        user.EnumWindows(inspect, 0)
        if expected_title in seen:
            return seen[expected_title]
        time.sleep(0.2)
    raise RuntimeError(f"Window {expected_title!r} missing. Exit={process.poll()}, windows={list(seen)!r}")


def app_database(executable):
    """The packaged app keeps its data beside the exe: <exe folder>\\data\\schedule.db (logs\\ and backups\\ next to it)."""
    return Path(executable).resolve().parent / "data" / "schedule.db"


def mcp_task_titles(executable, profile):
    """Ask ``<exe> --mcp`` (same exe, same data root as the GUI) for every task; returns the titles."""
    env = dict(os.environ, LOCALAPPDATA=str(profile))
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "schedule-helper-smoke", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "list_tasks", "arguments": {"status": "전체"}}},
    ]
    stdin = "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in requests).encode("utf-8")
    result = subprocess.run([str(executable), "--mcp"], input=stdin, capture_output=True, env=env, cwd=profile,
                            check=True, timeout=60)
    replies = [json.loads(line) for line in result.stdout.decode("utf-8").splitlines() if line.strip()]
    return json.dumps(replies[-1], ensure_ascii=False)


def make_alias(profile):
    """A directory junction naming the same folder with a different spelling (like an 8.3 name or a redirected profile)."""
    import _winapi

    alias = profile.parent / (profile.name + "_alias")
    _winapi.CreateJunction(str(profile), str(alias))
    return alias


def remove_alias(alias):
    try:
        os.rmdir(alias)  # removes only the junction, never its target
    except OSError:
        pass


def verify_old_layout_move(executable, profile, title="기존 위치 업무"):
    """Old %LOCALAPPDATA%\\ScheduleHelper layout -> data moved beside the exe once, old copy kept, MCP sees the same DB.

    The old app's pointer working-database.json names the old DB through a junction (another spelling of the same
    folder), which is what made RC67/RC68 write only a pointer and mark the old folder as moved.
    """
    from schedule_helper.desktop_store import DesktopStore

    old = profile / "ScheduleHelper" / "data" / "schedule.db"
    old.parent.mkdir(parents=True)
    with DesktopStore(old, product_profile=True) as store:
        store.add_manual(title)
    alias = make_alias(profile)
    try:
        aliased_old = alias / "ScheduleHelper" / "data" / "schedule.db"
        assert aliased_old.is_file() and aliased_old != old
        pointer = old.parent / "working-database.json"
        pointer.write_text(json.dumps({"database": str(aliased_old)}), encoding="utf-8")
        new = app_database(executable)
        assert not new.exists(), "The extracted app must start without data"
        env = dict(os.environ, LOCALAPPDATA=str(profile))
        child = subprocess.Popen([str(executable)], env=env, cwd=profile)
        try:
            wait_for_window(child, FIRST_RUN_TITLE)
            assert new.is_file(), "The old data was not moved beside the exe"
            with closing(sqlite3.connect(new.as_uri() + "?mode=ro", uri=True)) as connection:
                assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
                assert [row[0] for row in connection.execute("SELECT title FROM tasks")] == [title]
            assert (new.parent.parent / "logs" / "session.json").is_file(), "logs\\ must sit beside the exe"
            assert (new.parent.parent / "logs" / "data-move.log").is_file(), "No logs\\data-move.log"
            assert (profile / "ScheduleHelper" / "moved-to-new-location.txt").is_file(), "No marker in the old folder"
            assert old.is_file(), "The old copy must be kept"
            assert not (profile / "ScheduleHelper" / "logs").exists(), "The app must not log under %LOCALAPPDATA% any more"
            new_pointer = new.parent / "working-database.json"
            if new_pointer.is_file():
                target = json.loads(new_pointer.read_text(encoding="utf-8"))["database"]
                assert Path(target).resolve() == new.resolve(), f"The new pointer still names the old DB: {target}"
        finally:
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=15)
        assert title in mcp_task_titles(executable, profile), "--mcp did not read the same database as the GUI"
        print(f"Old layout (pointer through a junction) moved beside the exe, logs\\ present, --mcp reads the same DB: {executable}", flush=True)
        verify_pointer_only_repair(executable, profile, title, aliased_old)
    finally:
        remove_alias(alias)


def verify_pointer_only_repair(executable, profile, title, aliased_old):
    """RC67/RC68 state: new data\\ holds only a pointer to the old DB and the old folder is marked moved -> repaired at start."""
    new = app_database(executable)
    for name in ("schedule.db", "schedule.db-wal", "schedule.db-shm"):
        (new.parent / name).unlink(missing_ok=True)
    (new.parent / "working-database.json").write_text(json.dumps({"database": str(aliased_old)}), encoding="utf-8")
    assert (profile / "ScheduleHelper" / "moved-to-new-location.txt").is_file()
    env = dict(os.environ, LOCALAPPDATA=str(profile))
    child = subprocess.Popen([str(executable)], env=env, cwd=profile)
    try:
        deadline = time.monotonic() + 60
        while not new.is_file() and time.monotonic() < deadline and child.poll() is None:
            time.sleep(0.5)
        wait_for_window(child, FIRST_RUN_TITLE)
        assert new.is_file(), "The pointer-only state was not repaired"
        with closing(sqlite3.connect(new.as_uri() + "?mode=ro", uri=True)) as connection:
            assert [row[0] for row in connection.execute("SELECT title FROM tasks")] == [title]
    finally:
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=15)
    print(f"Pointer-only broken state repaired at start: {executable}", flush=True)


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
        wait_for_window(child, LEGACY_FIRST_RUN_TITLE if legacy else FIRST_RUN_TITLE)
        db = (profile / "ScheduleHelperSample" / "tasks.sqlite3" if legacy else app_database(executable))
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as connection:
            assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
            assert connection.execute("SELECT id,title FROM tasks ORDER BY id").fetchall() == list(expected_tasks)
            if not legacy:
                assert connection.execute("SELECT COUNT(*) FROM workspace_settings").fetchone() is not None
                assert not (profile / "ScheduleHelper" / "data").exists(), "Data must live beside the exe, not under %LOCALAPPDATA%"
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


def verify_update_failure_and_recovery(current, previous, profile, legacy_db, expected):
    env = dict(os.environ, LOCALAPPDATA=str(profile))
    current_db = app_database(current)
    withheld = current_db.with_name("업데이트 후 DB 보존.sqlite3")
    original = legacy_db.read_bytes()
    current_db.rename(withheld)
    try:
        child = subprocess.Popen([current], env=env, cwd=profile)
        try:
            hwnd = wait_for_window(child, "업무 저장소 열기 실패")
            user = ctypes.WinDLL("user32", use_last_error=True)
            user.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
            user.PostMessageW.restype = wintypes.BOOL
            assert user.PostMessageW(hwnd, 0x0010, 0, 0), "Could not close the startup diagnostic"
            assert child.wait(timeout=15) == 2
        finally:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=15)
        assert not current_db.exists(), "Failed startup silently recreated the selected database"
        assert legacy_db.read_bytes() == original, "Failed startup changed the legacy source"

        recovered = profile / "복구 사본.sqlite3"
        with closing(sqlite3.connect(legacy_db.as_uri() + "?mode=ro", uri=True)) as source:
            with closing(sqlite3.connect(recovered)) as destination:
                source.backup(destination)
        image = profile / "이전 버전 복구.png"
        subprocess.run([previous, "--db", recovered, "--snapshot", "dashboard", "--output", image],
                       env=env, cwd=profile, check=True, timeout=60)
        assert image.is_file() and image.stat().st_size > 0
        with closing(sqlite3.connect(recovered.as_uri() + "?mode=ro", uri=True)) as copy:
            assert copy.execute("SELECT id,title FROM tasks ORDER BY id").fetchall() == list(expected)
            assert copy.execute("SELECT due_date FROM task_deadlines WHERE task_id=?",
                                (expected[0][0],)).fetchone() == ("2029-03-02",)
            assert copy.execute("SELECT value FROM sample_settings WHERE key='work_end'").fetchone() == ("16:45",)
        assert legacy_db.read_bytes() == original, "Opening the recovery copy changed the legacy source"
        print("AT-29: the updated EXE stopped on a missing DB; the real 0.8.5 EXE opened the preserved recovery copy",
              flush=True)
    finally:
        if not current_db.exists():
            withheld.rename(current_db)


def verify_reset_after_upgrade(profile, legacy_db, expected, active):
    """Exercise a disposable copy migrated by the packaged app from a real 0.8.5 DB."""
    from schedule_helper.command_store import CommandService
    from schedule_helper.desktop_store import DesktopStore
    from schedule_helper.planning import PlanningStore

    previous = legacy_db.read_bytes()
    isolated = profile / "초기화 검증 사본"
    isolated.mkdir()
    path = PlanningStore.copy_database(active, isolated / "migrated.db")
    with DesktopStore(path, product_profile=True, require_existing=True) as store:
        service = CommandService(store)
        store.save_category("이관 확인용 구분", "#164E63")
        categories = store.categories(include_archived=True)
        request = service.request_workspace_reset()
        assert [(task["id"], task["title"]) for task in store.tasks()] == list(expected)
        assert service.apply(request["id"], request["fingerprint"], permanent=True) == 1
        assert service.apply(request["id"], request["fingerprint"], permanent=True) == 0

    with DesktopStore(path, product_profile=True, require_existing=True) as reopened:
        assert not reopened.tasks()
        assert reopened.categories(include_archived=True) == categories
        assert reopened.get_setting("work_end") == "16:45"
        assert reopened._connection.execute("PRAGMA foreign_key_check").fetchall() == []
    with DesktopStore(active, read_only=True) as original:
        assert [(task["id"], task["title"]) for task in original.tasks()] == list(expected)
    assert legacy_db.read_bytes() == previous
    print("Disposable 0.8.5 migration reset preserved settings, categories and the original profile", flush=True)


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
        with closing(sqlite3.connect(legacy_db, isolation_level=None)) as old:
            old.execute("INSERT INTO task_deadlines(task_id,due_date) VALUES (?,?)", (expected[0][0], "2029-03-02"))
            old.execute("INSERT OR REPLACE INTO sample_settings(key,value) VALUES ('work_end','16:45')")
        prior_app = install.with_name("이전 버전 복구 실행 파일")
        shutil.copytree(install, prior_app, ignore=shutil.ignore_patterns("unins*"))
        # Inno should recover the previous installation path from the shared AppId.
        subprocess.run([current, *silent, "/SP-"], check=True, timeout=180)
        from schedule_helper import __version__
        assert registered_version() == __version__
        verify(install / "ScheduleHelper.exe", profile, pdf, expected_tasks=expected)
        verify_update_failure_and_recovery(install / "ScheduleHelper.exe", prior_app / "ScheduleHelper.exe",
                                           profile, legacy_db, expected)
        verify_reset_after_upgrade(profile, legacy_db, expected, app_database(install / "ScheduleHelper.exe"))
        print("Existing installation upgraded in place and legacy task preserved", flush=True)
    finally:
        subprocess.run([install / "unins000.exe", *silent], check=True, timeout=120)


def long_path(path):
    """*path* with 8.3 short components (C:\\Users\\RUNNER~1) expanded; the input unchanged when that fails."""
    text = str(path)
    try:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetLongPathNameW.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
        kernel.GetLongPathNameW.restype = wintypes.DWORD
        buffer = ctypes.create_unicode_buffer(32768)
        length = kernel.GetLongPathNameW(text, buffer, len(buffer))
        if 0 < length < len(buffer):
            return buffer.value
    except (OSError, AttributeError):
        pass
    return text


def folder_prefix(folder):
    """Lower-case long-form path of *folder* with a trailing backslash, for prefix comparison."""
    return long_path(Path(folder).resolve()).lower().rstrip("\\") + "\\"


def matching_pids(process_lines, folder):
    """PIDs from ``pid|executable path`` lines whose path lies under *folder*; both sides use the long path form."""
    prefix = folder_prefix(folder)
    pids = []
    for line in process_lines.splitlines():
        pid, _, path = line.partition("|")
        if pid.strip().isdigit() and long_path(path.strip()).lower().startswith(prefix):
            pids.append(int(pid))
    return pids


def process_lines():
    """Raw ``pid|ExecutablePath`` lines of every running ScheduleHelper.exe (UTF-8, so Korean folder names survive)."""
    script = ("[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
              "Get-CimInstance Win32_Process -Filter \"Name='ScheduleHelper.exe'\" | "
              "ForEach-Object { \"$($_.ProcessId)|$($_.ExecutablePath)\" }")
    return subprocess.run(["powershell.exe", "-NoProfile", "-Command", script], capture_output=True,
                          check=True, timeout=60).stdout.decode("utf-8", errors="replace")


def running_from(folder):
    """PIDs of ScheduleHelper.exe processes whose executable lives under *folder* (matched by full path)."""
    return matching_pids(process_lines(), folder)


def check_uninstall_closes_running_app(setup, root, silent):
    """A silent uninstall must end the running GUI and --mcp processes of {app} (but not a copy elsewhere), remove
    every program file and keep data, backups and logs (docs/qa/UNINSTALL-RUNNING-APP.md)."""
    install = root / "실행 중 제거 폴더"
    profile = root / "실행 중 제거 사용자"
    profile.mkdir()
    subprocess.run([setup, *silent, "/SP-", f"/DIR={install}"], check=True, timeout=180)
    other = root / "다른 위치 복사본"
    shutil.copytree(install, other, ignore=shutil.ignore_patterns("unins*"))
    env = dict(os.environ, LOCALAPPDATA=str(profile))
    gui = mcp = bystander = None
    try:
        gui = subprocess.Popen([install / "ScheduleHelper.exe"], env=env, cwd=profile)
        wait_for_window(gui, FIRST_RUN_TITLE)
        mcp = subprocess.Popen([install / "ScheduleHelper.exe", "--mcp"], env=env, cwd=profile,
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        bystander = subprocess.Popen([other / "ScheduleHelper.exe", "--mcp"], env=env, cwd=profile,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        deadline = time.monotonic() + 30
        while len(running_from(install)) < 2 and time.monotonic() < deadline:
            time.sleep(0.5)
        assert len(running_from(install)) >= 2, (
            "GUI and --mcp must both be running before the uninstall; "
            f"expected prefix={folder_prefix(install)!r}, gui exit={gui.poll()}, mcp exit={mcp.poll()}, "
            f"processes={process_lines()!r}")
        for folder in ("data", "backups", "logs"):
            (install / folder).mkdir(exist_ok=True)
        (install / "data" / "keep.txt").write_text("user data", encoding="utf-8")
        subprocess.run([install / "unins000.exe", *silent], check=True, timeout=180)
        assert running_from(install) == [], "uninstall left ScheduleHelper.exe running from the install folder"
        assert bystander.poll() is None, "uninstall must not touch a ScheduleHelper.exe outside the install folder"
        assert running_from(other), "the copy outside the install folder must still be running"
        assert not (install / "ScheduleHelper.exe").exists(), "ScheduleHelper.exe was not removed"
        assert not (install / "_internal").exists(), "_internal was not removed"
        for folder in ("data", "backups", "logs"):
            assert (install / folder).is_dir(), f"{folder} must survive the uninstall"
        assert (install / "data" / "keep.txt").read_text(encoding="utf-8") == "user data"
        print("Uninstall closed the running GUI and --mcp processes, removed program files and kept user data", flush=True)
    finally:
        for process in (gui, mcp, bystander):
            if process is not None and process.poll() is None:
                process.kill()
            if process is not None:
                process.wait(timeout=15)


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
    check_uninstall_closes_running_app(release / "ScheduleHelper-Python-Setup.exe", root, silent)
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
    moved = root / "압축 해제 2"
    with zipfile.ZipFile(release / "ScheduleHelper-Python-Portable.zip") as archive:
        archive.extractall(moved)
    verify_old_layout_move(moved / "ScheduleHelper" / "ScheduleHelper.exe", root / "기존 위치 사용자")


if __name__ == "__main__":
    main(*(Path(arg).resolve() for arg in sys.argv[1:]))
