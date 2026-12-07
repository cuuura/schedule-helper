"""AL-01..AL-18 (docs/qa/ALERTS-FIXES.md): alerts, quiet hours, work days and the always-on panel settings.

Time is injected (``ReminderRuntime(clock=...)``); the panel is opened offscreen with one injected monitor, and the
Windows tray / hot-key layers are replaced by recorders. Nothing here touches the real mouse or keyboard.
"""
import os
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QEvent, QObject, QTimer, Signal
    from PySide6.QtGui import QKeySequence
    from PySide6.QtWidgets import (QApplication, QLabel, QListWidget, QMessageBox, QPushButton, QRadioButton, QSpinBox)
except ModuleNotFoundError:
    QApplication = None

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.desktop_timing import (KST, NotificationPreferences, ReminderRuntime, _signals, _stamp,
                                            decorate_tasks, read_workday_calendar)
from schedule_helper.overlay_placement import ScreenInfo, parse_hotkey, select_tasks

S1 = ScreenInfo("\\\\.\\DISPLAY1", (0, 0, 1920, 1080), (0, 0, 1920, 1040), 1.0, True)
QUIET_TITLE = "조용한 시간 동안 챙길 업무"


class Presenter:
    def __init__(self):
        self.cards = []
        self.counts = None
        self.items = ()
        self.available = True

    def can_show_reminder(self, mode):
        return self.available

    def set_missed_items(self, items):
        self.items = tuple(items)

    def show_recovery(self, *counts, acknowledge, inactive_interval, newly_overdue=0):
        self.counts, self.acknowledge, self.inactive_interval = counts, acknowledge, inactive_interval

    def show_reminder(self, title, detail, **actions):
        self.cards.append((title, detail, actions))
        actions["delivered"]()
        return True

    @property
    def titles(self):
        return [title for title, _, _ in self.cards]


class Clocked(unittest.TestCase):
    start = datetime(2026, 12, 7, 10, 0, tzinfo=KST)

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "alerts.sqlite3"
        self.store = DesktopStore(self.path)
        self.addCleanup(lambda: self.store.close())
        self.now = self.start
        patcher = mock.patch("schedule_helper.display_text._override", lambda: self.now.date())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.presenter = Presenter()
        self.runtime = ReminderRuntime(self.store, self.presenter, clock=lambda: self.now)

    def created(self, task):
        self.store._connection.execute("UPDATE tasks SET created_at=? WHERE id=?",
                                       (_stamp(self.now - timedelta(days=3)), task))

    def reminder(self, title, at, mode=None):
        task = self.store.add_manual(title)
        self.store._connection.execute("UPDATE tasks SET reminder_at=? WHERE id=?", (_stamp(at), task))
        self.created(task)
        if mode is not None:
            self.store.set_setting(f"notification_task:{task}", str(mode))
        return task

    def exact(self, title, day, clock, mode=None):
        task = self.store.add_manual(title, day)
        self.store._connection.execute("UPDATE task_plan SET due_time=? WHERE task_id=?", (clock, task))
        self.created(task)
        if mode is not None:
            self.store.set_setting(f"notification_task:{task}", str(mode))
        return task

    def dated(self, title, day, mode=None):
        task = self.store.add_manual(title, day)
        self.created(task)
        if mode is not None:
            self.store.set_setting(f"notification_task:{task}", str(mode))
        return task

    def tick(self, minutes=0):
        self.now += timedelta(minutes=minutes)
        return self.runtime.refresh(self.store.tasks())

    def walk(self, minutes):
        for _ in range(minutes):
            self.tick(1)

    def walk_to(self, target):
        while self.now < target:
            self.tick(1)

    def at(self, hour, minute=0, day=7):
        return datetime(2026, 12, day, hour, minute, tzinfo=KST)

    def signals(self, task, mode="normal"):
        record = next(item for item in self.store.tasks() if item["id"] == task)
        options = NotificationPreferences(self.store)
        found = _signals(record, mode, read_workday_calendar(self.store), options.aggressive_minutes, options.date_only_alert)
        return sorted(((s.at.astimezone(KST).strftime("%m-%d %H:%M"), s.detail) for s in found))

    def missed(self):
        return [tuple(row) for row in self.store._connection.execute("SELECT task_id,title FROM missed_reminders")]


