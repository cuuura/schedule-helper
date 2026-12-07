"""Opt-in Windows developer acceptance using official subscription adapters and fixed fixtures."""

import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timezone
import math
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Event

from schedule_helper import __version__, claude, codex, codex_registration
from schedule_helper.ai_selection import CLAUDE, CODEX
from schedule_helper.codex_capabilities import CAPABILITY_CHECKS
from schedule_helper.command_store import registration_review_mode, set_review_mode
from schedule_helper.deadline_evidence import requires_date_confirmation
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.operations import apply_auto
from schedule_helper.registration_probe import _matches_notice_task
from schedule_helper.subscription_probe import load_fixtures, write_report
from schedule_helper.task_chat import _mentioned_dates


@dataclass(frozen=True)
class Fixture:
    name: str
    text: str
    images: tuple
    due_roles: tuple
    groups: int
    period: tuple = ()


_VERSION = re.compile(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}(?:-(?:alpha|beta|rc)\.?[0-9]{1,4})?")
_CONNECTION_CODES = {"unavailable", "unsigned_cli", "version_unreadable", "login_unverified", "unverified",
                     "unsupported_platform", "auth", "timeout", "cancelled", "cli_error", "unsupported_cli",
                     "isolation", "isolation_unverified"}
_ADAPTER_CODES = {*claude.MESSAGES, "network", "session_disabled", "authorization_changed", "isolation_unverified"}
_SOURCE_BLOCKS = {"auth", "isolation", "isolation_unverified", "session_disabled", "cancelled", "limit", "unsupported_cli",
                  "native_required", "unavailable", "version_changed", "authorization_changed"}
_METADATA_CODES = {"unsupported", "unverified", "policy", "failed", "cancelled"}
_IMAGE_TITLES = {
    "equipment": re.compile(r"장비점검표(?:를)?(?:제출|회신|송부)(?:하기)?"),
    "material": re.compile(r"자료(?:를)?(?:제출|회신|송부)(?:하기)?"),
}
_PERIOD = Fixture("period", "1학기 예비수강신청 안내\n1학기 예비수강신청 기간은 2027년 1월 28일부터 1월 29일까지입니다.",
                  (), (), 1, ("2027-01-28", "2027-01-29"))


def _cases():
    texts, images = load_fixtures()
    ko01 = next(case for case in texts if case["id"] == "KO-01")
    image_cases = {case["id"]: (case["deadline"], files) for case, files in images}
    table_day, table = image_cases["table"]
    pages_day, pages = image_cases["multi-page"]
    table_roles, pages_roles = ((table_day, "equipment"),), ((pages_day, "material"),)
    return (
        Fixture("KO-01", ko01["document"], (), ((ko01["expected"]["explicit_deadlines"][0]["date"], "quantity"),), 1),
        Fixture("table", "", table, table_roles, 1),
        Fixture("multi-page", "", pages, pages_roles, 1),
        Fixture("mixed-images", "", table + pages, table_roles + pages_roles, 2),
    )


def _is_windows():
    return sys.platform == "win32"


def _matches_role(title, role):
    if role == "quantity":
        return _matches_notice_task(title)
    return _IMAGE_TITLES[role].fullmatch("".join(title.split()).rstrip(".")) is not None


def _matches_period(fixture, proposals, claims):
    if len(proposals) != 1 or len(claims) != 1:
        return False
    item = proposals[0]
    schedule = item.get("schedule") or {}
    return (item["date_status"] == "none" and item["due_date"] is None
            and (schedule.get("period_start"), schedule.get("period_end")) == fixture.period
            and "예비수강신청" in "".join(item["title"].split())
            and claims[0].get("due_time") is None and claims[0].get("condition") is None)


