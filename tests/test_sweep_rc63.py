"""RC63: the defects of the RC62 sweep (docs/qa/SWEEP-RC62-2026-12-09.md, SW-01..SW-12) as regression checks.

Keys are sent with QTest (never by calling the handler); every modal question is patched, nothing waits on a dialog.
"""
import faulthandler
import os
import sys
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
faulthandler.dump_traceback_later(280, exit=True)
sys.path.insert(0, str(Path(__file__).parent))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QAction, QKeySequence, QShortcut  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton, QScrollArea, QWidget  # noqa: E402

TODAY = date(2026, 12, 9)  # a Wednesday


class Rc63Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from schedule_helper.desktop import apply_theme
        cls.app = QApplication.instance() or QApplication(["rc63", "-platform", "offscreen"])
        apply_theme(cls.app)

    def setUp(self):
        from schedule_helper.desktop import Workspace
        from schedule_helper.desktop_store import DesktopStore
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "rc63.sqlite3"
        self.store = DesktopStore(self.path, product_profile=True)
        self.addCleanup(self.store.close)
        self.window = Workspace(self.store)
        self.addCleanup(self.window.close)
        self.window.clock.stop()
        self.asked = []

        def answer(parent, caption, text, *args, **kwargs):
            self.asked.append(text)
            return QMessageBox.Yes

        for patcher in (patch.object(QMessageBox, "question", staticmethod(answer)),
                        patch.object(QMessageBox, "information", staticmethod(answer)),
                        patch.object(QMessageBox, "warning", staticmethod(answer)),
                        patch("schedule_helper.qt_common.current_day", return_value=TODAY),
                        patch("schedule_helper.desktop.QMessageBox.exec", lambda self_: 0)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def task(self, title):
        return next((t for t in self.store.tasks() if t["title"] == title), None)

    def popup(self, **kwargs):
        self.window.open_quick_entry(**kwargs)
        return self.window.entry

    def register(self, title, due=""):
        entry = self.popup()
        entry.findChild(QWidget, "manual.name").setText(title)
        entry.findChild(QWidget, "manual.due").setText(due)
        next(b for b in entry.findChildren(QPushButton) if b.text() == "등록").click()
        return entry

    def ctrl_z(self, widget):
        QTest.keyClick(widget, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)


class UndoKey(Rc63Base):
    def test_sw01_ctrl_z_undoes_from_the_main_window(self):
        self.window.show()
        self.register("보고서 제출", "2026-12-20")
        self.assertIsNotNone(self.task("보고서 제출"))
        self.window.setFocus()
        self.ctrl_z(self.window)
        self.assertIsNone(self.task("보고서 제출"))
        self.assertIsNone(self.window.task_undo_button)

    def test_sw01_ctrl_z_from_a_button_of_the_main_window(self):
        self.window.show()
        self.register("버튼 포커스", "2026-12-20")
        self.window.quick_button.setFocus()
        self.ctrl_z(self.window.quick_button)
        self.assertIsNone(self.task("버튼 포커스"))

    def test_sw01_ctrl_z_from_the_quick_popup(self):
        self.window.show()
        self.register("앞 등록", "2026-12-20")
        entry = self.popup()
        chip = next(b for b in entry.findChildren(QPushButton) if b.objectName() == "manual.chip")
        chip.setFocus()
        self.ctrl_z(chip)
        self.assertIsNone(self.task("앞 등록"))
        entry.reject()

    def test_sw01_ctrl_z_from_the_day_popup(self):
        self.window.show()
        self.register("일자 팝업", "2026-12-20")
        self.window.show_day_tasks(date(2026, 12, 20))
        popup = self.window.day_popup
        self.assertTrue(popup.isVisible())
        popup.rows.setFocus()
        self.ctrl_z(popup.rows)
        self.assertIsNone(self.task("일자 팝업"))

    def test_sw01_a_focused_text_field_keeps_its_own_undo(self):
        self.window.show()
        self.register("글칸 포커스", "2026-12-20")
        self.window.search.setFocus()
        self.window.search.setText("검색어")
        self.ctrl_z(self.window.search)
        self.assertIsNotNone(self.task("글칸 포커스"))  # the key stayed with the search field
        self.assertIsNotNone(self.window.task_undo_button)

    def test_sw01_an_empty_popup_name_field_does_not_undo_the_registration(self):
        self.window.show()
        self.register("조용히", "2026-12-20")
        entry = self.popup()
        name = entry.findChild(QWidget, "manual.name")
        name.setFocus()
        self.ctrl_z(name)
        self.assertIsNotNone(self.task("조용히"))
        entry.reject()

    def test_sw01_no_ambiguous_ctrl_z_shortcut_anywhere(self):
        from schedule_helper import desktop

        self.window.show()
        self.popup()
        self.window.show_day_tasks(date(2026, 12, 20))
        wanted = {QKeySequence("Ctrl+Z").toString(), QKeySequence(QKeySequence.StandardKey.Undo).toString()}
        found = []
        for top in QApplication.topLevelWidgets():
            for shortcut in top.findChildren(QShortcut):
                if QKeySequence(shortcut.key()).toString() in wanted:
                    found.append(("shortcut", shortcut.parent()))
            for action in top.findChildren(QAction):
                if any(sequence.toString() in wanted for sequence in action.shortcuts()):
                    found.append(("action", action.text()))
        self.assertEqual(found, [])
        # and nothing in the sources registers a QShortcut for it either
        source = (Path(desktop.__file__).parent / "qt_common.py").read_text(encoding="utf-8")
        self.assertNotIn("StandardKey.Undo", source)

    def test_sw12_the_bar_names_the_change_it_undoes(self):
        self.window.show()
        self.register("보고서 제출", "2026-12-20")
        message = self.window.statusBar().currentMessage()
        self.assertIn("‘보고서 제출’ 등록 취소", message)
        self.register("다음 일", "2026-12-21")
        self.assertIn("‘다음 일’ 등록 취소", self.window.statusBar().currentMessage())
        self.ctrl_z(self.window)  # only the change that the bar names
        self.assertIsNone(self.task("다음 일"))
        self.assertIsNotNone(self.task("보고서 제출"))

    def test_sw12_completion_is_named_as_such(self):
        self.window.show()
        task_id = self.store.add_manual("마칠 일", "2026-12-20")
        self.window.refresh()
        self.assertIsNotNone(self.window.complete(task_id))
        message = self.window.statusBar().currentMessage()
        self.assertIn("‘마칠 일’ 완료 취소", message)


class QuickPopup(Rc63Base):
    def test_sw04_the_hidden_popup_comes_back_with_its_text(self):
        self.window.show()
        entry = self.popup()
        entry.findChild(QWidget, "manual.name").setText("쓰던 글")
        entry.findChild(QWidget, "manual.due").setText("12/24")
        self.window.close()
        self.assertFalse(entry.isVisible())
        again = self.window.open_quick_entry()  # tray / shortcut while the window is hidden
        self.assertIs(again, entry)
        self.assertTrue(entry.isVisible())
        self.assertEqual(entry.findChild(QWidget, "manual.name").text(), "쓰던 글")
        self.assertEqual(entry.findChild(QWidget, "manual.due").text(), "12/24")
        self.window.show()  # the window returns: no second popup
        self.assertEqual(entry.findChild(QWidget, "manual.name").text(), "쓰던 글")
        entry.reject()

    def test_sw04_a_cancelled_popup_is_not_kept(self):
        self.window.show()
        entry = self.popup()
        entry.findChild(QWidget, "manual.name").setText("버릴 글")
        entry.reject()
        again = self.window.open_quick_entry()
        self.assertIsNot(again, entry)
        self.assertEqual(again.findChild(QWidget, "manual.name").text(), "")
        again.reject()

    def test_sw08_an_open_popup_follows_a_habit_added_elsewhere(self):
        self.window.show()
        entry = self.popup()
        name = entry.findChild(QWidget, "manual.name")
        name.setText("공문 접수")
        category = entry.findChild(QWidget, "manual.category")
        self.assertLess(category.findData("행정"), 0)
        self.store.save_category("행정")  # another process (the AI app) wrote it; the app's refresh ping notices
        self.window.refresh()
        self.assertGreaterEqual(category.findData("행정"), 0)
        entry.reject()


class DayPopup(Rc63Base):
    def test_sw07_a_finished_task_says_finished_once(self):
        task_id = self.store.add_manual("끝난 일", "2026-12-10")
        self.store.set_status(task_id, "끝남")
        self.window.refresh()
        rows = self.window.day_rows(date(2026, 12, 10))
        subtitle = next(row["subtitle"] for row in rows if row["title"] == "끝난 일")
        self.assertEqual(subtitle.count("끝남"), 1, subtitle)
        self.assertTrue(subtitle.startswith("끝남 · 마감"))


class PanelRows(Rc63Base):
    def test_sw06_an_undone_change_leaves_no_row_in_the_panel(self):
        from schedule_helper.qt_overlay import OverlayController  # noqa: F401  (import check only)
        from schedule_helper.command_store import CommandService

        self.window.show()
        self.register("패널 되돌림", "2026-12-20")
        rows = []
        overlay = MagicMock()
        overlay.forget_done_rows.side_effect = lambda transaction: rows.append(transaction)
        self.window.overlay = overlay
        self.addCleanup(setattr, self.window, "overlay", None)
        task_id = self.task("패널 되돌림")["id"]
        transaction = CommandService(self.store).recent_task_change(task_id)["transaction"]
        self.window.task_undo_button.click()
        self.assertEqual(rows, [transaction])

    def test_sw06_the_row_is_removed_by_forget_and_deduplicated(self):
        from schedule_helper.qt_overlay import OverlayController

        fake = type("Fake", (), {})()
        fake._undo_task = lambda transaction: None
        fake._done_rows = []
        fake._draw_tasks = lambda: None
        fake._expire_done = lambda entry: None
        with patch("schedule_helper.qt_overlay.QTimer.singleShot"):
            OverlayController.offer_registration_undo(fake, 1, "A", 5, label="변경함", verb="변경")
            OverlayController.offer_registration_undo(fake, 1, "A", 5)
        self.assertEqual(len(fake._done_rows), 1)
        OverlayController.forget_done_rows(fake, 5)
        self.assertEqual(fake._done_rows, [])


class DueDates(unittest.TestCase):
    def test_sw09_more_typed_forms(self):
        from schedule_helper.relative_dates import parse_due_input

        today = date(2026, 12, 9)
        expected = {"금요일": date(2026, 12, 11), "이번 금요일": date(2026, 12, 11), "수요일": today,
                    "월요일": date(2026, 12, 14), "3일 뒤": date(2026, 12, 12), "3일 후": date(2026, 12, 12),
                    "일주일 뒤": date(2026, 12, 16), "2주 뒤": date(2026, 12, 23),
                    "다음 달 1일": date(2027, 1, 1), "다음달 1일": date(2027, 1, 1), "이번 달 25일": date(2026, 12, 25)}
        for text, day in expected.items():
            with self.subTest(text):
                self.assertEqual(parse_due_input(text, today), (day, "relative"))
        self.assertIsNone(parse_due_input("다음 달 31일", date(2026, 1, 9)))
        self.assertIsNone(parse_due_input("아무 날", today))

    def test_sw09_the_form_hint_lists_them(self):
        from schedule_helper.relative_dates import TYPED_DATE_FORMS

        for text in ("금요일", "3일 뒤", "일주일 뒤", "다음 달 1일"):
            self.assertIn(text, TYPED_DATE_FORMS)


class DueField(Rc63Base):
    def test_sw09_the_popup_shows_the_preview_for_the_new_forms(self):
        self.window.show()
        entry = self.popup()
        due = entry.findChild(QWidget, "manual.due")
        due.setText("금요일")
        texts = [label.text() for label in entry.findChildren(QLabel)]
        self.assertTrue(any("12/11" in text for text in texts), texts)
        entry.reject()


class Layouts(Rc63Base):
    def settings_overflow(self, width, key):
        from ui_ids import show_settings_category

        self.window.resize(width, 700)
        self.window.show()
        self.app.processEvents()
        self.window.navigate("설정")
        show_settings_category(self.window, key)
        self.app.processEvents()
        bars = []
        for area in self.window.findChildren(QScrollArea):
            if area.isVisible() and area.horizontalScrollBar().maximum() > 0:
                bars.append((area.objectName(), area.horizontalScrollBar().maximum()))
        return bars

    def test_sw03_no_horizontal_scroll_in_the_settings_at_900(self):
        for key in ("categories", "habits"):
            with self.subTest(key):
                self.assertEqual(self.settings_overflow(900, key), [])

    def test_sw03_no_horizontal_scroll_at_the_minimum_width(self):
        self.window.show()
        self.window.resize(100, 700)  # the window cannot go below its minimum width
        width = self.window.width()
        for key in ("categories", "habits"):
            with self.subTest(key):
                self.assertEqual(self.settings_overflow(width, key), [])

    def test_sw10_the_calendar_is_not_clipped_at_the_minimum_width(self):
        self.window.show()
        self.window.resize(100, 600)  # the window cannot go below its minimum
        self.app.processEvents()
        self.window.navigate("달력")
        self.app.processEvents()
        self.assertGreaterEqual(self.window.width(), 700)
        for area in self.window.findChildren(QScrollArea):
            if area.isVisible():
                self.assertEqual(area.horizontalScrollBar().maximum(), 0, area.objectName())


class McpUndo(unittest.TestCase):
    pass


try:
    from test_mcp_server import Base as _McpBase
except Exception:  # pragma: no cover
    _McpBase = None

if _McpBase is not None:
    class McpUndo(_McpBase):  # noqa: F811
        def test_sw11_an_app_side_undo_of_the_newest_change_is_not_followed_by_a_silent_older_undo(self):
            from schedule_helper.command_store import CommandService
            from schedule_helper.desktop_store import DesktopStore

            self.ok("add_task", title="AI 첫째", due="2026-12-10")
            self.ok("add_task", title="AI 둘째", due="2026-12-11")
            second = [t for t in self.tasks() if t["title"] == "AI 둘째"][0]["id"]
            with DesktopStore(self.path, product_profile=True) as store:
                change = CommandService(store).recent_task_change(second)
                CommandService(store).restore_transaction(change["transaction"])  # the app's 변경 취소
            self.assertEqual([t["title"] for t in self.tasks()], ["AI 첫째"])
            text = self.fails("undo_last", "이미 되돌려졌습니다")
            self.assertIn("AI 둘째", text)
            self.assertIn("AI 첫째", text)
            self.assertIn("skip_blocked", text)
            self.assertEqual([t["title"] for t in self.tasks()], ["AI 첫째"])  # nothing was removed
            text = self.ok("undo_last", skip_blocked=True)
            self.assertIn("AI 첫째", text)
            self.assertEqual(self.tasks(), [])

        def test_sw11_consecutive_mcp_undos_still_chain(self):
            self.ok("add_task", title="A", due="2026-12-10")
            self.ok("add_task", title="B", due="2026-12-11")
            self.ok("undo_last")
            self.ok("undo_last")
            self.assertEqual(self.tasks(), [])


if __name__ == "__main__":
    unittest.main()
