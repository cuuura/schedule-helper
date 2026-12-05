from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.desktop_timing import KST
from schedule_helper.planning import PlanningStore


class ReferenceNoticeTests(TestCase):
    def test_academic_and_briefing_are_opt_in_and_delivered_once_after_reopening(self):
        from schedule_helper.reference_notices import set_notice, claim_notices
        now = datetime(2027, 3, 2, 9, 0, tzinfo=KST)
        with TemporaryDirectory() as temp:
            path = Path(temp)/"tasks.db"
            with DesktopStore(path) as store:
                PlanningStore(store).import_annual("개강\t2027-03-02", True)
                self.assertEqual(claim_notices(store, now), [])
                set_notice(store, "브리핑", None, None, "09:00")
                set_notice(store, "학사", "개강", "2027-03-02", "09:00")
                self.assertEqual(len(claim_notices(store, now)), 2)
                self.assertEqual(store.tasks(), [])
            with DesktopStore(path) as reopened:
                self.assertEqual(claim_notices(reopened, now), [])