def _approval_choices(fixture, proposals, claims):
    """Require exact proposed dates and expected task roles before acting as fixture reviewer."""
    expected = dict(fixture.due_roles)
    observed = Counter(proposal["due_date"] for proposal in proposals if proposal["date_status"] == "explicit")
    if len(proposals) != len(expected) or observed != Counter(expected.keys()):
        return None
    confirmed = {}
    for proposal in proposals:
        day, position = proposal["due_date"], proposal["position"]
        if not _matches_role(proposal["title"], expected[day]):
            return None
        if claims[position].get("due_time") is not None or claims[position].get("condition") is not None:
            return None
        if requires_date_confirmation(proposal):
            if not fixture.images or set(_mentioned_dates(proposal["date_evidence"] or "")) != {day}:
                return None
            # Mirror human confirmation against the fixed PNG without correcting or filling in model dates.
            confirmed[position] = day
    return confirmed


def _calendar_events(app, store, tasks):
    from PySide6.QtCore import Qt
    from schedule_helper.desktop import Workspace
    from schedule_helper.qt_board import CalendarDay

    found = []
    identities = {row["id"] for row in tasks}
    months = {date.fromisoformat(row[key]).replace(day=1) for row in tasks
              for key in ("due", "period_start", "period_end") if row.get(key)}
    window = Workspace(store)
    window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    try:
        window.show()
        for month in sorted(months):
            window.view_month = month
            window.navigate("달력")
            app.processEvents()
            for index in range(window.grid.count()):
                cell = window.grid.itemAt(index).widget()
                if isinstance(cell, CalendarDay) and cell.day.month == month.month and cell.isVisible():
                    found.extend((identity, kind, cell.day.isoformat()) for kind, _, identity in cell.events
                                 if kind in {"마감", "기간 시작", "기간 끝"} and identity in identities)
    finally:
        window.close()
        app.processEvents()
    return found


def _connection(engine, timeout, cancel):
    if engine == CLAUDE:
        try:
            version = claude.check_subscription(timeout=min(claude.CONNECTION_TIMEOUT, timeout), cancel=cancel)
        except claude.ClaudeError as failure:
            return (failure.code if failure.code in _ADAPTER_CODES else "cli_error", failure.cli_version, None)
        return ("verified" if version else "version_unreadable", version, None)
    status = codex.check_subscription(timeout=min(45, timeout), cancel=cancel)
    cause = status.status_code if status.status_code in _CONNECTION_CODES else "unverified"
    verified = status.installed and status.subscription
    return ("verified" if verified else cause, status.version, status)


