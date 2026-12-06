"""Exercise the four general-settings controls across every pair of choices."""
import json
from contextlib import contextmanager
from itertools import combinations, product
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import patch

try:
    from PySide6.QtCore import QCoreApplication, QEvent, QTime
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QCheckBox, QPushButton, QRadioButton, QTimeEdit
except ImportError:
    QApplication = None


AXES = ("알림 강도", "패널 표시 방식", "패널에 표시할 업무", "AI 등록·대화 처리 방식")
LEVELS = (range(4), range(3), range(4), range(3))
# Two orthogonal Latin squares over four values; fold the fourth option away
# for the two three-choice controls. This meets the 4×4 lower bound of 16 rows.
TIMES_TWO = (0, 2, 3, 1)
CASES = tuple((notice, (notice ^ content) % 3, content, (notice ^ TIMES_TWO[content]) % 3)
              for notice, content in product(range(4), repeat=2))


class PairwiseCoverageTests(unittest.TestCase):
    def test_every_pair_of_choices_is_exercised_in_sixteen_cases(self):
        self.assertEqual(len(CASES), 16)
        for a, b in combinations(range(len(AXES)), 2):
            with self.subTest(pair=(AXES[a], AXES[b])):
                self.assertEqual({(row[a], row[b]) for row in CASES}, set(product(LEVELS[a], LEVELS[b])))


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class PreferencesIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["settings-pairs", "-platform", "offscreen"])

    @staticmethod
    def fields(panel):
        radios = panel.findChildren(QRadioButton)
        return tuple([widget for widget in radios if widget.property("preset") == name] for name in AXES)

    @staticmethod
    @contextmanager
    def widget_lifetime(widget):
        try:
            yield widget
        finally:
            widget.close()
            widget.deleteLater()
            QCoreApplication.sendPostedEvents(widget, QEvent.Type.DeferredDelete)

    def test_controls_persist_and_drive_the_review_after_restart(self):
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.desktop_timing import MODES, NotificationPreferences, read_workday_calendar
        from schedule_helper.overlay_placement import OverlaySettings, select_tasks
        from schedule_helper.qt_input import QuickInput
        from schedule_helper.qt_preferences import PreferencesPanel

        dated, undated, ambiguous = "결과보고서 제출", "회의록 작성", "최종본 점검"
        date = "2030-12-31"
        examples = (
            (f"{dated} 마감 {date}\n{ambiguous} 기한은 추후 안내합니다.", [
                dict(title=dated, due_date=date, date_status="explicit", date_evidence=f"마감 {date}"),
                dict(title=ambiguous, due_date=date, date_status="inferred", date_evidence="추후 안내"),
            ]),
            (f"{undated} · 기한 없음", [
                dict(title=undated, due_date=None, date_status="none", date_evidence=None),
            ]),
        )
        tasks = ((1, "마감", date, "할 일", 0), (2, "중요", "", "할 일", 1),
                 *((index, "일반 업무", "", "할 일", 0) for index in range(3, 10)))
        visible_ids = [{1}, set(range(1, 10)), {1, 2}, set(range(1, 7))]

        with TemporaryDirectory() as directory, patch("schedule_helper.qt_input.session_block_reason", return_value=None):
            for number, values in enumerate(CASES):
                with self.subTest(values=values):
                    notice, placement, content, review = values
                    path = Path(directory) / f"case-{number}.sqlite"
                    with DesktopStore(path) as store, self.widget_lifetime(PreferencesPanel(store, lambda: None)) as panel:
                        fields = self.fields(panel)
                        self.assertEqual(tuple(map(len, fields)), tuple(map(len, LEVELS)))
                        for field, selected in zip(fields, values):
                            field[selected].click()
                        clock = next(field for field in panel.findChildren(QTimeEdit)
                                     if field.accessibleName() == "근무 종료 시각")
                        controls = clock.parentWidget()
                        controls.findChild(QCheckBox).setChecked(True)
                        clock.setTime(QTime(17, 30))
                        controls.findChild(QPushButton).click()
                    with DesktopStore(path) as store, self.widget_lifetime(PreferencesPanel(store, lambda: None)) as panel:
                        store.set_setting("ai_engine", "claude-code")
                        self.assertEqual(tuple(next(i for i, option in enumerate(field) if option.isChecked())
                                               for field in self.fields(panel)), values)
                        settings = OverlaySettings.read(store)
                        self.assertEqual((settings.placement, settings.content), (placement, content))
                        self.assertEqual(NotificationPreferences(store).mode({"id": 1}), MODES[notice])
                        selected = select_tasks(tasks, settings.content, lambda due, _status: 1 if due else 4)
                        self.assertEqual({row[0] for row in selected}, visible_ids[content])
                        self.assertEqual(read_workday_calendar(store).normal_end.isoformat(timespec="minutes"), "17:30")
                        waiting = set()
                        for original, proposals in examples:
                            source = store.create_source(original)
                            raw = json.dumps({"tasks": proposals}, ensure_ascii=False)
                            with self.widget_lifetime(QuickInput(
                                store, source_id=source, analyze=lambda *_a, **_kw: raw,
                            )) as popup:
                                popup.analyze_button.click()
                                deadline = monotonic() + 3
                                while popup.attempt is not None and monotonic() < deadline:
                                    QTest.qWait(5)
                                self.assertIsNone(popup.attempt)
                            waiting.update(item["title"] for item in store.source(source)["proposals"] if not item["approved"])
                        expected = [[], [dated, undated], [dated]][review]
                        self.assertEqual([task["title"] for task in store.tasks()], expected)
                        self.assertEqual(waiting, {dated, undated, ambiguous} - set(expected))
