"""Operations fixes OP-01..OP-17 (docs/qa/OPERATIONS-FIXES.md): each test fails on the pre-fix behavior."""
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import shutil
from contextlib import closing
import sqlite3
from tempfile import TemporaryDirectory
import time
from unittest import TestCase, mock, skipIf

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import ExtraBackupError, PlanningStore
from schedule_helper.settings_changes import SettingsChangeLog

try:
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QMessageBox, QPushButton
    from schedule_helper.desktop import Workspace
except ImportError:  # pragma: no cover
    QApplication = None

PNG = b"\x89PNG\r\n\x1a\nfixture"


def app():
    return QApplication.instance() or QApplication(["operations-fixes", "-platform", "offscreen"])


def pump(seconds=0.2):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        time.sleep(0.01)


class Base(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()  # the product resolves paths (8.3 short names expand)
        self.path = self.root / "schedule.db"
        self.store = DesktopStore(self.path, product_profile=True)
        self.addCleanup(self.store.close)
        self.planner = PlanningStore(self.store)


class SingleInstanceTests(TestCase):
    @skipIf(QApplication is None, "Qt requires PySide6")
    def test_op01_second_launch_of_the_same_profile_shows_the_running_window(self):
        from schedule_helper.single_instance import InstanceServer, instance_name, notify_existing

        app()
        default = Path("C:/profile-a/ScheduleHelper/data/schedule.db")
        name = instance_name(None, default)
        self.assertNotEqual(name, instance_name(None, Path("C:/profile-b/ScheduleHelper/data/schedule.db")))
        self.assertNotEqual(name, instance_name(Path("C:/other/explicit.db"), default))
        self.assertFalse(notify_existing(name, timeout_ms=100))
        shown = []
        server = InstanceServer(name, lambda: shown.append(1))
        self.addCleanup(server.close)
        self.assertTrue(server.listening)
        # A real second process, like a second click on the Start menu icon.
        import subprocess
        import sys
        code = ("import sys;from PySide6.QtWidgets import QApplication;a=QApplication([]);"
                "from schedule_helper.single_instance import notify_existing;"
                "sys.exit(0 if notify_existing(sys.argv[1]) else 3)")
        child = subprocess.Popen([sys.executable, "-c", code, name], env=dict(__import__("os").environ, QT_QPA_PLATFORM="offscreen"))
        end = time.monotonic() + 20
        while child.poll() is None and time.monotonic() < end:
            pump(0.05)
        self.assertEqual(child.returncode, 0)
        pump(0.2)
        self.assertEqual(shown, [1])


class SingleInstanceFallbackTests(TestCase):
    @skipIf(QApplication is None, "Qt requires PySide6")
    def test_op01_a_running_app_that_does_not_answer_does_not_swallow_the_launch(self):
        import os
        import subprocess
        import sys
        from PySide6.QtNetwork import QLocalServer

        app()
        name = "ScheduleHelper-silent-test"
        QLocalServer.removeServer(name)
        silent = QLocalServer()
        self.addCleanup(silent.close)
        self.assertTrue(silent.listen(name))
        code = ("import sys;from PySide6.QtWidgets import QApplication;a=QApplication([]);"
                "from schedule_helper.single_instance import notify_existing;"
                "sys.exit(0 if notify_existing(sys.argv[1], timeout_ms=300) else 3)")
        child = subprocess.Popen([sys.executable, "-c", code, name], env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        end = time.monotonic() + 20
        while child.poll() is None and time.monotonic() < end:
            pump(0.05)
        self.assertEqual(child.returncode, 3)  # no acknowledgement: this launch starts normally


class RestoreAdoptionTests(Base):
    def test_op02_adopted_restore_is_copied_into_the_default_folder_and_keeps_the_old_workspace(self):
        from schedule_helper.working_database import working_database

        self.store.close()
        default = self.root / "data" / "schedule.db"
        default.parent.mkdir()
        shutil.copy(self.path, default)
        with DesktopStore(default, product_profile=True) as store:
            store.add_manual("기존 업무", "2027-01-05")
        other = self.root / "desktop-restore.sqlite3"
        with DesktopStore(self.path, product_profile=True) as store:
            store.add_manual("복원된 업무", "2027-02-01")
            PlanningStore(store).backup(self.root / "b.sqlite3")
        PlanningStore.copy_database(self.root / "b.sqlite3", other)
        with working_database(default) as selected:
            selected.remember_opened and selected.remember_opened()
            selected.adopt(other)
        other.unlink()  # the user cleans the desktop afterwards
        with working_database(default) as again:
            self.assertEqual(again.path, default)
            self.assertIn("복원한 업무 파일로 시작했습니다", again.notice)
            with DesktopStore(again.path, product_profile=True) as store:
                self.assertEqual([task["title"] for task in store.tasks()], ["복원된 업무"])
        recovery = list((default.parent / "schedule-automatic-backups").glob("before-restore-*.sqlite3"))
        self.assertEqual(len(recovery), 1)
        with DesktopStore(recovery[0], read_only=True) as old:
            self.assertEqual([task["title"] for task in old.tasks()], ["기존 업무"])
        self.assertEqual(json.loads((default.parent / "working-database.json").read_text("utf-8"))["database"], str(default))

    def test_op02_missing_selected_database_offers_the_default(self):
        from schedule_helper.working_database import reset_selection, selection_broken, working_database

        self.store.close()
        default = self.root / "data" / "schedule.db"
        default.parent.mkdir()
        shutil.copy(self.path, default)
        gone = self.root / "gone.sqlite3"
        (default.parent / "working-database.json").write_text(json.dumps({"database": str(gone)}), encoding="utf-8")
        self.assertTrue(selection_broken(default))
        with self.assertRaises(FileNotFoundError):
            with working_database(default):
                pass
        reset_selection(default)
        self.assertFalse(selection_broken(default))
        with working_database(default) as selected:
            self.assertEqual(selected.path, default)


class CodexVersionTests(Base):
    def test_op03_version_problem_names_installed_and_required_versions(self):
        from schedule_helper.codex import version_problem

        self.assertIsNone(version_problem("0.174.0"))
        older = version_problem("0.165.0")
        self.assertIn("설치됨 0.165.0", older)
        self.assertIn("0.174.0 이상 필요", older)
        self.assertIn("업데이트", older)
        self.assertIsNone(version_problem("0.180.1"))  # CV-01: newer releases pass the version check

    @skipIf(QApplication is None, "Qt requires PySide6")
    def test_op03_unsupported_version_is_a_failure_with_the_install_guide_first(self):
        from schedule_helper import codex
        from schedule_helper.qt_ai_settings import AiSettings

        app()
        settings = AiSettings(self.store, lambda: None, log=SettingsChangeLog())
        settings.show()
        report = codex.CodexStatus(True, True, "0.165.0", "…", metadata_status="unverified",
                                   status_code="unsupported_cli", isolation_check="version")
        with mock.patch("schedule_helper.codex.check_subscription", return_value=report):
            settings.choose_engine("codex")
            settings.diagnose("codex")
            end = time.monotonic() + 10
            while settings._connection_mask is not None and time.monotonic() < end:
                pump(0.05)
        text = settings.codex_status.text()
        self.assertIn("0.174.0 이상 필요", text)
        self.assertNotIn("자료 전송 없음", text)
        self.assertTrue(settings.codex_setup.isVisibleTo(settings))
        self.assertIsNone(self.store.get_setting("codex_login_verified_utc"))
        self.assertIn("버전 불일치", settings.status_summary())
        self.assertIn("0.174.0", settings.codex_runtime.text())
        self.assertEqual(settings.codex_next.text(), "설치 안내…")


class EngineStepTests(Base):
    def test_op04_steps_and_the_one_blocked_action(self):
        from schedule_helper.qt_ai_settings import connection_steps, steps_text

        self.assertEqual(connection_steps(None, False, False), (("todo", "todo", "todo"), "check"))
        self.assertEqual(connection_steps("unavailable", False, False)[1], "install")
        self.assertEqual(connection_steps("unsupported_cli", True, False)[1], "install")
        self.assertEqual(connection_steps("auth", False, False), (("ok", "fail", "todo"), "login"))
        self.assertEqual(connection_steps("verified", True, False), (("ok", "ok", "todo"), "test"))
        self.assertEqual(steps_text(("ok", "fail", "todo")), "① 설치 완료 · ② 로그인 필요 · ③ 시험 확인 전")

    @skipIf(QApplication is None, "Qt requires PySide6")
    def test_op04_engine_choice_is_logged_and_can_be_undone(self):
        from schedule_helper.ai_selection import selected_engine
        from schedule_helper.qt_ai_settings import AiSettings

        app()
        log = SettingsChangeLog()
        settings = AiSettings(self.store, lambda: None, log=log)
        self.assertIn("설치", settings.claude_steps.text())
        settings.choose_engine("claude-code")
        self.assertEqual(selected_engine(self.store), "claude-code")
        self.assertTrue(log.undo("ai").ok)
        self.assertIsNone(selected_engine(self.store))


@skipIf(QApplication is None, "Qt requires PySide6")
class EngineRowTests(Base):
    def visible_texts(self, settings, *names):
        return [getattr(settings, name).text() for name in names if getattr(settings, name).isVisibleTo(settings)]

    def test_op04_each_action_is_shown_once_and_the_selected_engine_reads_as_in_use(self):
        from schedule_helper.qt_ai_settings import AiSettings

        app()
        settings = AiSettings(self.store, lambda: None, log=SettingsChangeLog())
        settings.show()
        pump()
        # Nothing checked yet: "연결 확인" is the next step, so it is the row's own button (highlighted), not a second one.
        self.assertFalse(settings.claude_next.isVisibleTo(settings))
        self.assertFalse(settings.codex_next.isVisibleTo(settings))
        self.assertTrue(settings.codex_check.property("primary"))
        self.assertEqual(self.visible_texts(settings, "use_claude_button", "claude_next").count("Claude Code 사용"), 1)
        settings.choose_engine("claude-code")
        pump()
        self.assertEqual(settings.use_claude_button.text(), "사용 중")
        self.assertFalse(settings.use_claude_button.isEnabled())
        self.assertIn("사용 중", settings._engine_titles["claude-code"].text())
        self.assertNotIn("사용 중", settings._engine_titles["codex"].text())
        self.assertEqual(settings.use_codex_button.text(), "Codex 사용")
        settings.choose_engine("codex")
        pump()
        self.assertEqual(settings.use_codex_button.text(), "사용 중")
        self.assertEqual(settings.use_claude_button.text(), "Claude Code 사용")
        # A next step that has no button of its own in the row stays as the single highlighted button.
        settings._outcomes["codex"] = "unsupported_cli"
        settings.codex_setup.show()
        settings._refresh_steps()
        self.assertFalse(settings.codex_next.isVisibleTo(settings))
        self.assertTrue(settings.codex_setup.property("primary"))
        settings.codex_setup.hide()
        settings._refresh_steps()
        self.assertTrue(settings.codex_next.isVisibleTo(settings))
        self.assertEqual(settings.codex_next.text(), "설치 안내…")


@skipIf(QApplication is None, "Qt requires PySide6")
class BackupStatusTests(Base):
    def test_op05_category_status_follows_the_backup_files(self):
        import re

        app()
        window = Workspace(self.store)
        window.clock.stop()
        self.addCleanup(window.close)
        button = window.settings_bar.buttons["backup"]
        self.assertEqual(button.status_label.text(), "백업 없음")
        self.planner.daily_backup()
        window.backup_settings.refresh_backups()  # what every backup job calls when it finishes
        self.assertRegex(button.status_label.text(), r"^오늘 \d\d:\d\d$")
        self.assertIn("MB", window.backup_settings.recent_label.text())
        # The button on the page itself: the job ends with the list and the status redrawn.
        for file in self.planner.backup_directory.glob("automatic-*.sqlite3"):
            file.unlink()
        window.backup_settings.refresh_backups()
        self.assertEqual(button.status_label.text(), "백업 없음")
        page = window.backup_settings
        page._backup_job(lambda planning: planning.daily_backup(), "", success=page._today_backup_done)
        end = time.monotonic() + 10
        while page.guard.busy and time.monotonic() < end:
            pump(0.05)
        pump(0.3)
        self.assertRegex(button.status_label.text(), r"^오늘 \d\d:\d\d$")


class BackupTests(Base):
    def test_op05_same_day_backup_is_refreshed_atomically(self):
        day = date(2030, 1, 1)
        self.store.add_manual("백업 전")
        first = self.planner.daily_backup(day)
        self.store.add_manual("같은 날 이후")
        again = self.planner.daily_backup(day)
        self.assertEqual(again, first)
        with DesktopStore(first, read_only=True) as snapshot:
            self.assertEqual(len(snapshot.tasks()), 2)
        self.assertFalse(list(first.parent.glob(".refresh-*")))
        self.store.add_manual("한 번 더")
        self.planner.daily_backup(day, refresh=False)
        with DesktopStore(first, read_only=True) as snapshot:
            self.assertEqual(len(snapshot.tasks()), 2)

    @skipIf(QApplication is None, "Qt requires PySide6")
    def test_op05_todays_backup_button_reports_when_automatic_backup_is_off(self):
        from schedule_helper.backup_guard import BackupGuard
        from schedule_helper.qt_backup_settings import BackupSettings

        app()
        self.store.set_setting("automatic_backup", "off")
        page = BackupSettings(self.store, BackupGuard(), lambda: None)
        page._backup_job(lambda planning: planning.daily_backup(), "", success=page._today_backup_done)
        end = time.monotonic() + 10
        while page.guard.busy and time.monotonic() < end:
            pump(0.05)
        pump(0.2)
        self.assertIn("중단되어 있어 백업을 만들지 않았습니다", page.feedback.text())
        self.assertFalse(self.planner.backup_directory.exists())

    def test_op06_failures_have_korean_messages(self):
        from schedule_helper.display_text import korean_error

        self.assertIn("SQLite", korean_error(sqlite3.DatabaseError("file is not a database")))
        self.assertIn("권한", korean_error(PermissionError(13, "Access is denied")))
        self.assertEqual(korean_error(ValueError("이미 한국어입니다.")), "이미 한국어입니다.")
        junk = self.root / "junk.sqlite3"
        junk.write_bytes(b"hello")
        with self.assertRaises(sqlite3.DatabaseError):
            PlanningStore.copy_database(junk, self.root / "out.sqlite3")

    def test_op06_replace_swaps_an_existing_file_only_when_asked(self):
        target = self.root / "backup.sqlite3"
        target.write_bytes(b"old")
        with self.assertRaises(FileExistsError):
            self.planner.backup(target)
        self.planner.backup(target, replace=True)
        with DesktopStore(target, read_only=True):
            pass
        with self.assertRaisesRegex(FileExistsError, "사용 중인 파일"):
            PlanningStore.copy_database(self.path, self.path, replace=True)

    def test_op07_recent_backups_and_extra_folder_retry(self):
        self.planner.daily_backup(date(2030, 1, 1))
        rows = self.planner.backup_files()
        self.assertEqual(rows[0]["name"], "automatic-2030-01-01.sqlite3")
        self.assertGreater(rows[0]["size"], 0)
        extra = self.root / "usb"
        extra.mkdir()
        self.planner.set_additional_backup(extra)
        self.planner.daily_backup(date(2030, 1, 2))
        shutil.rmtree(extra)
        with self.assertRaises(ExtraBackupError):
            self.planner.daily_backup(date(2030, 1, 2), extra_only=True)
        with mock.patch("schedule_helper.planning.validate_workspace_snapshot") as check:
            with self.assertRaises(ExtraBackupError):
                self.planner.daily_backup(date(2030, 1, 2), extra_only=True)
        check.assert_not_called()  # a retry does not re-verify the local file


class SchemaVersionTests(Base):
    def test_op08_newer_schema_is_refused_on_open_and_restore(self):
        from schedule_helper.working_database import SCHEMA_VERSION

        self.assertEqual(self.store._connection.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
        backup = self.planner.backup(self.root / "b.sqlite3")
        with closing(sqlite3.connect(backup)) as db:
            db.execute(f"PRAGMA user_version={SCHEMA_VERSION + 1}")
        with self.assertRaisesRegex(ValueError, "더 새 버전"):
            PlanningStore.copy_database(backup, self.root / "restored.sqlite3")
        self.assertFalse((self.root / "restored.sqlite3").exists())
        with self.assertRaisesRegex(ValueError, "더 새 버전"):
            DesktopStore(backup, product_profile=True)


class ResetTests(Base):
    def request(self):
        from schedule_helper.command_store import CommandService

        commands = CommandService(self.store)
        return commands, commands.request_workspace_reset()

    def test_op09_reset_clears_planning_keys(self):
        self.store.set_setting("annual_later:1", "2027-01-01")
        self.store.set_setting("academic_moved:개학:2027-03-02", "2027-03-03")
        self.store.set_setting("work_end", "18:00")
        commands, row = self.request()
        self.assertEqual(commands.apply(row["id"], row["fingerprint"], permanent=True), 1)
        self.assertIsNone(self.store.get_setting("annual_later:1"))
        self.assertIsNone(self.store.get_setting("academic_moved:개학:2027-03-02"))
        self.assertEqual(self.store.get_setting("work_end"), "18:00")

    def test_op09_reset_without_a_recovery_copy_needs_the_explicit_flag(self):
        self.store.add_manual("지울 업무")
        commands, row = self.request()
        commands.apply(row["id"], row["fingerprint"], permanent=True, skip_recovery_copy=True)
        self.assertEqual(self.store.tasks(), [])
        self.assertFalse(list(self.planner.backup_directory.glob("*reset*")) if self.planner.backup_directory.exists() else [])
        self.store.add_manual("다시")
        commands, row = self.request()
        commands.apply(row["id"], row["fingerprint"], permanent=True)
        self.assertEqual(len(list(self.planner.backup_directory.glob("*reset*"))), 1)

    @skipIf(QApplication is None, "Qt requires PySide6")
    def test_op09_dialog_leads_with_the_warning_counts_and_the_recovery_copy_switch(self):
        from schedule_helper.qt_workspace_reset import WorkspaceResetDialog

        app()
        dialog = WorkspaceResetDialog(None, "요약", str(self.path), str(self.root), {"tasks": 3, "sources": 2})
        self.assertEqual(dialog.warning.text(), "되돌릴 수 없는 작업입니다")
        self.assertIn("업무 3건", dialog.count_table.text())
        self.assertFalse(dialog.skip_backup.isChecked())
        self.assertEqual(dialog.skip_backup.text(), "복구 사본도 만들지 않기")


class FirstRunTests(Base):
    def test_op10_a_blank_work_end_does_not_reopen_the_first_run_notice(self):
        from schedule_helper.onboarding import setup_needed

        self.assertTrue(setup_needed(self.store))
        self.store.set_setting("setup_completed_version", "1")
        self.store.set_setting("work_end", None)
        self.assertFalse(setup_needed(self.store))

    @skipIf(QApplication is None, "Qt requires PySide6")
    def test_op10_reopened_setup_is_named_for_what_it_does_and_accepts_blank(self):
        from schedule_helper.onboarding import SetupWizard

        app()
        window = Workspace(self.store)
        window.clock.stop()
        self.addCleanup(window.close)
        first = SetupWizard(window)
        reopened = SetupWizard(window, reopened=True)
        self.assertEqual(first.windowTitle(), "첫 실행 · 자료 처리 안내")
        self.assertIn("다시 열기", reopened.windowTitle())
        reopened.end_time.setText("")
        self.assertTrue(reopened.finish_setup())
        self.assertIsNone(self.store.get_setting("work_end"))


class ExportAndSearchTests(Base):
    def setUp(self):
        super().setUp()
        for title in ("2027학년도 예산 보고서 제출", "학생명단 정리", "PDF 변환 요청", "행사계획서(안) 결재"):
            self.store.add_manual(title, "2027-03-01")

    def test_op11_export_only_selected_tasks_and_replace_after_confirmation(self):
        found = self.planner.search("예산")
        ids = {row["id"] for row in found if row["kind"] == "업무"}
        out = self.root / "e.csv"
        self.planner.export_tasks(out, task_ids=ids)
        self.assertEqual(self.planner.last_export_count, len(ids))
        self.assertEqual(out.read_bytes()[:3], b"\xef\xbb\xbf")
        with self.assertRaisesRegex(FileExistsError, "같은 이름"):
            self.planner.export_tasks(out, task_ids=ids)
        self.planner.export_tasks(out, replace=True)
        self.assertEqual(self.planner.last_export_count, 4)
        self.assertFalse([p for p in self.root.iterdir() if p.name.endswith(".tmp")])
        self.planner.export_tasks(self.root / "e.xlsx", task_ids=ids)

    def test_op12_korean_search_rules(self):
        def titles(query):
            return [row["title"] for row in self.planner.search(query) if row["kind"] == "업무"]

        self.assertEqual(titles("예산을"), ["2027학년도 예산 보고서 제출"])
        self.assertEqual(titles("보고서 예산"), ["2027학년도 예산 보고서 제출"])
        self.assertEqual(titles("학생 명단"), ["학생명단 정리"])
        self.assertEqual(titles("행사 계획서"), ["행사계획서(안) 결재"])
        self.assertEqual(titles("ＰＤＦ"), ["PDF 변환 요청"])
        self.assertEqual(titles("pdf를"), ["PDF 변환 요청"])
        self.assertEqual(titles("회의"), [])  # a word ending in a particle letter is not cut to one syllable
        self.assertEqual(self.planner.search("   "), [])

    def test_op12_cap_reports_the_total(self):
        with mock.patch("schedule_helper.planning.SEARCH_LIMIT", 2):
            rows = self.planner.search("", status="할 일")
        self.assertEqual(len(rows), 2)
        self.assertGreaterEqual(rows.total, 4)

    @skipIf(QApplication is None, "Qt requires PySide6")
    def test_op11_op12_records_page_notes_and_exports_what_is_shown(self):
        app()
        window = Workspace(self.store)
        window.clock.stop()
        self.addCleanup(window.close)
        window.navigate("업무 기록")
        panel = window.plan_panel
        panel.record_kind.setCurrentText("업무 자료 검색")
        panel.term.setText("없는낱말")
        panel.refresh()
        self.assertIn("맞는 검색 결과가 없습니다", panel.records_note.text())
        panel.term.setText("예산")
        panel.refresh()
        self.assertGreaterEqual(panel.records.rowCount(), 1)
        out = self.root / "shown.csv"
        with mock.patch("schedule_helper.planning_ui.QFileDialog.getSaveFileName", return_value=(str(out), "CSV UTF-8 (*.csv)")):
            panel._export()
        self.assertEqual(len(out.read_text("utf-8-sig").splitlines()), 2)
        self.assertIn("검색 결과 업무 1건", panel.feedback.text())
        with mock.patch("schedule_helper.planning_ui.QFileDialog.getSaveFileName", return_value=(str(out), "CSV UTF-8 (*.csv)")), \
                mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            panel._export()
        self.assertIn("취소", panel.feedback.text())


@skipIf(QApplication is None, "Qt requires PySide6")
class InboxTests(Base):
    def test_op13_tabs_do_not_overlap_first_row_is_selected_and_excluded_can_be_restored_or_deleted(self):
        app()
        waiting = self.store.create_source("처리 대기 자료")
        failed = self.store.create_source("실패한 자료")
        gone = self.store.create_source("제외할 자료", [("image/png", PNG)])
        self.store._connection.execute("UPDATE ai_registration_requests SET failed=1 WHERE id=?", (failed,))
        self.store.dismiss_source(gone)
        window = Workspace(self.store)
        window.clock.stop()
        self.addCleanup(window.close)
        window.navigate("미처리 자료함")
        window.show()
        pump()
        tabs = [window.inbox.filters.tabText(i) for i in range(4)]
        self.assertEqual(tabs, ["처리 대기 1", "분석 중 0", "재시도 대기 1", "제외함 1"])
        self.assertEqual(window.navbar.buttons["미처리 자료함"].badge.text(), "2")
        self.assertEqual(window.inbox.selected_id(), waiting)
        window.inbox.filters.setCurrentIndex(2)
        self.assertIn("AI 연결을 확인", window.inbox.rows.item(0).text())
        self.assertIn("(한국 시각)", window.inbox.rows.item(0).text())
        window.inbox.filters.setCurrentIndex(3)
        self.assertTrue(window.inbox.restore.isVisibleTo(window.inbox) and window.inbox.purge.isVisibleTo(window.inbox))
        window.inbox.restore_selected()
        pump()
        self.assertEqual(self.store.source(gone)["state"], "pending")
        self.store.dismiss_source(gone)
        self.assertTrue(self.store.delete_dismissed_source(gone))
        self.assertEqual(self.store.source(gone), None)
        self.assertFalse(self.store.delete_dismissed_source(waiting))


@skipIf(QApplication is None, "Qt requires PySide6")
class InboxFirstTabTests(Base):
    def test_op13_a_lone_failed_draft_is_shown_without_picking_the_retry_tab(self):
        app()
        failed = self.store.create_source("실패한 캡처 초안")
        self.store._connection.execute("UPDATE ai_registration_requests SET failed=1 WHERE id=?", (failed,))
        window = Workspace(self.store)
        window.clock.stop()
        self.addCleanup(window.close)
        window.navigate("미처리 자료함")
        window.show()
        pump()
        inbox = window.inbox
        self.assertEqual(inbox.filters.currentIndex(), 2)
        self.assertTrue(inbox.rows.isVisibleTo(inbox))
        self.assertEqual(inbox.selected_id(), failed)
        inbox.filters.setCurrentIndex(0)  # a tab the user picked is not overridden later
        window.refresh()
        self.assertEqual(inbox.filters.currentIndex(), 0)


@skipIf(QApplication is None, "Qt requires PySide6")
class TrayAndDiagnosisTests(Base):
    def test_op14_tray_menu_tooltip_and_quit_warning(self):
        from schedule_helper.desktop import install_tray
        from schedule_helper.desktop_timing import ReminderRuntime
        from schedule_helper.qt_overlay import OverlayController

        qapp = app()
        self.store.create_source("자료")
        window = Workspace(self.store)
        window.clock.stop()
        self.addCleanup(window.close)
        window.attach_overlay(OverlayController(window.open_dashboard, window.open_input, window.complete, settings=self.store,
                                                open_review=lambda: None, open_pending=lambda: None,
                                                open_task=window.detail, wait_task=window.wait_task))
        self.addCleanup(window.overlay.close)
        tray = install_tray(window, qapp)
        window.refresh()
        texts = [action.text() for action in tray.contextMenu().actions()]
        self.assertIn("미처리 자료함 1", texts)
        self.assertIn("설정", texts)
        self.assertEqual(tray.toolTip(), "업무 비서 · 확인함 0 · 미처리 1")
        with mock.patch.object(window, "running_work", return_value=["백업 또는 복원"]), \
                mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as ask:
            next(action for action in tray.contextMenu().actions() if action.text() == "종료").trigger()
        self.assertIn("백업 또는 복원", ask.call_args.args[2])
        self.assertEqual(window.running_work(), [])

    def test_op15_diagnosis_text_has_ocr_language_and_a_copy_button(self):
        from schedule_helper.qt_diagnosis import DiagnosisDialog, integrity_report, ocr_line

        app()
        self.assertIn("한국어(kor)", ocr_line(()))
        self.assertIn("한국어(kor) 언어 데이터가 없어", ocr_line(("영어",)))
        self.assertEqual(integrity_report(self.path), "ok")
        dialog = DiagnosisDialog(None, ["ScheduleHelper 1"], self.path)
        end = time.monotonic() + 5
        while "확인 중" in dialog.text() and time.monotonic() < end:
            pump(0.05)
        self.assertIn("SQLite 검사  ok", dialog.text())
        dialog.copy()
        self.assertIn("ScheduleHelper 1", QApplication.clipboard().text())


@skipIf(QApplication is None, "Qt requires PySide6")
class DefaultsTests(Base):
    def test_op16_review_default_is_the_unset_state_and_other_pages_have_defaults(self):
        from schedule_helper.command_store import set_review_mode

        app()
        window = Workspace(self.store)
        window.clock.stop()
        self.addCleanup(window.close)
        set_review_mode(self.store, "auto")
        with mock.patch("schedule_helper.qt_preferences.confirm_reset", return_value=True):
            window.preferences_panel.reset_defaults()
        self.assertIsNone(self.store.get_setting("command_review_mode"))
        self.assertTrue(window.settings_log.undo("general").ok)
        self.assertEqual(self.store.get_setting("command_review_mode"), "auto")
        self.store.set_setting("completion_learning", "1")
        with mock.patch("schedule_helper.qt_settings_nav.confirm_reset", return_value=True):
            self.assertTrue(window.metadata_settings.reset_habit_defaults())
        self.assertIsNone(self.store.get_setting("completion_learning"))
        name = self.store.categories()[0]["name"]
        self.store.save_category(name, category_id=self.store.categories()[0]["id"], show_board=False)
        with mock.patch("schedule_helper.qt_settings_nav.confirm_reset", return_value=True):
            self.assertTrue(window.metadata_settings.reset_category_defaults())
        self.assertTrue(self.store.categories()[0]["show_board"])
        for key in ("categories", "habits"):
            self.assertIsNotNone(window.settings_pages[key].findChild(QPushButton, f"settings.resetDefaults.{key}"))


class InstallerTests(TestCase):
    def test_op17_registered_startup_path_that_vanished_is_named(self):
        from schedule_helper.qt_preferences import _registered_executable_missing

        self.assertEqual(_registered_executable_missing('"C:\\없는 폴더\\ScheduleHelper.exe"'), "C:\\없는 폴더\\ScheduleHelper.exe")
        self.assertEqual(_registered_executable_missing(str(Path(__file__))), "")

    def test_op17_installer_is_korean_and_explains_what_uninstall_keeps(self):
        root = Path(__file__).resolve().parents[1]
        setup = (root / "windows_python" / "setup.iss").read_bytes()
        self.assertTrue(setup.startswith(b"\xef\xbb\xbf"), "Korean text needs a UTF-8 byte-order mark for Inno Setup")
        text = setup.decode("utf-8-sig")
        self.assertIn('MessagesFile: "Korean.isl"', text)
        self.assertIn("업무 데이터(업무·원본·백업)는 이 PC에 그대로 남아 있습니다", text)
        isl = (root / "windows_python" / "Korean.isl").read_bytes()
        self.assertTrue(isl.startswith(b"\xef\xbb\xbf"))
        self.assertIn("LanguageID=$0412", isl.decode("utf-8-sig"))
        self.assertIn("사용하지 않음", (root / "windows_installer" / "ScheduleHelper.iss").read_text("utf-8").splitlines()[0])