class QuietHoursTests(Clocked):
    def test_al05_a_reminder_waiting_for_its_group_when_quiet_hours_start_is_not_lost(self):
        self.now = self.at(21, 50)
        self.store.set_setting("notification_quiet_hours", "22:00/07:00")
        self.runtime = ReminderRuntime(self.store, self.presenter, clock=lambda: self.now)
        self.reminder("먼저", self.at(21, 58))
        second = self.reminder("뒤이어", self.at(21, 59))
        self.tick()
        self.walk_to(self.at(22, 30))
        self.assertEqual(self.presenter.titles, ["먼저"])
        self.walk_to(self.at(7, 0, 8))
        self.assertEqual(self.presenter.titles, ["먼저", QUIET_TITLE + " 1건"])
        self.assertEqual(self.presenter.cards[-1][2]["task_id"], second)
        self.assertEqual(self.missed(), [(second, "뒤이어")])
        self.walk(30)
        self.assertEqual(len(self.presenter.cards), 2)

    def test_al05_deadline_inside_quiet_hours_is_announced_once_when_they_end(self):
        self.now = self.at(21, 0)
        self.store.set_setting("notification_quiet_hours", "22:00/07:00")
        self.runtime = ReminderRuntime(self.store, self.presenter, clock=lambda: self.now)
        task = self.exact("야간 마감", "2026-12-07", "23:30")
        self.tick()
        self.walk_to(self.at(6, 59, 8))
        self.assertEqual(self.presenter.cards, [])
        self.assertEqual(self.missed(), [(task, "야간 마감")])  # kept for the recovery summary
        self.tick(1)
        self.assertEqual(self.presenter.titles, [QUIET_TITLE + " 1건"])
        self.walk(20)
        self.assertEqual(len(self.presenter.cards), 1)

    def test_al05_everything_held_overnight_comes_as_one_batch_whatever_the_mode(self):
        self.now = self.at(21, 0)
        self.store.set_setting("notification_quiet_hours", "22:00/07:00")
        self.runtime = ReminderRuntime(self.store, self.presenter, clock=lambda: self.now)
        self.reminder("일반", self.at(23, 0))
        self.reminder("적극", self.at(23, 10), mode=2)
        self.reminder("확실", self.at(23, 20), mode=3)
        self.tick()
        self.walk_to(self.at(7, 0, 8))
        self.assertEqual(self.presenter.titles, [QUIET_TITLE + " 3건"])
        title, detail, actions = self.presenter.cards[0]
        self.assertEqual(actions["mode"], "persistent")  # the strongest mode among them
        self.assertEqual(len(actions["related"]), 3)
        self.assertEqual(sorted(name for _, name in actions["related"]), ["일반", "적극", "확실"])

    def test_al05_the_held_batch_survives_a_restart_during_quiet_hours(self):
        self.now = self.at(21, 0)
        self.store.set_setting("notification_quiet_hours", "22:00/07:00")
        self.runtime = ReminderRuntime(self.store, self.presenter, clock=lambda: self.now)
        self.reminder("자는 동안", self.at(23, 0))
        self.tick()
        self.walk_to(self.at(2, 0, 8))
        self.runtime = ReminderRuntime(self.store, self.presenter, clock=lambda: self.now)
        self.tick(1)
        self.walk_to(self.at(7, 0, 8))
        self.assertEqual(self.presenter.titles, [QUIET_TITLE + " 1건"])
        self.assertEqual(len(self.missed()), 1)

    def test_al05_date_only_alert_time_inside_quiet_hours_is_flagged_for_the_settings_page(self):
        from schedule_helper.desktop_timing import quiet_overlap_hint
        self.store.set_setting("notification_quiet_hours", "22:00/07:00")
        self.store.set_setting("notification_date_only_time", "23:00")
        self.assertIn("조용한 시간이 끝난 뒤", quiet_overlap_hint(self.store))
        self.store.set_setting("notification_date_only_time", "17:00")
        self.assertEqual(quiet_overlap_hint(self.store), "")

    def test_al09_quiet_hours_do_not_change_the_status_wording_or_the_urgent_highlight(self):
        self.now = self.at(23, 30)
        self.exact("자정 직전", "2026-12-08", "00:10", mode=2)
        plain = self.tick()[0]
        self.store.set_setting("notification_quiet_hours", "22:00/07:00")
        quiet = self.tick()[0]
        self.assertEqual((plain["status"], plain["urgent_alert"]), ("1시간 이내", True))
        self.assertEqual((quiet["status"], quiet["urgent_alert"]), ("1시간 이내", True))


