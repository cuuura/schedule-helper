"""AI 대화·권한·확인함·습관 수정 시험 (docs/qa/CHAT-FIXES.md, CH-01~CH-12)."""
import os
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from unittest import TestCase, mock, skipIf

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QDialogButtonBox
    from schedule_helper.desktop import Workspace
except ImportError:
    QApplication = None

from schedule_helper import claude
from schedule_helper.command_store import CommandService, set_review_mode
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import today


def reply(request, *operations, **extra):
    return dict(schema_version=1, request_id=request["request_key"], operations=list(operations), **extra)


def command(identifier, action, target=None, **payload):
    item = dict(id=identifier, action=action, payload=payload)
    if target:
        item["target"] = target
    return item


class ChatFixtureTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "w.db")
        self.addCleanup(self.store.close)
        self.service = CommandService(self.store)

    def mode(self, mode):
        set_review_mode(self.store, mode)

    def send(self, question, ids, *operations, **options):
        request = self.service.begin(question, ids, **options)
        return request, self.service.save(request["id"], reply(request, *operations))

    def task(self, identifier):
        return next(row for row in self.store.tasks() if row["id"] == identifier)


class DateExpressionTests(ChatFixtureTests):
    """CH-01"""

    def phrases(self):
        now = today()
        target = now + timedelta(days=10)
        tomorrow = now + timedelta(days=1)
        monday = now - timedelta(days=now.weekday())
        wednesday = monday + timedelta(days=7 + 2)
        due = now + timedelta(days=5)
        return [
            (f"시설 점검 마감을 {target.month}월 {target.day}일로 변경해 줘", target, "RESCHEDULE_TASK", {}),
            (f"시설 점검 마감을 {target.month}/{target.day}로 변경해 줘", target, "RESCHEDULE_TASK", {}),
            ("시설 점검 마감을 내일로 변경해 줘", tomorrow, "RESCHEDULE_TASK", {}),
            ("시설 점검 마감을 다음 주 수요일로 변경해 줘", wednesday, "RESCHEDULE_TASK", {}),
            ("시설 점검 3일 미뤄줘", due + timedelta(days=3), "RESCHEDULE_TASK", {}),
            ("시설 점검 이틀 앞당겨 줘", due - timedelta(days=2), "RESCHEDULE_TASK", {}),
            (f"시설 점검 {target.month}월 {target.day}일까지 대기로 해 줘", target, "SET_WAITING", {}),
            ("시설 점검 알림을 내일 9시로 설정해 줘", tomorrow, "SET_REMINDER", {"time": "09:00"}),
        ]

    def test_relative_and_yearless_dates_follow_each_mode(self):
        expected = {"confirm": (0, 1), "risk": None, "auto": (1, 0)}
        for mode in ("confirm", "risk", "auto"):
            self.mode(mode)
            for question, day, action, extra in self.phrases():
                with self.subTest(mode=mode, question=question):
                    task = self.store.add_manual("시설 점검", (today() + timedelta(days=5)).isoformat())
                    request, saved = self.send(question, [task], command("o", action, "t1", date=day.isoformat(), **extra))
                    if mode == "risk":
                        want = (0, 1) if action == "RESCHEDULE_TASK" else (1, 0)
                    else:
                        want = expected[mode]
                    self.assertEqual((saved["applied"], saved["pending"]), want, saved["summary"])

    def test_a_date_the_user_did_not_write_stays_blocked(self):
        self.mode("auto")
        task = self.store.add_manual("시설 점검", (today() + timedelta(days=5)).isoformat())
        day = (today() + timedelta(days=12)).isoformat()
        for question in ("시설 점검 마감 변경해 줘", "시설 점검 마감을 내일로 변경해 줘"):
            request, saved = self.send(question, [task], command("o", "RESCHEDULE_TASK", "t1", date=day))
            self.assertEqual((saved["applied"], saved["pending"]), (0, 0), question)


class BlockedBatchTests(ChatFixtureTests):
    """CH-02"""

    def test_everything_blocked_makes_no_inbox_item_and_says_why(self):
        for mode in ("confirm", "risk", "auto"):
            with self.subTest(mode=mode):
                self.mode(mode)
                task = self.store.add_manual("시설 점검", "2028-06-10")
                request, saved = self.send("시설 점검 마감 변경해 줘", [task],
                                           command("o", "RESCHEDULE_TASK", "t1", date="2028-06-20"))
                self.assertEqual((saved["applied"], saved["pending"]), (0, 0))
                self.assertIsNone(self.service.review(request["id"]))
                self.assertEqual(self.service.pending(), [])
                self.assertIn("날짜", saved["summary"])


