"""Bundle A: the 검색 hint line (06) and one row per task and day in the 일자별 업무 list and the day popup (16)."""
import os
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from schedule_helper import desktop
from schedule_helper.desktop import SEARCH_HINT, Workspace
from schedule_helper.desktop_store import DesktopStore

from ui_ids import nav_action

OPEN = {"completed_utc": None, "status": "할 일", "due": "2026-12-11", "due_time": None, "deadline_source": "recurrence"}


class MergeTests(unittest.TestCase):
    def merge(self, entries, by_id=None):
        return Workspace._merge_day_entries(entries, by_id if by_id is not None else {1: OPEN, 2: OPEN})

    def test_same_task_same_day_is_one_row_with_every_kind(self):
        rows = self.merge([("마감", "주간 회의", 1), ("권장 착수", "주간 회의", 1), ("마감", "다른 일", 2)])
        self.assertEqual(rows, [(("마감", "권장 착수"), "주간 회의", 1), (("마감",), "다른 일", 2)])

    def test_entries_without_a_task_stay_separate(self):
        rows = self.merge([("반복 예정", "주간 회의", None), ("반복 예정", "주간 회의", None), ("학사", "개강", "academic:3")])
        self.assertEqual([r[0] for r in rows], [("반복 예정",), ("반복 예정",), ("학사",)])

    def test_repeated_kind_is_listed_once(self):
        self.assertEqual(self.merge([("권장 착수", "가", 1), ("권장 착수", "가", 1)])[0][0], ("권장 착수",))

    def test_note_has_only_the_badges_that_apply(self):
        note = Workspace._day_note_merged(("마감", "권장 착수"), dict(OPEN))
        self.assertTrue(note.startswith("[마감] "), note)
        self.assertIn("[착수]", note)
        self.assertTrue(note.endswith("[반복]"), note)
        self.assertNotIn("반복 규칙", note)
        plain = Workspace._day_note_merged(("마감", "권장 착수"), dict(OPEN, deadline_source="user"))
        self.assertNotIn("[반복]", plain)

    def test_finished_task_is_one_finished_row_without_the_start_badge(self):
        done = dict(OPEN, completed_utc="2026-12-10T00:00:00", status="끝남")
        note = Workspace._day_note_merged(("마감", "권장 착수"), done)
        self.assertTrue(note.startswith("끝남 · 마감"), note)
        self.assertNotIn("[착수]", note)
        self.assertEqual(note, Workspace._day_note("마감", done))

    def test_single_kind_keeps_the_old_note(self):
        self.assertEqual(Workspace._day_note_merged(("권장 착수",), dict(OPEN)), "권장 착수")


class HintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_hint_shows_only_while_the_search_box_has_text(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = DesktopStore(Path(directory.name) / "hint.db")
        self.addCleanup(store.close)
        store.add_manual("업무", desktop.today().isoformat())
        window = Workspace(store)
        window.clock.stop()
        window.resize(1240, 820)
        window.show()
        self.addCleanup(window.close)
        nav_action(window, "dashboard").trigger()
        self.app.processEvents()
        self.assertTrue(window.search_hint.isHidden())
        window.search.setText("업")
        self.app.processEvents()
        self.assertFalse(window.search_hint.isHidden())
        self.assertEqual(window.search_hint.text(), SEARCH_HINT)
        window.search.setText("")
        self.app.processEvents()
        self.assertTrue(window.search_hint.isHidden())


if __name__ == "__main__":
    unittest.main()