class GroupingTests(Clocked):
    def test_al07_mixed_sends_the_first_reminder_at_once_and_groups_only_those_that_follow(self):
        self.reminder("A", self.at(10, 1))
        self.reminder("B", self.at(10, 2))
        self.reminder("C", self.at(10, 4))
        self.reminder("D", self.at(10, 12))
        self.tick()
        self.tick(1)
        self.assertEqual(self.presenter.titles, ["A"])
        self.walk_to(self.at(10, 5))
        self.assertEqual(self.presenter.titles, ["A"])
        self.tick(1)  # the five-minute window that A opened ends at 10:06
        self.assertEqual(self.presenter.titles, ["A", "챙길 업무 2건"])
        self.walk_to(self.at(10, 12))
        self.assertEqual(self.presenter.titles, ["A", "챙길 업무 2건", "D"])

    def test_al07_combined_still_waits_for_the_group_but_an_exact_deadline_goes_at_once(self):
        self.store.set_setting("notification_grouping", "combined")
        self.runtime = ReminderRuntime(self.store, self.presenter, clock=lambda: self.now)
        self.reminder("개인 알림", self.at(10, 2))
        self.exact("정각 마감", "2026-12-07", "10:03")
        self.tick()
        self.walk_to(self.at(10, 3))
        self.assertEqual(self.presenter.titles, ["정각 마감"])
        self.walk_to(self.at(10, 7))
        self.assertEqual(self.presenter.titles, ["정각 마감", "개인 알림"])

    def test_al08_a_long_batch_ends_with_the_number_left_out_and_lines_carry_no_question(self):
        self.store.set_setting("notification_grouping", "combined")
        self.runtime = ReminderRuntime(self.store, self.presenter, clock=lambda: self.now)
        for index in range(7):
            self.reminder(f"업무 {index + 1}", self.at(10, 1))
        self.tick()
        self.walk(8)
        title, detail, actions = self.presenter.cards[0]
        self.assertEqual(title, "챙길 업무 7건")
        lines = detail.splitlines()
        self.assertEqual(lines, ["업무 1", "업무 2", "업무 3", "업무 4", "업무 5", "외 2건"])
        self.assertEqual(len(actions["related"]), 7)

    def test_al08_notice_wording_has_no_internal_terms(self):
        task = self.dated("날짜만", "2026-12-17")
        self.store.set_setting("work_end", "18:00")
        for _, detail in self.signals(task):
            self.assertNotIn("내부", detail)
        self.assertEqual(self.signals(task)[0][1], "내일 마감 · 시각 미명시")


class DeadlineTimingTests(Clocked):
    def test_al11_without_a_work_end_the_staged_alerts_use_the_date_only_alert_time(self):
        task = self.dated("날짜만", "2026-12-17")
        self.assertEqual(self.signals(task, "aggressive"), [
            ("12-16 17:00", "내일 마감 · 시각 미명시"), ("12-17 14:00", "마감 3시간 전"),
            ("12-17 16:00", "마감 1시간 전"), ("12-17 16:50", "마감 10분 전"),
            ("12-17 17:00", "오늘 마감 · 시각 미명시")])
        self.assertEqual([d for _, d in self.signals(task, "persistent")],
                         ["내일 마감 · 시각 미명시", "마감 10분 전", "오늘 마감 · 시각 미명시"])
        self.assertEqual([d for _, d in self.signals(task, "normal")], ["내일 마감 · 시각 미명시", "오늘 마감 · 시각 미명시"])
        self.store.set_setting("notification_date_only_time", "16:00")
        self.assertIn(("12-17 13:00", "마감 3시간 전"), self.signals(task, "aggressive"))

    def test_al11_with_a_work_end_the_stages_still_follow_it(self):
        self.store.set_setting("work_end", "18:00")
        task = self.dated("날짜만", "2026-12-17")
        self.assertEqual([t for t, d in self.signals(task, "aggressive") if d.startswith("마감 ") and d.endswith("전")],
                         ["12-17 15:00", "12-17 17:50"])

    def test_al11_the_work_end_hint_explains_the_staged_alerts(self):
        from schedule_helper.qt_preferences import _WORK_END_HINT
        self.assertIn("적극적", _WORK_END_HINT)
        self.assertIn("시각 미명시 마감 알림", _WORK_END_HINT)

    def test_al12_a_deadline_on_a_rest_day_is_announced_on_the_last_workday_before_it(self):
        self.store.set_setting("work_end", "18:00")
        monday = self.dated("월요일 마감", "2026-12-14")
        saturday = self.dated("토요일 마감", "2026-12-12")
        sunday = self.dated("일요일 마감", "2026-12-13")
        christmas = self.dated("성탄절 마감", "2026-12-25")
        self.assertEqual(self.signals(monday), [("12-11 17:00", "12/14(월) 마감 · 시각 미명시"),
                                                ("12-14 17:00", "오늘 마감 · 사전 경고")])
        self.assertEqual(self.signals(saturday), [("12-11 17:00", "내일 마감 · 시각 미명시")])
        self.assertEqual(self.signals(sunday), [("12-11 17:00", "12/13(일) 마감 · 시각 미명시")])
        self.assertEqual(self.signals(christmas), [("12-24 17:00", "내일 마감 · 시각 미명시")])

    def test_al12_a_personal_day_off_counts_like_a_holiday(self):
        self.store.set_setting("workday_override:2026-12-16", "holiday")
        task = self.dated("휴무일 마감", "2026-12-16")
        self.assertEqual(self.signals(task), [("12-15 17:00", "내일 마감 · 시각 미명시")])
        task = self.dated("휴무 다음날 마감", "2026-12-17")
        self.assertEqual(self.signals(task)[0], ("12-15 17:00", "12/17(목) 마감 · 시각 미명시"))


