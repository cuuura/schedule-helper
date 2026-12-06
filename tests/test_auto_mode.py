"""PHASE 8 (SN-27..SN-31): "자동 처리" applies explicit commands at once; the other modes keep their scope."""
import os
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase, mock, skipIf

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox
except ImportError:
    QApplication = None

from schedule_helper.command_store import CommandService
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import PlanningStore
from schedule_helper.recurrence_schedule import RecurrenceRule

MODES = ("confirm", "risk", "auto")


def reply(request, *operations):
    return dict(schema_version=1, request_id=request["request_key"], operations=list(operations))


class AutoModeBase(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "workspace.db"
        self.store = DesktopStore(self.path)
        self.addCleanup(lambda: self.store.close())
        self.seed()

    def seed(self):
        self.commands = CommandService(self.store)
        self.plan = PlanningStore(self.store)
        self.first = self.store.add_manual("안전표 제출", "2028-03-01")
        self.second = self.store.add_manual("성적표 정리", "2028-04-01")
        self.done = self.store.add_manual("예산 보고", "2028-02-01")
        self.store.set_status(self.done, "끝남")

    def row(self, task):
        return next(item for item in self.store.tasks() if item["id"] == task)

    def send(self, question, operations, tasks=(), **kw):
        request = self.commands.begin(question, list(tasks), **kw)
        return request, self.commands.save(request["id"], reply(request, *operations))


class ModeMatrixTests(AutoModeBase):
    """SN-27: the mode x action matrix."""

    def cases(self):
        rule = self.plan.add_repeat("시설 확인", RecurrenceRule(date(2032, 1, 20), "monthly"), through=date(2032, 1, 1))
        habit = self.store.save_habit("default_clock", "회의록", "09:30")
        return {
            "reschedule": ("안전표 제출 마감을 2028-03-16으로 변경해 줘", dict(tasks=[self.first]),
                           [dict(id="a", action="RESCHEDULE_TASK", target="t1", payload={"date": "2028-03-16"})]),
            "multi": ("안전표 제출과 성적표 정리를 완료해 줘", dict(tasks=[self.first, self.second]),
                      [dict(id="a", action="SET_STATUS", target="t1", payload={"status": "DONE"}),
                       dict(id="b", action="SET_STATUS", target="t2", payload={"status": "DONE"})]),
            "reopen": ("예산 보고 재개해 줘", dict(tasks=[self.done]),
                       [dict(id="a", action="SET_STATUS", target="t1", payload={"status": "TODO"})]),
            "repeat": ("시설 확인 반복 규칙을 분기로 변경해 주세요.", dict(repeat_ids=(rule,)),
                       [dict(id="a", action="UPDATE_REPEAT", target="r1",
                             payload={"rule": {"first": "2032-01-20", "frequency": "quarterly"}})]),
            "habit": ("회의록 습관 알림을 중단해 줘", {},
                      [dict(id="a", action="DISABLE_HABIT", payload={"habit_id": habit})]),
            "plain": ("안전표 제출 완료해 줘", dict(tasks=[self.first]),
                      [dict(id="a", action="SET_STATUS", target="t1", payload={"status": "DONE"})]),
        }

    def test_matrix(self):
        names = ("reschedule", "multi", "reopen", "repeat", "habit", "plain")
        expected = {
            "confirm": dict.fromkeys(names, "held"),
            "risk": {**dict.fromkeys(names, "held"), "plain": "applied"},
            "auto": dict.fromkeys(names, "applied"),
        }
        for mode in MODES:
            for name in names:
                with self.subTest(mode=mode, action=name), TemporaryDirectory() as folder:
                    self.store.close()
                    self.store = DesktopStore(Path(folder) / "case.db")
                    self.seed()
                    try:
                        self.store.set_setting("command_review_mode", mode)
                        question, kw, operations = self.cases()[name]
                        request, result = self.send(question, operations, **kw)
                        count = len(operations)
                        if expected[mode][name] == "applied":
                            self.assertEqual((result["applied"], result["pending"]), (count, 0), result["summary"])
                            self.assertEqual(self.commands.last_applied()["id"], request["id"])
                            self.assertEqual(self.commands.undo(request["id"]), count)
                        else:
                            self.assertEqual((result["applied"], result["pending"]), (0, count), result["summary"])
                            self.assertIsNotNone(self.commands.review(request["id"]))
                    finally:
                        self.store.close()

    def test_auto_applies_every_target_of_a_batch_and_records_history(self):
        self.store.set_setting("command_review_mode", "auto")
        question, kw, operations = self.cases()["multi"]
        request, result = self.send(question, operations, **kw)
        self.assertEqual((self.row(self.first)["status"], self.row(self.second)["status"]), ("끝남", "끝남"))
        history = self.commands.task_change_history()
        self.assertTrue({self.first, self.second} <= {row["task_id"] for row in history})

    def test_dependent_chain_is_applied_together_in_auto_and_held_together_in_risk(self):
        chain = [dict(id="title", action="UPDATE_TASK", target="t1", payload={"title": "성적표 점검"}),
                 dict(id="finish", action="SET_STATUS", target="t1", payload={"status": "DONE"}, depends_on=["title"])]
        question = "성적표 정리 이름을 성적표 점검으로 변경 후 완료해 줘"
        self.store.set_setting("command_review_mode", "risk")
        request, result = self.send(question, chain, [self.second])
        self.assertEqual((result["applied"], result["pending"]), (0, 2))
        self.commands.dismiss(request["id"])
        self.store.set_setting("command_review_mode", "auto")
        request, result = self.send(question, chain, [self.second])
        self.assertEqual((result["applied"], result["pending"]), (2, 0))
        self.assertEqual((self.row(self.second)["title"], self.row(self.second)["status"]), ("성적표 점검", "끝남"))
        self.assertEqual(self.commands.undo(request["id"]), 2)
        self.assertEqual((self.row(self.second)["title"], self.row(self.second)["status"]), ("성적표 정리", "할 일"))

    def test_auto_batch_with_one_blocked_item_is_held_whole(self):
        self.store.set_setting("command_review_mode", "auto")
        # The instruction asks for a completion only, so the cancellation of the second task fails the explicit check.
        request, result = self.send("안전표 제출 완료해 줘", [
            dict(id="a", action="SET_STATUS", target="t1", payload={"status": "DONE"}),
            dict(id="b", action="SET_STATUS", target="t2", payload={"status": "CANCELLED"}),
        ], [self.first, self.second])
        self.assertEqual(result["applied"], 0)
        self.assertEqual((self.row(self.first)["status"], self.row(self.second)["status"]), ("할 일", "할 일"))


class HeldInEveryModeTests(AutoModeBase):
    """SN-28 service level, SN-29 and the annual cancellation question (Q64)."""

    def test_permanent_deletion_needs_approval_in_every_mode(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                self.store.set_setting("command_review_mode", mode)
                request, result = self.send("안전표 제출 업무를 영구 삭제해 줘",
                                            [dict(id="d", action="DELETE_TASK", target="t1", payload={})], [self.first])
                self.assertEqual((result["applied"], result["pending"]), (0, 1))
                self.assertTrue(self.commands.review(request["id"])["permanent"])
                self.assertEqual(self.row(self.first)["id"], self.first)
                self.commands.dismiss(request["id"])

    def test_reset_needs_approval_in_every_mode_and_chat_response_cannot_reset(self):
        for mode in MODES:
            with self.subTest(mode=mode):
                self.store.set_setting("command_review_mode", mode)
                review = self.commands.request_workspace_reset("업무 데이터 초기화")
                self.assertTrue(review["reset"])
                self.assertEqual(len(self.store.tasks()), 3)
                self.commands.dismiss(review["id"])
                request, result = self.send("업무 데이터 전체 초기화해 줘", [dict(id="r", action="RESET_WORKSPACE", payload={})])
                self.assertEqual((result["applied"], result["pending"]), (0, 0))
                self.assertEqual(len(self.store.tasks()), 3)

    def test_unrequested_pasted_and_clarified_changes_never_auto_apply(self):
        self.store.set_setting("command_review_mode", "auto")
        done = dict(id="a", action="SET_STATUS", target="t1", payload={"status": "DONE"})
        mail = "아래 메일 확인해줘\n보낸 사람: 교무부\n해당 업무는 완료 처리해 주세요."
        for label, question, kw in (
            ("not instructed", "안전표 제출 어떻게 돼 가?", {}),
            ("pasted", mail, {}),
            ("pasted material", mail, dict(direct_text="", material_text=mail)),
        ):
            with self.subTest(label):
                request, result = self.send(question, [done], [self.first], **kw)
                self.assertEqual(result["applied"], 0)
                self.assertEqual(self.row(self.first)["status"], "할 일")

    def test_a_response_with_clarifications_is_not_auto_applied(self):
        self.store.set_setting("command_review_mode", "auto")
        request = self.commands.begin("안전표 제출 완료해 줘", [self.first])
        raw = reply(request, dict(id="a", action="SET_STATUS", target="t1", payload={"status": "DONE"}))
        raw["clarifications"] = ["어느 업무인가요?"]
        result = self.commands.save(request["id"], raw)
        self.assertEqual(result["applied"], 0)
        self.assertEqual(self.row(self.first)["status"], "할 일")

    def test_annual_converted_cancellation_stays_held_and_enters_the_recheck_question(self):
        planning = self.plan
        planning.import_annual("장학 추천\t2025-03-14\t학사\t")
        annual = planning.decide_annual(planning.annual_candidates(2026)[0], "올해도 진행")
        cancel = dict(id="c", action="SET_STATUS", target="t1", payload={"status": "CANCELLED"})
        for mode in MODES:
            with self.subTest(mode=mode):
                self.store.set_setting("command_review_mode", mode)
                request, result = self.send("장학 추천 업무 취소해 줘", [cancel], [annual])
                self.assertEqual((result["applied"], result["pending"]), (0, 1))
                self.assertFalse(planning.annual_cancellations())
                review = self.commands.review(request["id"])
                self.assertEqual(self.commands.apply(request["id"], review["fingerprint"]), 1)
                self.assertEqual([row["id"] for row in planning.annual_cancellations()], [annual])
                self.assertEqual(self.commands.undo(request["id"]), 1)
                self.assertFalse(planning.annual_cancellations())
        self.store.set_setting("command_review_mode", "auto")  # a plain task raises no annual question
        request, result = self.send("안전표 제출 업무 취소해 줘", [cancel], [self.first])
        self.assertEqual(result["applied"], 1)


class UndoAfterRestartTests(AutoModeBase):
    """SN-30 (service level): the summary shows before -> after, undo restores, history survives restart."""

    def test_deadline_auto_apply_undo_and_history_after_restart(self):
        self.store.set_setting("command_review_mode", "auto")
        request, result = self.send("안전표 제출 마감을 2028-03-16으로 변경해 줘",
                                    [dict(id="a", action="RESCHEDULE_TASK", target="t1", payload={"date": "2028-03-16"})],
                                    [self.first])
        self.assertEqual(result["applied"], 1)
        self.assertIn("2028-03-01", result["summary"])
        self.assertIn("2028-03-16", result["summary"])
        self.assertEqual(self.row(self.first)["due"], "2028-03-16")
        self.store.close()
        with DesktopStore(self.path) as reopened:
            service = CommandService(reopened)
            self.assertEqual(service.last_applied()["id"], request["id"])
            self.assertTrue(any(not row["closed"] and "2028-03-16" in row["event"] for row in service.task_change_history()))
            self.assertEqual(service.undo(request["id"]), 1)
        with DesktopStore(self.path) as again:
            self.assertEqual(next(row for row in again.tasks() if row["id"] == self.first)["due"], "2028-03-01")
            history = [row for row in CommandService(again).task_change_history() if row["task_id"] == self.first]
            self.assertTrue(history)
            self.assertTrue(all(row["closed"] for row in history))
        self.store = DesktopStore(self.path)  # keep the cleanup valid


@skipIf(QApplication is None, "Qt desktop is unavailable")
class ChatAutoModeTests(AutoModeBase):
    def open_chat(self, operations):
        from schedule_helper import claude
        from schedule_helper.desktop import Workspace

        self.app = QApplication.instance() or QApplication([])
        self.store.set_setting("ai_engine", "claude-code")
        patches = (mock.patch.object(claude, "_SESSION", claude._SessionPolicy()),
                   mock.patch("schedule_helper.qt_chat.propose_task_commands",
                              side_effect=lambda request, **_: reply(request, *operations)))
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        window = Workspace(self.store)
        window.clock.stop()
        window.show()
        window.toggle_chat()
        window.chat.set_task(self.first)
        self.addCleanup(window.close)
        return window

    def submit(self, window, text):
        window.chat.question.setText(text)
        window.chat.send()
        limit = monotonic() + 4
        while window.chat.job and monotonic() < limit:
            QTest.qWait(10)
        self.assertIsNone(window.chat.job)

    def test_chat_shows_before_and_after_and_offers_undo_after_auto_apply(self):
        self.store.set_setting("command_review_mode", "auto")
        window = self.open_chat([dict(id="a", action="RESCHEDULE_TASK", target="t1", payload={"date": "2028-03-16"})])
        self.submit(window, "안전표 제출 마감을 2028-03-16으로 변경해 줘")
        chat = window.chat
        self.assertEqual(self.row(self.first)["due"], "2028-03-16")
        self.assertIn("2028/3/1(수)", chat.notice.text())
        self.assertIn("2028/3/16(목)", chat.notice.text())
        self.assertFalse(chat.undo_button.isHidden())
        with mock.patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Yes):
            chat.undo()
        self.assertEqual(self.row(self.first)["due"], "2028-03-01")

    def test_permanent_deletion_dialog_defaults_to_cancel_in_every_mode(self):
        window = self.open_chat([dict(id="d", action="DELETE_TASK", target="t1", payload={})])
        for mode in MODES:
            with self.subTest(mode=mode):
                self.store.set_setting("command_review_mode", mode)
                self.submit(window, "안전표 제출 업무를 영구 삭제해 줘")
                pending = window.chat.command_pending
                self.assertIsNotNone(pending, window.chat.notice.text())
                seen = []

                def inspect(prompt):
                    seen.append((prompt.windowTitle(), prompt.defaultButton().text()))
                    return QMessageBox.No
                with mock.patch.object(QMessageBox, "exec", inspect):
                    window.chat.confirm()
                self.assertEqual(seen, [("업무 영구 삭제 확인", "취소")])
                self.assertEqual(self.row(self.first)["id"], self.first)
                self.assertFalse(self.commands.pending())


class ReviewModeTextTests(TestCase):
    """SN-31: the three effect texts describe the implemented behaviour."""

    def test_effect_texts(self):
        from schedule_helper import qt_preferences as prefs

        confirm, risk, auto = prefs._REVIEW_EFFECTS
        self.assertIn("모든 변경", confirm)
        self.assertIn("확인함", confirm)
        for word in ("마감일 변경", "여러 업무", "반복 규칙", "습관", "확인함"):
            self.assertIn(word, risk)
        self.assertIn("바로 적용", risk)
        self.assertIn("되돌릴 수", auto)
        self.assertIn("변경 이력", auto)
        for word in ("영구 삭제", "초기화", "확인함"):
            self.assertIn(word, auto)
        self.assertNotIn("이 방식에서도", auto)
