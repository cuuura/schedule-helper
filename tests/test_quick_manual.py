"""빠른 입력 = 수동 등록 팝업 (QM-01..QM-10): every entry point opens the compact manual entry; the old paste window stays reachable."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QMimeData, Qt  # noqa: E402
from PySide6.QtGui import QImage, QKeySequence  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton  # noqa: E402

SNAPSHOTS = os.environ.get("QUICK_MANUAL_SNAPSHOTS")


class QuickManualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from schedule_helper.desktop import apply_theme
        cls.app = QApplication.instance() or QApplication(["quick-manual", "-platform", "offscreen"])
        apply_theme(cls.app)

    def setUp(self):
        from schedule_helper.desktop import Workspace
        from schedule_helper.desktop_store import DesktopStore
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "qm.sqlite3", product_profile=True)
        self.addCleanup(self.store.close)
        self.window = Workspace(self.store)
        self.addCleanup(self.window.close)
        self.window.clock.stop()
        self.addCleanup(self.app.clipboard().clear)

    def popup(self):
        self.window.open_quick_entry()
        entry = self.window.entry
        self.assertTrue(entry.isVisible())
        return entry

    def child(self, entry, name):
        from PySide6.QtWidgets import QWidget
        found = entry.findChild(QWidget, name)
        self.assertIsNotNone(found, name)
        return found

    def snap(self, widget, name):
        if SNAPSHOTS:
            Path(SNAPSHOTS).mkdir(parents=True, exist_ok=True)
            widget.grab().save(str(Path(SNAPSHOTS) / name))

    def save_button(self, entry):
        return next(b for b in entry.findChildren(QPushButton) if b.text() == "등록")

    # QM-01 -----------------------------------------------------------------------------------------------
    def test_every_entry_point_opens_the_popup(self):
        from schedule_helper.desktop import install_tray
        from schedule_helper.qt_overlay import OverlayController
        window = self.window
        overlay = OverlayController(window.open_dashboard, window.open_quick_entry, window.complete, settings=self.store)
        self.addCleanup(overlay.close)
        window.attach_overlay(overlay)
        tray = install_tray(window, self.app)
        self.addCleanup(tray.hide)
        paths = {
            "button": window.quick_button.click,
            "menu": window.quick_menu.actions()[0].trigger,
            "tray": window.tray_quick_action.trigger,
            "panel": overlay._quick_button.click,
            "shortcut": overlay._visit_quick,
        }
        if 0x245 in overlay._hotkeys:
            paths["hotkey"] = overlay._hotkeys[0x245]
        for label, action in paths.items():
            with self.subTest(label):
                action()
                entry = window.entry
                self.assertIsNotNone(entry, label)
                self.assertTrue(entry.isVisible(), label)
                self.assertFalse(window.dialog is not None and window.dialog.isVisible(), label)
                self.assertIs(self.app.focusWidget() or entry.focusWidget(), entry.focusWidget())
                self.assertIs(entry.focusWidget(), entry.findChild(type(entry.focusWidget()), "manual.name"))
                entry.reject()
        self.assertEqual(self.store.tasks(), [])

    def test_the_menu_keeps_the_paste_window(self):
        labels = [a.text() for a in self.window.quick_menu.actions()]
        self.assertEqual(labels, ["직접 등록", "원문 붙여넣기(입력함)"])
        self.window.quick_menu.actions()[1].trigger()
        self.assertTrue(self.window.dialog.isVisible())
        self.assertIsNone(self.window.entry)
        self.window.dialog.reject()

    def test_a_second_press_brings_the_open_popup_forward(self):
        entry = self.popup()
        self.window.open_quick_entry()
        self.assertIs(self.window.entry, entry)
        entry.reject()

    # QM-02 -----------------------------------------------------------------------------------------------
    def test_register_with_chip_time_category_importance_and_memo(self):
        from schedule_helper.display_text import current_day
        entry = self.popup()
        self.child(entry, "manual.name").setText("학부모 상담 자료")
        chips = {c.text(): c for c in entry.findChildren(QPushButton) if c.objectName() == "manual.chip"}
        self.assertEqual(list(chips), ["오늘", "내일", "이번 주 금", "다음 주 월"])
        chips["내일"].click()
        from datetime import timedelta
        tomorrow = (current_day() + timedelta(days=1)).isoformat()
        self.assertEqual(self.child(entry, "manual.due").text(), tomorrow)
        self.child(entry, "manual.dueTime").setText("15:30")
        category = self.child(entry, "manual.category")
        category.setCurrentIndex(1)
        self.child(entry, "manual.importance").setCurrentIndex(1)
        self.child(entry, "manual.memoToggle").click()
        self.child(entry, "manual.memo").setText("복사 30부")
        self.save_button(entry).click()
        self.assertFalse(entry.isVisible())
        task = next(t for t in self.store.tasks() if t["title"] == "학부모 상담 자료")
        self.assertEqual(task["due"], tomorrow)
        self.assertEqual((task["due_time"], task["importance"], task["memo"]), ("15:30", 1, "복사 30부"))
        self.assertEqual(task["category"], category.itemData(1))
        # the undo is offered on the main window and the panel row; undoing removes the task
        self.assertIsNotNone(getattr(self.window, "task_undo_button", None))
        self.window.task_undo_button.click()
        self.assertEqual([t for t in self.store.tasks() if t["title"] == "학부모 상담 자료"], [])

    def test_enter_registers_and_escape_cancels(self):
        entry = self.popup()
        self.child(entry, "manual.name").setText("엔터 등록")
        QTest.keyClick(self.child(entry, "manual.name"), Qt.Key.Key_Return)
        self.assertFalse(entry.isVisible())
        self.assertEqual([t["title"] for t in self.store.tasks()], ["엔터 등록"])
        entry = self.popup()
        self.child(entry, "manual.name").setText("취소할 일")
        QTest.keyClick(entry, Qt.Key.Key_Escape)
        self.assertFalse(entry.isVisible())
        self.assertEqual([t["title"] for t in self.store.tasks()], ["엔터 등록"])

    def test_chips_this_friday_and_next_monday(self):
        from datetime import date
        from schedule_helper.qt_common import manual_form
        with patch("schedule_helper.qt_common.current_day", return_value=date(2026, 12, 9)):  # a Wednesday
            form = manual_form(self.window, quick=True)
        chips = {c.text(): c for c in form.findChildren(QPushButton) if c.objectName() == "manual.chip"}
        from PySide6.QtWidgets import QLineEdit
        due = form.findChild(QLineEdit, "manual.due")
        chips["이번 주 금"].click()
        self.assertEqual(due.text(), "2026-12-11")
        chips["다음 주 월"].click()
        self.assertEqual(due.text(), "2026-12-14")
        chips["오늘"].click()
        self.assertEqual(due.text(), "2026-12-09")
        with patch("schedule_helper.qt_common.current_day", return_value=date(2026, 12, 12)):
            late = manual_form(self.window, quick=True)
        late_chips = {c.text(): c for c in late.findChildren(QPushButton) if c.objectName() == "manual.chip"}
        late_chips["이번 주 금"].click()
        self.assertEqual(late.findChild(QLineEdit, "manual.due").text(), "2026-12-18")  # Friday already passed: the next one

    # QM-03 habits ----------------------------------------------------------------------------------------
    def test_habit_prefill_and_summary(self):
        ids = {row["name"]: str(row["id"]) for row in self.store.categories()}
        name = next(iter(ids))
        self.store.save_habit("category", "공문", ids[name])
        self.store.save_habit("reminder_start", "공문", "3")
        self.store.save_habit("default_clock", "공문", "09:00")
        entry = self.popup()
        title = self.child(entry, "manual.name")
        title.setText("공문 회신")
        self.assertEqual(self.child(entry, "manual.category").currentData(), name)
        self.assertIn("습관 '공문' 적용", self.child(entry, "manual.categoryNote").text())
        summary = self.child(entry, "manual.habitSummary")
        self.assertTrue(summary.isHidden())  # reminder defaults need a deadline
        self.child(entry, "manual.due").setText("2027-01-05")
        self.assertFalse(summary.isHidden())
        self.assertIn("3일 전", summary.text())
        self.assertIn("09:00", summary.text())
        self.snap(entry, "popup-habit.png")
        self.save_button(entry).click()
        task = next(t for t in self.store.tasks() if t["title"] == "공문 회신")
        self.assertEqual((task["habit_start_days"], task["habit_clock"]), (3, "09:00"))
        self.assertEqual(task["category"], name)

    def test_a_touched_category_is_not_overwritten_by_a_habit(self):
        ids = {row["name"]: str(row["id"]) for row in self.store.categories()}
        name = next(iter(ids))
        self.store.save_habit("category", "공문", ids[name])
        entry = self.popup()
        combo = self.child(entry, "manual.category")
        combo.setCurrentIndex(0)
        combo.activated.emit(0)
        self.child(entry, "manual.name").setText("공문 회신")
        self.assertEqual(combo.currentData(), "")
        entry.reject()

    # QM-04 duplicates ------------------------------------------------------------------------------------
    def test_duplicate_asks_before_creating(self):
        self.store.add_manual("중복 업무", "2027-01-05")
        for answer, expected in ((QMessageBox.No, 1), (QMessageBox.Yes, 2)):
            entry = self.popup()
            self.child(entry, "manual.name").setText("중복 업무")
            self.child(entry, "manual.due").setText("2027-01-05")
            with patch.object(QMessageBox, "question", return_value=answer) as asked:
                self.save_button(entry).click()
            asked.assert_called_once()
            self.assertEqual(len(self.store.tasks()), expected)
            self.assertEqual(entry.isVisible(), answer == QMessageBox.No)
            if entry.isVisible():
                entry.reject()

    def test_validation_errors_keep_the_popup_open(self):
        entry = self.popup()
        self.save_button(entry).click()
        self.assertTrue(entry.isVisible())
        self.assertNotEqual(self.child(entry, "manual.name").text(), "x")
        self.child(entry, "manual.name").setText("시각만")
        self.child(entry, "manual.dueTime").setText("10:00")
        self.save_button(entry).click()
        self.assertTrue(entry.isVisible())
        self.assertEqual(self.store.tasks(), [])
        entry.reject()

    # QM-05 paste window ----------------------------------------------------------------------------------
    def test_link_switches_to_the_paste_window_keeping_what_was_typed(self):
        entry = self.popup()
        self.child(entry, "manual.name").setText("복사할 공문")
        self.child(entry, "manual.memoToggle").click()
        self.child(entry, "manual.memo").setText("메모 내용")
        self.child(entry, "quick.pasteLink").click()
        self.assertFalse(entry.isVisible())
        quick = self.window.dialog
        self.assertTrue(quick.isVisible())
        self.assertEqual(quick.typed.text(), "복사할 공문")
        self.assertEqual(quick.memo.text(), "메모 내용")
        quick.reject()

    def test_pasting_an_image_or_long_text_switches_with_the_content(self):
        entry = self.popup()
        image = QImage(40, 30, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.white)
        self.app.clipboard().setImage(image)
        QTest.keyClick(self.child(entry, "manual.name"), Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        self.assertFalse(entry.isVisible())
        quick = self.window.dialog
        self.assertTrue(quick.isVisible() and quick.source_id is not None)
        self.assertEqual(len(self.store.source(quick.source_id)["images"]), 1)
        quick.reject()
        entry = self.popup()
        self.child(entry, "manual.name").setText("앞글")
        self.app.clipboard().setText("첫째 줄\n둘째 줄\n셋째 줄")
        QTest.keyClick(self.child(entry, "manual.name"), Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        self.assertFalse(entry.isVisible())
        quick = self.window.dialog
        self.assertEqual(quick.typed.text(), "앞글")
        self.assertIn("둘째 줄", self.store.source(quick.source_id)["input"])
        quick.reject()

    def test_a_short_single_line_paste_stays_in_the_popup(self):
        entry = self.popup()
        self.app.clipboard().setText("짧은 제목")
        QTest.keyClick(self.child(entry, "manual.name"), Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(entry.isVisible())
        self.assertEqual(self.child(entry, "manual.name").text(), "짧은 제목")
        entry.reject()

    # QM-06 layout ----------------------------------------------------------------------------------------
    def test_popup_snapshot_and_small_screen_fit(self):
        entry = self.popup()
        self.snap(entry, "popup-default.png")
        area = entry.screen().availableGeometry()
        self.assertTrue(entry.frameGeometry().width() <= area.width() and entry.frameGeometry().height() <= area.height())
        self.assertTrue(entry.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        self.assertTrue(self.child(entry, "manual.memo").isHidden())
        self.assertFalse(self.child(entry, "manual.habitStartDays").isVisibleTo(entry))
        entry.reject()

    def test_the_old_modal_form_is_unchanged(self):
        from schedule_helper.qt_common import manual_form
        form = manual_form(self.window)
        self.assertIsNone(form.findChild(QPushButton, "manual.chip"))
        self.assertIsNone(form.findChild(QPushButton, "quick.pasteLink"))


if __name__ == "__main__":
    unittest.main()
