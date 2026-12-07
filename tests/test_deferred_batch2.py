"""DI-06..DI-11 (docs/qa/DEFERRED-IMPROVEMENTS.md, batch 2): manual registration fields, duplicate notice, task memo,
calendar category stripe, card noise and the day list after midnight. Written before the implementation; the clock is
injected (tests/views_support.py)."""
import os
from datetime import date, datetime
from unittest import TestCase, mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from views_support import KST, QtBase  # noqa: E402

from PySide6.QtCore import QTimer, Qt  # noqa: E402
from PySide6.QtWidgets import (QApplication, QComboBox, QDialogButtonBox, QLabel, QLineEdit, QMessageBox,  # noqa: E402
                               QPlainTextEdit)

from schedule_helper import operations, qt_input  # noqa: E402
from schedule_helper.desktop_store import DesktopStore  # noqa: E402



class TypedDateTests(TestCase):
    ref = date(2026, 12, 8)

    def setUp(self):
        global parse_typed_date
        from schedule_helper.relative_dates import parse_typed_date

    def test_di06_accepted_forms(self):
        for text, expected in (("2027-01-05", (date(2027, 1, 5), False)), ("2027/1/5", (date(2027, 1, 5), False)),
                               ("2027.1.5", (date(2027, 1, 5), False)), ("2027년 1월 5일", (date(2027, 1, 5), False)),
                               ("2027년1월5일", (date(2027, 1, 5), False)), ("1/5", (date(2027, 1, 5), True)),
                               ("12월 25일", (date(2026, 12, 25), True)), ("12/8", (date(2026, 12, 8), True)),
                               ("１／５", (date(2027, 1, 5), True)), ("2025-01-05", (date(2025, 1, 5), False))):
            self.assertEqual(parse_typed_date(text, self.ref), expected, text)

    def test_di06_refused_forms(self):
        for text in ("", "내일", "2027-02-30", "13/40", "2027-1", "abc", "2027년 1월"):
            self.assertIsNone(parse_typed_date(text, self.ref), text)


