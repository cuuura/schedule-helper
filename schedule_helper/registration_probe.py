"""Check the subscription-to-task path using one fixed notice in a disposable DB."""
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from .claude import ClaudeError, analyze_receipt, disable_ai_for_session
from .desktop_store import DesktopStore


def verify_registration(case, *, timeout, cancel, transmission_guard=None):
    attempted = 0

    def outcome(status):
        return {
            "source_cases_attempted": attempted,
            "registration": {"status": status, "verified": status == "verified"},
        }

    # The caller has checked the fixture digests. Never substitute a user-supplied document.
    if case["id"] != "KO-01":
        return outcome("fixture_integrity")
    notice = case["document"]
    due = case["expected"]["explicit_deadlines"][0]["date"]
    body = json.dumps({"user_instruction": "", "materials": [notice]}, ensure_ascii=False, separators=(",", ":"))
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
                attempted = 1
                raw = analyze_receipt(body, (), timeout=timeout, cancel=cancel, **options)
                if cancel.is_set():
                    return outcome("cancelled")
                if transmission_guard is not None:
                    transmission_guard()
                if not store.save_receipt(source, raw, expected_revision=store.source(source)["revision"]):
                    return outcome("storage_failed")
                replay = store.replay_receipt(source)
                if replay == "no_proposals":
                    return outcome(replay)
                if replay != "applied":
                    disable_ai_for_session("invalid_response")
                    return outcome("invalid_response")
                proposals = store.source(source)["proposals"]
                if len(proposals) != 1:
                    return outcome("mismatch")
                proposal = proposals[0]
                title = proposal["title"]
                if (proposal["date_status"] != "explicit" or proposal["due_date"] != due
                        or "보존상자" not in "".join(title.split()) or "수량" not in title
                        or proposal.get("due_time") or proposal.get("condition")):
                    return outcome("mismatch")
                if cancel.is_set():
                    return outcome("cancelled")
                if store.approve(source, [proposal["position"]]) != 1:
                    return outcome("storage_failed")
            with DesktopStore(db) as reopened:
                tasks = reopened.tasks()
                if len(tasks) == 1 and (tasks[0]["title"], tasks[0]["due"]) == (title, due):
                    links = reopened.linked_sources(tasks[0]["id"])
                    if len(links) == 1 and (links[0]["id"], links[0]["input"]) == (source, notice):
                        if transmission_guard is not None:
                            transmission_guard()
                        return outcome("verified")
                return outcome("storage_failed")
    except ClaudeError as error:
        return outcome(error.code)
    except (OSError, sqlite3.Error, ValueError):
        return outcome("storage_failed")
