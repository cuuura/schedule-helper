import gzip
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import PlanningStore


class WorkspaceMetadataTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "workspace.sqlite"
        self.store = DesktopStore(self.path)
        self.addCleanup(self.store.close)

    def test_categories_seed_rename_preserves_id_and_referenced_delete_is_rejected(self):
        self.assertEqual([row["name"] for row in self.store.categories()],
                         ["학사/학생/교무", "사업/예산", "시설/서무"])
        task = self.store.add_manual("예산 자료 정리")
        category = self.store.save_category("장부", "#337755")
        self.store.assign_category(task, category)
        self.store.set_setting("notification_category:장부", "2")
        self.store.save_category("회계 장부", "#337755", category_id=category)
        self.assertEqual(self.store.tasks()[0]["category"], "회계 장부")
        self.assertEqual(self.store.tasks()[0]["category_id"], category)
        self.assertEqual(self.store.get_setting("notification_category:회계 장부"), "2")
        with self.assertRaises(ValueError):
            self.store.delete_category(category)
        self.assertEqual(self.store.tasks()[0]["category_id"], category)
        self.store.delete_category(category, archive=True)
        self.assertEqual(self.store.tasks()[0]["category_id"], category)
        self.assertNotIn("회계 장부", self.store.ai_categories())

    def test_legacy_category_strings_are_retained_and_registered(self):
        task = self.store.add_manual("기존 업무")
        self.store._connection.execute("INSERT INTO task_board(task_id,state,category) VALUES (?,'할 일','옛 구분')", (task,))
        with DesktopStore(self.path) as reopened:
            category = next(row for row in reopened.categories() if row["name"] == "옛 구분")
            self.assertEqual(reopened.tasks()[0]["category_id"], category["id"])

    def test_local_category_habit_proposes_only_the_matching_task_without_model_metadata(self):
        category = self.store.save_category("교재 내부 분류")
        self.store.save_habit("category", "교재 사업", str(category))
        source = self.store.create_source("교재 사업 결과 제출\n별개 업무 시설 점검")
        tasks = [{"title": title, "due_date": None, "date_status": "none", "date_evidence": None}
                 for title in ("교재 사업 결과 제출", "시설 점검")]
        self.assertTrue(self.store.save_proposals(source, tasks))
        with DesktopStore(self.path) as reopened:
            first, second = reopened.source(source)["proposals"]
            self.assertEqual((first["category"], first["category_evidence"], first["category_grounded"]),
                             ("교재 내부 분류", "교재 사업", True))
            self.assertNotIn("category", second)
            self.assertEqual(reopened.tasks(), [])
            self.assertEqual(reopened.approve(source, [0, 1], confirmed_categories={0: "교재 내부 분류"}), 2)
            self.assertEqual([task["category"] for task in reopened.tasks()], ["교재 내부 분류", ""])

    def test_product_profile_upgrades_actual_legacy_fixture_and_keeps_a_backup(self):
        fixture = Path(__file__).with_name("fixtures") / "csharp-v071.sqlite3.gz"
        legacy = self.path.with_name("legacy.sqlite")
        legacy.write_bytes(gzip.decompress(fixture.read_bytes()))
        with DesktopStore(legacy, read_only=True) as previous:
            old = [(task["id"], task["title"], task["category"]) for task in previous.tasks()]
        with DesktopStore(legacy, product_profile=True) as upgraded:
            self.assertTrue(upgraded.migration_backup.is_file())
            self.assertEqual([(task["id"], task["title"], task["category"]) for task in upgraded.tasks()], old)
            names = {row["name"] for row in upgraded.categories()}
            self.assertTrue({category for _, _, category in old if category} <= names)
            self.assertTrue({"학사/학생/교무", "사업/예산", "시설/서무"} <= names)
        with DesktopStore(legacy, product_profile=True) as reopened:
            self.assertIsNone(reopened.migration_backup)

    def test_group_progress_separates_done_open_and_cancelled_and_reuses_source(self):
        source = self.store.create_source("교재 개발 사업 지시")
        second = self.store.create_source("별개 공문")
        proposals = [dict(title=title, due_date=None, date_status="none", date_evidence=None)
                     for title in ("교수 7명 확인서 취합", "결과보고서 제출", "수당 정산")]
        self.store.save_proposals(source, proposals)
        self.assertEqual(self.store.approve(source, [0, 1]), 2)
        self.assertEqual(self.store.approve(source, [2]), 1)
        self.store.register_source_manually(second, "독립 업무")
        self.assertNotEqual(self.store.work_group_for_source(source), self.store.work_group_for_source(second))
        task_a, task_b, task_c, _ = self.store.tasks()
        self.store.set_status(task_a["id"], "끝남")
        self.assertTrue(PlanningStore(self.store).archive_task(task_b["id"], cancel=True))
        group_id = self.store.work_group_for_source(source)
        self.assertEqual(self.store.work_group(group_id)["progress"], (1, 1, 1))
        self.assertEqual(self.store.work_group_progress()[group_id], (1, 2, 1))
        self.assertTrue(PlanningStore(self.store).archive_task(task_c["id"], cancel=True))
        self.assertEqual(self.store.work_group(group_id)["state"], "끝남")
        self.assertEqual(len(self.store.work_group(group_id)["tasks"]), 3)

    def test_rule_conflicts_are_visible_and_unrelated_scope_is_omitted(self):
        category = self.store.categories()[0]["id"]
        first = self.store.save_habit("category", "회의록", str(category), priority=1)
        self.store.save_habit("split", "결산", "separate", priority=1)
        self.assertEqual(self.store.habits_for("회의록 등록")["effects"], {"category": str(category)})
        revision = self.store.work_habits()[0]["revision"]
        self.store.save_habit("category", "회의록", str(category), habit_id=first, expected_revision=revision)
        with self.assertRaises(ValueError):
            self.store.save_habit("category", "회의록", str(category), habit_id=first, expected_revision=revision)
        other = str(self.store.categories()[1]["id"])
        # CH-11: saving a contradicting rule is refused now; a database that already holds one (older versions) is still read.
        with self.assertRaisesRegex(ValueError, "다른 값"):
            self.store.save_habit("category", "회의록", other, priority=1)
        with self.store._write() as db:
            db.execute("INSERT INTO work_habits(kind,match_text,effect,priority,enabled,revision,category_id) "
                       "VALUES ('category','회의록',?,1,1,1,?)", (other, int(other)))
        selected = self.store.habits_for("회의록 등록")
        self.assertEqual(selected["effects"], {})
        self.assertEqual(selected["conflicts"], ("category",))
        self.assertEqual(self.store.get_setting("rule_auto_learning", "0"), "0")

    def test_one_input_can_link_distinct_verified_sections_without_cross_group_guess(self):
        source = self.store.create_source(
            "제목: 정산 안내\n예산 보고서 제출\n\n제목: 장비 확인\n점검표 회신\n"
        )
        proposals = [dict(title=title, due_date=None, date_status="none", date_evidence=None,
                          group_label=heading, group_evidence=quote) for title, heading, quote in (
            ("예산 보고서 제출", "정산 안내", "제목: 정산 안내 예산 보고서 제출"),
            ("점검표 회신", "장비 확인", "제목: 장비 확인 점검표 회신"),
            ("실험실 확인", "정산 안내", "제목: 정산 안내 예산 보고서 제출"),
        )]
        self.store.save_proposals(source, proposals)
        record = self.store.source(source)
        self.assertEqual([item.get("group_label") for item in record["proposals"]], ["정산 안내", "장비 확인", None])
        self.assertEqual(self.store.approve(source, [0, 1]), 2)
        groups = [self.store.work_group(group_id) for group_id in self.store.work_groups_for_source(source)]
        self.assertEqual([(g["title"], [item["title"] for item in g["tasks"]], g["sources"]) for g in groups],
                         [("정산 안내", ["예산 보고서 제출"], [source]), ("장비 확인", ["점검표 회신"], [source])])

    def test_receipt_habit_defaults_are_bound_before_restart_and_do_not_change_actual_deadline(self):
        import json

        source = self.store.create_source("교재 결과보고서 제출 마감 2030-12-31")
        first = self.store.save_habit("reminder_start", "교재", "2")
        self.store.save_habit("default_clock", "교재", "09:30")
        raw = json.dumps({"tasks": [dict(title="교재 결과보고서 제출", due_date="2030-12-31",
                                        date_status="explicit", date_evidence="마감 2030-12-31")]})
        self.assertTrue(self.store.save_receipt(source, raw, expected_revision=0, habit_defaults=(2, "09:30")))
        self.store.save_habit("reminder_start", "교재", "4", habit_id=first, expected_revision=1)
        with DesktopStore(self.path) as reopened:
            self.assertEqual(reopened.replay_receipt(source), "applied")
            self.assertEqual(reopened.approve(source, [0]), 1)
            task = reopened.tasks()[0]
            self.assertEqual((task["due"], task["due_time"], task["habit_start_days"], task["habit_clock"]),
                             ("2030-12-31", None, 2, "09:30"))

    def test_mixed_source_habit_cannot_change_unrelated_siblings(self):
        import json

        titles = ("교재 보고서 제출", "시설 점검표 제출")
        source = self.store.create_source("\n".join(title + " 마감 2030-12-31" for title in titles))
        response = json.dumps({"tasks": [dict(title=title, due_date="2030-12-31", date_status="explicit",
                                               date_evidence="마감 2030-12-31") for title in titles]})
        self.assertTrue(self.store.save_receipt(source, response, habit_defaults=(2, "09:30", "교재", "교재")))
        self.assertEqual(self.store.replay_receipt(source), "applied")
        self.assertEqual(self.store.approve(source, [0, 1]), 2)
        self.assertEqual([(task["habit_start_days"], task["habit_clock"]) for task in self.store.tasks()],
                         [(2, "09:30"), (None, None)])

    def test_repeated_explicit_corrections_are_scanned_and_approved_once_with_undo(self):
        from schedule_helper.operations import save_details

        title = "동일 결산 업무"
        details = dict(condition="", completion_check="", priority=0, lead_days=0,
                       habit_start_days=2, habit_clock="09:00", habit_split="separate")
        for _ in range(3):
            task_id = self.store.add_manual(title, "2030-12-31")
            original = next(task for task in self.store.tasks() if task["id"] == task_id)
            save_details(self.store, original, title, original["due"], details, "사업/예산")
        self.assertEqual(self.store.habit_suggestions(), [])
        self.store.refresh_habit_suggestions()
        proposals = self.store.habit_suggestions()
        self.assertEqual({(row["kind"], row["effect"]) for row in proposals},
                         {("category", "2"), ("reminder_start", "2"), ("default_clock", "09:00"), ("split", "separate")})
        proposal = next(row for row in proposals if row["kind"] == "category")
        with DesktopStore(self.path) as reopened:
            habit = reopened.accept_habit_suggestion(proposal["id"], proposal["revision"])
            self.assertIsNotNone(habit)
            self.assertIsNone(reopened.accept_habit_suggestion(proposal["id"], proposal["revision"]))
            self.assertEqual(reopened.habits_for(title)["effects"], {"category": "2"})
            accepted = next(row for row in reopened.habit_suggestions(include_resolved=True) if row["id"] == proposal["id"])
            self.assertTrue(reopened.undo_habit_suggestion(accepted["id"], accepted["revision"]))
            self.assertEqual(reopened.habits_for(title)["effects"], {})

    def test_opt_in_builds_candidates_without_enabling_rules_and_rejects_stale_approval(self):
        from schedule_helper.operations import save_details

        title, due = "정산 근거 검토", "2031-01-31"
        self.assertIsNone(self.store.get_setting("rule_auto_learning"))
        self.store.set_setting("rule_auto_learning", "1")
        details = dict(condition="", completion_check="", priority=0, lead_days=0, habit_clock="09:15")
        for _ in range(3):
            task_id = self.store.add_manual(title, due)
            original = next(task for task in self.store.tasks() if task["id"] == task_id)
            save_details(self.store, original, title, due, details, "")

        with DesktopStore(self.path) as reopened:
            proposal, = reopened.habit_suggestions()
            self.assertEqual((proposal["kind"], proposal["effect"], proposal["observations"]),
                             ("default_clock", "09:15", 3))
            self.assertEqual(reopened.habits_for(title)["effects"], {})
            original = next(task for task in reopened.tasks() if task["id"] == task_id)
            save_details(reopened, original, title, due, dict(details, habit_clock="10:15"), "")
            self.assertEqual(reopened.habit_suggestions(), [])
            with self.assertRaisesRegex(ValueError, "반복 수정 근거가 변경"):
                reopened.accept_habit_suggestion(proposal["id"], proposal["revision"])
            self.assertEqual(reopened.habits_for(title)["effects"], {})
            self.assertEqual({task["due"] for task in reopened.tasks()}, {due})