class TargetTests(ChatFixtureTests):
    """CH-03"""

    def test_exact_longer_title_wins_over_the_title_it_contains(self):
        shorter = self.store.add_manual("회의", "2028-06-10")
        longer = self.store.add_manual("회의록 작성", "2028-06-11")
        self.assertEqual([row["id"] for row in self.service.candidates("회의록 작성 완료했어")], [longer])
        self.assertEqual([row["id"] for row in self.service.candidates("회의 완료했어")], [shorter])

    def test_unnamed_target_among_several_is_never_applied_even_automatically(self):
        self.mode("auto")
        shorter = self.store.add_manual("회의", "2028-06-10")
        longer = self.store.add_manual("회의록 작성", "2028-06-11")
        request, saved = self.send("회의록 작성 완료했어", [shorter, longer],
                                   command("x", "SET_STATUS", "t1", status="DONE"),
                                   command("y", "SET_STATUS", "t2", status="DONE"))
        self.assertEqual(saved["applied"], 0)
        self.assertGreaterEqual(saved["pending"], 1)
        self.assertEqual({row["status"] for row in self.store.tasks()}, {"할 일"})


class ReadWriteMixTests(ChatFixtureTests):
    """CH-05, CH-12 조회 건수"""

    def test_read_plus_change_is_a_change_request(self):
        from schedule_helper.command_store import change_requested

        self.store.add_manual("시설 점검", "2028-06-10")
        for question in ("시설 점검 마감 알려줘 그리고 내일로 미뤄줘", "시설 점검 마감 알려주고 이틀 미뤄줘",
                         "시설 점검 마감 알려줘 그리고 대기로 해줘"):
            with self.subTest(question=question):
                self.assertIsNone(self.service.local_read(question))
                self.assertTrue(change_requested(question))

    def test_plain_read_is_still_local(self):
        self.store.add_manual("시설 점검", "2028-06-10")
        self.assertIn("시설 점검", self.service.local_read("시설 점검 마감 알려줘"))

    def test_read_over_ten_rows_states_the_total(self):
        for index in range(14):
            self.store.add_manual(f"점검 {index:02d}", "2028-06-10")
        answer = self.service.local_read("미완료 업무 보여줘")
        self.assertIn("14건 중 10건", answer)
        self.assertEqual(len([line for line in answer.splitlines() if line.startswith("점검")]), 10)


class RegistrationTests(ChatFixtureTests):
    """CH-06, CH-07"""

    def test_existing_title_is_held_for_confirmation_in_every_mode(self):
        for mode in ("risk", "auto"):
            with self.subTest(mode=mode):
                self.mode(mode)
                self.store.add_manual(f"회의 준비 {mode}", "2028-06-10")
                request, saved = self.send(f"회의 준비 {mode} 업무 등록해 줘", [],
                                           command("o", "CREATE_TASK", title=f"회의 준비 {mode}"))
                self.assertEqual((saved["applied"], saved["pending"]), (0, 1))
                self.assertIn("이미", saved["summary"])
                self.assertEqual(len([row for row in self.store.tasks() if row["title"] == f"회의 준비 {mode}"]), 1)

    def test_new_title_is_still_registered_at_once(self):
        self.mode("risk")
        request, saved = self.send("회의 준비 업무 등록해 줘", [], command("o", "CREATE_TASK", title="회의 준비"))
        self.assertEqual((saved["applied"], saved["pending"]), (1, 0))

    def test_undoing_a_chat_registration_removes_its_history(self):
        self.mode("risk")
        request, saved = self.send("회의 준비 업무 등록해 줘", [], command("o", "CREATE_TASK", title="회의 준비"))
        identifier = self.store.tasks()[0]["id"]
        self.assertEqual(self.service.undo(request["id"]), 1)
        rows = self.store._connection.execute("SELECT * FROM task_history WHERE task_id=?", (identifier,)).fetchall()
        self.assertEqual(rows, [])
        again = self.store.add_manual("다음 업무")
        events = [row["event"] for row in self.store._connection.execute(
            "SELECT event FROM task_history WHERE task_id=?", (again,))]
        self.assertEqual(events.count("등록"), 1)


