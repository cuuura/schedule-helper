"""Exercise the three general-settings controls across every pair of choices."""
import json
from contextlib import contextmanager
from itertools import combinations, product
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import patch

try:
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLineEdit, QRadioButton
except ImportError:
    QApplication = None


AXES = ("알림 강도", "패널 표시 방식", "패널에 표시할 업무")
LEVELS = (range(4), range(3), range(4))
# A Latin square over four values; fold the fourth option away for the three-choice control.
# This meets the 4×4 lower bound of 16 rows.
CASES = tuple((notice, (notice ^ content) % 3, content) for notice, content in product(range(4), repeat=2))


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

    def test_controls_persist_after_restart(self):
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.desktop_timing import MODES, NotificationPreferences, read_workday_calendar
        from schedule_helper.overlay_placement import OverlaySettings, select_tasks
        from schedule_helper.qt_preferences import PreferencesPanel

        date = "2030-12-31"
        tasks = ((1, "마감", date, "할 일", 0), (2, "중요", "", "할 일", 1),
                 *((index, "일반 업무", "", "할 일", 0) for index in range(3, 10)))
        visible_ids = [{1}, set(range(1, 10)), {1, 2}, set(range(1, 7))]

        with TemporaryDirectory() as directory:
            for number, values in enumerate(CASES):
                with self.subTest(values=values):
                    notice, placement, content = values
                    path = Path(directory) / f"case-{number}.sqlite"
                    with DesktopStore(path) as store, self.widget_lifetime(PreferencesPanel(store, lambda: None)) as panel:
                        fields = self.fields(panel)
                        self.assertEqual(tuple(map(len, fields)), tuple(map(len, LEVELS)))
                        for field, selected in zip(fields, values):
                            field[selected].click()
                        clock = next(field for field in panel.findChildren(QLineEdit)
                                     if field.accessibleName() == "근무 종료 시각")
                        clock.setText("17:30")
                        clock.editingFinished.emit()
                    with DesktopStore(path) as store, self.widget_lifetime(PreferencesPanel(store, lambda: None)) as panel:
                        self.assertEqual(tuple(next(i for i, option in enumerate(field) if option.isChecked())
                                               for field in self.fields(panel)), values)
                        settings = OverlaySettings.read(store)
                        self.assertEqual((settings.placement, settings.content), (placement, content))
                        self.assertEqual(NotificationPreferences(store).mode({"id": 1}), MODES[notice])
                        selected = select_tasks(tasks, settings.content, lambda due, _status: 1 if due else 4)
                        self.assertEqual({row[0] for row in selected}, visible_ids[content])
                        self.assertEqual(read_workday_calendar(store).normal_end.isoformat(timespec="minutes"), "17:30")
