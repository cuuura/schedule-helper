from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from schedule_helper.desktop_store import DesktopStore
from schedule_helper.planning import PlanningStore
from schedule_helper.search_filters import parse_filter_reply


class SearchFilterTests(TestCase):
    def test_korean_substring_and_combined_filters_find_the_linked_original(self):
        with TemporaryDirectory() as folder, DesktopStore(Path(folder) / "records.sqlite3") as store:
            first = store.create_source("계획 원본", memo="정산 관련 메모")
            second = store.create_source("이전 정산 원본")
            store.register_source_manually(first, "제출 확인", "2028-04-14")
            store.register_source_manually(second, "제출 확인", "2028-05-14")
            ident = store.tasks()[0]["id"]
            store._connection.execute("INSERT INTO task_board(task_id,state,category) VALUES (?,'하는 중','교무')", (ident,))
            store._connection.execute("UPDATE task_plan SET priority=1 WHERE task_id=?", (ident,))
            planning = PlanningStore(store)
            results = planning.search("정산", category="교무", status="하는 중", priority=1,
                                      first="2028-04-01", last="2028-04-30", date_field="due")
            self.assertEqual([(row["kind"], row["id"]) for row in results], [("원본", first)])
            self.assertEqual(planning.search("'; DROP TABLE tasks; --"), [])
            self.assertEqual(len(store.tasks()), 2)

    def test_filter_contract_never_accepts_mutation_or_unknown_category(self):
        data = {"intent": "QUERY_LOCAL", "query": "정산", "category": "교무", "status": None,
                "priority": None, "first": None, "last": None, "date_field": "created", "clarification": ""}
        self.assertEqual(parse_filter_reply(data, ["교무"])["query"], "정산")
        for malformed in (dict(data, operation="DELETE"), dict(data, category="알 수 없음"),
                          dict(data, first="2028-04-01", last="2028-03-01")):
            with self.assertRaises(ValueError):
                parse_filter_reply(malformed, ["교무"])

    def test_received_period_can_find_unlinked_material_without_a_task_filter(self):
        with TemporaryDirectory() as folder, DesktopStore(Path(folder) / "records.sqlite3") as store:
            ident = store.create_source("정산 파일")
            store._connection.execute("UPDATE ai_registration_requests SET created_utc=? WHERE id=?",
                                      ("2028-05-01T16:00:00+00:00", ident))
            planning = PlanningStore(store)
            rows = planning.search("정산", first="2028-05-02", last="2028-05-02", date_field="received")
            self.assertEqual([(row["kind"], row["id"]) for row in rows], [("원본", ident)])
            self.assertEqual(planning.search("정산", last="2028-05-01", date_field="received"), [])

    def test_ai_search_sends_only_question_and_category_allowlist(self):
        import json
        from unittest.mock import patch
        from schedule_helper.search_filters import propose_filters

        response = dict(intent="QUERY_LOCAL", query="정산", category="교무", status=None, priority=3,
                        first=None, last=None, date_field="received", clarification="")
        with patch("schedule_helper.claude._run_request", return_value=json.dumps(response)) as request:
            self.assertEqual(propose_filters("낮은 정산 찾아줘", ["교무"]), response)
        body, images = request.call_args.args[:2]
        self.assertEqual(images, ())
        self.assertEqual(set(json.loads(body)), {"question", "categories", "today_kst"})