def _registration(app, db, fixture, engine, version, timeout, cancel):
    expected_dates = sorted(day for day, _ in fixture.due_roles)
    result = {"id": fixture.name, "status": "storage_failed", "images": len(fixture.images),
              "expected_deadlines": expected_dates, "source_attempted": 0, "receipt_received": False,
              "receipt_reopened": False, "registered": 0, "calendar_deadlines": [], "expected_groups": fixture.groups}
    if fixture.period:
        result.update(expected_period=dict(zip(("start", "end"), fixture.period)),
                      review_mode="risk", auto_registered=0)

    def attempted():
        result["source_attempted"] = 1

    try:
        with DesktopStore(db) as store:
            if fixture.period:
                set_review_mode(store, "risk")
            review_mode = registration_review_mode(store) if fixture.period else 0
            sentinel = store.add_manual("개발 인수 시험의 기존 업무", "2028-03-01")
            original_task = store.tasks()[0]
            source = store.create_source(fixture.text, images=fixture.images)
            revision = store.source(source)["revision"]
            payload = claude.build_source_prompt("", [fixture.text] if fixture.text else [])
            if engine == CLAUDE:
                raw = claude.analyze_receipt(payload, fixture.images, timeout=timeout, cancel=cancel,
                                             required_version=version, on_source_attempt=attempted)
            else:
                # The CLI opt-in is bound to this fixed fixture and disposable source revision.
                def authorized():
                    current = store.source(source)
                    if (not current or current["state"] != "pending" or current["revision"] != revision
                            or current["input"] != fixture.text or current["images"] != list(fixture.images)):
                        raise codex_registration.CodexRegistrationError("authorization_changed")
                raw = codex_registration.analyze_receipt(payload, fixture.images, timeout=timeout, cancel=cancel,
                                                         on_source_attempt=attempted, transmission_guard=authorized,
                                                         required_version=version)
            result["receipt_received"] = True
            if not store.save_receipt(source, raw, expected_revision=revision, review_mode=review_mode,
                                      codex_wire=engine == CODEX):
                return result
        with DesktopStore(db) as reopened:
            source_data = reopened.source(source)
            result["receipt_reopened"] = bool(source_data and source_data["has_receipt"])
            if not result["receipt_reopened"] or reopened.tasks() != [original_task]:
                return result
            replay = reopened.replay_receipt(source, revision)
            if replay != "applied":
                result["status"] = {"rejected": "invalid_response", "no_proposals": "no_proposals"}.get(replay, "storage_failed")
                return result
            proposals = reopened.source(source)["proposals"]
            parsed = codex_registration.parse_saved_receipt(raw) if engine == CODEX else claude.parse_receipt(raw)
            if fixture.period:
                result["auto_registered"] = apply_auto(reopened, source)
                period_matches = _matches_period(fixture, proposals, parsed["tasks"])
            else:
                confirmed = _approval_choices(fixture, proposals, parsed["tasks"])
                if confirmed is None:
                    result["status"] = "proposal_mismatch"
                    return result
                positions = [proposal["position"] for proposal in proposals]
                result["reviewed_image_dates"] = len(confirmed) if fixture.images else 0
                if reopened.approve(source, positions, confirmed_dates=confirmed) != len(positions):
                    return result
        with DesktopStore(db) as reopened:
            rows = reopened.tasks()
            tasks = [row for row in rows if row["id"] != sentinel]
            result["registered"] = len(tasks)
            result["idempotent"] = reopened.replay_receipt(source) == "missing" and (
                apply_auto(reopened, source) if fixture.period else reopened.approve(source, positions)) == 0
            result["existing_task_unchanged"] = [row for row in rows if row["id"] == sentinel] == [original_task]
            stored = reopened.source(source)
            result["sources_verified"] = bool(stored and stored["input"] == fixture.text
                                              and stored["images"] == list(fixture.images) and all(
                [item["id"] for item in reopened.linked_sources(row["id"])] == [source] for row in tasks))
            if fixture.period and not period_matches:
                result["status"] = "proposal_mismatch"
                return result
            if fixture.period and result["auto_registered"] == 0 and stored and stored["state"] == "ready":
                result["status"] = "review_required"
                return result
            if (not result["idempotent"] or not result["existing_task_unchanged"] or not result["sources_verified"]
                    or Counter(row["due"] for row in tasks if row["due"]) != Counter(expected_dates)):
                return result
            result["actual_groups"] = len({row["group_id"] for row in tasks if row["group_id"] is not None})
            calendar = _calendar_events(app, reopened, tasks)
            result["calendar_deadlines"] = sorted(day for _, kind, day in calendar if kind == "마감")
            expected = [(row["id"], "마감", row["due"]) for row in tasks if row["due"]]
            if fixture.period:
                result["calendar_period"] = {
                    key: next((day for _, kind, day in calendar if kind == caption), None)
                    for key, caption in (("start", "기간 시작"), ("end", "기간 끝"))
                }
                if len(tasks) != 1 or result["auto_registered"] != 1:
                    return result
                task = tasks[0]
                evidence = task.get("period_evidence")
                result["period_evidence_verified"] = bool(evidence and evidence in fixture.text)
                if (not result["period_evidence_verified"] or task.get("deadline_precision") != "period"
                        or (task.get("period_start"), task.get("period_end")) != fixture.period):
                    return result
                expected.extend((tasks[0]["id"], caption, day)
                                for caption, day in zip(("기간 시작", "기간 끝"), fixture.period))
            if Counter(calendar) != Counter(expected):
                result["status"] = "calendar_mismatch"
            elif result["actual_groups"] != fixture.groups:
                result["status"] = "grouping_mismatch"
            else:
                result["status"] = "verified"
    except (claude.ClaudeError, codex_registration.CodexRegistrationError) as failure:
        result["status"] = failure.code if failure.code in _ADAPTER_CODES else "cli_error"
        checks = CAPABILITY_CHECKS if engine == CODEX else claude.ISOLATION_CHECKS
        if (check := getattr(failure, "isolation_check", None)) in checks:
            result["isolation_check"] = check
    except (OSError, sqlite3.Error, ValueError):
        pass
    return result


