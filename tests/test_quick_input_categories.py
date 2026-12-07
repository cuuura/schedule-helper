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


@unittest.skipIf(QApplication is None, "Qt test requires PySide6")
class CategoryReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["schedule-category-test", "-platform", "offscreen"])

    def wait(self, predicate):
        end = monotonic() + 5
        while not predicate() and monotonic() < end:
            QTest.qWait(10)
        self.assertTrue(predicate(), "The analysis result did not reach the review UI.")

    def test_category_only_written_when_user_selects_it_and_filter_reminder_read_it(self):
        from schedule_helper.desktop import Workspace
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.desktop_timing import MODES, NotificationPreferences
        from schedule_helper.qt_input import QuickInput

        with TemporaryDirectory() as directory, DesktopStore(Path(directory) / "category.sqlite3") as store:
            store.set_setting("ai_engine", "claude-code")
            store.set_setting("notification_category:교무", "3")
            store.add_manual("외부 전송 대상이 아닌 기존 업무 제목")
            for wants_category in (True, False):
                with self.subTest(wants_category=wants_category):
                    transmitted = []

                    def engine(text, images, *, cancel):
                        transmitted.append(json.loads(text))
                        return json.dumps({"tasks": [dict(CORE, category="교무", category_evidence=EVIDENCE)]},
                                          ensure_ascii=False)

                    source = store.create_source(ORIGINAL)
                    # The saved source was received on the following calendar day in Korea.
                    store._connection.execute("UPDATE ai_registration_requests SET created_utc=? WHERE id=?",
                                              ("2030-03-03T15:05:00Z", source))
                    dialog = QuickInput(store, source_id=source, analyze=engine)
                    dialog.show()
                    self.app.processEvents()
                    self.assertTrue(dialog.include_analysis_context.isChecked())  # default on and remembered (CH-12)
                    dialog.include_analysis_context.setChecked(True)
                    self.assertIn("기존 분류 이름", dialog.message.text())
                    QTest.mouseClick(dialog.analyze_button, Qt.MouseButton.LeftButton)
                    self.wait(lambda: dialog.attempt is None)
                    self.assertEqual(transmitted, [{"user_instruction": "", "materials": [ORIGINAL],
                                                    "reference_day_kst": "2030-03-04",
                                                    "candidate_categories": ["학사/학생/교무", "사업/예산", "시설/서무", "교무"]}])
                    self.assertEqual(dialog.results.count(), 1)
                    self.assertIn("분류 제안 · 교무 · 본문 일치", dialog.results.item(0).text())
                    self.assertIn(EVIDENCE, dialog.results.item(0).text())
                    dialog.results.item(0).setCheckState(Qt.CheckState.Checked)
                    observed = []

                    def review_modal():
                        active = self.app.activeModalWidget()
                        if active is None:
                            return
                        choices = active.findChildren(QCheckBox)
                        observed.append((active.windowTitle(), [control.text() for control in choices],
                                         [control.isChecked() for control in choices]))
                        if len(choices) != 1:
                            active.reject()
                            return
                        if wants_category:
                            choices[0].setChecked(True)
                        active.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()

                    timer = QTimer(dialog, singleShot=True)
                    timer.timeout.connect(review_modal)
                    try:
                        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                            timer.start(20)
                            dialog.approve()
                    finally:
                        timer.stop()
                        dialog.close()
                    self.assertEqual(observed, [("업무 분류 확인", ["분류 교무 사용"], [False])])
                    registered = [task for task in store.tasks() if task["title"] == TITLE][-1]
                    self.assertEqual(registered["category"], "교무" if wants_category else "")
                    self.assertEqual(NotificationPreferences(store).mode(registered),
                                     MODES[3] if wants_category else "normal")
            workspace = Workspace(store)
            try:
                workspace.refresh()
                self.assertGreaterEqual(workspace.category.findData("교무"), 0)
            finally:
                workspace.close()


if __name__ == "__main__":
    unittest.main()
