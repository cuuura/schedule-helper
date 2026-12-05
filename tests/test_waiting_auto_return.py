from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import PlanningStore


class WaitingAutoReturnTests(TestCase):
    def test_timed_wait_reopens_only_its_original_active_task_after_restart(self):
        with TemporaryDirectory() as root:
            path = Path(root)/"wait.db"
            with DesktopStore(path) as store:
                timed, reply = [store.add_manual(name, "2027-02-01") for name in ("자료 열람", "회신 확인")]
                store.set_status(timed, "하는 중")
                planner = PlanningStore(store)
                for ident in (timed, reply):
                    planner.set_waiting(ident, date(2027, 1, 31), recheck_time="10:30",
                                        auto_return=ident == timed)
            with DesktopStore(path) as store:
                planner = PlanningStore(store)
                planner.refresh_today(datetime(2027, 1, 31, 10, 29))
                self.assertEqual({row["status"] for row in store.tasks()}, {"기다리는 중"})
                planner.refresh_today(datetime(2027, 1, 31, 10, 30))
                planner.refresh_today(datetime(2027, 1, 31, 10, 31))
                rows = {row["id"]:row for row in store.tasks()}
                self.assertEqual(rows[timed]["status"], "하는 중")
                self.assertEqual(rows[timed]["due"], "2027-02-01")
                self.assertEqual(rows[reply]["status"], "기다리는 중")
