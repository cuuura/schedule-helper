"""Seed an isolated Windows profile and inspect the packaged reset across process restarts."""

import argparse
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3

from schedule_helper.command_store import CommandService
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.operations import link_source
from schedule_helper.planning import KST, PlanningStore
from schedule_helper.task_links import save_links
from schedule_helper.task_semantics import save_memo
from schedule_helper.working_database import validate_workspace_snapshot


TASK_A = "초기화 시험 · 시설 점검"
TASK_B = "초기화 시험 · 기자재 확인"
CATEGORY = "초기화 시험 구분"
SETTINGS = {"setup_completed_version": "1", "work_end": "17:37",
            "source_retention": "path", "notification_mode": "0",
            "notification_date_only_time": "16:42", "command_review_mode": "auto",
            "completion_learning": "1"}  # the fixture needs learned reminder suggestions; the switch is off by default
WORK_TABLES = ("tasks", "ai_registration_requests", "ai_task_sources", "source_attachment_files",
               "attachment_objects", "task_history", "history_import_drafts", "recurrence_rules", "recurrence_occurrences",
               "habit_proposals", "habit_evidence", "work_habits", "task_memo", "task_links", "academic_events")


def _check(condition, message):
    if not condition:
        raise RuntimeError(message)


def _digest(path):
    return sha256(path.read_bytes()).hexdigest()


def _database(profile):
    return profile / "Local" / "ScheduleHelper" / "data" / "schedule.db"


def _counts(db):
    return {table: db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in WORK_TABLES}


def _object_files(db_path):
    root = db_path.parent / "attachments" / db_path.name
    return sorted(path.relative_to(db_path.parent).as_posix()
                  for path in root.rglob("*") if path.is_file())


def _work_digest(db):
    fields = {
        "tasks": "id,title,created_at,completed_at,reminder_at",
        "ai_registration_requests": "id,input,state,memo",
        "source_attachment_files": "request_id,kind,position,mode,object_sha256,external_locator",
        "task_history": "id,task_id,title,event,at_utc",
    }
    content = {table: [tuple(row) for row in db.execute(f"SELECT {columns} FROM {table} ORDER BY {columns}")]
               for table, columns in fields.items()}
    return sha256(json.dumps(content, ensure_ascii=False).encode("utf-8")).hexdigest()


def _seed(profile):
    path = _database(profile)
    _check(not path.exists(), "The reset fixture requires a new database in the isolated profile")
    external = profile / "synthetic-external.txt"
    external.write_text("작업공간 밖의 합성 원본", encoding="utf-8")
    png = (Path(__file__).resolve().parents[1] / "examples" / "registration" / "notice-page-1.png").read_bytes()
    doc = {"file_name": external.name, "data": external.read_bytes(), "extracted_text": "합성 원본",
           "status": "extracted", "detail": ""}
    with DesktopStore(path, product_profile=True) as store:
        planning = PlanningStore(store)
        for key, value in SETTINGS.items():
            store.set_setting(key, value)
        store.set_setting("source_retention", "copy")
        category_id = store.save_category(CATEGORY, "#285A91")
        first = store.add_manual(TASK_A)
        second = store.add_manual(TASK_B)
        store.assign_category(first, category_id)
        with store._write() as db:
            save_memo(db, first, "초기화 시험 · 업무 메모")  # DI-08: the memo table must be emptied by the reset too
            save_links(db, first, [{"url": "https://example.ac.kr/reset", "label": "초기화 시험"}])  # and the link table
        store.set_setting(f"notification_task:{first}", "2")
        store.set_status(second, "하는 중")
        shared = store.create_source("두 업무의 합성 공문", [("image/png", png)])
        # The normal link operation closes a source after processing it. An existing
        # shared source can have multiple task links from registration of proposals.
        link_source(store, shared, first, None)
        with store._write() as db:
            db.execute("INSERT INTO ai_task_sources(task_id,request_id) VALUES (?,?)", (second, shared))
        store.set_setting("source_retention", SETTINGS["source_retention"])
        linked = store.create_source(documents=[doc], attachment_paths={("document", 0): external})
        link_source(store, linked, second, None)
        store.create_source("합성 미처리 초안", memo="업무 초기화 시험용")
        planning.start_history_draft("합성 업무일지 초안")
        from schedule_helper.academic_events import AcademicEvents  # 학사 일정 (a period and a day) written the way an AI app does

        AcademicEvents(store).add_many([{"title": "초기화 시험 방학", "start": "2027-06-21", "end": "2027-08-31", "kind": "학기·방학"},
                                        {"title": "초기화 시험 개강", "start": "2027-09-01", "kind": "학기·방학"}], actor="agent")
        today = datetime.now(KST).date()
        planning.add_recurrence("초기화 시험 반복", today, 1)
        planning.refresh_today()
        for age in range(3, 0, -1):
            ident = store.add_manual("초기화 시험 업무 습관")
            store.set_status(ident, "완료")
            with store._write() as db:
                db.execute("UPDATE tasks SET completed_at=? WHERE id=?",
                           ((datetime.now(KST) - timedelta(days=age)).isoformat(), ident))
        planning.refresh_habits()
        store.save_habit("default_clock", "합성 공문", "09:30")
        manual = planning.backup(profile / "synthetic-manual.sqlite3")
        auto = planning.daily_backup()
        _check(auto is not None, "Could not create initial automatic snapshot")
        counts = _counts(store._connection)
        _check(all(counts.values()), f"Incomplete reset fixture: {counts}")
        initial = {"counts": counts, "first": first, "shared": shared, "linked": linked, "categories": store.categories(),
                   "work_digest": _work_digest(store._connection),
                   "files": {str(item.relative_to(profile)): _digest(item) for item in (manual, external)},
                   "auto": str(auto.relative_to(profile)),  # the app refreshes today's automatic backup, so it is checked by content
                   "objects": _object_files(path),
                   "source_digests": {"shared": sha256(png).hexdigest(), "linked": _digest(external)}}
        _check(initial["objects"], "The seed did not create a physically copied original")
        (profile / "reset-fixture.json").write_text(json.dumps(initial, ensure_ascii=False), encoding="utf-8")
    print(f"Prepared synthetic reset fixture: {counts}")