class StoredValueTests(Clocked):
    def test_al14_broken_stored_values_fall_back_to_defaults_and_are_listed(self):
        from schedule_helper.desktop_timing import stored_setting_problems
        self.dated("점검", "2026-12-07")
        for key, bad in (("notification_quiet_hours", "22:00"), ("notification_quiet_hours", "25:00/07:00"),
                         ("work_end", "6pm"), ("workday_override:2026-12-07", "short:xx")):
            with self.subTest(key=key, value=bad):
                self.store.set_setting(key, bad)
                self.tick(1)  # must not raise
                self.assertIn(key, stored_setting_problems(self.store))
                self.store.set_setting(key, None)
        self.assertEqual(stored_setting_problems(self.store), {})

    def test_al14_a_broken_quiet_rule_means_no_quiet_hours_and_a_broken_override_is_ignored(self):
        self.store.set_setting("notification_quiet_hours", "garbage")
        self.assertFalse(NotificationPreferences(self.store).quiet_at(self.at(23, 0)))
        self.store.set_setting("workday_override:2026-12-12", "short:xx")
        calendar = read_workday_calendar(self.store)
        self.assertFalse(calendar.working(date(2026, 12, 12)))  # Saturday: the default calendar


class HotkeyRuleTests(unittest.TestCase):
    def test_al13_common_keys_are_refused_with_the_reason(self):
        for text in ("Ctrl+C", "Ctrl+V", "Ctrl+X", "Ctrl+Z", "Ctrl+S", "Ctrl+A", "Alt+F4", "Alt+Tab", "Alt+Space"):
            with self.assertRaises(ValueError, msg=text) as raised:
                parse_hotkey(text)
            self.assertIn("다른 프로그램이", str(raised.exception), text)
            self.assertIn("Ctrl+Alt+H", str(raised.exception), text)

    def test_al13_one_modifier_alone_is_refused_except_the_default_style_keys(self):
        for text in ("Shift+A", "Shift+Space", "Shift+Tab", "Alt+H", "Ctrl+H", "Ctrl+1", "Ctrl+Backspace"):
            with self.assertRaises(ValueError, msg=text) as raised:
                parse_hotkey(text)
            self.assertIn("둘 이상", str(raised.exception), text)
        for text in ("Ctrl+Space", "Ctrl+F9", "Alt+F9", "Shift+F9"):
            parse_hotkey(text)  # Ctrl+Space is the shipped default; function keys do not type anything
        for text in ("Ctrl+Alt+H", "Ctrl+Shift+F12", "Alt+Shift+Q", "Ctrl+Alt+Space"):
            parse_hotkey(text)

    def test_al13_the_error_for_a_missing_modifier_or_key_still_names_the_modifiers(self):
        for text in ("A", "Ctrl+", "F5"):
            with self.assertRaises(ValueError, msg=text) as raised:
                parse_hotkey(text)
            self.assertIn("Ctrl, Alt, Shift", str(raised.exception), text)
        with self.assertRaises(ValueError) as raised:
            parse_hotkey("Ctrl+Alt+Ö")
        self.assertNotIn("Ctrl, Alt, Shift 중", str(raised.exception))  # the key is the problem, not the modifiers

    def test_al13_a_stored_key_that_breaks_the_rules_is_reported(self):
        from schedule_helper.overlay_placement import hotkey_rule_problem
        self.assertIsNone(hotkey_rule_problem(0x20020))
        self.assertIsNone(hotkey_rule_problem(0x60048))
        self.assertIn("다른 프로그램이", hotkey_rule_problem(0x20043))  # Ctrl+C
        self.assertIn("둘 이상", hotkey_rule_problem(0x10041))  # Shift+A


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class QtCase(Clocked):
    @classmethod
    def setUpClass(cls):
        from schedule_helper.desktop import apply_theme
        cls.app = QApplication.instance() or QApplication(["alerts", "-platform", "offscreen"])
        apply_theme(cls.app)

    def overlay(self, **settings):
        from schedule_helper.qt_overlay import OverlayController
        for key, value in settings.items():
            self.store.set_setting(key, value)
        overlay = OverlayController(lambda: None, lambda: None, lambda _: None, settings=self.store, screens=lambda: [S1])
        self.addCleanup(overlay.close)
        overlay.show()
        self.app.processEvents()
        return overlay

    def flush(self):
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        self.app.processEvents()

    def labels(self, overlay):
        self.flush()
        return [label.text() for label in overlay.body.findChildren(QLabel) if label.isVisibleTo(overlay.body)]

    def many(self, count, prefix="기한 없는 일"):
        for index in range(count):
            self.store.add_manual(f"{prefix} {index}")
        for item in self.store.tasks():
            self.created(item["id"])