class ManualDialogTests(QtBase):
    moment = datetime(2026, 12, 7, 10, 0, tzinfo=KST)

    def setUp(self):
        super().setUp()
        self.owner = mock.Mock()
        self.owner.store = self.store
        # a real parent widget carries the store the dialog reads categories and duplicates from
        from PySide6.QtWidgets import QWidget
        self.parent = QWidget()
        self.parent.store = self.store
        self.addCleanup(self.parent.close)
        for name, color in (("교무", "#2F6FB5"), ("행정", "#B5532F")):
            self.store.save_category(name, color)

    def _drive(self, title, due, *, clock="", category=None, importance=None, answers=()):
        seen = {"asked": [], "errors": []}
        answers = list(answers)

        def drive():
            box = QApplication.activeModalWidget()
            try:
                lines = box.findChildren(QLineEdit)
                lines[0].setText(title)
                lines[1].setText(due)
                if clock:
                    box.findChild(QLineEdit, "manual.dueTime").setText(clock)
                if category is not None:
                    combo = box.findChild(QComboBox, "manual.category")
                    combo.setCurrentIndex(combo.findData(category))
                if importance is not None:
                    box.findChild(QComboBox, "manual.importance").setCurrentIndex(importance)
                box.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()
            except AttributeError:  # a control the form does not have yet
                seen["missing"] = True
            if box.isVisible():
                seen["errors"] = [label.text() for label in box.findChildren(QLabel) if label.text()]
                box.reject()
        QTimer.singleShot(0, drive)

        def question(parent, caption, text, *args, **kwargs):
            seen["asked"].append(text)
            return QMessageBox.StandardButton.Yes if (answers.pop(0) if answers else True) else QMessageBox.StandardButton.No
        with mock.patch.object(qt_input.QMessageBox, "question", staticmethod(question)):
            seen["result"] = qt_input.manual_fields(self.parent)
        return seen

    # DI-06 -----------------------------------------------------------------------------------------------------
    def test_di06_the_form_has_clock_category_and_importance(self):
        seen = self._drive("회의 자료", "2027년 1월 5일", clock="14:30", category="교무", importance=2)
        self.assertEqual(tuple(seen["result"]), ("회의 자료", "2027-01-05"))
        self.assertEqual(seen["result"].extra, {"due_time": "14:30", "category": "교무", "importance": 2})
        plain = self._drive("간단", "")
        self.assertEqual(plain["result"].extra, {"due_time": None, "category": None, "importance": 0})

    def test_di06_other_date_forms_are_read(self):
        for text, expected in (("2027/1/5", "2027-01-05"), ("2027-01-05", "2027-01-05")):
            self.assertEqual(tuple(self._drive("제출", text)["result"]), ("제출", expected))
        seen = self._drive("올해 일", "12/25")
        self.assertEqual(tuple(seen["result"]), ("올해 일", "2026-12-25"))
        self.assertEqual(seen["asked"], [])

    def test_di06_a_yearless_past_day_means_next_year_without_asking(self):
        seen = self._drive("내년 일", "1/5")
        self.assertEqual(tuple(seen["result"]), ("내년 일", "2027-01-05"))
        self.assertEqual(seen["asked"], [])
        full = self._drive("지난 일", "2026-01-05", answers=[False])
        self.assertIsNone(full["result"])
        self.assertEqual(full["asked"], ["이미 지난 날짜입니다. 이대로 등록할까요?"])

    def test_di06_bad_input_stays_in_the_form(self):
        for due, clock, fragment in (("내일", "", "YYYY-MM-DD"), ("2027-02-30", "", "YYYY-MM-DD"),
                                     ("", "09:00", "마감 날짜"), ("2027-01-05", "25:00", "HH:MM")):
            seen = self._drive("제출", due, clock=clock)
            self.assertIsNone(seen["result"], (due, clock))
            self.assertTrue(any(fragment in text for text in seen["errors"]), (due, clock, seen["errors"]))

    def test_di06_store_saves_the_extra_fields(self):
        task = self.store.add_manual("보고서", "2027-01-05", due_time="14:30", category="교무", importance=2)
        row = next(t for t in self.store.tasks() if t["id"] == task)
        self.assertEqual((row["due_time"], row["category"], row["importance"]), ("14:30", "교무", 2))
        low = self.store.add_manual("낮은 일", None, importance=3)
        self.assertEqual(next(t for t in self.store.tasks() if t["id"] == low)["importance"], 3)
        with self.assertRaises(ValueError):
            self.store.add_manual("시각만", None, due_time="09:00")
        with self.assertRaises(ValueError):
            self.store.add_manual("없는 구분", None, category="없는 구분입니다")
        self.assertEqual(len([t for t in self.store.tasks() if t["title"] in ("시각만", "없는 구분")]), 0)

    # DI-07 -----------------------------------------------------------------------------------------------------
    def test_di07_same_title_and_deadline_asks(self):
        self.store.add_manual("예산 보고", "2027-01-05")
        seen = self._drive("예산 보고", "2027-01-05", answers=[False])
        self.assertIsNone(seen["result"])
        self.assertEqual(seen["asked"], ["같은 업무가 이미 있습니다 · 그래도 등록할까요?"])
        accepted = self._drive("예산  보고", "2027/1/5", answers=[True])
        self.assertEqual(tuple(accepted["result"]), ("예산  보고", "2027-01-05"))

    def test_di07_a_different_deadline_or_title_does_not_ask(self):
        self.store.add_manual("예산 보고", "2027-01-05")
        for title, due in (("예산 보고", "2027-01-06"), ("예산 보고서", "2027-01-05"), ("예산 보고", "")):
            seen = self._drive(title, due)
            self.assertEqual(seen["asked"], [], (title, due))
            self.assertIsNotNone(seen["result"])

    def test_di07_two_tasks_without_deadline_are_duplicates(self):
        self.store.add_manual("마감 없는 일")
        seen = self._drive("마감 없는 일", "", answers=[False])
        self.assertEqual(seen["asked"], ["같은 업무가 이미 있습니다 · 그래도 등록할까요?"])

    # DI-08 -----------------------------------------------------------------------------------------------------
    def _save(self, task_id, **changes):
        original = next(t for t in self.store.tasks() if t["id"] == task_id)
        plan = operations.task_plan(self.store, task_id)
        details = {"internal_due": "", "due_time": plan.get("due_time") or "", "condition": plan.get("condition", ""),
                   "completion_check": plan.get("completion_check", ""), "priority": 0, "lead_days": 0,
                   "anchor_task": None, "anchor_event": None, **changes}
        return operations.save_details(self.store, original, original["title"], original["due"] or "", details,
                                       original["category"], original["recheck_date"], original["reminder_utc"])

    def test_di08_memo_is_saved_shown_searched_and_undone(self):
        task = self.store.add_manual("행사 준비", "2027-01-05")
        self.assertEqual(next(t for t in self.store.tasks() if t["id"] == task)["memo"], None)
        transaction = self._save(task, memo="담당자 김OO\n연락처 확인")
        self.assertIsNotNone(transaction)
        self.assertEqual(next(t for t in self.store.tasks() if t["id"] == task)["memo"], "담당자 김OO\n연락처 확인")
        hits = self.plan.search("연락처")
        self.assertIn(task, [row["id"] for row in hits if row["kind"] == "업무"])
        self.assertTrue(all(row["detail"].endswith("· 메모에서 찾음") for row in hits if row["kind"] == "업무" and row["id"] == task))
        by_title = [row for row in self.plan.search("행사") if row["kind"] == "업무" and row["id"] == task]
        self.assertTrue(by_title and not any("메모에서" in row["detail"] for row in by_title))
        from schedule_helper.command_store import CommandService
        commands = CommandService(self.store)
        self.assertIn("메모 추가", next(row for row in commands.task_change_history() if row["transaction"] == transaction)["event"])
        again = self._save(task, memo="담당자 김OO\n연락처 확인")
        self.assertIsNone(again)
        changed = self._save(task, memo="바뀐 메모")
        self.assertIn("메모 변경", next(row for row in commands.task_change_history() if row["transaction"] == changed)["event"])
        self.assertEqual(commands.restore_transaction(changed), 1)
        self.assertEqual(next(t for t in self.store.tasks() if t["id"] == task)["memo"], "담당자 김OO\n연락처 확인")
        self._save(task, memo="")
        self.assertIsNone(next(t for t in self.store.tasks() if t["id"] == task)["memo"])

    def test_di08_memo_limit_is_2000(self):
        task = self.store.add_manual("긴 메모")
        self._save(task, memo="가" * 2000)
        with self.assertRaises(operations.FieldError) as raised:
            self._save(task, memo="가" * 2001)
        self.assertEqual(raised.exception.field, "memo")

    def test_di08_detail_form_has_a_memo_box_and_card_tooltips_carry_it(self):
        from schedule_helper.qt_details import show_task
        task = self.store.add_manual("행사 준비", "2026-12-09")
        self._save(task, memo="첫 줄\n둘째 줄")
        window = self.workspace()
        window.navigate("업무 진행판")
        rows = window._dashboard_board_rows["할 일"]
        tip = rows.item(0).toolTip()
        self.assertIn("메모", tip)
        self.assertIn("첫 줄", tip)
        row = next(t for t in self.store.tasks() if t["id"] == task)
        seen = {}

        def look():
            box = QApplication.activeModalWidget()
            memo = box.findChild(QPlainTextEdit, "task.detail.memo")
            if memo is None:  # the form has no memo box
                box.reject()
                return
            seen["text"] = memo.toPlainText()
            memo.setPlainText("바꾼 메모")
            from PySide6.QtWidgets import QPushButton
            next(b for b in box.findChildren(QPushButton) if b.text() in ("저장", "변경 저장")).click()
        QTimer.singleShot(0, look)
        show_task(window, self.store, row)
        self.assertEqual(seen.get("text"),"첫 줄\n둘째 줄")
        self.assertEqual(next(t for t in self.store.tasks() if t["id"] == task)["memo"], "바꾼 메모")

    def test_di08_the_floating_panel_card_tooltip_carries_the_memo(self):
        from PySide6.QtWidgets import QFrame
        from schedule_helper.overlay_placement import ScreenInfo
        from schedule_helper.qt_overlay import OverlayController
        task = self.store.add_manual("행사 준비", "2026-12-09")
        self._save(task, memo="패널에서도 보임")
        screen = ScreenInfo("\\\\.\\DISPLAY1", (0, 0, 1920, 1080), (0, 0, 1920, 1040), 1.0, True)
        overlay = OverlayController(lambda: None, lambda: None, lambda _: None, settings=self.store, screens=lambda: [screen])
        self.addCleanup(overlay.close)
        overlay.show()
        overlay.update(self.store.tasks())
        self.app.processEvents()
        cards = overlay.body.findChildren(QFrame, "taskCard")
        self.assertEqual(len(cards), 1)
        self.assertIn("패널에서도 보임", cards[0].toolTip())

    def test_di08_memo_survives_reset_and_deletion(self):
        task = self.store.add_manual("지울 업무")
        self._save(task, memo="남는 메모")
        from schedule_helper import workspace_reset
        counts = workspace_reset.examine(self.store._connection, batch_id=None)
        with self.store._write() as db:
            workspace_reset.clear(db, counts, batch_id=None)
        self.assertEqual(self.store._connection.execute("SELECT COUNT(*) FROM task_memo").fetchone()[0], 0)
        deleted = self.store.add_manual("삭제 시험")
        self._save(deleted, memo="사라질 메모")
        with self.store._write() as db:
            db.execute("DELETE FROM tasks WHERE id=?", (deleted,))
        self.assertEqual(self.store._connection.execute("SELECT COUNT(*) FROM task_memo").fetchone()[0], 0)

    # DI-09 -----------------------------------------------------------------------------------------------------
    def test_di09_calendar_chip_stripe_uses_the_category_colour(self):
        with_category = self.store.add_manual("교무 업무", "2026-12-09", category="교무")
        plain = self.store.add_manual("구분 없는 업무", "2026-12-09")
        window = self.workspace()
        window.navigate("달력")
        cell = self.cells(window)[date(2026, 12, 9)]
        self.assertEqual(cell._category("마감", with_category), ("교무", "#2F6FB5"))
        self.assertEqual(cell._category("마감", plain), ("", None))
        self.assertIn("구분 교무", cell.accessibleDescription())
        pixmap = cell.grab()
        image = pixmap.toImage()
        stripe = [image.pixelColor(7, y).name() for y in range(20, min(image.height(), 60))]
        self.assertIn("#2f6fb5", stripe)

    def test_di09_legend_is_a_tooltip_on_the_category_chooser(self):
        from schedule_helper.qt_board import category_legend
        text = category_legend(self.store.categories())
        self.assertIn("왼쪽", text)
        self.assertIn("교무", text)
        self.assertIn("#2F6FB5", text)

    # DI-10 -----------------------------------------------------------------------------------------------------
    def test_di10_cards_and_day_lines_drop_the_internal_source_word(self):
        self.add("직접 만든 업무", "2026-12-09")
        window = self.workspace()
        window.navigate("업무 진행판")
        text = " ".join(window._dashboard_board_rows["할 일"].item(i).text() for i in range(window._dashboard_board_rows["할 일"].count()))
        self.assertNotIn("사용자 지정", text)
        window.day(date(2026, 12, 9))
        self.assertNotIn("사용자 지정", " ".join(self.row_text(i) for i in self.rows(window)))

    # DI-11 -----------------------------------------------------------------------------------------------------
    def test_di11_a_chosen_day_gets_a_today_button_and_a_midnight_notice(self):
        window = self.workspace()
        window.day(date(2026, 12, 10))
        self.assertTrue(window.current.isVisibleTo(window))
        self.assertEqual(window.current.text(), "오늘")
        self.assertFalse(window.day_notice.isVisibleTo(window))
        self.clock = datetime(2026, 12, 8, 0, 0, 20, tzinfo=KST)
        window.refresh()
        self.assertTrue(window.day_notice.isVisibleTo(window))
        self.assertEqual(window.day_notice.text(), "오늘이 바뀌었습니다 · 오늘로 이동")
        self.assertEqual(window.title.text(), "12/10(목) 업무")
        window.day_notice.click()
        self.assertEqual(window.selected_day, date(2026, 12, 8))
        self.assertEqual(window.title.text(), "12/8(화) 업무")
        self.assertFalse(window.day_notice.isVisibleTo(window))

    def test_di11_the_today_button_works_and_a_following_list_needs_no_notice(self):
        window = self.workspace()
        window.day(date(2026, 12, 10))
        window.current.click()
        self.assertEqual(window.selected_day, date(2026, 12, 7))
        self.clock = datetime(2026, 12, 8, 0, 0, 20, tzinfo=KST)
        window.refresh()
        self.assertEqual(window.selected_day, date(2026, 12, 8))
        self.assertFalse(window.day_notice.isVisibleTo(window))

    def test_di11_the_chosen_day_survives_a_refresh_on_the_same_day(self):
        window = self.workspace()
        window.navigate("일자별 업무")
        window.day(date(2026, 12, 10))
        window.refresh()
        self.assertEqual(window.selected_day, date(2026, 12, 10))
