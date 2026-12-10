"""Shared harness of the P4-P6 tests (test_academic_settings.py, test_academic_tab.py, test_academic_tasks.py).

Modal dialogs are replaced by functions that fill them in; nothing blocks.
"""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from views_support import *  # noqa: F401,F403

from PySide6.QtCore import QDate, QPoint
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QFileDialog, QMessageBox

from schedule_helper import academic_calendar as cal, academic_events as ae, academic_impact, qt_academic, qt_task_menu
from schedule_helper.academic_events import AcademicEvents
from schedule_helper.overlay_placement import ScreenInfo
from schedule_helper.qt_academic import AcademicSettings, EventDialog, PreparationDialog
from schedule_helper.qt_overlay import OverlayController

TODAY = date(2026, 12, 7)  # the views harness clock (a Monday)
S1 = ScreenInfo("\\\\.\\DISPLAY1", (0, 0, 1920, 1080), (0, 0, 1920, 1040), 1.0, True)
YES = QMessageBox.StandardButton.Yes
WINTER = {"title": "동기방학", "start": "2026-12-21", "end": "2027-02-28", "kind": "학기·방학"}
MIDTERM = {"title": "중간고사", "start": "2027-04-19", "end": "2027-04-23", "kind": "성적·시험"}
CLOSURE = {"title": "개교기념일", "start": "2027-05-25", "kind": "공휴일·휴업"}
ENROLL = {"title": "수강신청", "start": "2026-12-08", "end": "2026-12-09", "kind": "수강·등록"}


def event(ident, title, start, end=None, kind="학기·방학"):
    days = 1 if not end else (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    return {"id": ident, "title": title, "start": start, "end": end, "kind": kind, "days": days, "source_url": "", "memo": "",
            "origin": "agent", "edited": False}


class Base(QtBase):  # noqa: F405
    def seed(self, *items):
        service = AcademicEvents(self.store)
        service.add_many(list(items) or [WINTER, MIDTERM, CLOSURE, ENROLL], skip_holidays=False)
        return service

    def event_id(self, title):
        return next(item["id"] for item in AcademicEvents(self.store).events() if item["title"] == title)

    def temp_dir(self):
        folder = TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        return folder.name

    def fill_event_dialog(self, **fields):
        """Replace EventDialog.exec: set the given fields (title, start, end, kind, url, memo) and accept like the Save button."""
        def run(dialog):
            if "title" in fields:
                dialog.title_edit.setText(fields["title"])
            if "start" in fields:
                dialog.start.setDate(QDate(*map(int, fields["start"].split("-"))))
            if "end" in fields:
                dialog.period.setChecked(bool(fields["end"]))
                if fields["end"]:
                    dialog.end.setDate(QDate(*map(int, fields["end"].split("-"))))
            if "kind" in fields:
                dialog.kind.setCurrentIndex(dialog.kind.findData(fields["kind"]))
            if "url" in fields:
                dialog.url.setText(fields["url"])
            if "memo" in fields:
                dialog.memo.setPlainText(fields["memo"])
            dialog.accept()
            return 1 if dialog.result() else 0
        return mock.patch.object(EventDialog, "exec", run)

    def fill_prep_dialog(self, **fields):
        def run(dialog):
            if "title" in fields:
                dialog.title_edit.setText(fields["title"])
            if "edge" in fields:
                dialog.edge.setCurrentIndex(dialog.edge.findData(fields["edge"]))
            if "days" in fields:
                dialog.days.setValue(fields["days"])
            if "units" in fields:
                dialog.units.setCurrentIndex(dialog.units.findData(fields["units"]))
            if "direction" in fields:
                dialog.direction.setCurrentIndex(dialog.direction.findData(fields["direction"]))
            if "category" in fields:
                dialog.category.setCurrentIndex(dialog.category.findData(fields["category"]))
            if "importance" in fields:
                dialog.importance.setCurrentIndex(dialog.importance.findData(fields["importance"]))
            if "memo" in fields:
                dialog.memo.setPlainText(fields["memo"])
            self.seen_preview = dialog.preview.text()
            dialog.accept()
            return 1 if dialog.result() else 0
        return mock.patch.object(PreparationDialog, "exec", run)

    def yes(self):
        return mock.patch.object(QMessageBox, "question", lambda *a, **k: YES)

    def tab(self, window):
        window.navigate("학사 일정")
        window.refresh()
        self.app.processEvents()
        return window.academic_panel

    def titles(self, panel):
        return [item["title"] for item in panel.visible_events()]
