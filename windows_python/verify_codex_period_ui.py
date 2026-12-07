"""Verify a disposable Codex UI test database without running a provider."""

import argparse
from datetime import date
import json
from pathlib import Path
import sys

from schedule_helper.ai_diagnostics import _read as read_diagnostic
from schedule_helper.ai_selection import CODEX, selected_engine
from schedule_helper.codex_capabilities import SUPPORTED_VERSION
from schedule_helper.command_store import registration_review_mode
from schedule_helper.desktop_lock import database_lock
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.operations import calendar_entries
from schedule_helper.planning import PlanningStore


FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "registration" / "codex-period-ui.txt"
PERIOD = ("2027-01-28", "2027-01-29")
TITLE = "1학기예비수강신청"


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def _require_exe_lock(path):
    try:
        with database_lock(path):
            pass
    except OSError as error:
        if error.errno == 32:  # ERROR_SHARING_VIOLATION from the product's exclusive Windows handle.
            return
        raise
    raise ValueError("The launched EXE did not hold the disposable database lock")


def create(path):
    _check(not path.exists(), "The period acceptance test needs a new temporary database")
    with DesktopStore(path, product_profile=True) as store:
        _check(not store.tasks() and selected_engine(store) is None, "The test database is not empty")


def inspect(path, phase):
    with DesktopStore(path, read_only=True, require_existing=True) as store:
        tasks = store.tasks()
        sources = list(store._connection.execute("SELECT id FROM ai_registration_requests ORDER BY id"))
        _check(registration_review_mode(store) == 1, "Expected the default risk-based registration mode")
        _check(store.get_setting("transmission_policy", "plain") == "plain", "Expected the fixture's default transmission policy")
        engine = selected_engine(store)
        if phase in ("opened", "preflight"):
            _check(not tasks and not sources, "The isolated database already contains work or source data")
        if phase == "opened":
            _check(engine is None, "The initial database already has a selected engine")
            return {"tasks": 0, "sources": 0}
        _check(engine == CODEX, "The selected engine was not Codex")
        connection = read_diagnostic(store, CODEX, "connection") or {}
        verified = (connection.get("status") == "verified" and connection.get("metadata_status") == "restricted"
                    and connection.get("cli_version") == SUPPORTED_VERSION and connection.get("source_attempted") is False)
        _check(verified, f"Codex profile preflight failed: {connection.get('status', 'missing')}, "
                         f"{connection.get('isolation_check', 'no_detail')}")
        summary = {"engine": CODEX, "cli_version": connection["cli_version"], "connection_metadata": "restricted",
                   "tasks": len(tasks), "sources": len(sources)}
        if phase == "preflight":
            return summary

        _check(len(tasks) == len(sources) == 1, "Expected exactly one task and one retained source")
        task = tasks[0]
        source_id = sources[0][0]
        source = store.source(source_id)
        _check(source["state"] == "approved" and source["input"] == FIXTURE.read_text(encoding="utf-8").strip(),
               "The fixed original was not retained with the approved task")
        _check(not source["images"] and not source["documents"], "The text-only case unexpectedly contains attachments")
        _check((task["period_start"], task["period_end"]) == PERIOD and task["due"] is None and task["due_time"] is None,
               "The exact two-day period was not stored separately from the actual deadline")
        _check(TITLE in "".join(task["title"].split()), "The stored task does not match the fixed registration fixture")
        linked = {row["id"] for row in store.linked_sources(task["id"])}
        _check(linked == {source_id}, "The task is not linked to the fixed original")
        automatic = store._connection.execute("SELECT task_id FROM ai_registration_auto_tasks WHERE request_id=?",
                                              (source_id,)).fetchall()
        _check([row[0] for row in automatic] == [task["id"]], "The automatic registration transaction was not recorded")
        events = calendar_entries(store, PlanningStore(store), 2027, tasks, date.fromisoformat(PERIOD[0]))
        projected = {(day, kind) for day, entries in events.items() for kind, _, ident in entries
                     if ident == task["id"] and kind in ("기간 시작", "기간 끝", "마감")}
        _check(projected == {(PERIOD[0], "기간 시작"), (PERIOD[1], "기간 끝")},
               "The calendar projection did not contain both period entries")
        return dict(summary, task_id=task["id"], source_id=source_id, auto_registered=1, actual_due=None,
                    period_start=PERIOD[0], period_end=PERIOD[1], original_link_verified=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("create", "opened", "preflight", "registered", "restarted"))
    parser.add_argument("database", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.phase == "create":
            create(args.database)
            return 0
        _require_exe_lock(args.database)
        summary = inspect(args.database, args.phase)
        print(json.dumps(dict(summary, phase=args.phase), ensure_ascii=False))
        return 0
    except (OSError, ValueError) as failure:
        print(f"Codex period verification failed: {failure}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
