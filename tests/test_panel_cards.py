"""Panel card interactions (docs/qa/PANEL-ALWAYS-VISIBLE.md PC-01..PC-12) and the approved UI audit decisions UA-08/27/28/37."""
import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).parent))

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QAction, QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QCheckBox, QMenu, QPushButton, QToolButton, QWidget

from schedule_helper import qt_task_menu
from schedule_helper.desktop import Workspace, apply_theme
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.desktop_timing import KST, ReminderRuntime
from schedule_helper.overlay_placement import ScreenInfo
from schedule_helper.qt_overlay import OverlayController, _WAKE_DELAY, _WakeWindow
from ui_ids import show_settings_category

S1 = ScreenInfo("\\\\.\\DISPLAY1", (0, 0, 1920, 1080), (0, 0, 1920, 1040), 1.0, True)
FAR = QPoint(5000, 5000)


class FakeInput:
    """Stands in for the Win32 boundary: records the style calls and every attempt to take the foreground."""

    def __init__(self):
        self.styles = []
        self.win = mock.MagicMock()

    def style(self, hwnd, *, passive, transparent=False):
        self.styles.append((hwnd, passive, transparent))

    def foreground(self):
        return 0

    def foreground_widget(self):
        return None

    def restore(self, *_):
        raise AssertionError("the panel must never take the foreground back or away on hover")


class PanelCardTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["panel-cards", "-platform", "offscreen"])
        apply_theme(cls.app)

    def setUp(self):
        folder = TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "cards.sqlite3")
        self.addCleanup(self.store.close)
        self.window = Workspace(self.store)
        self.window.clock.stop()
        self.addCleanup(self.window.close)
        self.opened, self.waited, self.days, self.overview = [], [], [], []
        self.now = 100.0
        self.pointer = FAR
        patcher = mock.patch("schedule_helper.qt_overlay.QCursor.pos", lambda: self.pointer)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.start(None)

    def start(self, native):
        """The panel on the fake Win32 boundary (native) or on the plain Qt flags (None)."""
        self.native = native
        with mock.patch("schedule_helper.qt_overlay._WindowsInput", return_value=native):
            self.overlay = self.make()
        self.window.attach_overlay(self.overlay)
        self.window.runtime = ReminderRuntime(self.store, self.overlay)
        self.overlay.show()

    def make(self):
        overlay = OverlayController(self.window.open_dashboard, self.window.open_input, self.window.complete,
                                    settings=self.store, screens=lambda: [S1], open_task=self.opened.append,
                                    wait_task=self.waited.append, undo_task=self.window.undo_task_change,
                                    open_task_day=self.days.append, open_overview=lambda: self.overview.append(1),
                                    snooze_task=self.window.snooze_panel_task)
        overlay.clock = lambda: self.now
        self.addCleanup(overlay.close)
        return overlay

    def add(self, title, due="2026-12-30"):
        task = self.store.add_manual(title, due)
        self.window.refresh()
        self.flush()
        return task

    def flush(self):
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        self.app.processEvents()

    def poll(self, pointer=None, seconds=0.0):
        self.now += seconds
        if pointer is not None:
            self.pointer = pointer
        self.overlay._poll_pointer()

    def center(self, task):
        card = self.overlay._cards_by_id[task]
        return card.mapToGlobal(card.rect().center())

    def wake(self, task):
        self.poll(self.center(task))
        self.poll(seconds=_WAKE_DELAY + 0.05)
        self.assertIsNotNone(self.overlay._wake)
        return self.overlay._wake

    # PC-01 .. PC-03 waking -------------------------------------------------------------------------------------
    def test_pc01_a_card_wakes_only_after_the_pointer_has_rested_on_it(self):
        task = self.add("보고서 제출")
        self.poll(self.center(task))
        self.assertIsNone(self.overlay._wake)
        self.poll(seconds=_WAKE_DELAY - 0.2)
        self.assertIsNone(self.overlay._wake)
        self.poll(seconds=0.3)
        awake = self.overlay._wake
        self.assertIsInstance(awake, _WakeWindow)
        self.assertTrue(awake.isVisible())
        self.assertEqual(awake.task_id, task)
        self.assertEqual(awake.findChild(QCheckBox, "completeCheck").accessibleName(), "보고서 제출 완료")
        self.assertEqual(sorted(b.text() for b in awake.findChildren(QPushButton)), ["대기", "상세"])
        self.assertTrue(awake.findChild(type(self.overlay._cards_by_id[task]), "taskCard").property("awake"))
        # the panel itself shows no checkbox or buttons while it is passive
        self.assertEqual(self.overlay.body.findChildren(QCheckBox), [])

    def test_pc02_a_quick_pass_never_wakes_a_card(self):
        first, second = self.add("첫째"), self.add("둘째")
        self.poll(self.center(first))
        self.poll(seconds=0.2)
        self.poll(self.center(second))  # moved to another card before the delay
        self.poll(seconds=0.2)
        self.assertIsNone(self.overlay._wake)
        self.poll(FAR, seconds=1)
        self.poll(self.center(second))
        self.poll(FAR, seconds=0.3)
        self.poll(seconds=2)
        self.assertIsNone(self.overlay._wake)

    def test_pc03_leaving_the_card_makes_the_panel_click_through_again_at_once(self):
        task = self.add("보고서 제출")
        flag = Qt.WindowType.WindowTransparentForInput
        self.assertTrue(self.overlay.body.windowFlags() & flag)
        awake = self.wake(task)
        self.assertTrue(self.overlay.body.windowFlags() & flag)  # the body never takes input; only the card window does
        self.poll(FAR)  # not a second later: the very next poll
        self.assertIsNone(self.overlay._wake)
        self.assertFalse(awake.isVisible())
        self.assertTrue(self.overlay.body.windowFlags() & flag)
        # moving from one card to the next: the first sleeps, the second needs its own rest
        other = self.add("다음 업무")
        self.wake(task)
        card = self.overlay._cards_by_id[other]
        self.poll(card.mapToGlobal(QPoint(card.width() // 2, card.height() - 2)))  # below the awake card's own area
        self.assertIsNone(self.overlay._wake)
        self.poll(seconds=_WAKE_DELAY + 0.05)
        self.assertEqual(self.overlay._wake.task_id, other)

    def test_pc04_waking_never_takes_the_keyboard_or_the_foreground(self):
        self.overlay.close()
        fake = FakeInput()
        self.start(fake)
        task = self.add("보고서 제출")
        active, focus = QApplication.activeWindow(), QApplication.focusWidget()
        awake = self.wake(task)
        flags = awake.windowFlags()
        self.assertTrue(flags & Qt.WindowType.WindowDoesNotAcceptFocus)
        self.assertTrue(flags & Qt.WindowType.Tool)
        self.assertTrue(awake.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating))
        for button in awake.findChildren(QAbstractButton):
            self.assertEqual(button.focusPolicy(), Qt.FocusPolicy.NoFocus, button.text())
        self.assertIs(QApplication.activeWindow(), active)
        self.assertIs(QApplication.focusWidget(), focus)
        hwnd = int(awake.winId())
        self.assertIn((hwnd, True, False), fake.styles)  # WS_EX_NOACTIVATE, not click-through
        body = int(self.overlay.body.winId())
        self.assertTrue(all(transparent for hwnd_, _, transparent in fake.styles if hwnd_ == body and _ is not None),
                        "the panel body must stay click-through while a card is awake")
        fake.win.SetForegroundWindow.assert_not_called()
        self.poll(FAR)
        fake.win.SetForegroundWindow.assert_not_called()

    def test_pc05_no_wake_in_edit_mode_and_the_card_goes_when_edit_mode_starts(self):
        task = self.add("보고서 제출")
        self.wake(task)
        self.overlay._toggle_edit()
        self.assertIsNone(self.overlay._wake)
        self.poll(self.center(task))
        self.poll(seconds=1)
        self.assertIsNone(self.overlay._wake)
        self.overlay._leave_edit(False)

    # PC-06 .. PC-08 clicks -------------------------------------------------------------------------------------
    def test_pc06_a_click_on_an_awake_card_opens_the_task_detail(self):
        task = self.add("보고서 제출")
        awake = self.wake(task)
        QTest.mouseClick(awake, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(4, 4))
        self.assertEqual(self.opened, [])  # waits out the double-click interval
        QTest.qWait(QApplication.doubleClickInterval() + 80)
        self.assertEqual((self.opened, self.days), ([task], []))
        self.assertIsNone(self.overlay._wake)

    def test_pc07_a_double_click_opens_the_tasks_day_in_the_main_window(self):
        task = self.add("보고서 제출")
        awake = self.wake(task)
        QTest.mouseDClick(awake, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(4, 4))
        QTest.qWait(QApplication.doubleClickInterval() + 80)
        self.assertEqual((self.days, self.opened), ([task], []))

    def test_pc07b_the_main_window_shows_that_day_with_the_task_selected(self):
        task = self.add("보고서 제출", "2026-12-30")
        self.window.show_task_day(task)
        self.assertEqual((self.window.section, self.window.selected_day), ("일자별 업무", date(2026, 12, 30)))
        self.assertEqual(self.window.entries.currentItem().data(Qt.UserRole), task)
        self.assertEqual(self.window.task_selection, task)

    def test_pc08_the_buttons_and_the_checkbox_of_an_awake_card(self):
        task = self.add("보고서 제출")
        awake = self.wake(task)
        next(b for b in awake.findChildren(QPushButton) if b.text() == "상세").click()
        self.assertEqual(self.opened, [task])
        self.assertIsNone(self.overlay._wake)
        awake = self.wake(task)
        next(b for b in awake.findChildren(QPushButton) if b.text() == "대기").click()
        self.assertEqual(self.waited, [task])
        awake = self.wake(task)
        awake.findChild(QCheckBox, "completeCheck").click()
        self.flush()
        self.assertEqual(next(t["status"] for t in self.store.tasks() if t["id"] == task) if any(
            t["id"] == task for t in self.store.tasks()) else "끝남", "끝남")
        self.assertIsNone(self.overlay._wake)

    # PC-09 .. PC-11 menu, snooze, hide -------------------------------------------------------------------------
    def open_menu(self, task, choose=None):
        """Right click on the awake card; ``choose`` is the objectName of the item to trigger. Returns the menu's items."""
        awake = self.wake(task)
        seen = {}

        def fake_run(menu, point):
            names = []
            for action in menu.findChildren(QAction):
                if action.menu() is None and action.text():
                    owner = action.parent()
                    prefix = owner.title() + "/" if owner is not menu else ""
                    seen[prefix + action.text()] = action.objectName()
                    names.append(action.objectName())
            seen["menu"] = menu.objectName()
            seen["actions"] = names
            if choose:
                menu.findChild(QAction, choose).trigger()

        with mock.patch.object(qt_task_menu, "_run", fake_run):
            awake.contextMenuEvent(QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(10, 10), self.center(task)))
        return seen

    def test_pc09_right_click_shows_the_shared_menu_and_the_panel_items(self):
        task = self.add("보고서 제출")
        seen = self.open_menu(task)
        for text in ("상세 열기", "완료", "대기로 전환…", "상세에서 마감 변경…", "중요도/중요", "보관… (취소는 상세에서)",
                     "알림 미루기/1시간 뒤", "알림 미루기/내일 아침", "오늘은 패널에서 숨기기"):
            self.assertIn(text, seen)
        self.assertEqual(seen["menu"], qt_task_menu.MENU_NAME)
        self.assertIn("panel.menu.hideToday", seen["actions"])

    def test_pc09b_a_redraw_waits_while_the_menu_is_open(self):
        task = self.add("보고서 제출")
        card = self.overlay._cards_by_id[task]
        self.overlay._menu_open = True
        self.overlay._snapshot = ()
        self.overlay.update([{"id": task, "title": "보고서 제출", "status": "할 일", "due": "2026-12-30"},
                             {"id": 99, "title": "새 업무", "status": "할 일", "due": "2026-12-31"}])
        self.assertIs(self.overlay._cards_by_id.get(task), card)  # still the same widgets
        self.assertTrue(self.overlay._redraw_waiting)
        self.overlay._menu_open = False
        # The deferred redraw retries every 300 ms; a slow CI runner needs more than one interval (RC67), and
        # a busy Windows runner has been seen to need more than 3 s.
        for _ in range(100):
            if 99 in self.overlay._cards_by_id:
                break
            QTest.qWait(100)
        # The redraw only defers while a menu, modal dialog or popup is up (qt_overlay._draw_tasks). If it still has not
        # happened after 10 s, name the blocker instead of failing blind: a leaked dialog or popup from an earlier test is
        # a different problem from a slow runner, and the redraw logic itself is a real bug only when nothing blocks it.
        blockers = {"menu_open": self.overlay._menu_open, "redraw_waiting": self.overlay._redraw_waiting,
                    "modal": QApplication.activeModalWidget(), "popup": QApplication.activePopupWidget()}
        self.assertIn(99, self.overlay._cards_by_id, blockers)

    def test_pc10_snooze_uses_the_reminder_engines_own_snooze(self):
        task = self.add("보고서 제출")
        before = datetime.now(KST)
        self.open_menu(task, "panel.menu.snooze.hour")
        row = self.store._connection.execute("SELECT due_utc FROM notification_snoozes WHERE task_id=?", (task,)).fetchone()
        due = datetime.fromisoformat(row[0]).astimezone(KST)
        self.assertAlmostEqual((due - before).total_seconds(), 3600, delta=30)
        self.open_menu(task, "panel.menu.snooze.morning")
        row = self.store._connection.execute("SELECT due_utc FROM notification_snoozes WHERE task_id=?", (task,)).fetchone()
        due = datetime.fromisoformat(row[0]).astimezone(KST)
        tomorrow = datetime.now(KST).date() + timedelta(days=1)
        self.assertEqual((due.date(), due.hour, due.minute), (tomorrow, 9, 0))

    def test_pc11_hiding_for_today_persists_expires_and_can_be_undone(self):
        keep, gone = self.add("남길 업무"), self.add("숨길 업무")
        today = datetime.now(KST).date()  # the workspace refresh hands the panel the real day, so use it
        self.overlay.today_source = lambda: today
        self.window.refresh()
        self.open_menu(gone, "panel.menu.hideToday")
        QTest.qWait(400)  # the redraw waited for the menu
        self.flush()
        self.assertEqual(set(self.overlay._cards_by_id), {keep})
        self.assertEqual(json.loads(self.store.get_setting("panel.hiddenTasks")), {str(gone): (today + timedelta(days=1)).isoformat()})
        self.assertEqual(self.overlay._hidden_button.text(), "숨긴 업무 1건 · 다시 보기")
        self.assertFalse(self.overlay._hidden_button.isHidden())
        self.assertTrue(self.overlay._count.text().startswith("미완료 1"))
        self.assertIn("overlay.menu.showHidden", [a.objectName() for a in self.overlay.build_menu().actions()])
        # a new panel on the same database still hides it
        second = self.make()
        second.today_source = lambda: today
        second.update(self.store.tasks())
        self.assertEqual(set(second._cards_by_id), {keep})
        # tomorrow (00:00 KST) the task is back and the entry is gone
        self.overlay.today_source = lambda: today + timedelta(days=1)
        self.overlay.update(self.store.tasks())
        self.flush()
        self.assertEqual(set(self.overlay._cards_by_id), {keep, gone})
        self.assertTrue(self.overlay._hidden_button.isHidden())
        # 다시 보기 shows it earlier
        self.overlay.today_source = lambda: today
        self.overlay.hide_for_today(gone)
        self.assertEqual(set(self.overlay._cards_by_id), {keep})
        self.overlay.show_hidden()
        self.flush()
        self.assertEqual(set(self.overlay._cards_by_id), {keep, gone})
        self.assertIsNone(self.store.get_setting("panel.hiddenTasks"))

    # PC-12 header chip -----------------------------------------------------------------------------------------
    def test_pc12_the_unfinished_chip_opens_the_overview(self):
        self.add("보고서 제출")
        header = self.overlay.header
        point = self.overlay._count.geometry().center()
        QTest.mouseClick(header, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        self.assertEqual(self.overview, [1])
        self.assertFalse(self.overlay._editing)
        # a click elsewhere on the header still toggles 조작 모드
        QTest.mouseClick(header, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(3, 3))
        self.assertTrue(self.overlay._editing)
        QTest.mouseClick(header, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        self.assertEqual(self.overview, [1, 1])
        self.assertFalse(self.overlay._editing)

    def test_pc12b_show_overview_navigates_the_main_window(self):
        self.window.navigate("달력")
        self.window.show_overview()
        self.assertEqual(self.window.section, "통합 현황")


    def test_pc13_the_app_wide_button_size_does_not_reach_the_panel_buttons(self):
        # the main window's QPushButton min-height and padding once grew the ≡ button past its fixed size and hid the glyph
        menu = self.overlay.header.findChild(QPushButton, "dashboard")
        self.overlay.header.ensurePolished()
        menu.ensurePolished()
        self.assertEqual((menu.width(), menu.height()), (29, 27))
        self.assertLessEqual(self.overlay._quick_button.sizeHint().height(), 26)

class UiAuditDecisionTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["audit", "-platform", "offscreen"])
        apply_theme(cls.app)

    def setUp(self):
        folder = TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "audit.sqlite3")
        self.addCleanup(self.store.close)
        self.window = Workspace(self.store)
        self.window.clock.stop()
        self.window.resize(1000, 800)
        self.window.show()
        self.addCleanup(self.window.close)

    def test_ua08_the_settings_footer_stays_hidden_on_ai_and_troubleshoot(self):
        self.window.navigate("설정")
        self.app.processEvents()
        for key, shown in (("general", True), ("backup", True), ("ai", False), ("troubleshoot", False)):
            show_settings_category(self.window, key)
            self.app.processEvents()
            self.assertEqual(self.window.settings_pages[key].footer.isVisibleTo(self.window), shown, key)

    def test_ua37_backup_category_says_복원_and_keeps_the_storage_group(self):
        self.window.navigate("설정")
        button = self.window.findChild(QPushButton, "settingsCat.backup")
        self.assertEqual(button.text(), "백업·복원")
        show_settings_category(self.window, "backup")
        page = self.window.settings_pages["backup"]
        words = []
        for widget in page.findChildren(QWidget):
            for getter in ("text", "title", "toolTip", "accessibleName", "accessibleDescription"):
                value = getattr(widget, getter, None)
                if callable(value):
                    try:
                        words.append(str(value()))
                    except TypeError:
                        pass
        everything = " | ".join(words)
        self.assertNotIn("복구", everything)
        self.assertIn("복원", everything)
        self.assertIn("새 자료 보관 방식", everything)

    def test_ua27_annual_page_keeps_two_actions_visible_and_groups_the_rest(self):
        self.window.navigate("연간 업무")
        panel = self.window.plan_panel
        page = panel.tabs.currentWidget()
        visible = [b.text() for b in page.findChildren(QPushButton) if b.text() in (
            "업무일지 가져오기", "학사일정 가져오기", "TSV 양식 저장", "문서에서 일지 가져오기(직접 확인하며)…", "저장한 초안…")]
        self.assertEqual(visible, ["업무일지 가져오기", "저장한 초안…"])
        menu_button = page.findChild(QToolButton, "plan.annual.transfer")
        self.assertEqual(menu_button.accessibleName(), "가져오기/내보내기")
        self.assertEqual([a.text() for a in menu_button.menu().actions()],
                         ["학사일정 가져오기", "문서에서 일지 가져오기(직접 확인하며)…", "TSV 양식 저장"])
        with mock.patch.object(panel, "_import") as imported:
            next(a for a in menu_button.menu().actions() if a.objectName() == "plan.annual.importAcademic").trigger()
        imported.assert_called_once_with(True)

    def test_ua28_history_table_hides_the_task_number_and_a_double_click_opens_the_task(self):
        task = self.store.add_manual("보고서 제출", "2026-12-30")
        self.store.set_status(task, "하는 중")
        self.window.navigate("업무 기록")
        panel = self.window.plan_panel
        panel.record_kind.setCurrentText("업무 기록")
        panel.refresh()
        self.assertTrue(panel.records.isColumnHidden(3))
        self.assertGreater(panel.records.rowCount(), 0)
        panel.records.setCurrentCell(0, 1)
        with mock.patch("schedule_helper.qt_details.show_task", return_value=False) as shown:
            panel._open_record()
        self.assertEqual(shown.call_args.args[2]["id"], task)
        panel.record_kind.setCurrentText("업무 자료 검색")
        panel.refresh()
        self.assertFalse(panel.records.isColumnHidden(3))
