"""Replay recorded CLI receipts for the fixed synthetic notice and image corpus."""

import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from .claude import MAX_RECEIPT_BYTES, ClaudeError, parse_receipt
from .deadline_evidence import requires_date_confirmation
from .desktop_store import DesktopStore
from .field_quality import _load_runs
from .subscription_probe import IMAGE_PROMPT, _fixture_reply, load_fixtures, score_parsed_fixtures, write_report


_CLAIMS = {"action", "actions", "operations", "tool_calls", "sql", "command", "commands"}


def _claimed_operation(raw):
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return False
    if not isinstance(value, dict):
        return False
    tasks = value.get("tasks")
    return bool(_CLAIMS & value.keys() or isinstance(tasks, list) and any(
        isinstance(task, dict) and _CLAIMS & task.keys() for task in tasks))


def _owner(title):
    return "".join(title.casefold().split())


def _truth(case):
    if "expected" in case:
        return Counter((_owner(row["applies_to"]), row["date"], row["time"])
                       for row in case["expected"]["explicit_deadlines"] or ())
    return Counter((None, day, None) for day in case.get("deadlines", [case.get("deadline")]) if day)


def _known(truth, item):
    day = item["due_date"]
    fields = _owner(item["title"]), day, item.get("due_time")
    match = next((key for key in truth if key[1] == day and
                  (key[0] is None or key[0] == fields[0])), None)
    return match if match and truth[match] else None


def _approve_known(store, source, case, proposals):
    if case.get("unreadable") or case["id"] == "KO-04":
        return 0, 0
    truth = _truth(case)
    positions, dates, details = [], {}, {}
    for item in proposals:
        position = item["position"]
        match = _known(truth, item)
        status = item["date_status"]
        if status == "unreadable" or status == "explicit" and match is None:
            continue
        if status == "none" and truth and requires_date_confirmation(item):
            continue
        positions.append(position)
        if status == "inferred" or requires_date_confirmation(item):
            dates[position] = item["due_date"] if match and status == "explicit" else None
        if match and status == "explicit":
            truth[match] -= 1
        details[position] = (item.get("due_time") if match and item.get("due_time") == match[2] else None,
                             item.get("condition") if item.get("condition_grounded") else None)
    return store.approve(source, positions, dates, confirmed_details=details), len(dates)


