import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipIf
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QMessageBox, QPushButton
except ModuleNotFoundError:
    QApplication = None
else:
    from schedule_helper.desktop_store import DesktopStore
    from schedule_helper.qt_input import QuickInput


@skipIf(QApplication is None, "PySide6 is not installed")
class QuickInputDuplicateTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "duplicates.sqlite3")
        self.addCleanup(self.store.close)
        self.original = self.source("이전 업무")
        self.assertEqual(self.store.approve(self.original, [0]), 1)
        self.existing = self.store.tasks()[0]["id"]

    def source(self, *titles):
        header = "발신: 기록기획실\n문서번호: 기록-13\n시행일: 2027년 4월 1일"
        source = self.store.create_source(header + "\n" + "\n".join(titles))
        payload = dict(tasks=[dict(title=title, due_date=None, date_status="none", date_evidence=None) for title in titles],
                       document=dict(number="기록-13", sender="기록기획실", issued="2027-04-01", evidence="문서번호: 기록-13"))
        self.assertTrue(self.store.save_receipt(source, json.dumps(payload, ensure_ascii=False)))
        self.assertEqual(self.store.replay_receipt(source), "applied")
        return source

    def dialog(self, source, *positions):
        form = QuickInput(self.store, source_id=source)
        form.show()
        self.addCleanup(form.close)
        for position in positions:
            form.results.item(position).setCheckState(Qt.CheckState.Checked)
        self.assertTrue(form.duplicate_link.isVisible())
        return form

    @staticmethod
    def pick(label):
        def choose(box):
            next(control for control in box.buttons() if control.text() == label).click()
            return box.result()
        return choose

    def test_return_leaves_the_review_pending_and_explicit_new_registers_separately(self):
        source = self.source("다시 등록할 업무")
        form = self.dialog(source, 0)
        with patch.object(QMessageBox, "exec", self.pick("돌아가기")):
            form.approve()
        self.assertEqual(self.store.source(source)["state"], "ready")
        self.assertEqual(len(self.store.tasks()), 1)
        self.assertEqual(form.results.item(0).checkState(), Qt.CheckState.Checked)
        with patch.object(QMessageBox, "exec", self.pick("새 업무로 등록")):
            form.approve()
        self.assertEqual(self.store.source(source)["state"], "approved")
        self.assertEqual(len(self.store.tasks()), 2)
        self.assertEqual([record["id"] for record in self.store.linked_sources(self.existing)], [self.original])

    def test_link_uses_checked_proposal_even_when_another_row_has_focus(self):
        source = self.source("확인한 제안 A", "포커스만 받은 제안 B")
        form = self.dialog(source, 0)
        form.results.setCurrentRow(1)

        def inspect(dialog):
            choose = next(field for field in dialog.findChildren(QComboBox) if field.accessibleName() == "연결할 제안")
            self.assertEqual((choose.count(), choose.currentData(), choose.currentText()), (1, 0, "확인한 제안 A"))
            next(button for button in dialog.findChildren(QPushButton) if button.text() == "선택 업무에 원본 연결").click()
            return dialog.result()

        with patch.object(QMessageBox, "exec", self.pick("기존 업무에 연결…")), \
                patch.object(QDialog, "exec", inspect), \
                patch.object(QMessageBox, "question", return_value=QMessageBox.Yes) as confirm:
            form.approve()
        self.assertIn("확인한 제안 A", confirm.call_args.args[2])
        self.assertEqual([item["approved"] for item in self.store.source(source)["proposals"]], [True, False])
        self.assertEqual(len(self.store.tasks()), 1)

    def test_multiselect_requires_explicit_link_choice(self):
        source = self.source("검토 항목 A", "검토 항목 B")
        form = self.dialog(source, 0, 1)

        def inspect(dialog):
            choose = next(field for field in dialog.findChildren(QComboBox) if field.accessibleName() == "연결할 제안")
            connect = next(button for button in dialog.findChildren(QPushButton) if button.text() == "선택 업무에 원본 연결")
            self.assertIsNone(choose.currentData())
            self.assertFalse(connect.isEnabled())
            choose.setCurrentIndex(choose.findData(1))
            self.assertTrue(connect.isEnabled())
            connect.click()
            return dialog.result()

        with patch.object(QMessageBox, "exec", self.pick("기존 업무에 연결…")), \
                patch.object(QDialog, "exec", inspect), patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            form.approve()
        self.assertEqual([item["approved"] for item in self.store.source(source)["proposals"]], [False, True])
        self.assertEqual(len(self.store.tasks()), 1)

    def test_manual_entry_freezes_the_proposal_before_the_duplicate_choice(self):
        source = self.source("직접 등록 대상 A", "별도 제안 B")
        form = self.dialog(source)
        form.results.setCurrentRow(0)

        def entered(*args):
            form.results.setCurrentRow(1)
            return "수정한 이름", None

        def inspect(dialog):
            choose = next(field for field in dialog.findChildren(QComboBox) if field.accessibleName() == "연결할 제안")
            self.assertEqual(choose.currentData(), 0)
            next(button for button in dialog.findChildren(QPushButton) if button.text() == "선택 업무에 원본 연결").click()
            return dialog.result()

        with patch("schedule_helper.qt_input.manual_fields", side_effect=entered), \
                patch.object(QMessageBox, "exec", self.pick("기존 업무에 연결…")), \
                patch.object(QDialog, "exec", inspect), patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            form.manual_task()
        self.assertEqual([item["approved"] for item in self.store.source(source)["proposals"]], [True, False])
        self.assertEqual(len(self.store.tasks()), 1)