class PanelListTests(QtCase):
    def test_al01_the_maximum_count_applies_to_an_open_panel_at_once(self):
        self.many(9)
        overlay = self.overlay(overlay_content="3")
        tasks = self.tick()
        overlay.update(tasks)
        self.assertEqual(sum(text.startswith("기한 없는 일") for text in self.labels(overlay)), 5)
        self.store.set_setting("overlay_preparation_limit", "2")
        overlay.update(tasks)  # the 30 s refresh with an unchanged task list
        self.assertEqual(sum(text.startswith("기한 없는 일") for text in self.labels(overlay)), 2)

    def test_al02_deadline_only_lists_every_task_that_has_a_deadline_urgent_ones_first(self):
        rows = [(1, "먼 마감", "2026-12-28", "할 일", 0, "", "", "", "", ""),
                (2, "마감 없음", "", "할 일", 0, "", "", "", "", ""),
                (3, "초과", "2026-12-01", "마감 초과", 0, "", "", "", "", ""),
                (4, "다음 주", "2026-12-14", "할 일", 0, "", "", "", "", "")]
        group = lambda due, status, start="": 0 if "초과" in status else 3 if due else 5
        picked = select_tasks(tuple(rows), 0, group, 5)
        self.assertEqual([row[1] for row in picked], ["초과", "다음 주", "먼 마감"])
        self.assertEqual([row[1] for row in select_tasks(tuple(rows), 0, group, 0)], ["초과", "다음 주", "먼 마감"])

    def test_al02_panel_in_deadline_only_mode_shows_dated_tasks(self):
        for title, day in (("다음 주 A", "2026-12-14"), ("3주 뒤", "2026-12-28"), ("오늘 것", "2026-12-07")):
            self.dated(title, day)
        self.store.add_manual("마감 없는 일")
        overlay = self.overlay(overlay_content="0")
        overlay.update(self.tick())
        texts = self.labels(overlay)
        for title in ("다음 주 A", "3주 뒤", "오늘 것"):
            self.assertIn(title, texts)
        self.assertNotIn("마감 없는 일", texts)

    def test_al03_the_chip_and_the_footer_tell_how_many_are_hidden(self):
        self.many(9)
        overlay = self.overlay(overlay_content="3")
        overlay.update(self.tick())
        texts = self.labels(overlay)
        self.assertEqual(overlay._count.text(), "미완료 9 · 표시 5")
        self.assertIn("외 4건 · 대시보드에서 보기", [button.text() for button in overlay.body.findChildren(QPushButton)])
        self.assertEqual(overlay._count.accessibleName(), "미완료 9건 중 5건 표시")
        self.store.set_setting("overlay_content", "1")
        overlay.update(self.tick())
        self.flush()
        self.assertEqual(overlay._count.text(), "미완료 9")
        self.assertFalse([b for b in overlay.body.findChildren(QPushButton) if b.text().startswith("외 ")])

    def test_al03_the_footer_opens_the_dashboard(self):
        opened = []
        from schedule_helper.qt_overlay import OverlayController
        self.many(9)
        overlay = OverlayController(lambda: opened.append("dashboard"), lambda: None, lambda _: None, settings=self.store,
                                    screens=lambda: [S1])
        self.addCleanup(overlay.close)
        overlay.show()
        overlay.update(self.tick())
        self.flush()
        next(b for b in overlay.body.findChildren(QPushButton) if b.text().startswith("외 ")).click()
        self.assertEqual(opened, ["dashboard"])

    def test_al04_visibility_cannot_go_below_ten_percent_and_reserved_space_is_not_dimmed(self):
        from PySide6.QtCore import QPoint
        from schedule_helper.overlay_placement import OverlaySettings
        self.store.set_setting("overlay_hover_transparency", "100")
        self.assertEqual(OverlaySettings.read(self.store).hover_transparency, 90)
        for placement, dimmed in ((0, True), (2, False)):
            self.store.set_setting("overlay_placement", str(placement))
            overlay = self.overlay()
            if placement == 2:
                from test_panel_drag_modes import FakeAppBar
                overlay._appbar = FakeAppBar(overlay)
                overlay.hide()
                overlay.show()
            inside = overlay.body.frameGeometry().center()
            with mock.patch("schedule_helper.qt_overlay.QCursor.pos", lambda: inside):
                overlay._poll_pointer()
            self.assertEqual(overlay.body.windowOpacity() < 0.5, dimmed, placement)
            overlay.close()


