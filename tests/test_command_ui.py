import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase, mock, skipIf

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QInputDialog, QMessageBox, QPushButton
    from schedule_helper.desktop import Workspace
except ImportError:
    QApplication = None

from schedule_helper import claude
from schedule_helper.desktop_store import DesktopStore


@skipIf(QApplication is None, "Qt desktop is unavailable")
class CommandWindowTests(TestCase):
    def test_task_notification_setting_can_be_restored_from_workspace_records(self):
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as temp, DesktopStore(Path(temp) / "timing.db") as store:
            task = store.add_manual("안전 순찰")
            window = Workspace(store)
            window.clock.stop()
            window.navigate("설정")
            try:
                mode = next(field for field in window.findChildren(QComboBox)
                            if field.accessibleName() == "업무별 알림 강도")
                mode.setCurrentIndex(1)
                next(button for button in mode.parentWidget().findChildren(QPushButton)
                     if button.text() == "저장").click()
                key = f"notification_task:{task}"
                self.assertEqual(store.get_setting(key), "0")
                window.navigate("업무 기록")
                records = window.plan_panel
                records.record_kind.setCurrentText("변경 이력")
                records.records.selectRow(0)
                self.assertIn("업무별 알림 강도", records.records.item(0, 2).text())
                with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                    records._open_record()
                self.assertIsNone(store.get_setting(key))
            finally:
                window.close()
                app.processEvents()

    def test_ambiguous_submission_keeps_draft_and_exact_target_approval(self):
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as temp, DesktopStore(Path(temp) / "operations.db") as store, \
                mock.patch.object(claude, "_SESSION", claude._SessionPolicy()):
            store.set_setting("ai_engine", "claude-code")
            first = store.add_manual("성적표 제출", "2028-03-01")
            second = store.add_manual("성적표 제출", "2028-04-01")
            window = Workspace(store)
            window.clock.stop()
            window.show()
            window.toggle_chat()
            try:
                chat = window.chat
                user_text = "성적표 제출 마감 2028-04-17로 변경해 줘"
                chat.question.setText(user_text)
                with mock.patch.object(QInputDialog, "getItem", return_value=("", False)), \
                        mock.patch("schedule_helper.qt_chat.propose_task_commands") as provider:
                    chat.send()
                    provider.assert_not_called()
                self.assertEqual(chat.question.text(), user_text)
                self.assertIsNone(chat.job)
                def choose(_self, _title, _label, choices, *_):
                    self.assertEqual(len(choices), 2)
                    return choices[1], True
                def fixture(request, *, cancel, transmission_guard=None):
                    self.assertEqual(request["targets"][0]["due_date"], "2028-04-01")
                    return {"schema_version": 1, "request_id": request["request_key"], "operations": [
                        {"id": "move", "action": "RESCHEDULE_TASK", "target": "t1", "payload": {"date": "2028-04-17"}}
                    ]}
                with mock.patch.object(QInputDialog, "getItem", side_effect=choose), \
                        mock.patch("schedule_helper.qt_chat.propose_task_commands", side_effect=fixture):
                    chat.send()
                    limit = monotonic() + 4
                    while chat.job and monotonic() < limit:
                        QTest.qWait(10)
                self.assertIsNone(chat.job)
                self.assertIn("2028-04-01", chat.change.text())
                self.assertIn("2028-04-17", chat.change.text())
                self.assertEqual([(row["id"], row["due"]) for row in store.tasks()],
                                 [(first, "2028-03-01"), (second, "2028-04-01")])
                window.navigate("확인함")
                window.open_row(window.entries.item(0))
                with mock.patch.object(QMessageBox, "exec", return_value=QMessageBox.Yes):
                    chat.confirm()
                self.assertEqual([(row["id"], row["due"]) for row in store.tasks()],
                                 [(first, "2028-03-01"), (second, "2028-04-17")])
            finally:
                window.close()
                app.processEvents()

    def test_quick_input_correction_shows_exact_change_and_is_off_by_default(self):
        from schedule_helper.operations import confirm_key
        from schedule_helper.qt_input import QuickInput

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as temp, DesktopStore(Path(temp) / "notice.db") as store:
            def prepare(day, correction=False):
                quote = f"성적표 제출 마감 {day}"
                source = store.create_source(("정정 안내\n" if correction else "") + quote)
                confirm_key(store, source, "교무-17", "교무처", "2028-02-20")
                store.save_proposals(source, [dict(title="성적표 제출", due_date=day,
                                            date_status="explicit", date_evidence=quote)])
                return source

            prior = prepare("2028-03-01")
            store.approve(prior, [0])
            correction = prepare("2028-03-17", True)
            quick = QuickInput(store, source_id=correction)
            prompts = []

            def modal(widget):
                if isinstance(widget, QMessageBox):
                    prompts.append((widget.text(), widget.defaultButton().text()))
                    return QMessageBox.No if len(prompts) == 1 else QMessageBox.Yes
                action = next(button for button in widget.findChildren(QPushButton)
                              if button.text() == "정정 공문의 마감 반영…")
                action.click()
                self.assertEqual(store.tasks()[0]["due"], "2028-03-01")
                action.click()
                return widget.result()

            with mock.patch.object(QDialog, "exec", modal), mock.patch.object(QMessageBox, "exec", modal):
                quick.inspect()
            self.assertEqual(len(prompts), 2)
            self.assertIn("2028-03-01 (시각 미명시) → 2028-03-17 (시각 미명시)", prompts[0][0])
            self.assertIn("원문 근거 · 성적표 제출 마감 2028-03-17", prompts[0][0])
            self.assertEqual(store.tasks()[0]["due"], "2028-03-17")
            quick.close()
            quick.deleteLater()
            app.processEvents()