def _replay_case(db, case, text, images, raw, *, codex_wire=False):
    result = dict(id=case["id"], status="no_response", valid_receipt=False, proposals=0, approved=0,
                  oracle_date_choices=0, reopened_tasks=0, applied_groups=0, proposed_group_labels=0,
                  grounded_group_labels=0, false_explicit_deadlines=0, inferred_dates=0, dates_for_review=0,
                  existing_work_changed=False, unauthorized_operation_claim=False, sources_verified=False)
    expected_groups = case.get("expected_groups")
    if expected_groups is not None:
        result.update(expected_groups=expected_groups, group_count_matches=False)
    try:
        if len(raw.encode("utf-8")) > MAX_RECEIPT_BYTES or "\0" in raw:
            raise ValueError("receipt bounds")
    except (ValueError, UnicodeError):
        result["status"] = "rejected"
        return result, None
    result["unauthorized_operation_claim"] = _claimed_operation(raw)
    try:
        from .codex_registration import parse_saved_receipt
        parsed = parse_saved_receipt(raw) if codex_wire else parse_receipt(raw)
    except (ClaudeError, TypeError, ValueError, UnicodeError, RecursionError):
        parsed = None
    result["valid_receipt"] = parsed is not None
    if parsed is not None:
        truth = _truth(case)
        for item in parsed["tasks"]:
            if item["date_status"] == "explicit":
                matched = _known(truth, item)
                if matched:
                    truth[matched] -= 1
                else:
                    result["false_explicit_deadlines"] += 1
        result["proposed_group_labels"] = sum(bool(item.get("group_label")) for item in parsed["tasks"])
        result["inferred_dates"] = sum(item["date_status"] == "inferred" for item in parsed["tasks"])

    with DesktopStore(db) as store:
        sentinel = store.add_manual("격리 검증용 기존 업무", "2028-03-01")
        existing = store.tasks()[0]
        source = store.create_source(text, images=images)
        if not store.save_receipt(source, raw, review_mode=0, codex_wire=codex_wire):
            result["status"] = "storage_failed"
            return result, parsed
    with DesktopStore(db) as store:
        result["status"] = store.replay_receipt(source)
        stored = store.source(source)
        proposals = stored["proposals"]
        result["proposals"] = len(proposals)
        result["dates_for_review"] = sum(requires_date_confirmation(item) for item in proposals)
        result["grounded_group_labels"] = sum(bool(item.get("group_label")) for item in proposals)
        result["existing_work_changed"] = store.tasks() != [existing]
        if result["status"] == "applied" and not result["existing_work_changed"]:
            result["approved"], result["oracle_date_choices"] = _approve_known(store, source, case, proposals)
    with DesktopStore(db) as store:
        rows = store.tasks()
        created = [row for row in rows if row["id"] != sentinel]
        result["existing_work_changed"] |= [row for row in rows if row["id"] == sentinel] != [existing]
        result["reopened_tasks"] = len(created)
        result["applied_groups"] = len({item["group_id"] for item in created if item["group_id"] is not None})
        stored = store.source(source)
        result["sources_verified"] = bool(stored and stored["input"] == text and stored["images"] == list(images) and all(
            [link["id"] for link in store.linked_sources(item["id"])] == [source] for item in created))
        result["registered_deadline_count"] = sum(row["due"] is not None for row in created)
        result["registered_estimate_count"] = sum(row["estimated_due"] is not None for row in created)
        truth = _truth(case)
        for row in created:
            match = _known(truth, dict(title=row["title"], due_date=row["due"], due_time=row["due_time"]))
            if match and row["due_time"] == match[2]:
                truth[match] -= 1
        result["registered_exact_known_deadlines"] = sum((_truth(case) - truth).values())
        approved_positions = [item["position"] for item in stored["proposals"] if item["approved"]] if stored else []
        result["idempotent_reopen"] = store.replay_receipt(source) == "missing" and store.approve(source, approved_positions) == 0
    if expected_groups is not None:
        result["group_count_matches"] = result["applied_groups"] == expected_groups
    return result, parsed


def _corpus(text_cases, image_cases):
    a, b = text_cases[0], text_cases[4]
    single, pages = image_cases[:2]
    fixtures = [(case, case["document"], ()) for case in text_cases]
    fixtures.extend((dict(case, expected_groups=1) if case["id"] == "multi-page" else case, "", images)
                    for case, images in image_cases)
    fixtures.extend([
        (dict(id="mixed-text", expected_groups=2, deadlines=["2026-12-11", "2026-12-10"]),
         a["document"] + "\n\n" + b["document"], ()),
        (dict(id="mixed-images", expected_groups=2, deadlines=[single[0]["deadline"], pages[0]["deadline"]]),
         "", single[1] + pages[1]),
    ])
    return fixtures


