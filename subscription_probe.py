"""Measure the Python release's Claude subscription path with fixed synthetic fixtures."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
from statistics import median
from threading import Event, Timer
from time import monotonic

from cli_contract_probe import FIXTURE as NOTICE_FIXTURE
from schedule_helper.claude import ClaudeError, OFFICIAL_VERSION, analyze_receipt, check_subscription, parse_receipt
from score_image_poc import ANSWERS as IMAGE_FIXTURE, score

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


def _fixture_reply(case, *, image=False):
    """Feed the production validator the fixture answers without a network or model."""
    if image:
        number = case["document_number"]
        pairs = [(case["deadline"], "합성 업무")] if case["deadline"] else []
    else:
        number = case["expected"]["document_number"]
        pairs = [(item["date"], item["applies_to"]) for item in case["expected"]["explicit_deadlines"] or ()]
    reply = {"tasks": [dict(title=title, due_date=due, date_status="explicit", date_evidence=due) for due, title in pairs]}
    if number is not None:
        reply["document"] = dict(number=number, sender=None, issued=None, evidence=number)
    if case["id"] == "KO-04":
        reply["no_action_required"] = "합성 참고용 공문"
    return json.dumps(reply, ensure_ascii=False)


def measure(text_cases, image_cases, *, live=False, timeout=150.0):
    valid_text, valid_image, elapsed = {}, {}, []
    errors = Counter()

    def attempt(case, content, attachments, *, image, results):
        started = monotonic()
        try:
            response = (analyze_receipt(content, attachments, timeout=timeout) if live else
                        _fixture_reply(case, image=image))
            results[case["id"]] = parse_receipt(response)
            if live:
                elapsed.append(monotonic() - started)
        except ClaudeError as failure:
            errors[failure.code] += 1
            return failure.code not in {
                "auth", "unavailable", "unsupported_cli", "isolation", "limit", "invalid_response", "session_disabled",
            }
        return True

    tried_text, tried_image = 0, 0
    for case in text_cases:
        tried_text += 1
        if not attempt(case, case["document"], (), image=False, results=valid_text):
            break
    else:
        for case, attachments in image_cases:
            tried_image += 1
            if not attempt(case, IMAGE_PROMPT, attachments, image=True, results=valid_image):
                break

    verified_text = [(case, valid_text[case["id"]]) for case in text_cases if case["id"] in valid_text]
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
    metrics = {
        "text": {
            "cases": len(text_cases), "attempted": tried_text, "valid_receipts": len(valid_text),
            "exact_explicit_date_cases": sum(_dates(parsed, explicit_only=True) == _expected_dates(case)
                                             for case, parsed in verified_text),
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
        "image": image_scores, "errors": dict(sorted(errors.items())),
        "source_cases_attempted": tried_text + tried_image if live else 0,
    }
    if elapsed:
        metrics["valid_receipt_seconds"] = {
            "median": round(median(elapsed), 3), "max": round(max(elapsed), 3),
        }
    return metrics


def _timed_cancel(case, timeout, seconds):
    event = Event()
    clicked = []

    def cancel():
        clicked.append(monotonic())
        event.set()

    timer = Timer(seconds, cancel)
    timer.daemon = True
    started = monotonic()
    timer.start()
    try:
        analyze_receipt(case["document"], timeout=timeout, cancel=event)
        outcome = "receipt_preceded_cancel"
    except ClaudeError as failure:
        outcome = failure.code
    finally:
        ended = monotonic()
        timer.cancel()
        timer.join()
    return {
        "outcome": outcome, "total_seconds": round(ended - started, 3),
        "cancel_scheduled_after_seconds": seconds,
        "cancel_return_seconds": round(max(0, ended - clicked[0]), 3) if clicked else None,
        "cancellation_stage": "not_instrumented",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true", help="Validate fixed fixture/scorer wiring only (default).")
    mode.add_argument("--auth-only", action="store_true", help="Check the verified native CLI and subscription without sending material.")
    mode.add_argument("--live", action="store_true", help="Use subscription quota for 25 fixed synthetic cases, with a preflight turn per case.")
    mode.add_argument("--cancel-only", action="store_true", help="Try cancellation on one fixed synthetic case. May use subscription quota.")
    parser.add_argument("--timeout", type=float, default=150.0, help="Deadline per case, in seconds.")
    parser.add_argument("--cancel-after", type=float, default=5.0, help="Timer delay for --cancel-only, in seconds.")
    parser.add_argument("--report", type=Path, help="Write a new aggregate JSON report file.")
    args = parser.parse_args(argv)
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be finite and positive")
    if args.cancel_only and (not math.isfinite(args.cancel_after) or not 0 < args.cancel_after < args.timeout):
        parser.error("--cancel-after must be finite, positive and less than --timeout")
    label = "auth-only" if args.auth_only else "live" if args.live else "cancel-only" if args.cancel_only else "offline-fixtures"
    report = dict(mode=label, protocol_baseline=OFFICIAL_VERSION, utc=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    result = 0
    if args.auth_only or args.live or args.cancel_only:
        try:
            version = check_subscription(timeout=min(15.0, args.timeout))
            report["subscription_check"] = "verified"
            if version is not None:
                report["cli_version"] = version
        except ClaudeError as failure:
            report.update(subscription_check=failure.code, source_cases_attempted=0)
            result = 3
    if result == 0 and not args.auth_only:
        try:
            text_cases, image_cases = load_fixtures()
        except (OSError, ValueError):
            parser.error("Fixed PoC synthetic fixtures are missing or differ from their approved bytes.")
        if args.cancel_only:
            cancel = _timed_cancel(text_cases[0], args.timeout, args.cancel_after)
            report.update(cancellation=cancel, source_cases_attempted=1)
            result = int(cancel["outcome"] != "cancelled")
        else:
            metrics = measure(text_cases, image_cases, live=args.live, timeout=args.timeout)
            report.update(metrics)
            result = int(metrics["text"]["valid_receipts"] != 20 or metrics["image"]["valid_receipts"] != 5
                         or metrics["image"]["unreadable"]["false_deadlines"] > 0)
    elif args.auth_only:
        report["source_cases_attempted"] = 0
    encoded = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.report is not None:
        with args.report.open("x", encoding="utf-8") as file:
            file.write(encoded)
    print(encoded, end="")
    return result


if __name__ == "__main__":
    raise SystemExit(main())
