"""SN-02..SN-05: top navigation structure, count badges, compact mode, shortcuts and masthead entry points."""
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton, QToolButton
from schedule_helper.desktop import STYLE, Workspace
from schedule_helper.desktop_store import DesktopStore

from ui_ids import nav_action

VIEW = ("통합 현황", "달력", "업무 진행판", "일자별 업무", "브리핑")
PLAN = ("연간 업무", "업무 기록", "학사 일정")
RIGHT = ("확인함", "미처리 자료함", "설정")
KEYS = {"통합 현황": "dashboard", "달력": "calendar", "업무 진행판": "board", "일자별 업무": "daily", "브리핑": "briefing",
        "연간 업무": "annual", "업무 기록": "records", "학사 일정": "academic", "확인함": "review", "미처리 자료함": "materials", "설정": "settings"}


class NavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        from schedule_helper import theme
        cls.app.setStyleSheet(theme.css(STYLE))

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = DesktopStore(Path(directory.name) / "nav.db")
        self.addCleanup(self.store.close)
        self.window = Workspace(self.store)
        self.window.clock.stop()
        self.addCleanup(self.window.close)
        self.bar = self.window.navbar
        self.resize(1240, 820)
        self.window.show()
        self.app.processEvents()

    def resize(self, width, height=820):
        self.window.resize(width, height)
        self.app.processEvents()

    def button(self, name):
        return self.bar.buttons[name]

    def inside_bar(self, widget):
        origin = widget.mapTo(self.bar, widget.rect().topLeft())
        return widget.isVisible() and origin.x() >= 0 and origin.x() + widget.width() <= self.bar.width()

    # -- SN-02 ---------------------------------------------------------------------------------------------------
    def test_groups_order_and_single_selection(self):
        layout = self.bar._layout
        order = [layout.itemAt(i).widget() for i in range(layout.count()) if layout.itemAt(i).widget() is not None]
        names = [w.objectName() for w in order if w.objectName().startswith("nav.") and not w.objectName().startswith("nav.group")]
        self.assertEqual(names, [f"nav.{KEYS[n]}" for n in VIEW + PLAN + RIGHT])
        self.assertEqual(sum(w.objectName() == "navSeparator" for w in order), 2)
        for name in VIEW + PLAN + RIGHT:
            nav_action(self.window, KEYS[name]).trigger()
            self.assertEqual(self.window.section, name)
            self.assertEqual([k for k, a in self.bar.actions_by_name.items() if a.isChecked()], [name])
        self.assertEqual(self.bar.accessibleName(), "화면 이동")

    def test_count_badge_is_hidden_at_zero_and_named_for_assistive_tech(self):
        for name in RIGHT[:2]:
            self.assertFalse(self.button(name).badge.isVisible(), name)
            self.assertEqual(self.button(name).accessibleName(), name)
        self.store.create_source("확인할 자료 하나")
        self.store.create_source("확인할 자료 둘")
        self.window.refresh()
        pending = self.button("미처리 자료함")
        self.assertTrue(pending.badge.isVisible())
        self.assertEqual((pending.badge.text(), pending.text()), ("2", "미처리 자료함"))
        self.assertEqual(pending.accessibleName(), "미처리 자료함, 2건")
        self.assertEqual(self.bar.actions_by_name["미처리 자료함"].text(), "미처리 자료함")
        review_count = len(self.window.review_items)
        self.assertEqual(self.button("확인함").badge.isVisible(), review_count > 0)
        self.assertEqual(self.button("확인함").accessibleName(), f"확인함, {review_count}건" if review_count else "확인함")
        from schedule_helper import theme
        self.assertIn(theme.hex_("danger_line"), self.app.styleSheet().lower())  # badge red now comes from the theme

    def test_summary_only_on_dashboard_but_notices_stay_everywhere(self):
        self.assertRegex(self.window.summary.text(), r"미완료 \d+")
        for name in VIEW[1:] + PLAN + RIGHT:
            self.window.navigate(name)
            self.assertEqual(self.window.summary.text(), "", name)
            # The day list opens on today (VW-04), so its title is the date.
            if name == "일자별 업무":
                self.assertTrue(self.window.title.text().endswith(" 업무"))
            else:
                self.assertEqual(self.window.title.text(), name)
        self.window.backup_failure = "자동 백업을 완료하지 못했습니다."
        for name in ("달력", "설정", "통합 현황"):
            self.window.navigate(name)
            self.assertIn(self.window.backup_failure, self.window.summary.text(), name)

    # -- SN-03 ---------------------------------------------------------------------------------------------------
    def test_threshold_is_measured_from_size_hints_and_follows_the_font(self):
        threshold = self.bar.threshold
        hints = sum(self.button(n).sizeHint().width() for n in VIEW + PLAN + RIGHT)
        self.assertGreaterEqual(threshold, hints)
        self.resize(threshold + 20)
        self.assertFalse(self.bar.compact)
        self.resize(threshold - 20)
        self.assertTrue(self.bar.compact)
        self.window.setStyleSheet("QFrame#navigation QToolButton {font-size:14pt;}")
        self.addCleanup(self.window.setStyleSheet, "")
        self.app.processEvents()
        self.assertGreater(self.bar.threshold, threshold)

    def test_compact_mode_collapses_only_the_two_left_groups(self):
        self.resize(self.bar.threshold - 20)
        self.assertTrue(self.bar.compact)
        for name in VIEW + PLAN:
            self.assertEqual(self.button(name).isVisible(), name == "통합 현황", name)
        self.assertTrue(self.bar.view_menu.isVisible() and self.bar.plan_menu.isVisible())
        self.assertEqual((self.bar.view_menu.text(), self.bar.plan_menu.text()), ("보기 ▾", "계획·기록 ▾"))
        for name, short in (("확인함", "확인함"), ("미처리 자료함", "미처리"), ("설정", "설정")):
            self.assertTrue(self.inside_bar(self.button(name)), name)
            self.assertEqual(self.button(name).text(), short)
        self.assertEqual(self.button("설정").accessibleName(), "설정")
        self.assertEqual(self.button("미처리 자료함").accessibleName(), "미처리 자료함")
        self.assertEqual([a.text() for a in self.bar.view_menu.menu().actions()], list(VIEW))
        self.assertEqual([a.text() for a in self.bar.plan_menu.menu().actions()], list(PLAN))

    def test_compact_menus_reach_every_destination_and_mark_the_current_page(self):
        self.resize(self.bar.threshold - 20)
        for menu_button, names in ((self.bar.view_menu, VIEW), (self.bar.plan_menu, PLAN)):
            for name in names:
                next(a for a in menu_button.menu().actions() if a.text() == name).trigger()
                self.app.processEvents()
                self.assertEqual(self.window.section, name)
                self.assertEqual([a.text() for a in menu_button.menu().actions() if a.isChecked()], [name])
                self.assertEqual([n for n, b in self.bar.buttons.items() if b.isVisible() and n in VIEW + PLAN], [name])
        self.bar.actions_by_name["미처리 자료함"].trigger()
        self.assertEqual(self.window.section, "미처리 자료함")
        self.assertTrue(self.bar.actions_by_name["미처리 자료함"].isChecked())

    def test_widening_restores_the_full_row_and_selection(self):
        self.window.navigate("업무 기록")
        self.resize(self.bar.threshold - 20)
        self.resize(self.bar.threshold + 20)
        self.assertFalse(self.bar.compact)
        for name in VIEW + PLAN:
            self.assertTrue(self.button(name).isVisible(), name)
        self.assertFalse(self.bar.view_menu.isVisible() or self.bar.plan_menu.isVisible())
        self.assertEqual((self.button("미처리 자료함").text(), self.button("설정").text()), ("미처리 자료함", "설정"))
        self.assertTrue(self.bar.actions_by_name["업무 기록"].isChecked())

    def test_right_group_stays_inside_the_bar_at_every_width(self):
        self.store.create_source("자료")
        self.window.refresh()
        for width in (1240, self.bar.threshold + 1, self.bar.threshold - 1, 1024, 800, 683):
            self.resize(width, 720)
            for name in RIGHT:
                self.assertTrue(self.inside_bar(self.button(name)), (width, name))

    def test_compact_menu_button_opens_a_menu_with_the_page_names(self):
        self.resize(self.bar.threshold - 20)
        menu = self.bar.view_menu.menu()
        menu.popup(self.bar.view_menu.mapToGlobal(self.bar.view_menu.rect().bottomLeft()))  # showMenu() would block
        self.app.processEvents()
        self.assertTrue(menu.isVisible())
        menu.close()

    # -- SN-04 ---------------------------------------------------------------------------------------------------
    def test_ctrl_digits_and_ctrl_comma_navigate(self):
        self.window.activateWindow()
        self.app.processEvents()
        for number, name in enumerate(VIEW + PLAN, 1):
            QTest.keyClick(self.window, Qt.Key(Qt.Key_0 + number), Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(self.window.section, name, number)
        QTest.keyClick(self.window, Qt.Key_Comma, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.window.section, "설정")

    def test_shortcuts_do_not_disturb_text_entry(self):
        self.window.activateWindow()
        self.window.navigate("통합 현황")
        self.window.search.setFocus()
        QTest.keyClicks(self.window.search, "12, 3")
        self.assertEqual(self.window.search.text(), "12, 3")
        self.assertEqual(self.window.section, "통합 현황")

    # -- SN-05 ---------------------------------------------------------------------------------------------------
    def test_masthead_quick_input_split_button_and_direct_registration_menu(self):
        quick = self.window.findChild(QPushButton, "masthead.quickInput")
        self.assertEqual((quick.text(), quick.accessibleName()), ("＋  빠른 입력", "＋  빠른 입력"))
        self.assertEqual([w.text() for w in self.window.findChildren(QLabel, "quickHint")], ["Ctrl+Space"])
        arrow = self.window.findChild(QToolButton, "masthead.quickMenu")
        self.assertEqual(arrow.text(), "▾")
        action = self.window.findChild(QAction, "masthead.manual")
        self.assertEqual(action.text(), "직접 등록")
        self.assertIn(action, arrow.menu().actions())
        self.assertIsNone(self.window.findChild(QPushButton, "masthead.manual"))
        self.assertEqual([a.text() for a in arrow.menu().actions()], ["직접 등록", "원문 붙여넣기(입력함)"])
        action.trigger()  # the compact manual entry popup (tests/test_quick_manual.py has the full flow)
        entry = self.window.entry
        self.assertTrue(entry.isVisible())
        entry.findChild(QLineEdit, "manual.name").setText("메뉴로 등록한 업무")
        next(b for b in entry.findChildren(QPushButton) if b.text() == "등록").click()
        self.assertIn("메뉴로 등록한 업무", [t["title"] for t in self.store.tasks()])
        before = len(self.store.tasks())
        action.trigger()
        self.window.entry.reject()
        self.assertEqual(len(self.store.tasks()), before)

    def test_quick_input_button_opens_the_dialog(self):
        with mock.patch.object(Workspace, "open_quick_entry") as opened:
            self.window.findChild(QPushButton, "masthead.quickInput").click()
        opened.assert_called_once()

    def test_quick_input_click_anywhere_on_the_left_segment(self):
        quick = self.window.findChild(QPushButton, "masthead.quickInput")
        hint = self.window.quick_hint
        self.assertIs(hint.parent(), quick)
        self.assertEqual(quick.accessibleDescription(), "Ctrl+Space")
        self.assertEqual(quick.accessibleName(), "＋  빠른 입력")
        right = hint.geometry()
        for point in (QPoint(8, quick.height() // 2), right.center(), QPoint(quick.width() - 2, quick.height() // 2)):
            with mock.patch.object(Workspace, "open_quick_entry") as opened:
                QTest.mouseClick(quick, Qt.LeftButton, Qt.NoModifier, point)
            opened.assert_called_once()
        self.assertEqual(quick.childAt(right.center()), None)  # the hint is mouse-transparent
        self.assertLessEqual(hint.geometry().right(), quick.rect().right())

    def test_quick_hint_text_updates_the_button_description_and_width(self):
        quick = self.window.quick_button
        short = quick.sizeHint().width()
        self.window.preferences_panel = None
        self.window.overlay = mock.Mock(quick_hotkey_text="Ctrl+Alt+Shift+Space", quick_hotkey_failed=False)
        self.window._refresh_quick_hint()
        self.assertEqual(quick.accessibleDescription(), "Ctrl+Alt+Shift+Space")
        self.assertGreater(quick.sizeHint().width(), short)
        self.assertLessEqual(self.window.quick_hint.geometry().right(), quick.rect().right())

    def test_quick_menu_arrow_opens_the_menu(self):
        arrow = self.window.findChild(QToolButton, "masthead.quickMenu")
        seen = []
        menu = arrow.menu()
        QTimer.singleShot(300, lambda: (seen.append(menu.isVisible()), menu.close()))
        QTest.mouseClick(arrow, Qt.LeftButton)  # InstantPopup: the click itself opens the menu (blocks until the timer closes it)
        self.assertEqual(seen, [True])

    def test_agent_chip_replaces_the_chat_toggle(self):
        chip = self.window.findChild(QPushButton, "masthead.agent")
        self.assertEqual((chip.text(), chip.accessibleName()), ("AI 연결 안 됨", "AI 연결 안 됨"))
        self.assertIsNone(self.window.findChild(QPushButton, "masthead.chat"))

    def test_date_stamp_format(self):
        self.assertRegex(self.window.stamp.text(), r"^\d{1,2}월 \d{1,2}일\([월화수목금토일]\) \d{2}:\d{2}$")


if __name__ == "__main__":
    unittest.main()