def run(engine, *, suite="corpus", allow_synthetic_transmission=False, timeout=150.0):
    """Return evidence for one selected provider; an unverified run exits nonzero."""
    if (engine not in (CLAUDE, CODEX) or suite not in ("period", "corpus")
            or not isinstance(timeout, (int, float)) or not 0 < timeout <= 300):
        raise ValueError("공급자와 300초 이하의 제한 시간을 지정하세요.")
    report = {"schema_version": 1, "app_version": __version__, "engine": engine, "suite": suite, "status": "blocked",
              "evidence": "windows_developer_qa", "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "source_attempted": 0, "live_receipts": 0, "cases": []}
    if not allow_synthetic_transmission:
        return 2, dict(report, cause="consent_required")
    if not _is_windows():
        return 2, dict(report, cause="windows_required")
    try:
        cases = (_PERIOD,) if suite == "period" else _cases()
    except (OSError, ValueError, KeyError, StopIteration):
        return 2, dict(report, cause="fixture_integrity")
    report["expected_cases"] = [case.name for case in cases]
    cancel = Event()
    connection, version, codex_status = _connection(engine, timeout, cancel)
    report["connection"] = connection
    if isinstance(version, str) and _VERSION.fullmatch(version):
        report["cli_version"] = version
    if codex_status and codex_status.metadata_status in _METADATA_CODES:
        report["metadata_status"] = codex_status.metadata_status
    if codex_status and codex_status.isolation_check in CAPABILITY_CHECKS:
        report["connection_isolation_check"] = codex_status.isolation_check
    if connection != "verified":
        return 2, dict(report, cause=connection)
    if engine == CODEX and not codex.registration_transport_available():
        return 2, dict(report, cause="isolation")
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        return 2, dict(report, cause="qt_unavailable")

    app = QApplication.instance() or QApplication([])
    with TemporaryDirectory(prefix="schedule-live-registration-") as root:
        for fixture in cases:
            result = _registration(app, Path(root) / f"{fixture.name}.sqlite3", fixture, engine, version, timeout, cancel)
            report["cases"].append(result)
            if result["status"] in _SOURCE_BLOCKS or result["status"] == "invalid_response":
                break
    report["live_receipts"] = sum(result["receipt_received"] for result in report["cases"])
    report["source_attempted"] = sum(result["source_attempted"] for result in report["cases"])
    if report["cases"] and report["source_attempted"] == 0 and report["cases"][0]["status"] in _SOURCE_BLOCKS:
        return 2, dict(report, cause=report["cases"][0]["status"])
    passed = len(report["cases"]) == len(cases) and all(result["status"] == "verified" for result in report["cases"])
    return (0 if passed else 1), dict(report, status="verified" if passed else "failed")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", required=True, choices=(CLAUDE, CODEX))
    parser.add_argument("--suite", choices=("period", "corpus"), default="corpus",
                        help="One fixed two-day period or the notice and three image cases")
    parser.add_argument("--report", required=True, type=Path, help="New aggregate JSON report path")
    parser.add_argument("--allow-synthetic-transmission", action="store_true",
                        help="Permit the selected subscription to analyze the checked-in fixtures using its quota")
    parser.add_argument("--timeout", type=float, default=150.0, help="Positive per-request time limit, up to 300 seconds")
    options = parser.parse_args(argv)
    if not math.isfinite(options.timeout) or not 0 < options.timeout <= 300:
        parser.error("--timeout must be positive and at most 300 seconds")
    if options.report.exists() or not options.report.parent.is_dir():
        parser.error("--report requires a new file in an existing directory")
    try:
        code, report = run(options.engine, suite=options.suite, allow_synthetic_transmission=options.allow_synthetic_transmission,
                           timeout=options.timeout)
        write_report(options.report, report)
    except KeyboardInterrupt:
        return 130
    return code


if __name__ == "__main__":
    raise SystemExit(main())
