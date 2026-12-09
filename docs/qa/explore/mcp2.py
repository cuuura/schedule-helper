import sys
exec(open(__file__.replace("mcp2.py", "mcp_direct.py"), encoding="utf-8").read().split("db = tmp / \"m.sqlite\"")[0])
init = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "e", "version": "1"}}
db = tmp / "m2.sqlite"
c = C(db); c.rpc("initialize", init)


def t(label, tool, args=None, n=600):
    r = c.call(tool, args or {})
    txt = json.loads(r[0])["result"]["content"][0]["text"] if r and r[0].startswith("{") else str(r)
    print(f"--- {label}\n    {txt[:n]}".replace("\n ", "\n    "), flush=True)
    return txt


t("add A", "add_task", {"title": "A업무", "category": "사업/예산", "due": "2026-12-20"})
t("add B", "add_task", {"title": "B업무"})
t("undo -> then add C reuse id?", "undo_last")
t("add C", "add_task", {"title": "C업무"})
t("habits add conflict", "set_habits", {"add": [{"kind": "category", "contains": "공문", "value": "사업/예산"},
                                                {"kind": "category", "contains": "공문서", "value": "시설/서무"}]})
t("habits add dup in one call", "set_habits", {"add": [{"kind": "reminder_start", "contains": "x", "value": "3"},
                                                       {"kind": "reminder_start", "contains": "x", "value": "3"}]})
t("habits value out of range", "set_habits", {"add": [{"kind": "reminder_start", "contains": "y", "value": "-1"}]})
t("habits value text", "set_habits", {"add": [{"kind": "reminder_start", "contains": "y", "value": "사흘"}]})
t("habits empty contains", "set_habits", {"add": [{"kind": "category", "contains": "", "value": "사업/예산"}]})
t("habits unknown category", "set_habits", {"add": [{"kind": "category", "contains": "z", "value": "없는구분"}]})
t("list_habits", "list_habits", n=900)
t("habits disable all", "set_habits", {"disable": [1, 2]})
t("undo habits", "undo_last")
# user edits task in the app (direct DB) after AI change, then undo
t("add D (AI)", "add_task", {"title": "D업무"})
s = DesktopStore(db); did = [x["id"] for x in s.tasks() if x["title"] == "D업무"][0]
s.set_status(did, "완료", actor="status"); s.close()
t("undo after user completed D in app", "undo_last")
t("list all", "list_tasks", {"status": "전체"}, 900)
t("set_categories rename merge", "set_categories", {"categories": ["사업", "시설/서무", "학사/학생/교무"], "rename": [{"from": "사업/예산", "to": "사업"}]})
t("get_task A", "get_task", {"task_id": 1})
t("undo set_categories", "undo_last")
t("list_categories", "list_categories", n=500)
t("set_categories 31", "set_categories", {"categories": [f"c{i}" for i in range(31)]})
t("set_categories dup fold", "set_categories", {"categories": ["가", "가 ", "ＡＢ", "ab"]})
t("update_task due bad", "update_task", {"task_id": 1, "due": "내일"})
t("update_task no change", "update_task", {"task_id": 1})
t("update_task clear due w/ time", "update_task", {"task_id": 1, "due": ""})
t("set_status 완료 twice", "set_status", {"task_id": 1, "status": "완료"})
t("set_status 완료 again", "set_status", {"task_id": 1, "status": "완료"})
t("undo", "undo_last"); t("undo", "undo_last"); t("undo", "undo_last")
t("importance bad", "add_task", {"title": "imp", "importance": 99})
t("note 100k", "add_task", {"title": "longnote", "note": "가" * 100000})
t("source_text 1M", "add_task", {"title": "bigsrc", "source_text": "가" * 1000000}, n=300)
t("title newline", "add_task", {"title": "줄\n바꿈"})
t("title leading spaces/dup", "add_task", {"title": "  C업무  "})
c.p.kill()
