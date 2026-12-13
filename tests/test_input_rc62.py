"""RC62 입력·등록 fixes from the exploratory test (docs/qa/EXPLORE-INPUT-2026-12-09.md): EI-01..EI-15 as regression checks.

Every modal question is patched (and recorded); nothing here can wait on a hidden dialog.
"""
import faulthandler
import os
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
faulthandler.dump_traceback_later(240, exit=True)

from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, QRect, QUrl, Qt  # noqa: E402
from PySide6.QtGui import QDropEvent, QImage  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox, QPushButton, QWidget  # noqa: E402

TODAY = date(2026, 12, 9)  # a Wednesday


class FakeScreen:
    def __init__(self, rect):
        self._rect = rect

    def availableGeometry(self):
        return self._rect


class InputRc62Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from schedule_helper.desktop import apply_theme
        cls.app = QApplication.instance() or QApplication(["rc62", "-platform", "offscreen"])
        apply_theme(cls.app)

    def setUp(self):
        from schedule_helper.desktop import Workspace
        from schedule_helper.desktop_store import DesktopStore
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "rc62.sqlite3", product_profile=True)
        self.addCleanup(self.store.close)
        self.window = Workspace(self.store)
        self.addCleanup(self.window.close)
        self.window.clock.stop()
        self.addCleanup(self.app.clipboard().clear)
        self.asked = []
        self.answer = {"value": QMessageBox.Yes}

        def question(parent, caption, text, *args, **kwargs):
            self.asked.append(text)
            return self.answer["value"]

        def inform(parent, caption, text, *args, **kwargs):
            self.asked.append(text)
            return QMessageBox.Ok

        for patcher in (patch.object(QMessageBox, "question", staticmethod(question)),
                        patch.object(QMessageBox, "information", staticmethod(inform)),
                        patch.object(QMessageBox, "warning", staticmethod(inform)),
                        patch("schedule_helper.qt_common.current_day", return_value=TODAY),
                        patch("schedule_helper.desktop.QMessageBox.exec", lambda self_: 0)):
            patcher.start()
            self.addCleanup(patcher.stop)

    # helpers ---------------------------------------------------------------------------------------------
    def popup(self, **kwargs):
        self.window.open_quick_entry(**kwargs)
        entry = self.window.entry
        self.assertTrue(entry.isVisible())
        return entry

    def child(self, root, name):
        found = root.findChild(QWidget, name)
        self.assertIsNotNone(found, name)
        return found

    def save_button(self, entry):
        return next(b for b in entry.findChildren(QPushButton) if b.text() == "등록")

    def chips(self, entry):
        return {c.text(): c for c in entry.findChildren(QPushButton) if c.objectName() == "manual.chip"}

    def register(self, title, due="", clock=""):
        entry = self.popup()
        self.child(entry, "manual.name").setText(title)
        self.child(entry, "manual.due").setText(due)
        self.child(entry, "manual.dueTime").setText(clock)
        self.save_button(entry).click()
        return entry

    def task(self, title):
        return next((t for t in self.store.tasks() if t["title"] == title), None)

    def errors(self, entry):
        from PySide6.QtWidgets import QLabel
        return [label.text() for label in entry.findChildren(QLabel) if label.text() and "형식" in label.text()]

    # EI-01 -----------------------------------------------------------------------------------------------
    def test_ei01_relative_words_and_weekdays_are_accepted(self):
        for text, expected in (("내일", "2026-12-10"), ("모레", "2026-12-11"), ("오늘", "2026-12-09"),
                               ("다음주 월요일", "2026-12-14"), ("다음 주 월", "2026-12-14"), ("이번 주 금", "2026-12-11"),
                               ("이번주 금요일", "2026-12-11"), ("12/25", "2026-12-25")):
            with self.subTest(text):
                entry = self.register("날짜 " + text, text)
                self.assertFalse(entry.isVisible(), self.errors(entry))
                self.assertEqual(self.task("날짜 " + text)["due"], expected)

    def test_ei01_the_resolved_date_is_shown_beside_the_field(self):
        entry = self.popup()
        preview = self.child(entry, "manual.duePreview")
        due = self.child(entry, "manual.due")
        due.setText("내일")
        self.assertEqual(preview.text(), "→ 12/10(목)")
        due.setText("2027-01-05")
        self.assertEqual(preview.text(), "→ 2027-01-05(화)")
        due.setText("다음주")
        self.assertIn("확인", preview.text())
        due.setText("")
        self.assertEqual(preview.text(), "")
        entry.reject()

    def test_ei01_the_error_lists_the_accepted_forms(self):
        entry = self.register("제출", "다음주")
        self.assertTrue(entry.isVisible())
        text = self.child(entry, "manual.dueError").text()
        for form in ("1/5", "내일"):  # the short sentence under the date field gives examples
            self.assertIn(form, text)
        tip = self.child(entry, "manual.dueError").toolTip()  # the full list of forms is the tooltip
        for form in ("YYYY-MM-DD", "1/5", "내일", "모레", "다음 주 월요일"):
            self.assertIn(form, tip)
        self.assertIsNone(self.task("제출"))
        entry.reject()

    # EI-02 -----------------------------------------------------------------------------------------------
    def test_ei02_enter_on_a_chip_selects_it_without_registering(self):
        entry = self.popup()
        self.child(entry, "manual.name").setText("칩 엔터")
        chip = self.chips(entry)["내일"]
        chip.setFocus()
        QTest.keyClick(chip, Qt.Key.Key_Return)
        self.assertTrue(entry.isVisible())
        self.assertEqual(self.child(entry, "manual.due").text(), "2026-12-10")
        self.assertIsNone(self.task("칩 엔터"))
        QTest.keyClick(self.child(entry, "manual.due"), Qt.Key.Key_Return)  # a text field still submits
        self.assertFalse(entry.isVisible())
        self.assertEqual(self.task("칩 엔터")["due"], "2026-12-10")

    # EI-03 -----------------------------------------------------------------------------------------------
    def test_ei03_the_day_popup_fills_an_empty_or_untouched_date(self):
        entry = self.popup()
        self.window.register_on_day(date(2026, 12, 18))
        self.assertIs(self.window.entry, entry)
        self.assertEqual(self.child(entry, "manual.due").text(), "2026-12-18")
        self.window.register_on_day(date(2026, 12, 20))  # filled by the app, not typed: follows silently
        self.assertEqual(self.child(entry, "manual.due").text(), "2026-12-20")
        self.assertEqual(self.asked, [])
        entry.reject()

    def test_ei03_a_typed_date_is_asked_before_it_changes(self):
        entry = self.popup()
        due = self.child(entry, "manual.due")
        QTest.keyClicks(due, "2027-02-01")
        self.answer["value"] = QMessageBox.No
        self.window.register_on_day(date(2026, 12, 18))
        self.assertEqual(self.asked, ["마감을 12/18로 바꿀까요?"])
        self.assertEqual(due.text(), "2027-02-01")
        self.answer["value"] = QMessageBox.Yes
        self.window.register_on_day(date(2026, 12, 18))
        self.assertEqual(due.text(), "2026-12-18")
        entry.reject()

    # EI-04 -----------------------------------------------------------------------------------------------
    def test_ei04_switching_never_drops_the_popups_input(self):
        self.window._show_input(None)
        quick = self.window.dialog
        quick.typed.setText("첫 글")
        quick.memo.setText("첫 메모")
        entry = self.popup()
        self.child(entry, "manual.name").setText("두번째 제목")
        self.child(entry, "manual.memoToggle").click()
        self.child(entry, "manual.memo").setText("두번째 메모")
        self.child(entry, "quick.pasteLink").click()
        self.assertFalse(entry.isVisible())
        self.assertIn("첫 글", quick.typed.text())
        self.assertIn("두번째 제목", quick.typed.text())
        self.assertIn("첫 메모", quick.memo.text())
        self.assertIn("두번째 메모", quick.memo.text())
        self.assertIn("덧붙", quick.message.text())
        quick.typed.clear()
        quick.memo.clear()
        quick.reject()

    # EI-05 -----------------------------------------------------------------------------------------------
    def open_source(self, text="공문 내용"):
        source_id = self.store.create_source(text, (), "")
        self.window.open_input(source_id)
        quick = self.window.dialog
        self.assertTrue(quick.isVisible())
        return source_id, quick

    def test_ei05_a_source_excluded_elsewhere_disables_the_window(self):
        source_id, quick = self.open_source()
        self.assertFalse(quick._stale.isVisible())
        self.store.dismiss_source(source_id)
        quick.manual_task()  # the click on 직접 등록…
        self.assertTrue(quick._stale.isVisible())
        self.assertEqual(quick.stale_text.text(), "이 자료는 다른 곳에서 처리 제외되었습니다.")
        for control in (quick.manual, quick.store_button, quick.dismiss_button, quick.paste_button):
            self.assertFalse(control.isEnabled())
        self.assertEqual(self.store.tasks(), [])
        # 제외 취소 puts it back and re-enables the window
        quick.stale_restore.click()
        self.assertFalse(quick._stale.isVisible())
        self.assertTrue(quick.manual.isEnabled())
        self.assertEqual(self.store.source(source_id)["state"], "pending")
        quick.reject()

    def test_ei05_a_refresh_notices_and_close_works(self):
        source_id, quick = self.open_source()
        self.store.dismiss_source(source_id)
        self.window.refresh()
        self.assertTrue(quick._stale.isVisible())
        quick.stale_close.click()
        self.assertFalse(quick.isVisible())

    def test_ei05_a_deleted_source_cannot_be_restored(self):
        source_id, quick = self.open_source()
        self.store.dismiss_source(source_id)
        self.store.delete_dismissed_source(source_id)
        self.assertTrue(quick.sync_source_state())
        self.assertFalse(quick.stale_restore.isVisible())
        quick.stale_close.click()

    # EI-06 -----------------------------------------------------------------------------------------------
    def test_ei06_an_old_error_disappears_when_a_field_changes(self):
        entry = self.register("시각", "2026-12-20", clock="3시")
        self.assertTrue(entry.isVisible())
        error = self.child(entry, "manual.error")
        self.assertNotEqual(error.text(), "")
        self.child(entry, "manual.dueTime").setText("")
        self.assertEqual(error.text(), "")
        entry.reject()

    # EI-07 -----------------------------------------------------------------------------------------------
    def test_ei07_a_yearless_day_that_just_passed_is_asked(self):
        self.answer["value"] = QMessageBox.Yes
        entry = self.register("지난 일", "12/1")
        self.assertEqual(len(self.asked), 1)
        self.assertIn("올해 12/1은 지났습니다. 2027년 12/1로 할까요, 올해(지난 날짜)로 할까요?", self.asked[0])
        self.assertFalse(entry.isVisible())
        self.assertEqual(self.task("지난 일")["due"], "2027-12-01")

    def test_ei07_the_past_this_year_can_be_chosen_and_cancel_keeps_the_popup(self):
        self.answer["value"] = QMessageBox.No
        entry = self.register("올해로", "12/8")
        self.assertEqual(len(self.asked), 1)  # no second "이미 지난 날짜" question
        self.assertEqual(self.task("올해로")["due"], "2026-12-08")
        self.answer["value"] = QMessageBox.Cancel
        entry = self.register("취소", "12/1")
        self.assertTrue(entry.isVisible())
        self.assertIsNone(self.task("취소"))
        entry.reject()

    def test_ei07_a_far_past_yearless_day_means_next_year_and_is_shown(self):
        entry = self.popup()
        self.child(entry, "manual.due").setText("1/5")
        self.assertEqual(self.child(entry, "manual.duePreview").text(), "→ 2027-01-05(화)")
        entry.reject()
        entry = self.register("내년", "1/5")
        self.assertEqual(self.asked, [])
        self.assertEqual(self.task("내년")["due"], "2027-01-05")

    # EI-08 -----------------------------------------------------------------------------------------------
    def test_ei08_the_title_limit_is_announced(self):
        entry = self.popup()
        count = self.child(entry, "manual.nameCount")
        name = self.child(entry, "manual.name")
        self.assertTrue(count.isHidden())
        name.setText("가" * 185)
        self.assertFalse(count.isHidden())
        self.assertEqual(count.text(), "185/200자")
        name.setText("가" * 300)
        self.assertEqual(len(name.text()), 200)
        self.assertIn("200자까지", count.text())
        entry.reject()

    # EI-09 -----------------------------------------------------------------------------------------------
    def test_ei09_pasted_titles_are_tidied(self):
        entry = self.register("엑셀\t복사\n제목", "")
        self.assertFalse(entry.isVisible(), self.errors(entry))
        self.assertIsNotNone(self.task("엑셀 복사 제목"))
        zero, rlo = chr(0x200B), chr(0x202E)
        entry = self.register(f"숨은{zero}문자{rlo}제목", "")
        self.assertFalse(entry.isVisible())
        self.assertIsNotNone(self.task("숨은문자제목"))

    def test_ei09_other_control_characters_are_refused_with_a_clear_message(self):
        entry = self.register("제어" + chr(1) + "문자", "")
        self.assertTrue(entry.isVisible())
        from PySide6.QtWidgets import QLabel
        self.assertTrue(any("제어 문자" in l.text() for l in entry.findChildren(QLabel)))
        entry.reject()

    # EI-10 / EI-14 ---------------------------------------------------------------------------------------
    def test_ei10_an_image_pasted_into_the_date_or_time_field_goes_to_the_inbox(self):
        for field in ("manual.due", "manual.dueTime"):
            with self.subTest(field):
                entry = self.popup()
                image = QImage(40, 30, QImage.Format.Format_RGB32)
                image.fill(Qt.GlobalColor.white)
                self.app.clipboard().setImage(image)
                QTest.keyClick(self.child(entry, field), Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
                self.assertFalse(entry.isVisible())
                quick = self.window.dialog
                self.assertTrue(quick.isVisible() and quick.source_id is not None)
                quick.reject()

    def test_ei14_a_whitespace_only_paste_is_ignored(self):
        entry = self.popup()
        self.app.clipboard().setText("  \n  ")
        name = self.child(entry, "manual.name")
        QTest.keyClick(name, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(name.text(), "")
        self.assertTrue(entry.isVisible())
        entry.reject()

    # EI-11 -----------------------------------------------------------------------------------------------
    def test_ei11_ctrl_z_undoes_the_registration(self):
        self.window.show()
        self.window.activateWindow()
        self.register("되돌릴 일", "2026-12-20")
        self.assertIsNotNone(self.task("되돌릴 일"))
        self.window.setFocus()
        QTest.keyClick(self.window, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)  # the real key: no fallback call (SW-01)
        self.assertIsNone(self.task("되돌릴 일"))
        self.assertFalse(self.window.undo_last_registration())

    def test_ei11_the_undo_stays_at_least_ten_seconds(self):
        delays = []
        real = __import__("PySide6.QtCore", fromlist=["QTimer"]).QTimer.singleShot
        with patch("schedule_helper.desktop.QTimer.singleShot", lambda ms, *a: delays.append(ms) or real(10 ** 7, *a)):
            self.register("오래 남는 취소", "2026-12-20")
        self.assertTrue(delays and min(delays) >= 10000, delays)

    def test_ei11_a_hidden_app_says_it_registered_and_a_click_opens_the_undo(self):
        self.window.tray = MagicMock()
        self.window.hide()
        self.register("트레이 알림", "2026-12-20")
        self.window.tray.showMessage.assert_called_once()
        self.assertEqual(self.window.tray.showMessage.call_args[0][0], "등록함 · 되돌리기")
        self.assertIsNotNone(self.task("트레이 알림"))
        self.window.tray_message_clicked()  # SW-02: a click opens the window with 변경 취소; the undo is a button press
        self.assertIsNotNone(self.task("트레이 알림"))
        self.assertTrue(self.window.isVisible())
        self.assertIsNotNone(self.window.task_undo_button)
        self.window.task_undo_button.click()
        self.assertIsNone(self.task("트레이 알림"))
        self.window.tray = None

    def test_ei11_no_tray_message_while_the_window_is_visible(self):
        self.window.tray = MagicMock()
        self.window.show()
        self.register("창이 보임", "2026-12-20")
        self.window.tray.showMessage.assert_not_called()
        self.window.tray = None

    # EI-12 -----------------------------------------------------------------------------------------------
    def test_ei12_a_file_dropped_on_the_popup_goes_to_the_paste_window(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "공문.txt"
        path.write_text("공문 본문", encoding="utf-8")
        entry = self.popup()
        self.assertTrue(entry.acceptDrops())
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path))])
        with patch("schedule_helper.qt_input.QuickInput._attach_paths") as attach:
            event = QDropEvent(QPointF(10, 10), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                               Qt.KeyboardModifier.NoModifier)
            from schedule_helper.qt_common import _DropSwitch
            drops = entry.findChild(_DropSwitch)
            self.assertTrue(drops.eventFilter(self.child(entry, "manual.name"), event))  # the dispatch Qt does for a drop
        self.assertFalse(entry.isVisible())
        attach.assert_called_once()
        self.assertEqual([Path(p) for p in attach.call_args[0][0]], [path])
        self.assertTrue(self.window.dialog.isVisible())
        self.window.dialog.reject()

    # EI-13 -----------------------------------------------------------------------------------------------
    def test_ei13_closing_the_paste_window_says_where_the_text_went(self):
        self.window._show_input(None)
        quick = self.window.dialog
        quick.typed.setText("입력함에 남을 글")
        quick.reject()
        self.assertIn("입력함에 보관했습니다", self.window.statusBar().currentMessage())
        self.assertEqual(len(self.store.sources()), 1)

    # EI-15 -----------------------------------------------------------------------------------------------
    def test_ei15_the_popup_fits_a_small_work_area(self):
        from schedule_helper.qt_common import place_compact_popup
        entry = self.popup()
        area = QRect(0, 0, 400, 300)
        fake = FakeScreen(area)
        with patch("PySide6.QtGui.QGuiApplication.screenAt", return_value=fake):
            self.window.hide()
            place_compact_popup(entry, self.window)
        self.assertLessEqual(entry.frameGeometry().width(), area.width())
        entry.reject()


if __name__ == "__main__":
    unittest.main()
