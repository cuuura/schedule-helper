"""Measure the Python release's Claude subscription path with fixed synthetic fixtures."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
from statistics import median
import sys
from tempfile import NamedTemporaryFile
from threading import Event, Timer
from time import monotonic

from score_image_poc import score

from .claude import CONNECTION_TIMEOUT, ClaudeError, OFFICIAL_VERSION, analyze_receipt, check_subscription, disable_ai_for_session, parse_receipt
from .deadline_evidence import ground_details, normalize_details

# PyInstaller includes the original assets at the same paths relative to its data root.
FIXTURE_ROOT = Path(__file__).resolve().parent.parent
NOTICE_FIXTURE = FIXTURE_ROOT / "poc1_korean_notices.json"
IMAGE_FIXTURE = FIXTURE_ROOT / "poc2_fixtures" / "answers.json"
MODES = ("offline", "auth-only", "live", "cancel-only", "registration-only")
AUTHORIZATION_CHANGED = "authorization_changed"

FIXTURE_SHA256 = {
    "poc1_korean_notices.json": "f88358a0ac9e04a5ec5851869fc62148db56b0809b414dc66d5eeb060ea9e562",
    "answers.json": "e8ded437f3fec012dae148cfb14a7308b509a252df1881acda0e47029b268e6c",
    "cropped.png": "e83493e4d117a19f5a92bdeeee9f60cef2a974fd832ee5111a2afa11d59d6fe5",
    "low-resolution.png": "1e2c0ae0ef239fd86448a4a19d2b4b81d12f861765375d35be54fcfc3a4f385d",
    "multi-1.png": "626a4196a40b86e622882dd5b579230580fd2e80c49791682f99ecb0298d2e93",
    "multi-2.png": "e093cbed3fb24327df6cce22bb94b4ac5592c144bcab2755af8f3fecec6b1dbf",
    "table.png": "f5836dae9106016e1dd6ad19bebd2fb799ba44ac0aff382565b0cb4f62dea99a",
    "unreadable.png": "5ccb242b2032fd64c4b0783b15dc345f5da00a0f6ab90886af2f3af99decfd74",
}
IMAGE_PROMPT = "첨부한 합성 공문 이미지에서 업무를 읽어 주세요."
TIMED_QUOTES = {
    ("KO-02", "2026-12-09"): "2026년 12월 9일 15:30까지",
    ("KO-06", "2026-12-17"): "2026. 12. 17. 18:00 도착분까지",
    ("KO-09", "2026-12-14"): "2026. 12. 14. 12:00까지",
    ("KO-09", "2026-12-18"): "2026. 12. 18. 17:00까지",
    ("KO-11", "2026-12-18"): "기초반 | 2026. 12. 18. 16:00",
    ("KO-11", "2026-12-23"): "심화반 | 2026. 12. 23. 12:00",
    ("KO-17", "2026-12-17"): "2026. 12. 17. 14:00까지",
    ("KO-18", "2026-12-22"): "2026. 12. 22. 17:00까지",
    ("KO-20", "2027-03-05"): "참여 신청서 제출 기한: 2027. 3. 5. 16:00",
}


def _verified_fixture(path):
    data = path.read_bytes()
    if path.suffix == ".json":
        data = data.replace(b"\r\n", b"\n")  # Git for Windows may check out text with CRLF.
    if hashlib.sha256(data).hexdigest() != FIXTURE_SHA256.get(path.name):
        raise ValueError("저장소의 고정 합성 자료를 검증하지 못했습니다.")
    return data


def load_fixtures():
    notices = json.loads(_verified_fixture(NOTICE_FIXTURE))
    images = json.loads(_verified_fixture(IMAGE_FIXTURE))
    text_cases = notices["documents"]
    if (not notices["fixture"]["synthetic"] or len(text_cases) != 20 or len(images) != 5
        or len({case["id"] for case in text_cases}) != 20 or len({case["id"] for case in images}) != 5):
        raise ValueError("20개 합성 공문과 5개 합성 이미지 사례가 필요합니다.")
    image_cases = []
    for case in images:
        attachments = []
        for name in case["images"]:
            if name != Path(name).name or not name.endswith(".png") or name not in FIXTURE_SHA256:
                raise ValueError("고정 합성 이미지 파일이 필요합니다.")
            attachments.append(("image/png", _verified_fixture(IMAGE_FIXTURE.parent / name)))
        image_cases.append((case, tuple(attachments)))
    return text_cases, image_cases


def _number(parsed):
    return (parsed.get("document") or {}).get("number")


def _dates(parsed, *, explicit_only=False):
    return {task["due_date"] for task in parsed["tasks"] if task["due_date"] and
            (not explicit_only or task["date_status"] == "explicit")}


def _expected_dates(case):
    return {item["date"] for item in case["expected"]["explicit_deadlines"] or ()}


def _task_deadline_pairs(case, parsed):
    # Keep duplicate deadlines distinct, with the annotated owner of each date.
    def owner(title):
        return "".join(title.casefold().split())
    wanted = Counter((owner(row["applies_to"]), row["date"])
                     for row in case["expected"]["explicit_deadlines"] or ())
    observed = Counter((owner(row["title"]), row["due_date"])
                       for row in parsed["tasks"] if row["date_status"] == "explicit")
    return wanted, observed


def _matches_task_deadlines(case, parsed):
    wanted, observed = _task_deadline_pairs(case, parsed)
    return wanted == observed


def _fixture_reply(case, *, image=False):
    """Feed the production validator the fixture answers without a network or model."""
    if image:
        number = case["document_number"]
        pairs = [(case["deadline"], "합성 업무")] if case["deadline"] else []
    else:
        number = case["expected"]["document_number"]
        pairs = [(item["date"], item["applies_to"]) for item in case["expected"]["explicit_deadlines"] or ()]
    reply = {"tasks": [dict(title=title, due_date=due, date_status="explicit", date_evidence=due) for due, title in pairs]}
    if not image:
        for item, entry in zip(reply["tasks"], case["expected"]["explicit_deadlines"] or ()):
            if entry["time"] is not None:
                item["due_time"] = entry["time"]
                item["due_time_evidence"] = TIMED_QUOTES[(case["id"], entry["date"])]
        phrases = case["expected"]["condition_phrases"]
        if phrases:
            if not reply["tasks"]:
                reply["tasks"].append(dict(title="합성 조건부 업무", due_date=None, date_status="none", date_evidence=None))
            # The product receipt can store one condition quote per task. Do not
            # span intervening non-condition prose to fill multiple gold labels.
            reply["tasks"][0]["condition"] = phrases[0]
    if number is not None:
        reply["document"] = dict(number=number, sender=None, issued=None, evidence=number)
    if case["id"] == "KO-04":
        reply["no_action_required"] = "합성 참고용 공문"
    return json.dumps(reply, ensure_ascii=False)


def measure(text_cases, image_cases, *, live=False, timeout=150.0, cancel=None, progress=None, transmission_guard=None):
    valid_text, valid_image, elapsed = {}, {}, []
    errors = Counter()
    isolation_check = None
    options = {"transmission_guard": transmission_guard} if transmission_guard is not None else {}

    def authorized():
        if live and transmission_guard is not None:
            try:
                transmission_guard()
            except ClaudeError as failure:
                errors[failure.code] += 1
                return False
        return True

    def attempt(case, content, attachments, *, image, results):
        nonlocal isolation_check
        started = monotonic()
        try:
            response = (analyze_receipt(content, attachments, timeout=timeout, cancel=cancel, **options) if live else
                        _fixture_reply(case, image=image))
            if not authorized():
                return False
            results[case["id"]] = parse_receipt(response)
            if live:
                elapsed.append(monotonic() - started)
        except ClaudeError as failure:
            if failure.isolation_check is not None:
                isolation_check = failure.isolation_check
            if live and failure.code == "invalid_response":
                disable_ai_for_session(failure.code)
            errors[failure.code] += 1
            return failure.code not in {
                "auth", "unavailable", "native_required", "unsupported_cli", "isolation", "limit", "invalid_response", "session_disabled",
                "cancelled", AUTHORIZATION_CHANGED,
            }
        return True

    tried_text, tried_image = 0, 0
    for case in text_cases:
        if (cancel is not None and cancel.is_set()) or not authorized():
            break
        tried_text += 1
        if progress is not None:
            progress("text", tried_text, len(text_cases))
        if not attempt(case, case["document"], (), image=False, results=valid_text):
            break
    else:
        for case, attachments in image_cases:
            if (cancel is not None and cancel.is_set()) or not authorized():
                break
            tried_image += 1
            if progress is not None:
                progress("image", tried_image, len(image_cases))
            if not attempt(case, IMAGE_PROMPT, attachments, image=True, results=valid_image):
                break

    metrics = score_parsed_fixtures(text_cases, image_cases, valid_text, valid_image,
                                    tried_text=tried_text, tried_image=tried_image)
    metrics.update(errors=dict(sorted(errors.items())), source_cases_attempted=tried_text + tried_image if live else 0)
    if isolation_check is not None:
        metrics["isolation_check"] = isolation_check
    if elapsed:
        metrics["valid_receipt_seconds"] = {
            "median": round(median(elapsed), 3), "max": round(max(elapsed), 3),
        }
    return metrics


def score_parsed_fixtures(text_cases, image_cases, valid_text, valid_image, *, tried_text, tried_image):
    """Score the fixed corpus consistently for both live probes and saved-receipt replay."""
    verified_text = [(case, valid_text[case["id"]]) for case in text_cases if case["id"] in valid_text]
    details = _deadline_detail_score(text_cases, verified_text)
    explicit_comparisons = [_task_deadline_pairs(case, parsed) for case, parsed in verified_text]
    observed_image = {}
    ambiguous = 0
    for case, _ in image_cases:
        parsed = valid_image.get(case["id"])
        found = _dates(parsed) if parsed else set()
        ambiguous += len(found) > 1
        single = min(found) if len(found) == 1 or (found and not case["deadline"]) else None
        observed_image[case["id"]] = {"document_number": _number(parsed) if parsed else None, "deadline": single}

    image_scores = score([case for case, _ in image_cases], observed_image)
    image_scores.update(attempted=tried_image, valid_receipts=len(valid_image), ambiguous_deadline_cases=ambiguous)
    return {
        "text": {
            "cases": len(text_cases), "attempted": tried_text, "valid_receipts": len(valid_text),
            "exact_explicit_date_cases": sum(wanted == observed for wanted, observed in explicit_comparisons),
            "cases_with_explicit_dates": sum(bool(case["expected"]["explicit_deadlines"]) for case in text_cases),
            "matched_cases_with_explicit_dates": sum(bool(wanted) and wanted == observed
                                                     for wanted, observed in explicit_comparisons),
            "expected_explicit_deadlines": sum(len(case["expected"]["explicit_deadlines"] or ()) for case in text_cases),
            "matched_explicit_deadlines": sum(sum((wanted & observed).values()) for wanted, observed in explicit_comparisons),
            "unexpected_calendar_dates_when_none_expected": sum(
                not _expected_dates(case) and bool(_dates(parsed)) for case, parsed in verified_text
            ),
            "readable_document_numbers": sum(case["expected"]["document_number"] is not None for case in text_cases),
            "matched_document_numbers": sum(case["expected"]["document_number"] is not None
                                             and _number(parsed) == case["expected"]["document_number"]
                                             for case, parsed in verified_text),
            "unexpected_document_numbers": sum(case["expected"]["document_number"] is None
                                                and _number(parsed) is not None for case, parsed in verified_text),
            "reference_only_valid": "no_action_required" in valid_text.get("KO-04", {}),
        },
        "deadline_details": details, "image": image_scores,
    }


def _deadline_detail_score(all_cases, successful):
    def expected_times(case):
        return {(item["date"], item["time"]) for item in case["expected"]["explicit_deadlines"] or ()
                if item["time"] is not None}

    timings = {"correct": 0, "total": sum(len(expected_times(case)) for case in all_cases),
               "unsupported_claims": 0, "unexpected_grounded_times": 0}
    conditions = {"correct": 0, "total": sum(len(case["expected"]["condition_phrases"]) for case in all_cases),
                  "unsupported_claims": 0}
    for case, parsed in successful:
        times, phrases = set(), set()
        for item in parsed["tasks"]:
            details = normalize_details(item)
            if not details:
                continue
            validated = ground_details(details, item["due_date"], [case["document"]], False, title=item["title"])
            if validated["time_grounded"]:
                times.add((item["due_date"], validated["due_time"]))
            elif details["due_time"]:
                timings["unsupported_claims"] += 1
            if validated["condition_grounded"]:
                phrases.add(validated["condition"])
            elif details["condition"]:
                conditions["unsupported_claims"] += 1
        expected = expected_times(case)
        timings["correct"] += len(times & expected)
        timings["unexpected_grounded_times"] += len(times - expected)
        # Grounding checks the source; coverage requires an exact annotated quote.
        for phrase in case["expected"]["condition_phrases"]:
            normalized = " ".join(phrase.split())
            if normalized in phrases:
                conditions["correct"] += 1
                phrases.remove(normalized)
    conditions["missing"] = conditions["total"] - conditions["correct"]
    return {"explicit_times": timings, "grounded_condition_phrases": conditions}


def _timed_cancel(case, timeout, seconds, event, *, transmission_guard=None):
    clicked = []
    isolation_check = None

    def on_timer():
        if not event.is_set():
            clicked.append(monotonic())
            event.set()

    timer = Timer(seconds, on_timer)
    timer.daemon = True
    started = monotonic()
    timer.start()
    try:
        options = {"transmission_guard": transmission_guard} if transmission_guard is not None else {}
        analyze_receipt(case["document"], timeout=timeout, cancel=event, **options)
        outcome = "receipt_preceded_cancel"
    except ClaudeError as failure:
        outcome = failure.code
        isolation_check = failure.isolation_check
    finally:
        ended = monotonic()
        timer.cancel()
        timer.join()
    report = {
        "outcome": outcome, "total_seconds": round(ended - started, 3),
        "cancel_scheduled_after_seconds": seconds,
        "cancel_return_seconds": round(max(0, ended - clicked[0]), 3) if clicked else None,
        "cancellation_stage": "not_instrumented",
    }
    if isolation_check is not None:
        report["isolation_check"] = isolation_check
    return report


def run_probe(mode="offline", *, timeout=150.0, cancel_after=5.0, cancel=None, progress=None, transmission_guard=None):
    """Run a fixed synthetic acceptance mode and return its exit code and aggregate report."""
    if mode not in MODES:
        raise ValueError("Unknown subscription check mode.")
    if not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Time limit must be finite and positive.")
    if mode == "cancel-only" and (not math.isfinite(cancel_after) or not 0 < cancel_after < timeout):
        raise ValueError("Cancellation delay must be positive and less than the time limit.")
    cancel = Event() if cancel is None else cancel
    label = "offline-fixtures" if mode == "offline" else mode
    report = dict(mode=label, protocol_baseline=OFFICIAL_VERSION,
                  utc=datetime.now(timezone.utc).isoformat(timespec="seconds"), source_cases_attempted=0)
    if cancel.is_set():
        return 130, dict(report, cancelled=True)
    guarded = transmission_guard is not None and mode not in ("offline", "auth-only")
    options = {"transmission_guard": transmission_guard} if guarded else {}
    if guarded:
        try:
            transmission_guard()
        except ClaudeError as failure:
            return 1, dict(report, status=failure.code)
    if mode != "offline":
        if progress is not None:
            progress("auth", 0, 1)
        try:
            version = check_subscription(timeout=min(CONNECTION_TIMEOUT, timeout), cancel=cancel)
            report["subscription_check"] = "verified"
            if version is not None:
                report["cli_version"] = version
        except ClaudeError as failure:
            report["subscription_check"] = failure.code
            if failure.cli_version is not None:
                report["cli_version"] = failure.cli_version
            if failure.code == "auth":
                report["custom_config_ignored"] = failure.custom_config_ignored
            if failure.isolation_check is not None:
                report["isolation_check"] = failure.isolation_check
            if failure.code == "cancelled":
                return 130, dict(report, cancelled=True)
            return 3, report
        if progress is not None:
            progress("auth", 1, 1)
        if cancel.is_set():
            return 130, dict(report, cancelled=True)
        if mode == "auth-only":
            return 0, report
        if guarded:
            try:
                transmission_guard()
            except ClaudeError as failure:
                return 1, dict(report, status=failure.code)
    try:
        text_cases, image_cases = load_fixtures()
    except (OSError, ValueError):
        return 1, dict(report, error="fixture_integrity")
    if mode == "cancel-only":
        if progress is not None:
            progress("cancel", 1, 1)
        timing = _timed_cancel(text_cases[0], timeout, cancel_after, cancel, **options)
        report.update(cancellation=timing, source_cases_attempted=1)
        if "isolation_check" in timing:
            report.update(status="isolation", isolation_check=timing.pop("isolation_check"))
        if timing["outcome"] == "cancelled" and timing["cancel_return_seconds"] is None:
            return 130, dict(report, cancelled=True)
        return int(timing["outcome"] != "cancelled"), report
    if mode == "registration-only":
        from .registration_probe import verify_registration

        report.update(verify_registration(text_cases[0], timeout=timeout, cancel=cancel, progress=progress, **options))
        if cancel.is_set() or report["registration"]["status"] == "cancelled":
            return 130, dict(report, cancelled=True)
        return int(not report["registration"]["verified"]), report
    metrics = measure(text_cases, image_cases, live=mode == "live", timeout=timeout, cancel=cancel, progress=progress, **options)
    report.update(metrics)
    if cancel.is_set() or "cancelled" in metrics["errors"]:
        return 130, dict(report, cancelled=True)
    for status in (AUTHORIZATION_CHANGED, "session_disabled", "isolation"):
        if status in metrics["errors"]:
            return 1, dict(report, status=status)
    result = int(metrics["text"]["valid_receipts"] != 20 or metrics["image"]["valid_receipts"] != 5
                 or metrics["image"]["unreadable"]["false_deadlines"] > 0)
    return result, report


def _encode_report(report):
    return json.dumps(report, ensure_ascii=False, indent=2) + "\n"


def write_report(path, report):
    """Publish a complete UTF-8 JSON report without replacing an existing file."""
    target = Path(path).expanduser()
    if os.path.lexists(target):
        raise FileExistsError("The report already exists.")
    temporary = None
    try:
        with NamedTemporaryFile(dir=target.parent, prefix=".schedule-subscription-", suffix=".tmp", delete=False) as output:
            temporary = Path(output.name)
            output.write(_encode_report(report).encode("utf-8"))
            output.flush()
            os.fsync(output.fileno())
        if os.name == "nt":
            os.rename(temporary, target)
        else:
            os.link(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", dest="mode", action="store_const", const="offline",
                      help="Validate fixed fixture/scorer wiring only (default).")
    mode.add_argument("--auth-only", dest="mode", action="store_const", const="auth-only",
                      help="Check the verified native CLI and subscription without sending material.")
    mode.add_argument("--live", dest="mode", action="store_const", const="live",
                      help="Use subscription quota for 25 fixed synthetic cases, with a preflight turn per case.")
    mode.add_argument("--cancel-only", dest="mode", action="store_const", const="cancel-only",
                      help="Try cancellation on one fixed synthetic case. May use subscription quota.")
    mode.add_argument("--registration-only", dest="mode", action="store_const", const="registration-only",
                      help="Verify one synthetic registration in a private temporary DB. Uses subscription quota.")
    parser.set_defaults(mode="offline")
    parser.add_argument("--timeout", type=float, default=150.0, help="Deadline per case, in seconds.")
    parser.add_argument("--cancel-after", type=float, default=5.0, help="Timer delay for --cancel-only, in seconds.")
    parser.add_argument("--report", type=Path, help="New aggregate JSON destination, required in the Windows GUI package.")
    args = parser.parse_args(argv)
    if sys.stdout is None and args.report is None:
        parser.error("--report is required when the executable has no console.")
    if args.report is not None:
        target = args.report.expanduser()
        if os.path.lexists(target) or not target.parent.is_dir():
            parser.error("--report must be a new file in an existing directory.")
        try:
            with NamedTemporaryFile(dir=target.parent, prefix=".schedule-subscription-check-"):
                pass
        except OSError:
            parser.error("Cannot write to the report directory.")
    try:
        status, report = run_probe(args.mode, timeout=args.timeout, cancel_after=args.cancel_after)
    except ValueError as error:
        parser.error(str(error))
    if args.report is not None:
        try:
            write_report(args.report, report)
        except OSError:
            parser.error("Could not safely publish the report file.")
    if sys.stdout is not None:
        print(_encode_report(report), end="")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
