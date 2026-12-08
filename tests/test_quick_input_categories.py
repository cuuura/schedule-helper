import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import patch

from schedule_helper.claude import ClaudeError, MAX_INPUT_CHARS, build_source_prompt, parse_receipt

try:
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QCheckBox, QDialogButtonBox, QMessageBox
except ImportError:
    QApplication = None

ORIGINAL = "교무 · 교육 결과 보고"
EVIDENCE = "교무 · 교육 결과 보고"
TITLE = "교육 결과 보고서 제출"
CORE = {"title": TITLE, "due_date": None, "date_status": "none", "date_evidence": None}


class CategoryEnvelopeTests(unittest.TestCase):
    def test_optional_categories_remain_separate_and_bounded(self):
        body = build_source_prompt("검토해 주세요.", ["x" * 41850], ["교무", *(f"{i}·" * 30 for i in range(40))])
        payload = json.loads(body)
        self.assertEqual(payload["materials"], ["x" * 41850])
        self.assertEqual(payload["candidate_categories"][0], "교무")
        self.assertLess(len(payload["candidate_categories"]), 32)
        self.assertLessEqual(len(body), MAX_INPUT_CHARS)
        self.assertNotIn("candidate_categories", json.loads(build_source_prompt("", ["원본 자료"])))

    def test_response_requires_category_and_evidence_pair(self):
        for extra in ({"category": "교무"}, {"category_evidence": EVIDENCE}, {"category": "", "category_evidence": EVIDENCE}):
            with self.subTest(extra=extra), self.assertRaises(ClaudeError):
                parse_receipt(json.dumps({"tasks": [dict(CORE, **extra)]}))
        self.assertEqual(parse_receipt(json.dumps({"tasks": [CORE]}))["tasks"][0], CORE)
        quote = parse_receipt(json.dumps({"tasks": [dict(CORE, category="교무", category_evidence="교무 ·\n교육 결과 보고")]}))
        self.assertEqual(quote["tasks"][0]["category_evidence"], EVIDENCE)


if __name__ == "__main__":
    unittest.main()