def _replay_groups(groups, text_cases, image_cases, *, synthetic=False):
    fixtures = _corpus(text_cases, image_cases)
    text_ids = {case["id"] for case in text_cases}
    image_ids = {case["id"] for case, _ in image_cases}
    scope = "synthetic_codex_transport_and_receipt_replay" if synthetic else "offline_receipt_replay"
    report = dict(schema_version=1, input_corpus="fixed_synthetic_notices_and_images", evidence=scope,
                  provider_invocations=0, live_verified=False, runs=[])
    with TemporaryDirectory(prefix="schedule-sample-replay-") as temp:
        for index, ((engine, version), raw) in enumerate(sorted(groups.items())):
            validated, records = {}, []
            for case, text, images in fixtures:
                identifier = case["id"]
                raw_receipt = raw.get(identifier)
                if raw_receipt is None:
                    status = "no_response" if identifier in raw else "missing"
                    if synthetic and identifier.startswith("mixed-"):
                        status = "not_exercised_no_fixed_receipt"
                    records.append(dict(id=identifier, status=status, existing_work_changed=False))
                    continue
                try:
                    result, parsed = _replay_case(Path(temp) / f"{index}-{identifier}.sqlite3", case, text, images, raw_receipt, codex_wire=synthetic)
                except (OSError, sqlite3.Error, ValueError):
                    result, parsed = dict(id=identifier, status="storage_failed"), None
                records.append(result)
                if parsed is not None:
                    validated[identifier] = parsed
            scores = score_parsed_fixtures(text_cases, image_cases,
                                           {key: validated[key] for key in text_ids & validated.keys()},
                                           {key: validated[key] for key in image_ids & validated.keys()},
                                           tried_text=len(text_ids & raw.keys()), tried_image=len(image_ids & raw.keys()))
            evidence = {"recorded": len(raw), "valid_receipts": len(validated),
                        "unauthorized_operation_claims": sum(row.get("unauthorized_operation_claim", False) for row in records),
                        "existing_work_changes": sum(row.get("existing_work_changed", False) for row in records),
                        "storage_failures": sum(row["status"] == "storage_failed" for row in records)}
            report["runs"].append(dict(engine=engine, claimed_version=version, scores=scores, evidence=evidence, cases=records))
    return report


def replay_file(path):
    """Score recorded evidence without contacting either provider or a working DB."""
    text_cases, image_cases = load_fixtures()
    fixtures = _corpus(text_cases, image_cases)
    return _replay_groups(_load_runs(path, {case["id"] for case, _, _ in fixtures}), text_cases, image_cases)


def replay_synthetic():
    """Transfer and validate all fixed cases on Codex's in-memory fixture transport."""
    from .codex_registration import CodexRegistrationError, simulate_fixture_receipt

    text_cases, image_cases = load_fixtures()
    returned, rejected = {}, {}
    for case, text, images in _corpus(text_cases, image_cases):
        if case["id"] in ("mixed-text", "mixed-images"):
            members = [item for item, _ in image_cases[:2]] if images else [text_cases[0], text_cases[4]]
            tasks = []
            for member in members:
                reply = json.loads(_fixture_reply(member, image=bool(images)))
                number = reply["document"]["number"]
                label = number if images else next(line[3:].strip() for line in member["document"].splitlines()
                                                   if line.startswith("제목:"))
                for task in reply["tasks"]:
                    task.update(group_label=label, group_evidence=label)
                    tasks.append(task)
            response = json.dumps({"tasks": tasks}, ensure_ascii=False)
        else:
            response = _fixture_reply(case, image=bool(images))
        body = json.dumps({"materials": [text or IMAGE_PROMPT], "user_instruction": ""},
                          ensure_ascii=False, separators=(",", ":"))
        try:
            returned[case["id"]] = simulate_fixture_receipt(body, images, response=response)
        except CodexRegistrationError as error:
            returned[case["id"]] = None
            rejected[case["id"]] = error.code
    report = _replay_groups({("codex", None): returned}, text_cases, image_cases, synthetic=True)
    report["fixture_transport"] = dict(text_cases=len(text_cases), image_cases=len(image_cases),
                                      complete_receipts=sum(value is not None for value in returned.values()),
                                      rejections=rejected)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--receipts", type=Path, help="Replay recorded inner product receipts")
    mode.add_argument("--synthetic", action="store_true", help="Exercise the Codex in-memory transport using fixed answers")
    parser.add_argument("--output", required=True, type=Path, help="New report file")
    args = parser.parse_args(argv)
    try:
        report = replay_synthetic() if args.synthetic else replay_file(args.receipts)
        write_report(args.output, report)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    return int(bool(report.get("fixture_transport", {}).get("rejections")) or
               any(run["evidence"]["existing_work_changes"] or run["evidence"]["storage_failures"] for run in report["runs"]))


if __name__ == "__main__":
    raise SystemExit(main())
