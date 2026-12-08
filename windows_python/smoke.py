"""Exercise actual Qt inputs against a temporary DB, then seed release screenshots."""
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtWidgets import QApplication
from schedule_helper.desktop import Workspace, STYLE, today
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.qt_common import ManualFields
from schedule_helper.qt_input import QuickInput

def main(folder):
    folder.mkdir(parents=True, exist_ok=False)
    app = QApplication([])
    app.setStyleSheet(STYLE)
    quote = "성적 입력 점검표를 2027-03-15 17:00까지 제출 · 도착분만 인정"

    with TemporaryDirectory() as temp:
        # Quick Input keeps pasted text in the inbox ("입력함에 보관"); nothing is analysed inside the app.
        with DesktopStore(Path(temp)/"inbox.sqlite3") as store:
            ui = QuickInput(store)
            ui.show()
            QApplication.clipboard().setText("교무처 공문 · "+quote)
            ui.paste()
            assert ui.source_id and store.source(ui.source_id)["state"] == "pending"
            assert ui.store_button.text() == "입력함에 보관" and not hasattr(ui, "analyze_button")
            assert ui.store_in_inbox() and not ui.isVisible()
            assert [r["id"] for r in store.sources()] == [ui.source_id] and not store.tasks()
            # Direct registration from a saved source: the source is linked and leaves the inbox.
            manual = QuickInput(store, source_id=ui.source_id)
            fields = ManualFields(("성적 입력 점검표 제출", "2027-03-15"))
            fields.extra = {"due_time": "17:00", "category": None, "importance": 1}
            import schedule_helper.qt_input as qt_input
            original, qt_input.manual_fields = qt_input.manual_fields, lambda *a, **k: fields
            try:
                manual.manual_task()
            finally:
                qt_input.manual_fields = original
            assert len(store.tasks()) == 1 and store.tasks()[0]["due"] == "2027-03-15"
            assert store.linked_sources(store.tasks()[0]["id"])
        # An AI app's change (through the MCP server) shows once as "Claude가 N건 등록함" and undoes by batch.
        db = Path(temp)/"agent.sqlite3"
        DesktopStore(db, product_profile=True).close()
        from schedule_helper.mcp_server import McpServer
        server = McpServer(db, notify=lambda: None)
        server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                       "params": {"protocolVersion": "2025-06-18", "clientInfo": {"name": "claude-ai", "version": "1"}}})
        with DesktopStore(db, product_profile=True) as store:
            window = Workspace(store)
            window.clock.stop()
            window.show()
            server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
                "name": "add_tasks", "arguments": {"tasks": [{"title": "성적 입력 점검표 제출", "due": "2027-03-15"},
                                                              {"title": "예산서 제출", "due": "2027-03-20"}]}}})
            window.refresh()
            notice = window.result_notices[-1]
            assert notice.title == "Claude가 2건 등록함" and notice.action_labels == ["보기", "되돌리기"], notice.title
            window.refresh()
            assert len(window.result_notices) == 1, "the same batch was announced twice"
            assert "연결됨" in window.agent_chip.text()
            from unittest.mock import patch
            from PySide6.QtWidgets import QMessageBox
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                notice.run("되돌리기")
            assert not [t for t in store.tasks() if t["title"] in ("성적 입력 점검표 제출", "예산서 제출")]
            window.close()
    with DesktopStore(folder/"sample.sqlite3") as store:
        from schedule_helper.planning import PlanningStore
        planning = PlanningStore(store)
        log_text = "지난해 12월 3일, 시설팀과 난방기 정기점검을 진행했습니다."
        draft = planning.start_history_draft(log_text, document={
            "file_name": "시설팀 업무일지.txt", "data": log_text.encode(), "extracted_text": log_text,
            "status": "extracted", "detail": "이 PC에서 본문을 읽었습니다.",
        })
        planning.save_history_draft(draft, f"난방기 정기점검\t{today().year - 1}-12-03\t시설")
        year = today().year
        planning.import_annual(f"학기말 점검 회의\t{year - 1}-12-01\t교무\t종강")
        planning.import_annual(f"종강\t{year - 1}-12-18\n종강\t{year}-12-17", academic=True)
        from datetime import timedelta
        grouped = (("참여 교수 확인서 취합", 1), ("교재 개발 결과보고서 제출", 6))
        notice_text = "교재 개발 사업 안내\n" + "\n".join(
            f"{title} 기한 {(today()+timedelta(days=offset)).isoformat()}" for title, offset in grouped)
        group_source = store.create_source(notice_text)
        store.save_proposals(group_source, [
            {"title": title, "due_date": (today()+timedelta(days=offset)).isoformat(),
             "date_status": "explicit", "date_evidence": line}
            for (title, offset), line in zip(grouped, notice_text.splitlines()[1:])])
        assert store.approve(group_source, [0, 1]) == 2
        grouped_tasks = {row["title"]: row["id"] for row in store.tasks()}
        categories = {row["name"]: row["id"] for row in store.categories()}
        for title, offset, status in (("기자재 수리 견적 회신",-1,"할 일"),("참여 교수 확인서 취합",1,"하는 중"),
                ("강의실 변경 결재",2,"기다리는 중"),("수강 정정 공지",0,"끝남"),("교재 개발 결과보고서 제출",6,"할 일")):
            task = grouped_tasks.get(title) or store.add_manual(title,(today()+timedelta(days=offset)).isoformat())
            name = "시설/서무" if "기자재" in title or "강의실" in title else "사업/예산" if "교재" in title else "학사/학생/교무"
            store.assign_category(task, categories[name])
            if status == "기다리는 중":
                assert planning.set_waiting(task, today() + timedelta(days=1), recheck_time="09:00")
            else:
                store.set_status(task,status)
            if status == "하는 중":
                store.set_setting(f"notification_task:{task}", "3")
                store._connection.execute("UPDATE task_plan SET lead_days=? WHERE task_id=?", (2, task))
        # A waiting task whose recheck time has already passed: the 확인함 shows a "대기 재확인" row for it.
        overdue = store.add_manual("장비 납품 회신 확인", (today()+timedelta(days=3)).isoformat())
        store.assign_category(overdue, categories["시설/서무"])
        assert planning.set_waiting(overdue, today() - timedelta(days=1), recheck_time="09:00")
        evidence = "교재 개발 결과보고서 제출 기한 2027-03-15 17:00까지 도착분"
        header = "공문번호: 교무-137\n발신처: 교무처\n시행일: 2027-03-01"
        prior = store.create_source(header)
        from schedule_helper.operations import confirm_key
        confirm_key(store, prior, "교무-137", "교무처", "2027-03-01")
        store.register_source_manually(prior, "교재 개발 보고서 서식 확인")
        store.create_source(header+"\n교무 · 교재 개발 사업 안내\n제출 항목  결과보고서\n"+evidence)
        store.create_source("학과 운영비 집행 계획 제출 안내\n담당자에게 제출 일정을 확인해 주세요.",
            images=[("image/png", (Path(__file__).resolve().parents[1]/"poc2_fixtures"/"table.png").read_bytes())])
        store.create_source("기한은 추후 안내합니다. 시설 점검표를 준비하세요.")
        excluded = store.create_source("학과 회람 · 참고용 행사 안내")
        assert store.dismiss_source(excluded)
        from schedule_helper.command_store import CommandService
        CommandService(store).request_workspace_reset()  # the 확인함 keeps the data-reset confirmation row
    print("PASS Qt paste, inbox keep, manual registration, agent notice and undo, sample seed")
if __name__=="__main__":
    errors = []
    def report_exception(kind, value, traceback):
        errors.append(kind.__name__)
        sys.__excepthook__(kind, value, traceback)
    sys.excepthook = report_exception
    main(Path(sys.argv[1]))
    if errors:
        raise RuntimeError(f"Unhandled Qt exceptions: {errors}")
