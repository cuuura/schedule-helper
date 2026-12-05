"""Synthetic unit tests for the offline scorer; these are not field measurements."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase, mock

from schedule_helper.field_quality import load_annotations, main, score_files, write_report


def task(title, day=None, status="none", clock=None):
    return dict(title=title, due_date=day, date_status=status, due_time=clock)


def reply(*tasks, document=None, reference=False):
    proposed = []
    for item in tasks:
        row = {key: item[key] for key in ("title", "due_date", "date_status")}
        row["date_evidence"] = item["due_date"]
        if item["due_time"] is not None:
            row.update(due_time=item["due_time"], due_time_evidence="제출 13:30까지")
        proposed.append(row)
    payload = dict(tasks=proposed)
    if document:
        payload["document"] = dict(document, evidence="내부 표본 식별 근거")
    if reference:
        payload["no_action_required"] = "내부 대조용 응답"
    return json.dumps(payload, ensure_ascii=False)


def notice(identifier, outcome="reference_only", tasks=(), document=None):
    return dict(id=identifier, expected=dict(outcome=outcome, tasks=list(tasks), document=document))


class FieldQualityTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        self.annotations = folder / "truth.json"
        self.receipts = folder / "recorded.json"
        self.output = folder / "summary.json"
        self.notices = [notice(f"PRIVATE-{index:02}") for index in range(50)]
        self.rows = {item["id"]: reply(reference=True) for item in self.notices}

    def save(self, *, provenance="real_redacted", second_run=False):
        self.annotations.write_text(json.dumps(dict(schema_version=1, provenance=provenance, notices=self.notices),
                                               ensure_ascii=False), encoding="utf-8")
        runs = [dict(engine="claude-code", version="2.1.332", source="recorded_cli", input_sha256="f" * 64,
                     receipts=[dict(id=identifier, response=raw) for identifier, raw in self.rows.items()])]
        if second_run:
            runs.append(dict(engine="codex", version="0.152.0-alpha.1", source="recorded_cli",
                             receipts=[dict(id="PRIVATE-00", response=reply(reference=True))]))
        self.receipts.write_text(json.dumps(dict(schema_version=1, runs=runs), ensure_ascii=False), encoding="utf-8")

    def set_case(self, index, outcome, expected, raw, document=None):
        identifier = self.notices[index]["id"]
        self.notices[index] = notice(identifier, outcome, expected, document)
        self.rows[identifier] = raw

    def test_scores_swapped_dates_as_false_and_separates_phantom_items_outcomes_and_identity(self):
        first, second = "2028-02-29", "2028-03-02"
        self.set_case(0, "tasks", [dict(task("성적표 초안", first, "explicit"), aliases=["성적표 1차"]),
                                   task("성적표 최종", second, "explicit")],
                      reply(task("성적표  1차", second, "explicit"), task("성적표 최종", first, "explicit"),
                            document=dict(number="다른번호", sender="Ａ 학사과", issued=None)),
                      dict(number="비식별-042", sender="A학사과", issued="2028-02-24"))
        self.set_case(1, "tasks", [task("실험실 확인", status="unreadable")],
                      reply(task("실험실 확인", first, "explicit"), task("존재하지 않는 결재", second, "explicit")))
        self.set_case(2, "unreadable", [], reply(task("존재하지 않는 제출", first, "explicit"),
                                                document=dict(number="환각-5", sender=None, issued=None)))
        self.set_case(3, "tasks", [task("기자재 점검", first, "explicit", "09:00")],
                      reply(task("기자재 점검", first, "explicit", "13:30")))
        self.set_case(4, "tasks", [task("회의 자료 재확인", first, "explicit")], reply(reference=True))
        self.set_case(5, "unreadable", [], reply())
        self.set_case(6, "reference_only", [], reply())
        self.set_case(7, "tasks", [task("안내문 배포", second, "explicit")],
                      reply(task("안내문 배포", second, "explicit")))
        self.save(second_run=True)
        with mock.patch("schedule_helper.claude.analyze_receipt", side_effect=AssertionError("must be offline")):
            report = score_files(self.annotations, self.receipts)
        self.assertEqual(report["field_measurement"], "minimum_met")
        claude, codex = report["groups"]
        self.assertEqual((claude["version"], codex["version"]), ("2.1.332", "0.152.0-alpha.1"))
        self.assertTrue(claude["meets_minimum"])
        self.assertFalse(codex["meets_minimum"])
        self.assertEqual(codex["coverage"]["missing"], 49)
        self.assertEqual(claude["items"], dict(expected=6, predicted=7, matched=5, missing=1, fabricated=2))
        self.assertEqual(claude["deadlines"], dict(expected=5, expected_with_clock=1, predicted=7, date_correct=2,
                                                   exact_correct=1, missing=1, wrong_date=2, wrong_detail=1,
                                                   false_claims=5, false_on_unreadable=2))
        self.assertEqual(claude["identity"]["number"]["wrong"], 1)
        self.assertEqual(claude["identity"]["number"]["fabricated"], 1)
        self.assertEqual(claude["identity"]["sender"]["correct"], 1)
        self.assertEqual(claude["identity"]["issued"]["missing"], 1)
        self.assertEqual(claude["outcomes"]["fabricated"], 2)
        self.assertEqual(claude["outcomes"]["missing"], 1)
        write_report(report, self.output)
        encoded = self.output.read_text(encoding="utf-8")
        for private in ("PRIVATE-", "2028-02-29", "성적표", "환각-5", "내부 대조용", "f" * 64):
            self.assertNotIn(private, encoded)
        with self.assertRaises(FileExistsError):
            write_report({}, self.output)
        self.assertEqual(json.loads(encoded), report)

    def test_missing_invalid_and_no_response_are_distinct_and_do_not_fake_coverage(self):
        self.rows["PRIVATE-01"] = None
        self.rows["PRIVATE-02"] = '{"tasks":[],"action":"DELETE_TASK"}'
        del self.rows["PRIVATE-03"]
        self.save()
        report = score_files(self.annotations, self.receipts)
        self.assertEqual(report["field_measurement"], "insufficient_recorded_responses")
        self.assertEqual(report["groups"][0]["coverage"], dict(notices=50, recorded=49, valid=47,
                                                              invalid=1, missing=1, no_response=1))
        self.assertEqual(report["groups"][0]["outcomes"]["missing"], 3)

    def test_rejects_synthetic_labels_duplicate_ids_and_ambiguous_item_aliases(self):
        self.save(provenance="synthetic_fixture")
        with self.assertRaisesRegex(ValueError, "비식별화한 실제 공문"):
            load_annotations(self.annotations)
        self.notices[-1]["id"] = self.notices[0]["id"]
        self.save()
        with self.assertRaisesRegex(ValueError, "고유|서로 다른"):
            load_annotations(self.annotations)
        self.notices[-1]["id"] = "PRIVATE-49"
        self.notices[0] = notice("PRIVATE-00", "tasks", [task("동일 이름"), dict(task("다른 업무"), aliases=["동일 이름"])])
        self.save()
        with self.assertRaisesRegex(ValueError, "별칭"):
            load_annotations(self.annotations)

    def test_cli_saves_only_aggregate_and_cancel_writes_nothing(self):
        self.save()
        cancel = Event()
        with self.assertRaises(InterruptedError):
            score_files(self.annotations, self.receipts, cancel=cancel, progress=lambda *_: cancel.set())
        self.assertFalse(self.output.exists())
        self.assertEqual(main(["--annotations", str(self.annotations), "--receipts", str(self.receipts),
                               "--output", str(self.output)]), 0)
        self.assertEqual(json.loads(self.output.read_bytes())["notices_total"], 50)
