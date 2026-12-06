"""Source provenance for explicit proposals, independent of model confidence."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import patch

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.operations import apply_auto, resume_analyses, task_plan

try:
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialogButtonBox, QLineEdit, QMessageBox
except ImportError:
    QApplication = None


DUE = "2030-12-31"
TITLE = "최종본 제출"
IMAGE = Path(__file__).resolve().parents[1] / "poc2_fixtures" / "table.png"


def receipt(quote, *, title=TITLE, **details):
    return json.dumps({"tasks": [{
        "title": title, "due_date": DUE, "date_status": "explicit", "date_evidence": quote, **details,
    }]}, ensure_ascii=False)


class ExplicitDateGroundingTests(unittest.TestCase):
    def test_unsafe_dates_are_rechecked_after_restart_for_auto_and_manual_approval(self):
        cases = [
            ("최종본 제출 마감 2029-12-31", "마감 2029-12-31"),
            ("최종본 제출 마감 2029-12-31", "마감 2030-12-31"),
            ("최종본 제출 안내 시행일: 2030-12-31", "시행일: 2030-12-31"),
            ("최종본 제출 기존 마감 2030-12-31 취소", "마감 2030-12-31"),
            ("교재 시안 제출 마감 2030-12-31\n최종본 제출 기한은 추후 안내합니다.", "마감 2030-12-31"),
            ("교재 시안 제출 마감 2030-12-31, 최종본 제출 마감 2031-01-31", "마감 2030-12-31"),
            ("업무 | 제출기한\n시안 | 2028-01-04\n업무 | 공고일\n최종본 | 2030-12-31", "2030-12-31"),
            ("최종본 제출 안내", "마감 2030-12-31"),
        ]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "test.sqlite"
            pending = []
            with DesktopStore(path) as store:
                for index, (original, quote) in enumerate(cases):
                    source = store.create_source(original, memo=f"{TITLE} {quote}")
                    store.save_receipt(source, receipt(quote), review_mode=1)
                    # Exercise both already-reviewed legacy rows and pending receipts.
                    if index % 2:
                        self.assertEqual(store.replay_receipt(source), "applied")
                    pending.append(source)
            with DesktopStore(path) as store:
                resume_analyses(store)
                self.assertEqual(store.tasks(), [])
                for index, source in enumerate(pending):
                    with self.subTest(original=cases[index][0]):
                        proposal = store.source(source)["proposals"][0]
                        self.assertFalse(proposal["date_grounded"])
                        self.assertEqual(proposal["due_date"], DUE)
                        with self.assertRaisesRegex(ValueError, "마감일"):
                            store.approve(source, [0])
                        self.assertEqual(store.approve(source, [0], {0: None}), 1)
                self.assertTrue(all(task["due"] is None for task in store.tasks()))

    def test_notice_subject_can_qualify_the_same_named_deadline(self):
        from schedule_helper.deadline_evidence import date_grounded

        title = "연말 보존 상자 수량표 제출"
        heading = "제목: 연말 보존 상자 수량 조사"
        body = "보존 상자 수량표를 2030-12-31까지 제출하세요."
        def grounded(header, line):
            return date_grounded(DUE, DUE, [header + "\n" + line], title=title)

        self.assertTrue(grounded(heading, body))
        self.assertFalse(grounded("제목: 연말 휴가 안내", body))
        self.assertFalse(grounded(heading, "연초 " + body))
        self.assertFalse(grounded(heading, body.replace("수량표를", "수량표를 연초 기한인")))
        self.assertFalse(grounded(heading, "교재 시안을 2030-12-31까지 제출하세요."))

    def test_omitted_deadlines_require_review_after_restart(self):
        cases = ("최종본 제출\n마감 2027-12-15", "최종본 제출 기한은 12월 15일까지입니다.",
                 "최종본 제출은 다음 주 금요일까지입니다.", "최종본 제출: 12/15(화) 18:00",
                 "최종본 제출: 2027. 12. 15.(수) 18시", "최종본 제출 · 수신 후 3영업일 이내")
        reply = json.dumps({"tasks": [{"title": TITLE, "due_date": None, "date_status": "none",
                                      "date_evidence": None}]}, ensure_ascii=False)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "omitted.sqlite"
            with DesktopStore(path) as store:
                store.set_setting("command_review_mode", "auto")
                sources = [store.create_source(line) for line in cases]
                sources.append(store.create_source(TITLE, images=[("image/png", IMAGE.read_bytes())]))
                sources.append(store.create_source(TITLE, documents=[{
                    "file_name": "업무.txt", "data": b"original", "extracted_text": TITLE,
                    "status": "partial", "detail": "일부만 판독",
                }]))
                no_deadline = store.create_source("시행일: 2027-12-01\n" + TITLE + " · 기한 없음")
                for source in [*sources, no_deadline]:
                    store.save_receipt(source, reply, review_mode=2)
            with DesktopStore(path) as store:
                resume_analyses(store)
                self.assertEqual(store.source(no_deadline)["state"], "approved")
                for source in sources:
                    self.assertEqual(store.source(source)["state"], "ready")
                    with self.assertRaisesRegex(ValueError, "마감일"):
                        store.approve(source, [0])
                    self.assertEqual(store.approve(source, [0], {0: DUE}), 1)

    def test_verified_text_and_extracted_attachment_allow_approval(self):
        line = "최종본 제출 마감 2030년 12월 31일"
        table = "업무\t제출기한\t공고일\n최종본\t2030-12-31\t2030-10-12"
        with TemporaryDirectory() as directory, DesktopStore(Path(directory) / "test.sqlite") as store:
            source = store.create_source(line)
            store.save_receipt(source, receipt(line), review_mode=1)
            self.assertEqual(store.replay_receipt(source), "applied")
            self.assertTrue(store.source(source)["proposals"][0]["date_grounded"])
            self.assertEqual(apply_auto(store, source), 1)
            for status in ("extracted", "partial"):
                source = store.create_source("", documents=[{
                    "file_name": "일정.tsv", "data": table.encode(), "extracted_text": table,
                    "status": status, "detail": "추출한 원문",
                }])
                store.save_receipt(source, receipt("최종본\t2030-12-31"))
                self.assertEqual(store.replay_receipt(source), "applied")
                self.assertTrue(store.source(source)["proposals"][0]["date_grounded"])
                self.assertEqual(store.approve(source, [0]), 1)
            self.assertEqual([task["due"] for task in store.tasks()], [DUE, DUE, DUE])

    def test_a_confirmed_date_does_not_reinstate_an_unsupported_time(self):
        line = "최종본 제출 마감 2030-12-31까지. 성적 검토 회의는 15:30에 시작합니다."
        with TemporaryDirectory() as directory, DesktopStore(Path(directory) / "test.sqlite") as store:
            source = store.create_source(line)
            store.save_receipt(source, receipt("마감 2030-12-31", due_time="15:30", due_time_evidence=line))
            self.assertEqual(store.replay_receipt(source), "applied")
            proposal = store.source(source)["proposals"][0]
            self.assertTrue(proposal["date_grounded"])
            self.assertIsNone(proposal["due_time"])
            with self.assertRaises(ValueError):
                store.approve(source, [0], {0: DUE}, confirmed_details={0: ("15:30", None)})
            self.assertEqual(store.approve(source, [0]), 1)
            self.assertIsNone(task_plan(store, store.tasks()[0]["id"]).get("due_time"))


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class ExplicitDateReviewTests(unittest.TestCase):
    def test_screenshot_proposal_requires_opening_original_and_entering_a_date(self):
        from schedule_helper.qt_input import QuickInput

        app = QApplication.instance() or QApplication(["explicit-date-test", "-platform", "offscreen"])
        with TemporaryDirectory() as directory, DesktopStore(Path(directory) / "test.sqlite") as store:
            store.set_setting("ai_engine", "claude-code")
            store.set_setting("ai_review_mode", "1")
            source = store.create_source("", images=[("image/png", IMAGE.read_bytes())])
            dialog = QuickInput(store, source_id=source, analyze=lambda *_a, **_kw: receipt(f"마감 {DUE}"))
            try:
                dialog.show()
                dialog.start()
                end = monotonic() + 5
                while dialog.attempt is not None and monotonic() < end:
                    QTest.qWait(15)
                self.assertEqual(dialog.results.count(), 1)
                item = dialog.results.item(0)
                self.assertIn("AI 날짜 제안", item.text())
                self.assertIn("원문 확인 필요", item.text())
                item.setCheckState(Qt.CheckState.Checked)
                dialog.approve()
                self.assertEqual(store.tasks(), [])
                self.assertIn("날짜 확인", dialog.message.text())
                observed = []

                def confirm_date():
                    editor = app.activeModalWidget()
                    field = editor.findChild(QLineEdit)
                    observed.extend((editor.windowTitle(), field.text()))
                    field.setText("2031-01-02")
                    editor.findChild(QDialogButtonBox).button(QDialogButtonBox.Save).click()

                QTimer.singleShot(30, confirm_date)
                dialog.edit_date()
                self.assertEqual(observed, ["날짜 확인", ""])
                self.assertIn("사용자 확인", dialog.results.item(0).text())
                self.assertEqual(dialog.results.item(0).checkState(), Qt.CheckState.Checked)
                with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                    dialog.approve()
                self.assertEqual([task["due"] for task in store.tasks()], ["2031-01-02"])
            finally:
                dialog.close()