class CompletionPhraseTests(TestCase):
    """CH-12 완료 표현"""

    def test_everyday_completion_phrases_are_recognised(self):
        from schedule_helper.command_intent import explicitly_completed

        for text in ("시설 점검 끝났어", "시설 점검 끝났어요", "시설 점검 다 했어", "시설 점검 다 했어요", "시설 점검 완료됐어",
                     "시설 점검 완료 부탁해요", "시설 점검 마무리했어", "시설 점검 완료 처리 부탁해요"):
            with self.subTest(text=text):
                self.assertTrue(explicitly_completed(text))
        for text in ("시설 점검 다 했어?", "시설 점검 끝났나요", "시설 점검 완료되면 알려줘", "시설 점검 끝나면 완료할게"):
            with self.subTest(text=text):
                self.assertFalse(explicitly_completed(text))


class ReviewModeTextTests(TestCase):
    """CH-12 모드 설명"""

    def test_risk_description_mentions_cancel_and_finished_tasks(self):
        from schedule_helper.qt_preferences import _REVIEW_EFFECTS

        self.assertIn("취소", _REVIEW_EFFECTS[1])
        self.assertIn("끝난 업무", _REVIEW_EFFECTS[1])


class HabitStoreTests(ChatFixtureTests):
    """CH-10, CH-11"""

    def setUp(self):
        super().setUp()
        self.store.initialize_metadata()
        self.finance = self.store.save_category("재무", "#112233")
        self.general = self.store.save_category("총무", "#223344")

    def revision(self, habit):
        return next(row for row in self.store.work_habits() if row["id"] == habit)

    def test_duplicate_and_conflicting_habits_are_refused_with_a_reason(self):
        self.store.save_habit("category", "예산", str(self.finance))
        with self.assertRaisesRegex(ValueError, "이미"):
            self.store.save_habit("category", "예산", str(self.finance))
        with self.assertRaisesRegex(ValueError, "다른 값"):
            self.store.save_habit("category", "예산", str(self.general))
        with self.assertRaisesRegex(ValueError, "다른 값"):
            self.store.save_habit("category", "예산 편성", str(self.general))
        self.assertEqual(len(self.store.work_habits()), 1)
        # A different priority is a deliberate override, and a stopped habit never conflicts.
        self.store.save_habit("category", "예산", str(self.general), priority=5)
        stopped = self.store.save_habit("category", "결산", str(self.finance), enabled=False)
        self.store.save_habit("category", "결산", str(self.general))
        self.assertTrue(stopped)

    def test_chat_habit_creation_reports_the_same_conflict(self):
        self.mode("auto")
        self.store.save_habit("category", "예산", str(self.finance))
        request = self.service.begin("예산 습관을 총무 구분으로 추가해 줘", [])
        # The chat window shows this message and closes the request (qt_chat._receive_operations).
        with self.assertRaisesRegex(ValueError, "다른 값"):
            self.service.save(request["id"], reply(request, command(
                "o", "CREATE_HABIT", kind="category", match_text="예산", effect=str(self.general))))
        self.assertEqual(len(self.store.work_habits()), 1)

    def test_undo_goes_back_once_and_never_flips_back_and_forth(self):
        habit = self.store.save_habit("reminder_start", "결산", "3")
        self.store.save_habit("reminder_start", "결산", "5", habit_id=habit, expected_revision=1)
        self.store.save_habit("reminder_start", "결산", "7", habit_id=habit, expected_revision=2)
        self.store.undo_habit(habit, self.revision(habit)["revision"])
        self.assertEqual(self.revision(habit)["effect"], "5")
        with self.assertRaisesRegex(ValueError, "이미"):
            self.store.undo_habit(habit, self.revision(habit)["revision"])
        self.assertEqual(self.revision(habit)["effect"], "5")

    def test_undo_right_after_creation_cancels_the_creation(self):
        habit = self.store.save_habit("reminder_start", "결산", "3")
        self.store.undo_habit(habit, 1)
        self.assertEqual(self.revision(habit)["enabled"], 0)