class AlertCardTests(QtCase):
    @staticmethod
    def role(overlay, name):
        return next(b for b in overlay._alert.findChildren(QPushButton) if b.property("role") == name)

    def test_al05_a_persistent_card_stays_when_quiet_hours_start(self):
        self.now = self.at(21, 50)
        self.store.set_setting("notification_quiet_hours", "22:00/07:00")
        overlay = self.overlay()
        self.runtime = ReminderRuntime(self.store, overlay, clock=lambda: self.now)
        self.reminder("확실하게", self.at(21, 55), mode=3)
        self.tick()
        self.walk_to(self.at(21, 59))
        self.assertTrue(overlay._alert is not None and overlay._alert.isVisible())
        self.walk_to(self.at(22, 30))
        self.assertTrue(overlay._alert.isVisible())

    def test_al10_muting_says_what_happened_and_can_be_undone(self):
        task = self.store.add_manual("회신 확인")
        overlay = self.overlay()
        overlay.show_reminder("회신 확인", mode="persistent", task_id=task)
        buttons = lambda: [b.text() for b in overlay._alert.findChildren(QPushButton)]
        self.assertNotIn("팝업 끄기", buttons())
        self.assertIn("이 업무 알림 끄기", buttons())
        self.role(overlay, "mute").click()
        self.assertEqual(self.store.get_setting(f"notification_task:{task}"), "0")
        self.assertIn("되돌리기", buttons())
        self.assertTrue(any("알림을 껐습니다" in label.text() for label in overlay._alert.findChildren(QLabel)))
        self.role(overlay, "undo").click()
        self.assertIsNone(self.store.get_setting(f"notification_task:{task}"))

    def test_al10_undo_restores_an_earlier_per_task_choice(self):
        task = self.store.add_manual("회신 확인")
        self.store.set_setting(f"notification_task:{task}", "2")
        overlay = self.overlay()
        overlay.show_reminder("회신 확인", mode="aggressive", task_id=task)
        self.role(overlay, "mute").click()
        self.role(overlay, "undo").click()
        self.assertEqual(self.store.get_setting(f"notification_task:{task}"), "2")

    def test_al17_buttons_have_accessible_names(self):
        task = self.store.add_manual("회신 확인")
        overlay = self.overlay()
        overlay.show_reminder("회신 확인", mode="persistent", task_id=task, snooze=lambda: None)
        for button in overlay._alert.findChildren(QPushButton):
            self.assertTrue(button.accessibleName(), button.text())
        self.assertTrue(overlay._heading.accessibleName())
        for button in (overlay._quick_button, overlay._recovery_button):
            self.assertTrue(button.accessibleName(), button.text())
        self.many(2)
        overlay.update(self.tick())
        self.flush()
        for button in overlay._complete_buttons:
            self.assertIn("완료", button.accessibleName())
            self.assertIn("기한 없는 일", button.accessibleName())


class FakeTray(QObject):
    messageClicked = Signal()

    def __init__(self):
        super().__init__()
        self.messages = []

    def showMessage(self, *args):
        self.messages.append(args[:2])


