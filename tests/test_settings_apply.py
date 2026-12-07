"""SN-07..SN-15: settings apply when committed, can be undone once per item, and fail without half-applied state."""
import os
import re
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from sqlite3 import OperationalError
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtGui import QKeySequence
    from PySide6.QtWidgets import (
        QApplication, QCheckBox, QComboBox, QDateEdit, QKeySequenceEdit, QLabel, QLineEdit, QMessageBox,
        QPushButton, QSpinBox, QTimeEdit, QWidget,
    )
except ImportError:
    QApplication = None

from contextlib import contextmanager

from schedule_helper.settings_changes import CHANGED_ELSEWHERE, SettingsChangeLog
from ui_ids import expand_section, preset_option, show_settings_category


@contextmanager
def reset_answer(confirm):
    """Answer the Korean reset confirmation and record what it showed."""
    seen = {}

    def fake(box):
        seen.update(buttons=[b.text() for b in box.buttons()], default=box.defaultButton().text(),
                    escape=box.escapeButton().text(), text=box.text())
        box.findChild(QPushButton, "settings.resetConfirm." + ("accept" if confirm else "cancel")).click()
        return 0

    with patch.object(QMessageBox, "exec", new=fake):
        yield seen


class ChangeLogTests(unittest.TestCase):
    def make(self, value):
        state = {"v": value}
        return state, (lambda: state["v"]), (lambda new: state.update(v=new))

    def test_undo_restores_the_previous_value_once(self):
        log = SettingsChangeLog()
        state, read, write = self.make("1")
        state["v"] = "0"
        log.record("general", "mode", "알림 강도", "1", "0", read=read, write=write)
        self.assertEqual(log.latest("general").label, "알림 강도")
        self.assertIsNone(log.latest("backup"))
        self.assertTrue(log.undo("general").ok)
        self.assertEqual(state["v"], "1")
        self.assertIsNone(log.latest("general"))
        self.assertFalse(log.undo("general").ok)

    def test_only_the_last_change_of_an_item_is_kept_and_the_latest_item_is_offered(self):
        log = SettingsChangeLog()
        state, read, write = self.make("0")
        other, other_read, other_write = self.make("x")
        log.record("general", "mode", "알림 강도", "1", "0", read=read, write=write)
        log.record("general", "other", "다른 항목", "a", "x", read=other_read, write=other_write)
        state["v"] = "2"
        log.record("general", "mode", "알림 강도", "0", "2", read=read, write=write)
        self.assertEqual([e.key for e in log.entries], ["other", "mode"])
        self.assertEqual(log.latest("general").old, "0")

    def test_undo_is_refused_when_the_value_changed_elsewhere(self):
        log = SettingsChangeLog()
        state, read, write = self.make("0")
        log.record("general", "mode", "알림 강도", "1", "0", read=read, write=write)
        state["v"] = "3"
        result = log.undo("general")
        self.assertFalse(result.ok)
        self.assertEqual(result.message, CHANGED_ELSEWHERE)
        self.assertEqual(state["v"], "3")

    def test_a_failing_undo_keeps_the_entry_and_reports(self):
        log = SettingsChangeLog()
        state, read, _ = self.make("0")

        def broken(_):
            raise OSError("쓰기 오류")

        log.record("general", "mode", "알림 강도", "1", "0", read=read, write=broken)
        result = log.undo("general")
        self.assertFalse(result.ok)
        self.assertIn("쓰기 오류", result.message)
        self.assertIsNotNone(log.latest("general"))

    def test_entries_record_time_and_listeners_hear_changes(self):
        moment = datetime(2030, 1, 2, 18, 54)
        log = SettingsChangeLog(lambda: moment)
        heard = []
        log.subscribe(lambda: heard.append(1))
        state, read, write = self.make("0")
        change = log.record("general", "mode", "알림 강도", "1", "0", read=read, write=write)
        self.assertEqual(change.clock, "18:54")
        log.undo("general")
        self.assertEqual(len(heard), 2)


class FakeLive:
    def __init__(self):
        self.calls = []
        self.fail = None

    def configure(self, requested):
        if self.fail:
            raise ValueError(self.fail)
        self.calls.append(requested)

    def _toggle_visible(self):
        pass