@skipIf(QApplication is None, "Qt desktop is unavailable")
class ChatWindowTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["chat-fixes", "-platform", "offscreen"])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = DesktopStore(Path(folder.name) / "w.db")
        self.addCleanup(self.store.close)
        self.service = CommandService(self.store)

    def wait(self, condition, seconds=6):
        end = monotonic() + seconds
        while not condition() and monotonic() < end:
            QTest.qWait(10)

    def test_answer_survives_selecting_another_task_while_waiting(self):
        """CH-04"""
        gate = Event()
        with mock.patch.object(claude, "_SESSION", claude._SessionPolicy()):
            self.store.set_setting("ai_engine", "claude-code")
            first = self.store.add_manual("시설 점검", "2028-06-10")
            second = self.store.add_manual("연구 계획 회의", "2028-06-12")
            window = Workspace(self.store)
            window.clock.stop()
            window.show()
            window.navigate("일자별 업무")
            window.select_task(first)
            window.toggle_chat()
            chat = window.chat
            try:
                def provider(request, *, cancel, transmission_guard=None):
                    gate.wait(5)
                    return reply(request, message="시설 점검 마감은 2028-06-10입니다.")

                chat.question.setText("시설 점검 마감일이 언제야")
                with mock.patch("schedule_helper.qt_chat.propose_task_commands", side_effect=provider):
                    chat.send()
                    self.wait(lambda: chat.job is not None, 2)
                    window.select_task(second)
                    gate.set()
                    self.wait(lambda: chat.job is None)
                self.assertEqual(chat.task_id, second)
                rows = self.service.conversation(5)
                self.assertEqual(rows[0]["state"], "applied")
                self.assertIn("2028-06-10", rows[0]["answer"])
                self.assertNotIn("대상이 변경", chat.notice.text())
            finally:
                gate.set()
                window.close()

    def test_excluded_proposal_is_marked_in_the_history(self):
        """CH-08"""
        from schedule_helper.qt_chat import TaskChat

        set_review_mode(self.store, "confirm")
        task = self.store.add_manual("시설 점검", "2028-06-10")
        request = self.service.begin("시설 점검 마감을 2028-06-20으로 변경해 줘", [task])
        self.service.save(request["id"], reply(request, command("o", "RESCHEDULE_TASK", "t1", date="2028-06-20")))
        chat = TaskChat(self.store)
        self.addCleanup(chat.close)
        chat.set_task(task)
        chat.show_command_review(request["id"])
        self.assertIn("변경 확인 대기", chat.history.toPlainText())
        chat.discard()
        text = chat.history.toPlainText()
        self.assertIn("제외함", text)
        self.assertNotIn("변경 확인 대기", text)

    def test_habit_editor_keeps_an_archived_category(self):
        """CH-09"""
        from schedule_helper import qt_workspace_metadata as meta

        self.store.initialize_metadata()
        kept = self.store.save_category("재무", "#112233")
        archived = self.store.save_category("총무", "#223344")
        habit = self.store.save_habit("category", "예산 집행", str(archived))
        self.store.delete_category(archived, archive=True)
        row = next(item for item in self.store.work_habits() if item["id"] == habit)
        seen = {}

        def press_save():
            dialog = self.app.activeModalWidget()
            combo = next(box for box in dialog.findChildren(QComboBox) if box.findData(str(kept)) >= 0)
            seen["shown"] = combo.currentText()
            buttons = dialog.findChildren(QDialogButtonBox)[0]
            next(button for button in buttons.buttons() if button.text() == "저장").click()

        QTimer.singleShot(150, press_save)
        meta._habit_editor(None, self.store, row)
        after = next(item for item in self.store.work_habits() if item["id"] == habit)
        self.assertIn("총무", seen["shown"])
        self.assertEqual(after["effect"], str(archived))

    def test_all_habits_list_shows_every_habit(self):
        """CH-12 모든 습관 보기"""
        from schedule_helper import qt_workspace_metadata as meta

        self.store.initialize_metadata()
        category = self.store.save_category("재무", "#112233")
        self.store.save_habit("category", "예산", str(category))
        self.store.save_habit("reminder_start", "결산", "3", enabled=False)
        captured = []

        def look():
            dialog = self.app.activeModalWidget()
            captured.extend(item.text() for item in dialog.findChildren(meta.QListWidget)[0].findItems(
                "*", meta.Qt.MatchWildcard))
            dialog.reject()

        QTimer.singleShot(150, look)
        meta.show_all_habits(None, self.store)
        self.assertEqual(len(captured), 2)
        self.assertTrue(any("예산" in text for text in captured))
        self.assertTrue(any("중지" in text for text in captured))

    def test_analysis_context_is_on_by_default_and_remembered(self):
        """CH-12 습관 함께 보내기"""
        from schedule_helper.qt_input import QuickInput

        dialog = QuickInput(self.store)
        self.addCleanup(dialog.close)
        self.assertTrue(dialog.include_analysis_context.isChecked())
        dialog.include_analysis_context.setChecked(False)
        again = QuickInput(self.store)
        self.addCleanup(again.close)
        self.assertFalse(again.include_analysis_context.isChecked())
