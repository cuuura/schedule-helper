"""Check the subscription-to-task path using one fixed notice in a disposable DB."""
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory

from .claude import ISOLATION_CHECKS, ClaudeError, analyze_receipt, build_source_prompt, disable_ai_for_session, parse_receipt
from .desktop_store import DesktopStore


def _matches_notice_task(title):
    # KO-01 asks for the quantity list to be sent. Keep variants local to this fixture.
    compact = "".join(title.split()).rstrip(".")
    return re.fullmatch(r"(?:기록기획실(?:에|로))?(?:연말)?보존상자수량(?:표)?(?:를|을)?"
                        r"(?:작성(?:후|및))?(?:기록기획실(?:에|로))?"
                        r"(?:제출|회신|송부)(?:하기)?", compact) is not None


def _mismatches(proposals, parsed, due):
    if len(proposals) != 1:
        return ["task_count"]
    proposal = proposals[0]
    claims = parsed["tasks"][0]
    fields = []
    matched_task = _matches_notice_task(proposal["title"])
    if not matched_task:
        fields.append("task_identity")
    if proposal["date_status"] != "explicit" or proposal["due_date"] != due:
        fields.append("deadline")
    elif matched_task and not proposal.get("date_grounded"):
        fields.append("deadline_evidence")
    if claims.get("due_time") is not None:
        fields.append("unexpected_time")
    if claims.get("condition") is not None:
        fields.append("unexpected_condition")
    return fields


def verify_registration(case, *, timeout, cancel, transmission_guard=None, progress=None):
    attempted = 0
    received = False
    stage = "preparation"

    def report_stage(phase):
        if progress is not None:
            progress(f"registration-{phase}", 1, 1)

    def source_attempt():
        nonlocal attempted, stage
        attempted = 1
        stage = "response"
        report_stage(stage)

    def outcome(status, *, fields=(), isolation_check=None):
        registration = {"status": status, "verified": status == "verified", "stage": stage,
                        "receipt_received": received}
        if fields:
            registration["mismatch_fields"] = fields
        if status == "isolation" and isolation_check in ISOLATION_CHECKS:
            registration["isolation_check"] = isolation_check
        return {
            "source_cases_attempted": attempted,
            "registration": registration,
        }

    # The caller has checked the fixture digests. Never substitute a user-supplied document.
    if case["id"] != "KO-01":
        return outcome("fixture_integrity")
    notice = case["document"]
    due = case["expected"]["explicit_deadlines"][0]["date"]
    body = build_source_prompt("", [notice])
    try:
        with TemporaryDirectory(prefix="schedule-registration-check-") as location:
            db = Path(location) / "probe.sqlite3"
            with DesktopStore(db) as store:
                source = store.create_source(notice)
                if cancel.is_set():
                    return outcome("cancelled")
                options = {}
                if transmission_guard is not None:
                    transmission_guard()
                    options["transmission_guard"] = transmission_guard
                stage = "preflight"
                report_stage(stage)
                raw = analyze_receipt(body, (), timeout=timeout, cancel=cancel, on_source_attempt=source_attempt,
                                      **options)
                received = True
                if cancel.is_set():
                    return outcome("cancelled")
                if transmission_guard is not None:
                    transmission_guard()
                stage = "storage"
                if not store.save_receipt(source, raw, expected_revision=store.source(source)["revision"]):
                    return outcome("storage_failed")
                report_stage("validation")
                replay = store.replay_receipt(source)
                stage = "validation"
                if replay == "no_proposals":
                    return outcome(replay)
                if replay == "rejected":
                    disable_ai_for_session("invalid_response")
                    return outcome("invalid_response")
                if replay != "applied":
                    stage = "storage"
                    return outcome("storage_failed")
                proposals = store.source(source)["proposals"]
                fields = _mismatches(proposals, parse_receipt(raw), due)
                if fields:
                    return outcome("mismatch", fields=fields)
                proposal = proposals[0]
                title = proposal["title"]
                if cancel.is_set():
                    return outcome("cancelled")
                stage = "storage"
                report_stage(stage)
                if store.approve(source, [proposal["position"]]) != 1:
                    return outcome("storage_failed")
            with DesktopStore(db) as reopened:
                tasks = reopened.tasks()
                if len(tasks) == 1 and (tasks[0]["title"], tasks[0]["due"]) == (title, due):
                    links = reopened.linked_sources(tasks[0]["id"])
                    if len(links) == 1 and (links[0]["id"], links[0]["input"]) == (source, notice):
                        if transmission_guard is not None:
                            transmission_guard()
                        stage = "complete"
                        return outcome("verified")
                return outcome("storage_failed")
    except ClaudeError as error:
        return outcome(error.code, isolation_check=error.isolation_check)
    except (OSError, sqlite3.Error, ValueError):
        return outcome("storage_failed")
