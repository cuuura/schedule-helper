import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from schedule_helper.claude import ClaudeError, parse_receipt
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.operations import task_plan
from subscription_probe import load_fixtures, measure

DUE = "2028-02-29"
QUOTE = "2028년 2월 29일 15:30까지"
CONDITION = "변경된 부서만 기한 내 도착한 원본 제출"
SOURCE = f"안전 점검표를 {QUOTE} 제출합니다. {CONDITION}."
LEGACY = Path(__file__).with_name("fixtures") / "csharp-v071.sqlite3.gz"


def proposal(**updates):
    return dict({
        "title": "안전 점검표 제출", "due_date": DUE, "date_status": "explicit", "date_evidence": QUOTE,
        "due_time": "15:30", "due_time_evidence": QUOTE, "condition": CONDITION,
    }, **updates)


class DeadlineDetailsTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "db.sqlite3"

    def _receipt(self, store, source, tasks=None, images=(), *, memo="", documents=()):
        identifier = store.create_source(source, images, memo, documents=documents)
        self.assertTrue(store.save_receipt(identifier, json.dumps({"tasks": tasks or [proposal()]}), 0))
        self.assertEqual(store.replay_receipt(identifier), "applied")
        return identifier

    def test_strict_contract_and_field_pairing(self):
        for invalid in (
            proposal(due_time="25:00"),
            proposal(due_time="3:30"),
            proposal(due_time_evidence=None),
            proposal(due_time=None),
            proposal(date_status="inferred"),
            proposal(unsupported_extra="bad schema"),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ClaudeError):
                parse_receipt(json.dumps({"tasks": [invalid]}))
        parsed = parse_receipt(json.dumps({"tasks": [proposal()]}))["tasks"][0]
        self.assertEqual(parsed["due_time"], "15:30")
        self.assertEqual(parsed["condition"], CONDITION)

    def test_lazy_extension_is_atomic_on_legacy_database(self):
        original = gzip.decompress(LEGACY.read_bytes())
        self.path.write_bytes(original)
        with DesktopStore(self.path) as store:
            self.assertIsNone(store.migration_backup)
            self.assertIsNone(store._connection.execute(
                "SELECT 1 FROM sqlite_master WHERE name='ai_registration_deadline_details'"
            ).fetchone())
        self.assertEqual(self.path.read_bytes(), original)
        with DesktopStore(self.path) as store:
            identifier = self._receipt(store, SOURCE)
        with DesktopStore(self.path) as store:
            item = store.source(identifier)["proposals"][0]
            self.assertTrue(item["time_grounded"] and item["condition_grounded"])
            self.assertEqual(store.source(1)["proposals"][0]["title"], "시설 점검표 제출")
            self.assertNotIn("due_time", store.source(1)["proposals"][0])
            with self.assertRaises(ValueError):
                store.approve(identifier, [0])
            with self.assertRaises(ValueError):
                store.approve(identifier, [0], confirmed_details={0: ("16:30", CONDITION)})
            with self.assertRaises(ValueError):
                store.approve(identifier, [0], {0: "2028-03-01"}, confirmed_details={0: ("15:30", CONDITION)})
            self.assertEqual(store.approve(identifier, [0], confirmed_details={0: ("15:30", CONDITION)}), 1)
            self.assertEqual(store.approve(identifier, [0], confirmed_details={0: ("15:30", CONDITION)}), 0)
            settings = task_plan(store, store.tasks()[-1]["id"])
            self.assertEqual((settings["due_time"], settings["condition"]), ("15:30", CONDITION))

    def test_unsupported_clock_and_memo_quote_withheld_but_review_remains(self):
        with DesktopStore(self.path) as store:
            identifier = self._receipt(store, "본문에 날짜만 있습니다.", memo=SOURCE)
            item = store.source(identifier)["proposals"][0]
            self.assertTrue(item["details_need_review"])
            self.assertIsNone(item["due_time"])
            self.assertIsNone(item["condition"])
            with self.assertRaises(ValueError):
                store.approve(identifier, [0])
            self.assertEqual(store.approve(identifier, [0], {0: None}), 1)
            plan = task_plan(store, store.tasks()[0]["id"])
            self.assertIsNone(plan["due_time"])
            self.assertEqual(plan["condition"], "")
            for evidence in (
                "2028년 2월 29일 17:00까지",
                "2028년 2월 28일 15:30까지",
                "2028년 2월 29일 UTC 15:30까지",
                "2028년 2월 29일 15:30-06:00까지",
                "2028년 2월 29일 15:30부터 제출",
                "2028년 2월 29일 15:30 그리고 16:00까지",
                "행사는 2028년 2월 29일 15:30에 시작합니다.",
            ):
                invalid = self._receipt(store, evidence, [proposal(due_time_evidence=evidence, condition=None)])
                self.assertIsNone(store.source(invalid)["proposals"][0]["due_time"])

    def test_image_cannot_gain_confirmed_clock_without_exact_review(self):
        with DesktopStore(self.path) as store:
            png = b"\x89PNG\r\n\x1a\nfixture"
            identifier = self._receipt(store, "", images=[("image/png", png)])
            item = store.source(identifier)["proposals"][0]
            self.assertEqual(item["due_time"], "15:30")
            self.assertFalse(item["time_grounded"])
            self.assertFalse(item["condition_grounded"])
            with self.assertRaises(ValueError):
                store.approve(identifier, [0])
            self.assertEqual(store.approve(identifier, [0], {0: DUE}, confirmed_details={0: (None, CONDITION)}), 1)
            settings = task_plan(store, store.tasks()[0]["id"])
            self.assertIsNone(settings["due_time"])
            self.assertEqual(settings["condition"], CONDITION)

    def test_review_batch_rolls_back_when_second_confirmation_is_missing(self):
        with DesktopStore(self.path) as store:
            identifier = self._receipt(store, SOURCE, [proposal(), proposal(title="별도 업무")])
            with self.assertRaises(ValueError):
                store.approve(identifier, [0, 1], confirmed_details={0: ("15:30", CONDITION)})
            self.assertEqual(store.tasks(), [])
            self.assertTrue(all(not row["approved"] for row in store.source(identifier)["proposals"]))

    def test_probe_checks_fixed_clock_and_condition_evidence(self):
        text_cases, image_cases = load_fixtures()
        report = measure(text_cases, image_cases)
        self.assertEqual(report["deadline_details"]["explicit_times"]["correct"], 9)
        conditions = report["deadline_details"]["grounded_condition_phrases"]
        self.assertEqual((conditions["correct"], conditions["total"], conditions["missing"]), (8, 13, 5))
        self.assertEqual(report["source_cases_attempted"], 0)


if __name__ == "__main__":
    unittest.main()