class FakeRegistry:
    def __init__(self):
        self.enabled = False
        self.fail = False
        self.writes = []

    def set(self, enabled):
        self.writes.append(enabled)
        if self.fail:
            raise OSError("레지스트리에 쓰지 못했습니다.")
        self.enabled = enabled

    def read(self):
        return "cmd" if self.enabled else None


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class AppliedSettingsBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from schedule_helper.desktop import apply_theme
        cls.app = QApplication.instance() or QApplication(["settings-apply", "-platform", "offscreen"])
        apply_theme(cls.app)

    def setUp(self):
        from schedule_helper.desktop_store import DesktopStore
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "settings.sqlite"
        self.store = DesktopStore(self.path)
        self.addCleanup(self.store.close)
        self.live = FakeLive()
        self.registry = FakeRegistry()
        # Pair the fake registry with the Windows branch only in this module; Qt and other OS checks stay native.
        for name, replacement in (("sys", SimpleNamespace(platform="win32")),
                                  ("_set_login", self.registry.set), ("_read_login", self.registry.read),
                                  ("_launch_command", lambda: "cmd"), ("_migrate_login", lambda: None)):
            patcher = patch(f"schedule_helper.qt_preferences.{name}", replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def panel(self, store=None, log=None):
        from schedule_helper.qt_preferences import PreferencesPanel
        self.log = log or getattr(self, "log", None) or SettingsChangeLog()
        panel = PreferencesPanel(store or self.store, lambda: None, overlay=lambda: self.live,
                                 ordinary_workspace=True, log=self.log)
        panel.resize(700, 900)
        panel.show()
        for key in ("notify", "panel", "workday"):
            expand_section(panel, key)
        self.app.processEvents()
        self.addCleanup(panel.close)
        return panel

    @staticmethod
    def field(panel, name, kind=QWidget):
        found = panel.findChild(kind, name)
        assert found is not None, name
        return found

    def error(self, panel, key):
        label = self.field(panel, f"prefs.error.{key}", QLabel)
        return label.text() if label.isVisible() else ""

    def commit(self, widget):
        widget.editingFinished.emit()
        self.app.processEvents()

    def click_login(self, panel):
        login = self.field(panel, "prefs.login", QCheckBox)
        self.assertTrue(login.isEnabled(), login.accessibleDescription())
        login.click()
        return login


class ImmediateApplyTests(AppliedSettingsBase):
    def test_there_are_no_per_field_save_buttons(self):
        panel = self.panel()
        self.assertEqual([b.text() for b in panel.findChildren(QPushButton) if b.text() == "저장"], [])
        for name in ("prefs.hotkeySave", "prefs.panelSave", "prefs.overrideSave.notification_category",
                     "prefs.overrideSave.notification_task"):
            self.assertIsNone(panel.findChild(QPushButton, name), name)
        self.assertEqual(panel.findChildren(QCheckBox, "prefs.workEndEnabled"), [])

    def test_radio_choices_apply_on_click_and_log_one_change_each(self):
        panel = self.panel()
        preset_option(panel, "notificationMode", 3).click()
        self.assertEqual(self.store.get_setting("notification_mode"), "3")
        self.assertEqual(self.log.latest("general").label, "알림 강도")
        preset_option(panel, "panelPlacement", 2).click()
        self.assertEqual(self.store.get_setting("overlay_placement"), "2")
        self.assertEqual(self.live.calls[-1].placement, 2)
        preset_option(panel, "panelContent", 1).click()
        self.assertEqual(self.store.get_setting("overlay_content"), "1")
        preset_option(panel, "reviewMode", 0).click()
        self.assertEqual(self.store.get_setting("command_review_mode"), "confirm")
        self.assertEqual(self.log.latest("general").label, "AI가 바꿀 때")

    def test_combo_and_spin_apply_when_committed(self):
        panel = self.panel()
        grouping = self.field(panel, "prefs.grouping", QComboBox)
        grouping.setCurrentIndex(grouping.findData("individual"))
        self.assertEqual(self.store.get_setting("notification_grouping"), "individual")
        grouping.setCurrentIndex(grouping.findData("combined"))
        minutes = self.field(panel, "prefs.groupMinutes", QSpinBox)
        minutes.setValue(12)
        self.assertIsNone(self.store.get_setting("notification_group_minutes"))  # not committed yet
        self.commit(minutes)
        self.assertEqual(self.store.get_setting("notification_group_minutes"), "12")
        height = self.field(panel, "prefs.heightStep", QComboBox)
        height.setCurrentIndex(height.findData("large"))
        self.assertEqual(self.store.get_setting("overlay_height"), "large")
        self.assertEqual(self.live.calls[-1].height_step, "large")
        limit = self.field(panel, "prefs.preparationLimit", QSpinBox)
        limit.setValue(8)
        self.commit(limit)
        self.assertEqual(self.store.get_setting("overlay_preparation_limit"), "8")
        transparency = self.field(panel, "prefs.transparency", QSpinBox)
        transparency.setValue(40)
        self.commit(transparency)
        self.assertEqual(self.store.get_setting("overlay_hover_transparency"), "60")
        self.assertEqual(self.live.calls[-1].hover_transparency, 60)

    def test_hover_visibility_is_shown_inverted_and_stored_unchanged(self):
        """SN-12: stored 85 reads 15 %; typing 40 stores 60; merely opening and closing writes nothing."""
        panel = self.panel()
        field = self.field(panel, "prefs.transparency", QSpinBox)
        self.assertEqual(field.accessibleName(), "마우스를 올렸을 때 보이는 정도")
        self.assertEqual(field.value(), 15)
        self.assertIn("마우스를 올리면 15%만 보임", panel.section_summary("panel").split(" · "))
        self.assertIsNone(self.store.get_setting("overlay_hover_transparency"))
        toggle = expand_section(panel, "panel")
        toggle.click()  # collapse, then open again
        toggle.click()
        self.assertIsNone(self.store.get_setting("overlay_hover_transparency"))
        self.assertIsNone(self.log.latest("general"))
        field.setValue(40)
        self.commit(field)
        self.assertEqual(self.store.get_setting("overlay_hover_transparency"), "60")
        self.assertIn("마우스를 올리면 40%만 보임", panel.section_summary("panel").split(" · "))
        self.assertTrue(self.log.undo("general").ok)
        self.assertEqual(field.value(), 15)
        self.store.set_setting("overlay_hover_transparency", "70")
        reopened = self.panel()
        self.assertEqual(self.field(reopened, "prefs.transparency", QSpinBox).value(), 30)

    def test_review_mode_options_use_the_mockup_order_and_keep_stored_values(self):
        panel = self.panel()
        shown = [preset_option(panel, "reviewMode", index) for index in range(3)]
        self.assertEqual([option.text() for option in shown], ["항상 확인", "중요한 것만 확인", "자동 처리"])
        self.assertTrue(shown[1].isChecked())  # new installs: stored "risk"
        for index, stored in enumerate(("confirm", "risk", "auto")):
            shown[index].click()
            self.assertEqual(self.store.get_setting("command_review_mode"), stored)
            self.assertTrue(all(shown[i].isChecked() == (i == index) for i in range(3)))
            self.assertEqual(shown[index].toolTip(), shown[index].accessibleDescription())
        self.assertEqual([preset_option(panel, "panelPlacement", i).text() for i in range(3)],
                         ["화면 위에 띄우기", "가장자리로 비키기", "자리 확보"])

    def test_unchanged_values_write_and_log_nothing(self):
        panel = self.panel()
        self.commit(self.field(panel, "prefs.preparationLimit", QSpinBox))
        self.commit(self.field(panel, "prefs.workEnd", QLineEdit))
        self.assertEqual(self.log.entries, ())
        self.assertIsNone(self.store.get_setting("overlay_preparation_limit"))

    def test_values_survive_a_restart_and_the_log_does_not(self):
        from schedule_helper.desktop_store import DesktopStore
        panel = self.panel()
        preset_option(panel, "notificationMode", 0).click()
        work_end = self.field(panel, "prefs.workEnd", QLineEdit)
        work_end.setText("17:30")
        self.commit(work_end)
        self.click_login(panel)
        self.assertTrue(self.registry.enabled)
        panel.close()
        self.store.close()
        with DesktopStore(self.path) as reopened:
            self.log = SettingsChangeLog()
            again = self.panel(reopened, self.log)
            self.assertTrue(preset_option(again, "notificationMode", 0).isChecked())
            self.assertEqual(self.field(again, "prefs.workEnd", QLineEdit).text(), "17:30")
            self.assertTrue(self.field(again, "prefs.login", QCheckBox).isChecked())
            self.assertEqual(self.log.entries, ())
            again.close()

    def test_work_end_is_one_field_where_empty_means_not_set(self):
        panel = self.panel()
        work_end = self.field(panel, "prefs.workEnd", QLineEdit)
        self.assertEqual(work_end.text(), "")
        self.assertEqual(work_end.accessibleName(), "근무 종료 시각")
        hint = self.field(panel, "prefs.workEndHint", QLabel)
        self.assertIn("설정 안 함", hint.text())
        work_end.setText("17:30")
        self.commit(work_end)
        self.assertEqual(self.store.get_setting("work_end"), "17:30")
        work_end.setText("")
        self.commit(work_end)
        self.assertIsNone(self.store.get_setting("work_end"))
        self.assertEqual(self.error(panel, "workEnd"), "")

    def test_other_time_fields_commit_on_editing_finished(self):
        panel = self.panel()
        date_only = self.field(panel, "prefs.dateOnly", QTimeEdit)
        date_only.setTime(date_only.time().fromString("16:15", "HH:mm"))
        self.commit(date_only)
        self.assertEqual(self.store.get_setting("notification_date_only_time"), "16:15")
        enabled = self.field(panel, "prefs.quietEnabled", QCheckBox)
        enabled.setChecked(True)
        self.assertEqual(self.store.get_setting("notification_quiet_hours"), "22:00/07:00")
        start = self.field(panel, "prefs.quietStart", QTimeEdit)
        start.setTime(start.time().fromString("23:30", "HH:mm"))
        self.commit(start)
        self.assertEqual(self.store.get_setting("notification_quiet_hours"), "23:30/07:00")
        enabled.setChecked(False)
        self.assertIsNone(self.store.get_setting("notification_quiet_hours"))

    def test_workday_exception_applies_when_the_kind_is_chosen(self):
        panel = self.panel()
        day = self.field(panel, "prefs.workdayDate", QDateEdit)
        day.setDate(day.date().fromString("2031-03-04", "yyyy-MM-dd"))
        kind = self.field(panel, "prefs.workdayKind", QComboBox)
        kind.setCurrentIndex(1)
        self.assertEqual(self.store.get_setting("workday_override:2031-03-04"), "holiday")
        kind.setCurrentIndex(3)
        self.assertEqual(self.store.get_setting("workday_override:2031-03-04"), "short:16:30")
        end = self.field(panel, "prefs.workdayShortEnd", QTimeEdit)
        end.setTime(end.time().fromString("15:00", "HH:mm"))
        self.commit(end)
        self.assertEqual(self.store.get_setting("workday_override:2031-03-04"), "short:15:00")
        self.assertEqual(self.log.latest("general").label, "날짜별 근무 예외")
        kind.setCurrentIndex(0)
        self.assertIsNone(self.store.get_setting("workday_override:2031-03-04"))

    def test_changing_the_date_alone_does_not_write_an_exception(self):
        panel = self.panel()
        day = self.field(panel, "prefs.workdayDate", QDateEdit)
        day.setDate(day.date().addDays(3))
        self.assertEqual(self.log.entries, ())


class InvalidInputTests(AppliedSettingsBase):
    def test_bad_work_end_shows_the_error_under_the_field_and_keeps_the_text(self):
        panel = self.panel()
        work_end = self.field(panel, "prefs.workEnd", QLineEdit)
        work_end.setText("17:30")
        self.commit(work_end)
        for bad in ("25:00", "9:5", "abc", "17:60"):
            work_end.setText(bad)
            self.commit(work_end)
            self.assertIn("HH:MM", self.error(panel, "workEnd"), bad)
            self.assertEqual(work_end.text(), bad)
            self.assertEqual(self.store.get_setting("work_end"), "17:30")
        self.assertEqual(len(self.log.entries), 1)
        work_end.setText("18:15")
        self.commit(work_end)
        self.assertEqual(self.error(panel, "workEnd"), "")
        self.assertEqual(self.store.get_setting("work_end"), "18:15")

    def test_an_error_does_not_block_other_fields_or_leak_a_value_later(self):
        panel = self.panel()
        work_end = self.field(panel, "prefs.workEnd", QLineEdit)
        work_end.setText("25:00")
        self.commit(work_end)
        preset_option(panel, "notificationMode", 0).click()
        self.assertEqual(self.store.get_setting("notification_mode"), "0")
        panel.refresh_saved_settings()
        panel.hide()
        panel.show()
        self.assertIsNone(self.store.get_setting("work_end"))

    def test_malformed_reminder_stages_are_rejected_and_good_ones_normalised(self):
        panel = self.panel()
        stages = self.field(panel, "prefs.stages", QLineEdit)
        for bad in ("X", "10,10", "0", "10081", "", "5,,10"):
            stages.setText(bad)
            self.commit(stages)
            self.assertNotEqual(self.error(panel, "stages"), "", bad)
            self.assertEqual(stages.text(), bad)
            self.assertIsNone(self.store.get_setting("notification_aggressive_minutes"))
        stages.setText("30, 120")
        self.commit(stages)
        self.assertEqual(self.error(panel, "stages"), "")
        self.assertEqual(self.store.get_setting("notification_aggressive_minutes"), "120,30")
        self.assertEqual(stages.text(), "120, 30")

    def test_quiet_hours_with_equal_start_and_end_are_rejected(self):
        panel = self.panel()
        enabled = self.field(panel, "prefs.quietEnabled", QCheckBox)
        enabled.setChecked(True)
        start = self.field(panel, "prefs.quietStart", QTimeEdit)
        finish = self.field(panel, "prefs.quietEnd", QTimeEdit)
        finish.setTime(start.time())
        self.commit(finish)
        self.assertIn("다르게", self.error(panel, "quiet"))
        self.assertEqual(self.store.get_setting("notification_quiet_hours"), "22:00/07:00")
        finish.setTime(finish.time().fromString("06:00", "HH:mm"))
        self.commit(finish)
        self.assertEqual(self.error(panel, "quiet"), "")
        self.assertEqual(self.store.get_setting("notification_quiet_hours"), "22:00/06:00")

    def test_bad_hotkeys_are_rejected_before_anything_is_applied(self):
        panel = self.panel()
        editor = self.field(panel, "prefs.hotkey", QKeySequenceEdit)
        calls = len(self.live.calls)
        for sequence, message in (("A", "Ctrl, Alt, Shift"), ("Ctrl+Space", "Ctrl+Space"), ("Ctrl+", "Ctrl, Alt, Shift")):
            editor.setKeySequence(QKeySequence(sequence))
            self.commit(editor)
            self.assertIn(message, self.error(panel, "hotkey"), sequence)
            self.assertIsNone(self.store.get_setting("overlay_hotkey"))
        self.assertEqual(len(self.live.calls), calls)
        editor.setKeySequence(QKeySequence("Ctrl+Alt+J"))
        self.commit(editor)
        self.assertEqual(self.error(panel, "hotkey"), "")
        self.assertIsNotNone(self.store.get_setting("overlay_hotkey"))
        self.assertEqual(self.log.latest("general").label, "패널 숨김 단축키")

    def test_live_configure_failure_restores_the_previous_value_and_logs_nothing(self):
        from schedule_helper.overlay_placement import OverlaySettings
        panel = self.panel()
        before = OverlaySettings.read(self.store)
        self.live.fail = "다른 프로그램이 사용 중인 단축키입니다."
        editor = self.field(panel, "prefs.hotkey", QKeySequenceEdit)
        editor.setKeySequence(QKeySequence("Ctrl+Alt+J"))
        self.commit(editor)
        self.assertIn("사용 중", self.error(panel, "hotkey"))
        self.assertEqual(OverlaySettings.read(self.store), before)
        self.assertIsNone(self.store.get_setting("overlay_hotkey"))
        self.assertEqual(QKeySequence.listToString([editor.keySequence()], QKeySequence.PortableText).lower(),
                         "ctrl+alt+h")
        self.assertEqual(self.log.entries, ())
        width = self.field(panel, "prefs.widthStep", QComboBox)
        width.setCurrentIndex(width.findData("wide"))
        self.assertEqual(width.currentData(), "default")
        self.assertIsNone(self.store.get_setting("overlay_width"))
        self.assertNotEqual(self.error(panel, "widthStep"), "")
        preset_option(panel, "panelPlacement", 1).click()
        self.assertTrue(preset_option(panel, "panelPlacement", 0).isChecked())
        self.assertIsNone(self.store.get_setting("overlay_placement"))
        self.assertEqual(self.log.entries, ())

    def test_a_database_failure_puts_the_saved_value_back_and_logs_nothing(self):
        panel = self.panel()
        with patch.object(self.store, "set_setting", side_effect=OperationalError("database is locked")):
            preset_option(panel, "notificationMode", 3).click()
        self.assertTrue(preset_option(panel, "notificationMode", 1).isChecked())
        self.assertIn("적용하지 못했습니다", self.error(panel, "notificationMode"))
        self.assertIsNone(self.store.get_setting("notification_mode"))
        self.assertEqual(self.log.entries, ())
        preset_option(panel, "notificationMode", 3).click()  # recovers on the next attempt
        self.assertEqual(self.store.get_setting("notification_mode"), "3")
        self.assertEqual(self.error(panel, "notificationMode"), "")


class LoginRegistryTests(AppliedSettingsBase):
    def test_toggling_writes_the_registry_and_logs(self):
        panel = self.panel()
        login = self.click_login(panel)
        self.assertTrue(self.registry.enabled)
        change = self.log.latest("general")
        self.assertEqual((change.label, change.old, change.new), ("Windows 로그인 시 실행", False, True))
        login.click()
        self.assertFalse(self.registry.enabled)
        self.assertEqual(self.registry.writes, [True, False])

    def test_registry_failure_restores_the_checkbox_and_logs_nothing(self):
        panel = self.panel()
        self.registry.fail = True
        login = self.click_login(panel)
        self.assertFalse(login.isChecked())
        self.assertFalse(self.registry.enabled)
        self.assertIn("레지스트리", self.error(panel, "login"))
        self.assertEqual(self.log.entries, ())

    def test_undo_restores_the_registry_and_a_failing_undo_reports(self):
        panel = self.panel()
        login = self.click_login(panel)
        self.assertTrue(self.log.undo("general").ok)
        self.assertFalse(self.registry.enabled)
        self.assertFalse(login.isChecked())
        login.click()
        self.registry.fail = True
        result = self.log.undo("general")
        self.assertFalse(result.ok)
        self.assertTrue(self.registry.enabled)
        self.assertTrue(login.isChecked())
        self.assertIn("레지스트리", result.message)

    def test_undo_is_refused_when_the_registry_changed_elsewhere(self):
        panel = self.panel()
        self.click_login(panel)
        self.registry.enabled = False  # removed by another tool
        result = self.log.undo("general")
        self.assertEqual(result.message, CHANGED_ELSEWHERE)

    def test_a_non_default_database_cannot_register_and_says_why(self):
        from schedule_helper.qt_preferences import PreferencesPanel
        panel = PreferencesPanel(self.store, lambda: None, ordinary_workspace=False, log=SettingsChangeLog())
        self.addCleanup(panel.close)
        login = panel.findChild(QCheckBox, "prefs.login")
        self.assertFalse(login.isEnabled())
        self.assertTrue(login.accessibleDescription())
        login.click()
        self.assertEqual(self.registry.writes, [])

    def test_non_windows_cannot_register_and_says_why(self):
        with patch("schedule_helper.qt_preferences.sys", SimpleNamespace(platform="linux")):
            panel = self.panel()
        login = self.field(panel, "prefs.login", QCheckBox)
        self.assertFalse(login.isEnabled())
        self.assertIn("Windows", login.accessibleDescription())
        login.click()
        self.assertEqual(self.registry.writes, [])


class UndoTests(AppliedSettingsBase):
    def test_undo_restores_the_setting_and_the_control(self):
        panel = self.panel()
        preset_option(panel, "notificationMode", 0).click()
        preset_option(panel, "panelPlacement", 2).click()
        result = self.log.undo("general")  # the most recent change only
        self.assertTrue(result.ok)
        self.assertIsNone(self.store.get_setting("overlay_placement"))
        self.assertEqual(self.live.calls[-1].placement, 0)
        self.assertTrue(preset_option(panel, "panelPlacement", 0).isChecked())
        self.assertEqual(self.store.get_setting("notification_mode"), "0")
        self.assertTrue(self.log.undo("general").ok)
        self.assertIsNone(self.store.get_setting("notification_mode"))
        self.assertTrue(preset_option(panel, "notificationMode", 1).isChecked())

    def test_undo_is_refused_after_the_value_changed_elsewhere(self):
        panel = self.panel()
        preset_option(panel, "notificationMode", 0).click()
        self.store.set_setting("notification_mode", "3")
        result = self.log.undo("general")
        self.assertFalse(result.ok)
        self.assertEqual(result.message, CHANGED_ELSEWHERE)
        self.assertEqual(self.store.get_setting("notification_mode"), "3")

    def test_undoing_a_panel_change_reconfigures_the_live_panel_and_rolls_back_on_failure(self):
        panel = self.panel()
        height = self.field(panel, "prefs.heightStep", QComboBox)
        height.setCurrentIndex(height.findData("small"))
        self.live.fail = "작업 영역을 확보하지 못했습니다."
        result = self.log.undo("general")
        self.assertFalse(result.ok)
        self.assertEqual(self.store.get_setting("overlay_height"), "small")
        self.live.fail = None
        self.assertTrue(self.log.undo("general").ok)
        self.assertIsNone(self.store.get_setting("overlay_height"))

    def test_undoing_the_review_mode_restores_the_mode(self):
        panel = self.panel()
        preset_option(panel, "reviewMode", 2).click()
        self.assertEqual(self.store.get_setting("command_review_mode"), "auto")
        self.assertTrue(self.log.undo("general").ok)
        self.assertTrue(preset_option(panel, "reviewMode", 1).isChecked())

    def test_undoing_the_work_end_clears_or_restores_it(self):
        panel = self.panel()
        work_end = self.field(panel, "prefs.workEnd", QLineEdit)
        work_end.setText("17:30")
        self.commit(work_end)
        self.assertTrue(self.log.undo("general").ok)
        self.assertEqual(work_end.text(), "")
        self.assertIsNone(self.store.get_setting("work_end"))


class OverrideTests(AppliedSettingsBase):
    def test_category_overrides_are_plain_settings_and_are_logged(self):
        self.store.save_category("공문", "#336699")
        panel = self.panel()
        target = next(c for c in panel.findChildren(QComboBox) if c.accessibleName() == "분류별 알림 대상")
        mode = next(c for c in panel.findChildren(QComboBox) if c.accessibleName() == "분류별 알림 강도")
        target.setCurrentIndex(target.findData("공문"))
        mode.setCurrentIndex(2)
        self.assertEqual(self.store.get_setting("notification_category:공문"), "1")
        self.assertEqual(self.log.latest("general").label, "분류별 알림 예외")
        self.assertTrue(self.log.undo("general").ok)
        self.assertIsNone(self.store.get_setting("notification_category:공문"))
        self.assertEqual(mode.currentIndex(), 0)

    def test_task_overrides_keep_the_task_undo_and_stay_out_of_the_settings_log(self):
        task = self.store.add_manual("안전 순찰")
        panel = self.panel()
        mode = next(c for c in panel.findChildren(QComboBox) if c.accessibleName() == "업무별 알림 강도")
        mode.setCurrentIndex(1)
        self.assertEqual(self.store.get_setting(f"notification_task:{task}"), "0")
        self.assertIsNone(self.log.latest("general"))
        change = self.store._connection.execute(
            "SELECT COUNT(*) FROM change_log WHERE entity_id=?", (task,)).fetchone()[0]
        self.assertEqual(change, 1)  # exactly one record: the existing task undo path

    def test_no_open_tasks_disables_the_task_override_with_a_reason(self):
        panel = self.panel()
        target = next(c for c in panel.findChildren(QComboBox) if c.accessibleName() == "업무별 알림 대상")
        self.assertFalse(target.isEnabled())
        self.assertEqual(target.currentText(), "열린 업무 없음")


class DefaultsTests(AppliedSettingsBase):
    def seed(self, panel):
        preset_option(panel, "notificationMode", 3).click()
        preset_option(panel, "panelPlacement", 2).click()
        work_end = self.field(panel, "prefs.workEnd", QLineEdit)
        work_end.setText("17:30")
        self.commit(work_end)
        self.click_login(panel)
        self.store.set_setting("workday_override:2031-03-04", "holiday")
        self.store.set_setting("notification_quiet_hours", "22:00/07:00")
        self.task = self.store.add_manual("보존할 업무")
        self.store.set_setting(f"notification_task:{self.task}", "2")
        panel.refresh_saved_settings()

    def test_cancel_changes_nothing_and_confirm_restores_code_defaults(self):
        panel = self.panel()
        self.seed(panel)
        with reset_answer(False) as asked:
            self.assertFalse(panel.reset_defaults())
        self.assertIn("알림 강도", asked["text"])
        self.assertIn("근무 종료 시각과 Windows 로그인 시 실행은 그대로 둡니다", asked["text"])
        self.assertNotIn("→ 설정 안 함", asked["text"])
        self.assertEqual(asked["buttons"], ["기본값으로 되돌리기", "취소"])
        self.assertEqual((asked["default"], asked["escape"]), ("취소", "취소"))
        self.assertEqual(self.store.get_setting("notification_mode"), "3")
        with reset_answer(True):
            self.assertTrue(panel.reset_defaults())
        for key in ("notification_mode", "overlay_placement", "notification_quiet_hours"):
            self.assertIsNone(self.store.get_setting(key), key)
        # Reviewer decision: the working condition and the startup registration are not reset.
        self.assertEqual(self.store.get_setting("work_end"), "17:30")
        self.assertTrue(self.registry.enabled)
        self.assertTrue(preset_option(panel, "notificationMode", 1).isChecked())
        self.assertEqual(self.field(panel, "prefs.workEnd", QLineEdit).text(), "17:30")
        self.assertTrue(self.field(panel, "prefs.login", QCheckBox).isChecked())
        # Calendar data and task data are not settings of this screen.
        self.assertEqual(self.store.get_setting("workday_override:2031-03-04"), "holiday")
        self.assertEqual(self.store.get_setting(f"notification_task:{self.task}"), "2")
        self.assertEqual(self.log.latest("general").label, "일반 설정 기본값 복원")

    def test_the_reset_is_one_change_that_undoes_as_a_unit(self):
        panel = self.panel()
        self.seed(panel)
        with reset_answer(True):
            panel.reset_defaults()
        self.assertTrue(self.log.undo("general").ok)
        self.assertEqual(self.store.get_setting("notification_mode"), "3")
        self.assertEqual(self.store.get_setting("overlay_placement"), "2")
        self.assertEqual(self.store.get_setting("work_end"), "17:30")
        self.assertTrue(self.registry.enabled)
        self.assertTrue(preset_option(panel, "notificationMode", 3).isChecked())
        self.assertEqual(self.live.calls[-1].placement, 2)

    def test_already_default_screen_asks_nothing(self):
        panel = self.panel()
        with patch.object(QMessageBox, "exec", autospec=True) as asked:
            self.assertFalse(panel.reset_defaults())
        asked.assert_not_called()

    def test_work_end_and_login_alone_do_not_make_the_screen_non_default(self):
        panel = self.panel()
        work_end = self.field(panel, "prefs.workEnd", QLineEdit)
        work_end.setText("17:30")
        self.commit(work_end)
        self.click_login(panel)
        with patch.object(QMessageBox, "exec", autospec=True) as asked:
            self.assertFalse(panel.reset_defaults())
        asked.assert_not_called()

    def test_a_failure_during_the_reset_rolls_everything_back(self):
        panel = self.panel()
        self.seed(panel)
        self.live.fail = "작업 영역을 확보하지 못했습니다."
        with reset_answer(True):
            self.assertFalse(panel.reset_defaults())
        self.assertEqual(self.store.get_setting("notification_mode"), "3")
        self.assertEqual(self.store.get_setting("overlay_placement"), "2")
        self.assertEqual(self.store.get_setting("work_end"), "17:30")
        self.assertTrue(self.registry.enabled)

    def test_a_partial_failure_restores_the_registry(self):
        panel = self.panel()
        self.click_login(panel)
        self.live.fail = "작업 영역을 확보하지 못했습니다."
        with self.assertRaises(ValueError):
            panel._apply_values({"startup.login": False, "overlay_placement": "2"})
        self.assertTrue(self.registry.enabled)


class WorkspaceFooterTests(AppliedSettingsBase):
    def window(self):
        from schedule_helper.desktop import Workspace
        window = Workspace(self.store)
        window.clock.stop()
        window.resize(1000, 800)
        window.navigate("설정")
        window.show()
        self.app.processEvents()
        self.addCleanup(window.close)
        return window

    @staticmethod
    def footer(window, name):
        return window.settings_page.currentWidget().findChild(QWidget, name)

    def test_every_category_page_has_a_footer_that_follows_its_own_changes(self):
        window = self.window()
        for key in ("general", "categories", "habits", "ai", "backup", "troubleshoot"):
            show_settings_category(window, key)
            line = self.footer(window, "settings.changeLine")
            self.assertIsNotNone(line, key)
            self.assertEqual(line.accessibleName(), "설정 저장 결과")
            scope = self.footer(window, "settings.undoScope")
            self.assertEqual(scope.text(), "되돌리기는 이번 실행 중 마지막 변경에만 쓸 수 있습니다.")
        show_settings_category(window, "general")
        self.assertFalse(self.footer(window, "settings.undo").isVisible())
        preset_option(window.preferences_panel, "notificationMode", 0).click()
        self.app.processEvents()
        line = self.footer(window, "settings.changeLine")
        self.assertRegex(line.text(), r"^✓ \d\d:\d\d ‘알림 강도’ 적용됨")
        undo = self.footer(window, "settings.undo")
        self.assertTrue(undo.isVisible())
        self.assertEqual(undo.text(), "되돌리기")
        show_settings_category(window, "backup")
        self.assertFalse(self.footer(window, "settings.undo").isVisible())
        show_settings_category(window, "general")
        undo = self.footer(window, "settings.undo")
        undo.click()
        self.assertEqual(self.store.get_setting("notification_mode"), None)
        self.assertTrue(preset_option(window.preferences_panel, "notificationMode", 1).isChecked())
        self.assertIn("되돌렸습니다", self.footer(window, "settings.changeLine").text())
        self.assertFalse(self.footer(window, "settings.undo").isVisible())

    def test_undo_after_an_outside_change_shows_the_refusal(self):
        window = self.window()
        preset_option(window.preferences_panel, "notificationMode", 0).click()
        self.store.set_setting("notification_mode", "2")
        self.footer(window, "settings.undo").click()
        self.assertIn(CHANGED_ELSEWHERE, self.footer(window, "settings.changeLine").text())
        self.assertEqual(self.store.get_setting("notification_mode"), "2")

    def test_reset_buttons_exist_only_where_a_default_exists(self):
        window = self.window()
        for key, expected in (("general", True), ("categories", False), ("habits", False), ("ai", True),
                              ("backup", True), ("troubleshoot", False)):
            show_settings_category(window, key)
            found = window.settings_page.currentWidget().findChild(QPushButton, f"settings.resetDefaults.{key}")
            self.assertEqual(found is not None, expected, key)

    def test_backup_changes_are_logged_undone_and_reset(self):
        window = self.window()
        show_settings_category(window, "backup")
        automatic = window.backup_settings.automatic
        automatic.setCurrentIndex(1)
        self.assertEqual(self.store.get_setting("automatic_backup"), "off")
        self.assertIn("‘자동 백업’ 적용됨", self.footer(window, "settings.changeLine").text())
        self.footer(window, "settings.undo").click()
        self.assertIsNone(self.store.get_setting("automatic_backup"))
        self.assertEqual(automatic.currentIndex(), 0)
        automatic.setCurrentIndex(1)
        window.backup_settings.retention.setCurrentIndex(2)
        self.assertEqual(self.store.get_setting("source_retention"), "extracted")
        with reset_answer(True) as asked:
            self.footer(window, "settings.resetDefaults.backup").click()
        self.assertEqual((asked["buttons"], asked["default"]), (["기본값으로 되돌리기", "취소"], "취소"))
        self.assertIsNone(self.store.get_setting("automatic_backup"))
        self.assertIsNone(self.store.get_setting("source_retention"))
        self.assertEqual(automatic.currentIndex(), 0)
        self.footer(window, "settings.undo").click()
        self.assertEqual(self.store.get_setting("automatic_backup"), "off")
        self.assertEqual(self.store.get_setting("source_retention"), "extracted")

    def test_backup_write_failure_restores_the_choice(self):
        window = self.window()
        automatic = window.backup_settings.automatic
        with patch.object(self.store, "set_setting", side_effect=OperationalError("database is locked")):
            automatic.setCurrentIndex(1)
        self.assertEqual(automatic.currentIndex(), 0)
        self.assertIn("적용하지 못했습니다", window.backup_settings.feedback.text())
        self.assertEqual(window.settings_log.entries, ())

    def test_ai_reset_only_touches_the_transmission_policy(self):
        window = self.window()
        self.store.set_setting("ai_engine", "claude-code")
        window.ai_settings.transmission_policy.setCurrentIndex(
            window.ai_settings.transmission_policy.findData("blocked"))
        self.assertEqual(self.store.get_setting("transmission_policy"), "blocked")
        show_settings_category(window, "ai")
        self.assertIn("‘AI 전송 정책’ 적용됨", self.footer(window, "settings.changeLine").text())
        with reset_answer(True) as asked:
            self.footer(window, "settings.resetDefaults.ai").click()
        self.assertEqual((asked["buttons"], asked["default"]), (["기본값으로 되돌리기", "취소"], "취소"))
        self.assertEqual(self.store.get_setting("transmission_policy", "plain"), "plain")
        self.assertEqual(self.store.get_setting("ai_engine"), "claude-code")
        self.footer(window, "settings.undo").click()
        self.assertEqual(self.store.get_setting("transmission_policy"), "blocked")
        self.assertEqual(window.ai_settings.transmission_policy.currentData(), "blocked")

    def test_ai_policy_failure_restores_the_combo_with_an_error_line(self):
        window = self.window()
        combo = window.ai_settings.transmission_policy
        with patch("schedule_helper.qt_ai_settings.set_policy", side_effect=OperationalError("locked")):
            combo.setCurrentIndex(combo.findData("blocked"))
        self.assertEqual(combo.currentData(), "plain")
        self.assertEqual(window.settings_log.entries, ())
        show_settings_category(window, "ai")
        self.assertTrue(self.footer(window, "prefs.error.transmissionPolicy").isVisible())


if __name__ == "__main__":
    unittest.main()
