"""Exercise actual Qt inputs against a temporary DB, then seed release screenshots."""
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QCheckBox, QDialogButtonBox, QMessageBox
from schedule_helper.desktop import Workspace, STYLE, today
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.qt_input import QuickInput

def main(folder):
    folder.mkdir(parents=True, exist_ok=False)
    app = QApplication([])
    app.setStyleSheet(STYLE)
    from time import monotonic, sleep
    from schedule_helper.command_store import set_review_mode
    quote = "성적 입력 점검표를 2027-03-15 17:00까지 제출 · 도착분만 인정"
    payload = {"tasks":[{"title":"성적 입력 점검표 제출","due_date":"2027-03-15","date_status":"explicit",
                         "date_evidence":quote, "category":"교무", "category_evidence":"교무처 공문", "due_time":"17:00", "due_time_evidence":quote, "condition":"도착분만 인정"}]}

    def analyze(store):
        store.set_setting("notification_category:교무", "2")
        store.set_setting("ai_engine", "claude-code")
        ui = QuickInput(store)
        ui.show()
        QApplication.clipboard().setText("교무처 공문 · "+quote)
        ui.paste()
        ui.engine = lambda *a,**kw: json.dumps(payload, ensure_ascii=False)
        ui.start()
        cutoff=monotonic()+10
        while ui.cancel and monotonic()<cutoff:
            app.processEvents()
            sleep(.01)
        return ui

    with TemporaryDirectory() as temp:
        # "중요한 것만 확인": a dated, quoted notice registers by itself and shows the automatic registration.
        with DesktopStore(Path(temp)/"automatic.sqlite3") as automatic:
            ui = analyze(automatic)
            assert ui.message.text()=="자동 등록 1건", ui.message.text()
            assert len(automatic.tasks())==1 and automatic.tasks()[0]["due"]=="2027-03-15"
            ui.close()
        # The desktop path: [AI 분석] closes Quick Input and the analysis registers in the background (BG-01..BG-03, BG-07).
        for mode, kind, title in ((None, "registered", "자동 등록 1건"), ("confirm", "review", "확인할 제안 1건")):
            with DesktopStore(Path(temp)/f"background-{kind}.sqlite3") as background:
                set_review_mode(background, mode)
                background.set_setting("ai_engine", "claude-code")
                window = Workspace(background)
                window.clock.stop()
                window.show()
                window.open_input()
                quick = window.dialog
                quick.add("교무처 공문 · "+quote)
                quick.engine = lambda *a, **kw: json.dumps(payload, ensure_ascii=False)
                quick.analyze_button.click()
                assert not quick.isVisible(), "Quick Input stayed open after [AI 분석]"
                cutoff = monotonic()+10
                while (window.analyses.running() or not window.result_notices) and monotonic() < cutoff:
                    app.processEvents()
                    sleep(.01)
                notice = window.result_notices[-1]
                assert (notice.kind, notice.title) == (kind, title), (notice.kind, notice.title)
                assert len(background.tasks()) == (1 if kind == "registered" else 0)
                if kind == "review":  # review stays possible: the source reopens from the review queue
                    window.open_input(notice.source_id)
                    assert window.dialog.results.count() == 1
                window.close()
        db = Path(temp)/"registration.sqlite3"
        with DesktopStore(db) as store:
            # The manual approval flow (time, condition and category dialog) is what this check exercises.
            set_review_mode(store, "confirm")
            ui = analyze(store)
            assert ui.results.count()==1, ui.message.text()
            ui.results.item(0).setCheckState(Qt.Checked)
            def confirm_time_and_condition():
                dialog = app.activeModalWidget()
                if dialog is None or dialog.windowTitle() != "마감 시각·조건·분류 확인":
                    app.exit(2)
                    return
                for box in dialog.findChildren(QCheckBox):
                    box.setChecked(True)
                dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Save).click()
            with patch.object(QMessageBox,"question",return_value=QMessageBox.Yes):
                QTimer.singleShot(30,confirm_time_and_condition)
                ui.approve()
        with DesktopStore(db) as store:
            assert len(store.tasks())==1 and store.tasks()[0]["due"]=="2027-03-15"
            assert store.tasks()[0]["category"] == "교무"
            assert store.linked_sources(store.tasks()[0]["id"])
            from schedule_helper.operations import task_plan
            details = task_plan(store,store.tasks()[0]["id"])
            assert details["due_time"]=="17:00" and details["condition"]=="도착분만 인정"
            assert store.approve(ui.source_id,[0])==0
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
                next_due = (today()+timedelta(days=4)).isoformat()
                from schedule_helper.command_store import CommandService
                commands = CommandService(store)
                chat = commands.begin(f"{title} 마감을 {next_due}로 변경해 줘.", [task])
                commands.save(chat["id"], {
                    "schema_version": 1, "request_id": chat["request_key"], "operations": [
                        {"id": "deadline", "action": "RESCHEDULE_TASK", "target": "t1",
                         "payload": {"date": next_due}}]})
                assert commands.review(chat["id"])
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
        source=store.create_source(header+"\n교무 · 교재 개발 사업 안내\n제출 항목  결과보고서\n"+evidence)
        store.save_receipt(source,json.dumps({"document":{"number":"교무-137","sender":"교무처","issued":"2027-03-01","evidence":"공문번호: 교무-137"},
            "tasks":[{"title":"교재 개발 결과보고서 제출","due_date":"2027-03-15",
            "date_status":"explicit","date_evidence":evidence,"category":"교무","category_evidence":"교무 · 교재 개발 사업 안내","due_time":"17:00","due_time_evidence":evidence,"condition":"도착분"}]},ensure_ascii=False))
        assert store.replay_receipt(source)=="applied"
        store.create_source("학과 운영비 집행 계획 제출 안내\n담당자에게 제출 일정을 확인해 주세요.",
            images=[("image/png", (Path(__file__).resolve().parents[1]/"poc2_fixtures"/"table.png").read_bytes())])
        unverified = store.create_source("기한은 추후 안내합니다. 시설 점검표를 준비하세요.")
        store.save_receipt(unverified, json.dumps({"tasks":[{
            "title":"시설 점검표 준비", "due_date":"2030-12-31", "date_status":"explicit",
            "date_evidence":"2030년 12월 31일까지 제출"}]}, ensure_ascii=False))
        assert store.replay_receipt(unverified) == "applied"
        assert store.source(unverified)["proposals"][0]["date_grounded"] is False
        omitted = store.create_source("예산서 제출 안내\n제출 기한은 수신 후 3영업일 이내입니다.")
        store.save_receipt(omitted, json.dumps({"tasks": [{
            "title": "예산서 제출", "due_date": None, "date_status": "none", "date_evidence": None,
        }]}, ensure_ascii=False), review_mode=2)
        assert store.replay_receipt(omitted) == "applied"
        assert store.source(omitted)["proposals"][0]["deadline_omitted"]
        excluded = store.create_source("학과 회람 · 참고용 행사 안내")
        assert store.dismiss_source(excluded)
        retry = store.create_source("교과목 변경 신청서 제출")
        store.mark_analysis_failed(retry, store.source(retry)["revision"])
        from schedule_helper.command_store import CommandService
        commands = CommandService(store)
        task = store.add_manual("시험 회의실 예약")
        deletion = commands.begin("시험 회의실 예약 업무를 영구 삭제해 줘", [task])
        result = commands.save(deletion["id"], {
            "schema_version": 1, "request_id": deletion["request_key"],
            "operations": [{"id": "remove", "action": "DELETE_TASK", "target": "t1", "payload": {}}],
        })
        assert (result["pending"], result["applied"]) == (1, 0)
    print("PASS Qt paste, local receipt, selected approval, durable linked task after restart")
if __name__=="__main__":
    errors = []
    def report_exception(kind, value, traceback):
        errors.append(kind.__name__)
        sys.__excepthook__(kind, value, traceback)
    sys.excepthook = report_exception
    main(Path(sys.argv[1]))
    if errors:
        raise RuntimeError(f"Unhandled Qt exceptions: {errors}")
