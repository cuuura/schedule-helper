import test_desktop_timing as timing

# Use the normal scheduler, real SQLite dispatch ledger and injected presenter.
from unittest import TestCase


class GroupingModesTests(TestCase):
    def test_22_simultaneous_notifications_group_or_deliver_individually(self):
        for grouping, count in (("individual",22), ("combined",1), ("mixed",2)):  # AL-07: mixed sends the first at once, the 21 that follow as one group
            with self.subTest(grouping=grouping):
                case = timing.DesktopTimingTests()
                case.setUp()
                try:
                    case.store.set_setting("notification_grouping", grouping)
                    case.store.set_setting("notification_group_minutes","1")
                    for i in range(22):
                        case.add_reminder(f"공문 {i}",1)
                    case.tick()
                    case.tick(1)
                    case.tick(1)
                    for _ in range(24):
                        case.tick()
                    self.assertEqual(len(case.presenter.cards),count)
                    self.assertEqual(case.store._connection.execute("SELECT COUNT(*) FROM notification_dispatch WHERE state='delivered'").fetchone()[0],22)
                finally:
                    case.doCleanups()
