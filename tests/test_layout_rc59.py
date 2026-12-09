"""RC59 layout fixes (docs/ux/ui-review/UI-AUDIT-2026-12-09.md): UA-01, 02, 05-07, 21, 23, 26."""
import os
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock, skipIf

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QPushButton, QScrollArea, QStyleOptionViewItem
    from schedule_helper.desktop import STYLE, Workspace
    from schedule_helper.qt_board import _CARD_DATA_ROLE, _task_caption, make_lane
    from schedule_helper.qt_details import build_task_dialog
    from schedule_helper.desktop_timing import KST
except ImportError:
    QApplication = None

from schedule_helper.desktop_store import DesktopStore
from ui_ids import SETTINGS_CATEGORIES, nav_action, show_settings_category


class _Screen:
    """A 1366x768 screen at 150% scale: about 910x512 logical pixels."""

    def availableGeometry(self):
        return QRect(0, 0, 910, 512)


@skipIf(QApplication is None, "PySide6 desktop dependency is unavailable")
class LayoutTests(TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.app.setStyleSheet(STYLE)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = DesktopStore(Path(temp.name) / "work.sqlite3")
        self.addCleanup(self.store.close)
        patch = mock.patch("schedule_helper.desktop.today", return_value=date(2026, 12, 9))
        patch.start()
        self.addCleanup(patch.stop)

    def workspace(self, width=1240, height=620):
        window = Workspace(self.store)
        window.clock.stop()
        self.addCleanup(window.close)
        window.resize(width, height)
        window.show()
        self.app.processEvents()
        return window

    # UA-01 / UA-02
    def test_detail_dialog_fits_a_910x512_screen_with_visible_buttons(self):
        task_id = self.store.add_manual("교재 개발 결과보고서 제출", "2026-12-15")
        task = next(t for t in self.store.tasks() if t["id"] == task_id)
        dialog = build_task_dialog(None, self.store, task)
        self.addCleanup(dialog.close)
        self.assertLessEqual(dialog.minimumSizeHint().height(), 512)
        dialog.show()
        from schedule_helper.qt_common import fit_window_to_screen
        fit_window_to_screen(dialog, _Screen())
        self.app.processEvents()
        self.assertLessEqual(dialog.height(), 512)
        self.assertLessEqual(dialog.width(), 910)
        buttons = {b.text(): b for b in dialog.findChildren(QPushButton)}
        self.assertNotIn("업무 취소…", buttons)
        for text in ("변경 저장", "이 업무 취소하기…"):
            rect = buttons[text].rect().translated(buttons[text].mapTo(dialog, buttons[text].rect().topLeft()))
            self.assertTrue(dialog.rect().contains(rect), text)
        save, cancel = buttons["변경 저장"], buttons["이 업무 취소하기…"]
        self.assertGreater(save.mapTo(dialog, save.rect().topLeft()).x() - cancel.mapTo(dialog, cancel.rect().topRight()).x(), 150)

    # UA-05 / UA-06 / UA-07
    def test_settings_pages_have_one_scroll_area_and_no_outer_overflow_in_a_low_window(self):
        window = self.workspace()
        nav_action(window, "settings").trigger()
        self.app.processEvents()
        outer = window.page.parentWidget().parentWidget()
        self.assertIsInstance(outer, QScrollArea)
        for key in SETTINGS_CATEGORIES:
            show_settings_category(window, key)
            self.app.processEvents()
            page = window.settings_page.currentWidget()
            self.assertFalse(outer.verticalScrollBar().isVisible() and outer.verticalScrollBar().maximum() > 0,
                             f"{key}: outer scroll bar")
            nested = [area for area in page.findChildren(QScrollArea) if area.isVisible()]
            self.assertLessEqual(len(nested), 1, f"{key}: more than one scroll area in the page")
            bars = [a for a in (outer, *nested) if a.verticalScrollBar().isVisible()]
            self.assertLessEqual(len(bars), 1, f"{key}: two vertical scroll bars")

    def test_general_settings_use_the_borderless_scroll_area_of_the_other_categories(self):
        window = self.workspace(1240, 760)
        nav_action(window, "settings").trigger()
        show_settings_category(window, "general")
        general = window.findChild(QScrollArea, "preferencesScroll")
        self.assertEqual(general.frameShape(), QScrollArea.Shape.NoFrame)
        self.assertEqual(general.widget().layout().contentsMargins().left(), 0)

    # UA-23 / UA-26
    def test_empty_states_are_centred_inside_their_lists(self):
        window = self.workspace(1240, 760)
        for section, state in (("일자별 업무", window.empty_note), ("브리핑", window.empty_note), ("확인함", window.empty_note),
                               ("미처리 자료함", window.inbox.empty)):
            window.navigate(section)
            self.app.processEvents()
            view = window.inbox.rows if section == "미처리 자료함" else window.entries
            self.assertTrue(state.isVisible(), section)
            self.assertTrue(view.viewport().rect().contains(state.geometry()), section)
            self.assertIs(state.parentWidget(), view.viewport())
            self.assertLessEqual(abs(state.geometry().center().y() - view.viewport().rect().center().y()), 2)
            self.assertTrue(state.text(), section)

    def test_empty_state_hides_when_rows_exist(self):
        self.store.add_manual("오늘 마감", "2026-12-09")
        window = self.workspace(1240, 760)
        window.navigate("일자별 업무")
        window.refresh()
        self.assertFalse(window.empty_note.isVisible())

    def test_annual_tables_fit_the_page_and_explain_when_empty(self):
        window = self.workspace(1240, 620)
        window.navigate("연간 업무")
        self.app.processEvents()
        outer = window.page.parentWidget().parentWidget()
        self.assertFalse(outer.verticalScrollBar().isVisible() and outer.verticalScrollBar().maximum() > 0)
        panel = window.plan_panel
        table = panel.cancellations
        self.assertEqual(table.empty_state.text(), "취소한 업무가 없습니다.")
        self.assertTrue(table.empty_state.isVisible())
        self.assertTrue(table.viewport().rect().contains(table.empty_state.geometry()))
        self.assertLess(panel.annual.sizeHint().height(), 192)

    # UA-21
    def test_board_card_shows_the_category_as_its_own_chip(self):
        self.store.save_category("RC59 구분", "#237861")
        task_id = self.store.add_manual("교재 개발 결과보고서 제출", "2026-12-15", category="RC59 구분")
        task = next(t for t in self.store.tasks() if t["id"] == task_id)
        caption, _, _ = _task_caption(task, "할 일", date(2026, 12, 9), KST, None)
        self.assertNotIn("RC59 구분", caption)
        _, rows = make_lane("할 일", [task], date(2026, 12, 9), KST, None, lambda _: None, lambda _: None, overdue={})
        item = rows.item(0)
        self.assertEqual(item.data(_CARD_DATA_ROLE)[5], "RC59 구분")
        self.assertIn("업무 구분 RC59 구분", item.data(Qt.ItemDataRole.AccessibleDescriptionRole))
        for width in (300, 190):  # a wide and a narrow lane: the chip's colour is painted at the right end of the title line
            image = QImage(width, 51, QImage.Format.Format_RGB32)
            image.fill(Qt.GlobalColor.white)
            from PySide6.QtGui import QPainter
            painter = QPainter(image)
            option = QStyleOptionViewItem()
            option.rect = QRect(0, 0, width, 51)
            option.font = rows.font()
            rows.itemDelegate().paint(painter, option, rows.indexFromItem(item))
            painter.end()
            probe = image.pixelColor(width - 14, 12)  # inside the chip, left of its right border
            self.assertNotEqual(probe.name(), "#ffffff", width)
            self.assertGreater(probe.green(), probe.red())  # the pale green of the category colour

    def test_empty_board_lane_says_so(self):
        lane, rows = make_lane("하는 중", [], date(2026, 12, 9), KST, None, lambda _: None, lambda _: None, overdue={})
        lane.resize(220, 200)
        lane.show()
        self.addCleanup(lane.close)
        self.app.processEvents()
        from schedule_helper.qt_common import EmptyState
        states = rows.viewport().findChildren(EmptyState)
        self.assertEqual([s.text() for s in states], ["하는 중인 업무가 없습니다"])
        self.assertTrue(states[0].isVisible())