def _verify(profile, phase):
    path = _database(profile)
    initial = json.loads((profile / "reset-fixture.json").read_text(encoding="utf-8"))
    before = phase in ("requested", "cancelled")
    with DesktopStore(path, read_only=True, require_existing=True) as store:
        counts = _counts(store._connection)
        expected = initial["counts"] if before else dict.fromkeys(WORK_TABLES, 0)
        _check(counts == expected, f"{phase}: expected {expected}, observed {counts}")
        if before:
            _check(_work_digest(store._connection) == initial["work_digest"], f"{phase}: existing work content changed")
        _check({key: store.get_setting(key) for key in SETTINGS} == SETTINGS, f"{phase}: settings changed")
        _check(store.categories() == initial["categories"], f"{phase}: work categories changed")
        _check(store.get_setting(f"notification_task:{initial['first']}") == ("2" if before else None),
               f"{phase}: per-task notification policy differs from the expected scope")
        pending_resets = sum(row["reset"] for row in CommandService(store).pending())
        _check(pending_resets == int(phase == "requested"), f"{phase}: unexpected queued reset count {pending_resets}")
        for name, digest in initial["files"].items():
            _check(_digest(profile / name) == digest, f"{phase}: pre-existing file changed: {name}")
        automatic = profile / initial["auto"]
        _check(automatic.is_file(), f"{phase}: today's automatic backup is missing")
        with closing(sqlite3.connect(automatic.as_uri() + "?mode=ro", uri=True)) as db:
            validate_workspace_snapshot(db, full=True)
            if before:  # refreshed by the app at start, but still the pre-reset work
                _check(_counts(db) == initial["counts"] and _work_digest(db) == initial["work_digest"],
                       f"{phase}: today's automatic backup lost the pre-reset work")
        _check(_object_files(path) == (initial["objects"] if before else []),
               f"{phase}: managed original files differ from the expected scope")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            validate_workspace_snapshot(db, full=True)
        backups = sorted(PlanningStore(store).backup_directory.glob("automatic-*-reset-*.sqlite3"))
        if before:
            _check(not backups, f"{phase}: unexpected pre-approval reset backup")
        else:
            recovered = []
            for candidate in backups:
                with closing(sqlite3.connect(candidate.as_uri() + "?mode=ro", uri=True)) as db:
                    validate_workspace_snapshot(db, full=True)
                    if _counts(db) == initial["counts"] and _work_digest(db) == initial["work_digest"]:
                        restored_path = profile / "synthetic-restored.sqlite3"
                        if not restored_path.exists():
                            PlanningStore.copy_database(candidate, restored_path)
                        with DesktopStore(restored_path, read_only=True, require_existing=True) as restored:
                            _check(_counts(restored._connection) == initial["counts"], "Restored snapshot work counts differ")
                            for key in ("shared", "linked"):
                                source = restored.source(initial[key])
                                restored_data = source["attachment_files"][0]["data"] if source else None
                                _check(restored_data and sha256(restored_data).hexdigest() == initial["source_digests"][key],
                                       f"Restored {key} source bytes differ from the initial fixture")
                        recovered.append(candidate.name)
            _check(len(backups) == len(recovered) == 1,
                   f"{phase}: expected one verified pre-reset backup with original work, saw {recovered}")
        print(f"Reset phase {phase}: {counts}; existing files, settings and categories verified")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    parser.add_argument("phase", choices=("seed", "requested", "cancelled", "approved", "restarted"))
    args = parser.parse_args()
    # The packaged app is started with the same SCHEDULEHELPER_HOME, so data, backups\ and logs\ resolve identically here.
    os.environ["SCHEDULEHELPER_HOME"] = str(args.profile.resolve() / "Local" / "ScheduleHelper")
    if args.phase == "seed":
        _seed(args.profile.resolve())
    else:
        _verify(args.profile.resolve(), args.phase)


if __name__ == "__main__":
    main()