class TrayTests(QtCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch("schedule_helper.qt_overlay.QSystemTrayIcon")
        self.icon = patcher.start()
        self.icon.isSystemTrayAvailable.return_value = True
        self.icon.side_effect = AssertionError("a second tray icon was created")
        self.addCleanup(patcher.stop)

    def test_al06_a_tray_reminder_uses_the_one_app_icon(self):
        overlay = self.overlay()
        tray = FakeTray()
        overlay.attach_tray(tray)
        self.assertTrue(overlay.show_reminder("회신 확인", "알림 시각 도달", mode="aggressive", task_id=1,
                                              delivered=lambda: None))
        self.assertEqual(tray.messages, [("회신 확인", "알림 시각 도달")])
        self.icon.assert_not_called()

    def test_al06_a_click_goes_to_what_was_shown_last(self):
        overlay = self.overlay()
        tray = FakeTray()
        overlay.attach_tray(tray)
        opened, delivered = [], []
        with mock.patch.object(overlay, "_open_tray_message", lambda *a: opened.append(a[0])):
            overlay.show_reminder("회신 확인", "알림", mode="normal", task_id=1, delivered=lambda: delivered.append(1))
            self.assertTrue(overlay.handle_tray_click())
            self.assertEqual((opened, delivered), (["회신 확인"], [1]))
            self.assertFalse(overlay.handle_tray_click())  # nothing pending: the reference notice gets it
            overlay.show_reminder("두 번째", "알림", mode="normal", task_id=2, delivered=lambda: delivered.append(2))
            overlay.supersede_tray_message()  # a reference notice was toasted after the reminder
            self.assertFalse(overlay.handle_tray_click())
            self.assertEqual(opened, ["회신 확인"])

    def test_al06_an_unclicked_message_expires_as_unconfirmed_and_frees_the_icon(self):
        overlay = self.overlay()
        overlay.attach_tray(FakeTray())
        unconfirmed = []
        overlay.show_reminder("회신 확인", "알림", mode="normal", task_id=1, undelivered=lambda: unconfirmed.append(1))
        self.assertFalse(overlay.can_show_reminder("normal"))
        overlay.expire_tray_message()
        self.assertEqual(unconfirmed, [1])
        self.assertTrue(overlay.can_show_reminder("normal"))

    def test_al06_the_workspace_routes_the_tray_click(self):
        from schedule_helper.desktop import Workspace
        window = Workspace(self.store)
        self.addCleanup(window.close)
        window.clock.stop()
        overlay = self.overlay()
        window.overlay = overlay
        calls = []
        window.open_reference_notice = lambda: calls.append("reference")
        with mock.patch.object(overlay, "_open_tray_message", lambda *a: calls.append("reminder")):
            overlay.attach_tray(FakeTray())
            overlay.show_reminder("회신 확인", "알림", mode="normal", task_id=1, delivered=lambda: None)
            window.tray_message_clicked()
            window.tray_message_clicked()
        self.assertEqual(calls, ["reminder", "reference"])
        window.overlay = None


class RecoveryTests(QtCase):
    def test_al16_each_task_is_one_line_however_many_stages_were_missed(self):
        self.now = self.at(12, 0)
        self.runtime = ReminderRuntime(self.store, self.presenter, clock=lambda: self.now)
        task = self.exact("적극 마감", "2026-12-07", "18:00", mode=2)
        self.tick()
        self.tick(400)
        self.assertEqual(self.presenter.counts[0], 1)  # tasks, not stages
        self.assertEqual(len(self.presenter.items), 1)
        item = self.presenter.items[0]
        self.assertEqual((item[0], item[1]), (task, "적극 마감"))
        self.assertGreaterEqual(item[3], 3)  # how many alerts were folded into the line

    def test_al16_the_summary_lists_the_missed_tasks_and_explains_unknown_display(self):
        self.now = self.at(12, 0)
        overlay = self.overlay()
        opened = []
        overlay._open_task = opened.append
        self.runtime = ReminderRuntime(self.store, overlay, clock=lambda: self.now)
        first = self.reminder("첫 업무", self.at(12, 30))
        self.reminder("둘째 업무", self.at(13, 0))
        self.tick()
        self.tick(120)
        seen = {}

        def inspect():
            box = next(widget for widget in self.app.topLevelWidgets() if isinstance(widget, QMessageBox) and widget.isVisible())
            seen["text"] = box.text()
            seen["buttons"] = [b.text() for b in box.buttons()]
            next(b for b in box.buttons() if b.text() == "놓친 알림 목록…").click()

        def list_dialog():
            for widget in self.app.topLevelWidgets():
                rows = widget.findChild(QListWidget, "recoveryMissedList") if widget.isVisible() else None
                if rows is not None:
                    seen["rows"] = [rows.item(i).text() for i in range(rows.count())]
                    rows.setCurrentRow(0)
                    rows.itemActivated.emit(rows.item(0))
                    return
            QTimer.singleShot(50, list_dialog)

        QTimer.singleShot(100, inspect)
        QTimer.singleShot(400, list_dialog)
        QTimer.singleShot(4000, lambda: [w.close() for w in self.app.topLevelWidgets() if w.isVisible()])
        overlay.open_recovery()
        self.assertIn("놓친 알림 2건", seen["text"])
        self.assertEqual(len(seen["rows"]), 2)
        self.assertIn("첫 업무", seen["rows"][0])
        self.assertIn("12:30", seen["rows"][0])
        self.assertEqual(opened, [first])

    def test_al16_unknown_display_has_an_explanation(self):
        overlay = self.overlay()
        overlay.show_recovery(0, 2, 0, 0, acknowledge=lambda: None)
        seen = {}

        def inspect():
            box = next(widget for widget in self.app.topLevelWidgets() if isinstance(widget, QMessageBox) and widget.isVisible())
            seen["text"] = box.text()
            box.close()

        QTimer.singleShot(100, inspect)
        overlay.open_recovery()
        self.assertIn("표시 여부 미상", seen["text"])
        self.assertIn("확인하지 못한", seen["text"])


class SettingsPageTests(QtCase):
    def page(self):
        from schedule_helper.desktop import Workspace
        window = Workspace(self.store)
        self.addCleanup(window.close)
        window.clock.stop()
        panel = window.preferences_panel
        panel.show()
        self.app.processEvents()
        return window, panel

    def spin(self, panel):
        return panel.findChild(QSpinBox, "prefs.preparationLimit")

    def test_al02_every_filter_has_an_explanation_and_the_limit_is_named_for_what_it_does(self):
        window, panel = self.page()
        radios = [r for r in panel.findChildren(QRadioButton) if r.property("presetKey") == "panelContent"]
        self.assertEqual(len(radios), 4)
        for radio in radios:
            self.assertTrue(radio.toolTip(), radio.text())
        spin = self.spin(panel)
        self.assertEqual(spin.accessibleName(), "마감 임박이 아닌 업무 최대 건수")
        self.assertEqual(spin.minimum(), 1)

    def test_al02_the_limit_is_dimmed_with_a_reason_where_it_has_no_effect(self):
        window, panel = self.page()
        spin = self.spin(panel)
        reason = panel.findChild(QLabel, "prefs.limitReason")
        self.store.set_setting("overlay_content", "0")
        panel.refresh_saved_settings()
        self.assertFalse(spin.isEnabled())
        self.assertFalse(reason.isHidden())
        self.assertIn("마감만", reason.text())
        self.store.set_setting("overlay_content", "3")
        panel.refresh_saved_settings()
        self.assertTrue(spin.isEnabled())
        self.assertTrue(reason.isHidden())

    def test_al04_the_visibility_spin_starts_at_ten_percent(self):
        window, panel = self.page()
        self.assertEqual(panel.findChild(QSpinBox, "prefs.transparency").minimum(), 10)

    def test_al05_the_date_only_alert_row_warns_when_it_falls_in_quiet_hours(self):
        window, panel = self.page()
        hint = panel.findChild(QLabel, "prefs.dateOnlyHint")
        self.assertTrue(hint.isHidden())
        self.store.set_setting("notification_quiet_hours", "22:00/07:00")
        self.store.set_setting("notification_date_only_time", "23:00")
        panel.refresh_saved_settings()
        self.assertFalse(hint.isHidden())
        self.assertIn("조용한 시간이 끝난 뒤", hint.text())

    def test_al13_a_refused_hide_key_is_flagged_and_a_rule_breaking_stored_key_is_reported(self):
        window, panel = self.page()
        warn = panel.findChild(QLabel, "prefs.warn.hideHotkey")
        self.assertTrue(warn.isHidden())
        overlay = self.overlay()
        overlay._hide_failed = "Ctrl+Alt+H"
        window.overlay = overlay
        panel.refresh_saved_settings()
        self.assertFalse(warn.isHidden())
        self.assertIn("다른 프로그램이 사용 중", warn.text())
        self.assertIn("Ctrl+Alt+H", warn.text())
        window.overlay = None
        rule = panel.findChild(QLabel, "prefs.warn.hotkeyRule")
        self.assertTrue(rule.isHidden())
        self.store.set_setting("overlay_hotkey", str(0x20043))  # Ctrl+C written by an older build
        panel.refresh_saved_settings()
        self.assertFalse(rule.isHidden())
        self.assertIn("다른 프로그램이", rule.text())

    def test_al13_the_hide_key_refusal_reaches_the_settings_text_for_a_busy_key(self):
        from schedule_helper.desktop import Workspace
        from test_quick_input_open import FakeWin
        from schedule_helper.qt_overlay import OverlayController
        window = Workspace(self.store)
        self.addCleanup(window.close)
        window.clock.stop()
        overlay = OverlayController(window.open_dashboard, window.open_input, window.complete, settings=self.store,
                                    screens=lambda: [S1])
        if overlay._windows is None:
            self.skipTest("global hot keys need Windows")
        self.addCleanup(overlay.close)
        overlay._windows.win = FakeWin(overlay._windows.win, busy=[(0x4003, 0x48)])  # Ctrl+Alt+H is taken
        self.store.set_setting("overlay_hotkey", str(0x60048))
        window.attach_overlay(overlay)
        overlay.show()
        self.assertTrue(overlay.hide_hotkey_failed)
        warn = window.preferences_panel.findChild(QLabel, "prefs.warn.hideHotkey")
        window.preferences_panel.refresh_saved_settings()
        self.assertFalse(warn.isHidden())

    def test_al14_broken_stored_values_are_listed_on_the_settings_page(self):
        window, panel = self.page()
        label = panel.findChild(QLabel, "prefs.storedProblems")
        self.assertTrue(label.isHidden())
        self.store.set_setting("notification_quiet_hours", "25:00/07:00")
        panel.refresh_saved_settings()
        self.assertFalse(label.isHidden())
        self.assertIn("조용한 시간", label.text())
        self.assertIn("기본값", label.text())

    def test_al15_the_exception_list_shows_each_day_and_can_remove_one(self):
        window, panel = self.page()
        self.store.set_setting("workday_override:2026-12-24", "holiday")
        self.store.set_setting("workday_override:2026-12-12", "workday")
        self.store.set_setting("workday_override:2026-12-16", "short:15:00")
        panel.refresh_saved_settings()
        rows = panel.findChild(QListWidget, "prefs.workdayList")
        texts = [rows.item(i).text() for i in range(rows.count())]
        self.assertEqual(texts, ["2026-12-12(토) · 일반 근무일", "2026-12-16(수) · 단축 근무일 15:00",
                                 "2026-12-24(목) · 휴무일"])
        rows.setCurrentRow(2)
        panel.findChild(QPushButton, "prefs.workdayRemove").click()
        self.assertIsNone(self.store.get_setting("workday_override:2026-12-24"))
        self.assertEqual(rows.count(), 2)
        self.assertEqual(window.settings_log.latest("general").label, "날짜별 근무 예외")

    def test_al15_choosing_a_day_first_says_what_it_is(self):
        from PySide6.QtCore import QDate
        from PySide6.QtWidgets import QDateEdit
        window, panel = self.page()
        picker = panel.findChild(QDateEdit, "prefs.workdayDate")
        status = panel.findChild(QLabel, "prefs.workdayStatus")
        for day, expected in ((QDate(2026, 12, 12), "토요일 · 쉬는 날"), (QDate(2026, 12, 25), "기독탄신일 · 공휴일"),
                              (QDate(2026, 12, 16), "수요일 · 근무일")):
            picker.setDate(day)
            self.assertIn(expected, status.text())
        self.store.set_setting("workday_override:2026-12-16", "holiday")
        picker.setDate(QDate(2026, 12, 15))
        picker.setDate(QDate(2026, 12, 16))
        self.assertIn("수요일 · 쉬는 날(직접 지정)", status.text())


if __name__ == "__main__":
    unittest.main()
