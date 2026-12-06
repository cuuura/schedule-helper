import os
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipIf

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QLineEdit, QPushButton
    from schedule_helper.qt_details import show_task
except ImportError:
    QApplication = None

from schedule_helper.command_store import CommandService
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.operations import save_details
from schedule_helper.planning import PlanningStore
from schedule_helper.waiting import WAIT_MODES, auto_return_enabled

DETAILS = dict(condition="", completion_check="", priority=0, lead_days=0)


def mode(store, ident):
    return auto_return_enabled(store._connection, ident)


def edit(store, ident, **kw):
    task = next(t for t in store.tasks() if t["id"] == ident)
    args = dict(title=task["title"], due=task["due"], recheck=task["recheck_date"], recheck_time=task["recheck_time"],
                status=task["status"])
    args.update(kw)
    return save_details(store, task, args["title"], args["due"], DETAILS, "", args["recheck"], None,
                        status=args["status"], recheck_time=args["recheck_time"], auto_return=args.get("auto_return"))


class DetailWaitModeTests(TestCase):
    def setUp(self):
        self.root = TemporaryDirectory()
        self.path = Path(self.root.name) / "wait.db"
        self.store = DesktopStore(self.path)

    def tearDown(self):
        self.store.close()
        self.root.cleanup()

    def test_sn32_detail_sets_auto_return_and_it_returns_without_question(self):
        ident = self.store.add_manual("자료 열람", "2027-02-01")
        self.store.set_status(ident, "하는 중")
        edit(self.store, ident, status="기다리는 중", recheck="2027-01-31", recheck_time="10:30", auto_return=True)
        self.store.close()
        self.store = DesktopStore(self.path)
        row = self.store.tasks()[0]
        self.assertTrue(mode(self.store, ident))
        self.assertEqual(row["status"], "기다리는 중")
        planner = PlanningStore(self.store)
        planner.refresh_today(datetime(2027, 1, 31, 10, 29))
        self.assertEqual(self.store.tasks()[0]["status"], "기다리는 중")
        planner.refresh_today(datetime(2027, 1, 31, 10, 30))
        self.assertEqual(self.store.tasks()[0]["status"], "하는 중")
        self.assertEqual(planner.waiting_reviews(datetime(2027, 1, 31, 11, 0)), [])
        self.assertFalse(mode(self.store, ident))

    def test_sn33_existing_modes_survive_title_and_date_edits_and_undo_restores(self):
        auto, reply = [self.store.add_manual(n) for n in ("자동", "재확인")]
        planner = PlanningStore(self.store)
        planner.set_waiting(auto, date(2027, 1, 31), recheck_time="10:30", auto_return=True)
        planner.set_waiting(reply, date(2027, 1, 31), recheck_time="10:30")
        edit(self.store, auto, title="자동 수정")
        edit(self.store, reply, title="재확인 수정")
        edit(self.store, auto, recheck="2027-02-02")
        edit(self.store, reply, recheck="2027-02-02")
        self.assertTrue(mode(self.store, auto))
        self.assertFalse(mode(self.store, reply))
        transaction = edit(self.store, auto, auto_return=False)
        self.assertFalse(mode(self.store, auto))
        CommandService(self.store).restore_transaction(transaction)
        self.assertTrue(mode(self.store, auto))
        transaction = edit(self.store, reply, auto_return=True)
        self.assertTrue(mode(self.store, reply))
        CommandService(self.store).restore_transaction(transaction)
        self.assertFalse(mode(self.store, reply))

    def test_leaving_waiting_clears_auto_return(self):
        ident = self.store.add_manual("자동")
        PlanningStore(self.store).set_waiting(ident, date(2027, 1, 31), auto_return=True)
        transaction = edit(self.store, ident, status="하는 중")
        self.assertFalse(mode(self.store, ident))
        CommandService(self.store).restore_transaction(transaction)
        self.assertTrue(mode(self.store, ident))


@skipIf(QApplication is None, "PySide6 desktop dependency is unavailable")
class DetailWaitModeDialogTests(TestCase):
    def run_dialog(self, store, ident, act):
        app = QApplication.instance() or QApplication([])
        seen = {}

        def drive():
            dialog = next(w for w in app.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible())
            combo = next(c for c in dialog.findChildren(QComboBox) if c.accessibleName() == "대기 방식")
            try:
                act(dialog, combo, seen)
            except BaseException as error:
                seen["error"] = error
                dialog.reject()
        QTimer.singleShot(0, drive)
        show_task(None, store, next(t for t in store.tasks() if t["id"] == ident))
        if "error" in seen:
            raise seen["error"]
        return seen

    def test_dialog_shows_mode_only_while_waiting_and_saves_choice(self):
        with TemporaryDirectory() as root, DesktopStore(Path(root) / "d.db") as store:
            ident = store.add_manual("자료 열람")

            def act(dialog, combo, seen):
                status = next(c for c in dialog.findChildren(QComboBox) if c.findText("기다리는 중") >= 0)
                seen["hidden"] = not combo.isVisibleTo(dialog)
                self.assertEqual([combo.itemText(i) for i in range(combo.count())], list(WAIT_MODES))
                status.setCurrentText("기다리는 중")
                seen["shown"] = combo.isVisibleTo(dialog)
                combo.setCurrentIndex(1)
                next(e for e in dialog.findChildren(QLineEdit) if e.accessibleName() == "대기 재확인 날짜").setText("2027-01-31")
                next(b for b in dialog.findChildren(QPushButton) if b.text() == "변경 저장").click()
            seen = self.run_dialog(store, ident, act)
            self.assertTrue(seen["hidden"] and seen["shown"])
            self.assertTrue(mode(store, ident))

            def reopen(dialog, combo, seen):
                seen["index"] = combo.currentIndex()
                dialog.reject()
            self.assertEqual(self.run_dialog(store, ident, reopen)["index"], 1)
