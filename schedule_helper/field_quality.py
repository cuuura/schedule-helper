"""Score previously recorded model receipts against private, deidentified annotations."""

from __future__ import annotations

import argparse
from datetime import date, time
import json
from pathlib import Path
import re
import sys
import unicodedata

from .claude import ClaudeError, parse_receipt

MIN_NOTICES = 50
_MAX_NOTICES = 5_000
_MAX_RUNS = 16
_NOTICE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,47}")
_VERSION = re.compile(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}(?:-(?:alpha|beta|rc)\.?[0-9]{1,6})?")
_ENGINES = {"claude-code", "codex"}
_IDENTITY = ("number", "sender", "issued")
_OUTCOMES = {"tasks", "reference_only", "unreadable"}


def _unique_fields(pairs):
    mapped = dict(pairs)
    if len(mapped) != len(pairs):
        raise ValueError("JSON 항목 이름이 반복됩니다.")
    return mapped


def _read(path, limit):
    with Path(path).open("rb") as source:
        payload = source.read(limit + 1)
    if len(payload) > limit:
        raise ValueError("선택한 JSON 파일이 크기 한도를 넘었습니다.")
    try:
        return json.loads(payload.decode("utf-8-sig"), object_pairs_hook=_unique_fields)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("선택한 파일을 UTF-8 JSON으로 읽을 수 없습니다.") from None


def _shape(value, required, optional=(), label="항목"):
    if not isinstance(value, dict) or not set(required) <= set(value) <= set(required) | set(optional):
        raise ValueError(f"{label}의 JSON 필드를 확인하세요.")


def _version(value):
    if type(value) is not int or value != 1:
        raise ValueError("지원하는 자료 형식은 schema_version 1입니다.")


def _label(value, maximum):
    if (not isinstance(value, str) or not value.strip() or len(value) > maximum
            or any(unicodedata.category(char) in {"Cc", "Cs"} for char in value)):
        raise ValueError("정답의 업무명, 별칭 또는 공문 식별 값을 확인하세요.")
    return value.strip()


def _iso_day(value):
    if value is None:
        return None
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except (TypeError, ValueError):
        pass
    raise ValueError("정답의 날짜는 YYYY-MM-DD 형식이어야 합니다.")


def _iso_clock(value):
    if value is None:
        return None
    try:
        if time.fromisoformat(value).strftime("%H:%M") == value:
            return value
    except (TypeError, ValueError):
        pass
    raise ValueError("정답의 시각은 HH:MM 형식이어야 합니다.")


def _item_name(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _identity_value(field, value):
    if value is None or field == "issued":
        return value
    return "".join(unicodedata.normalize("NFKC", value).upper().split())


def _expected(value):
    _shape(value, ("outcome", "tasks", "document"), label="공문 정답")
    outcome, tasks, document = (value[key] for key in ("outcome", "tasks", "document"))
    if type(outcome) is not str or outcome not in _OUTCOMES or not isinstance(tasks, list) or len(tasks) > 40:
        raise ValueError("정답의 공문 판정 또는 업무 목록을 확인하세요.")
    if bool(tasks) != (outcome == "tasks"):
        raise ValueError("업무가 있는 공문만 정답 업무를 포함해야 합니다.")
    owners, normalized = {}, []
    for index, task in enumerate(tasks):
        _shape(task, ("title", "date_status", "due_date"), ("aliases", "due_time"), "업무 정답")
        aliases = task.get("aliases", [])
        if not isinstance(aliases, list) or len(aliases) > 20:
            raise ValueError("업무마다 제목 별칭을 20개 이내로 입력하세요.")
        names = {_item_name(_label(label, 200)) for label in [task["title"], *aliases]}
        if owners.keys() & names:
            raise ValueError("한 공문의 서로 다른 업무에 같은 제목이나 별칭을 사용할 수 없습니다.")
        owners.update(dict.fromkeys(names, index))
        status, day, clock = task["date_status"], _iso_day(task["due_date"]), _iso_clock(task.get("due_time"))
        if (status not in ("explicit", "inferred", "none", "unreadable")
                or (status in ("explicit", "inferred")) != (day is not None)
                or (clock is not None and status != "explicit")):
            raise ValueError("정답의 마감일, 시각과 판독 상태가 일치하지 않습니다.")
        normalized.append(dict(date_status=status, due_date=day, due_time=clock))
    if document is None:
        identity = dict.fromkeys(_IDENTITY)
    else:
        _shape(document, _IDENTITY, label="문서 식별 정답")
        identity = {field: _identity_value(field, _iso_day(document[field]) if field == "issued"
                                           else _label(document[field], 160) if document[field] is not None else None)
                    for field in _IDENTITY}
    return dict(outcome=outcome, tasks=normalized, document=identity, owners=owners)


def load_annotations(path):
    """Load independently annotated notices without reading originals or opening the app DB."""
    raw = _read(path, 16 * 1024 * 1024)
    _shape(raw, ("schema_version", "provenance", "notices"), label="정답 파일")
    _version(raw["schema_version"])
    if raw["provenance"] != "real_redacted":
        raise ValueError("사용자가 비식별화한 실제 공문 자료임을 확인하세요.")
    notices = raw["notices"]
    if not isinstance(notices, list) or not MIN_NOTICES <= len(notices) <= _MAX_NOTICES:
        raise ValueError(f"서로 다른 실제 공문 {MIN_NOTICES}~{_MAX_NOTICES:,}건의 정답이 필요합니다.")
    result = {}
    for number, entry in enumerate(notices, 1):
        try:
            _shape(entry, ("id", "expected"), label="공문 행")
            identifier = entry["id"]
            if not isinstance(identifier, str) or not _NOTICE_ID.fullmatch(identifier) or identifier in result:
                raise ValueError("서로 다른 불투명 영문·숫자 ID를 사용하세요.")
            result[identifier] = _expected(entry["expected"])
        except ValueError as error:
            raise ValueError(f"정답 {number}번째 행을 확인하세요. {error}") from None
    return result


def _load_runs(path, annotations):
    raw = _read(path, 64 * 1024 * 1024)
    _shape(raw, ("schema_version", "runs"), label="응답 파일")
    _version(raw["schema_version"])
    if not isinstance(raw["runs"], list) or not 1 <= len(raw["runs"]) <= _MAX_RUNS:
        raise ValueError(f"엔진·버전 실행 기록 1~{_MAX_RUNS}개를 선택하세요.")
    groups = {}
    for run in raw["runs"]:
        _shape(run, ("engine", "version", "source", "receipts"), ("input_sha256",), "실행 기록")
        engine, version = run["engine"], run["version"]
        if (not isinstance(engine, str) or engine not in _ENGINES or not isinstance(version, str)
                or not _VERSION.fullmatch(version) or run["source"] != "recorded_cli"):
            raise ValueError("기록된 CLI 응답의 엔진과 실제 버전을 확인하세요.")
        if "input_sha256" in run and (not isinstance(run["input_sha256"], str)
                                      or not re.fullmatch(r"[0-9a-f]{64}", run["input_sha256"])):
            raise ValueError("실행 기록의 자료 확인 값 형식을 확인하세요.")
        receipts = run["receipts"]
        if not isinstance(receipts, list) or len(receipts) > len(annotations):
            raise ValueError("응답 행 수가 정답 자료와 일치하지 않습니다.")
        group = groups.setdefault((engine, version), {})
        for item in receipts:
            _shape(item, ("id", "response"), label="응답 행")
            identifier, response = item["id"], item["response"]
            if (not isinstance(identifier, str) or identifier not in annotations or identifier in group
                    or (response is not None and not isinstance(response, str))):
                raise ValueError("정답과 일치하는 고유한 공문 ID와 기록 응답을 사용하세요.")
            group[identifier] = response
    return groups


def _counts(names):
    return dict.fromkeys(names.split(), 0)


def _group_report(engine, version):
    return dict(
        engine=engine, version=version, meets_minimum=False,
        coverage=_counts("notices recorded valid invalid missing no_response"),
        outcomes=_counts("expected_tasks expected_reference_only expected_unreadable correct missing fabricated"),
        items=_counts("expected predicted matched missing fabricated"),
        deadlines=_counts("expected expected_with_clock predicted date_correct exact_correct missing wrong_date "
                          "wrong_detail false_claims false_on_unreadable"),
        identity=dict(expected_documents=0, complete_correct=0, unexpected_documents=0,
                      **{field: _counts("expected predicted correct missing wrong fabricated") for field in _IDENTITY}),
    )


def _grade_identity(metrics, expected, predicted):
    expected_any = any(expected.values())
    metrics["expected_documents"] += int(expected_any)
    metrics["complete_correct"] += int(expected_any and expected == predicted)
    metrics["unexpected_documents"] += int(not expected_any and any(predicted.values()))
    for field in _IDENTITY:
        truth, answer = expected[field], predicted[field]
        scores = metrics[field]
        scores["expected"] += int(truth is not None)
        scores["predicted"] += int(answer is not None)
        if truth is not None:
            scores["correct" if answer == truth else "missing" if answer is None else "wrong"] += 1
        elif answer is not None:
            scores["fabricated"] += 1


def _grade_notice(report, expected, parsed):
    predicted = parsed["tasks"] if parsed is not None else []
    outcomes = report["outcomes"]
    outcomes["expected_" + expected["outcome"]] += 1
    if parsed is None:
        outcomes["missing"] += 1
    else:
        outcome = "tasks" if predicted else "reference_only" if parsed.get("no_action_required") else "unreadable"
        label = "correct" if outcome == expected["outcome"] else "missing" if outcome == "unreadable" else "fabricated"
        outcomes[label] += 1
    document = (parsed or {}).get("document", {})
    _grade_identity(report["identity"], expected["document"],
                    {field: _identity_value(field, document.get(field)) for field in _IDENTITY})

    items, deadlines = report["items"], report["deadlines"]
    items["expected"] += len(expected["tasks"])
    items["predicted"] += len(predicted)
    matched = {}
    for answer in predicted:
        index = expected["owners"].get(_item_name(answer["title"]))
        due = answer["due_date"]
        deadlines["predicted"] += int(due is not None)
        if index is None or index in matched:
            items["fabricated"] += 1
            deadlines["false_claims"] += int(due is not None)
            deadlines["false_on_unreadable"] += int(due is not None and (expected["outcome"] == "unreadable"
                or (index is not None and expected["tasks"][index]["date_status"] == "unreadable")))
        else:
            matched[index] = answer
            items["matched"] += 1
    items["missing"] += len(expected["tasks"]) - len(matched)
    for index, truth in enumerate(expected["tasks"]):
        answer = matched.get(index, {})
        due, proposed = truth["due_date"], answer.get("due_date")
        if due is None:
            deadlines["false_claims"] += int(proposed is not None)
            deadlines["false_on_unreadable"] += int(proposed is not None and truth["date_status"] == "unreadable")
            continue
        deadlines["expected"] += 1
        deadlines["expected_with_clock"] += int(truth["due_time"] is not None)
        if proposed is None:
            deadlines["missing"] += 1
        elif proposed != due:
            deadlines["wrong_date"] += 1
            deadlines["false_claims"] += 1
        else:
            deadlines["date_correct"] += 1
            precise = (answer.get("due_time"), answer["date_status"]) == (truth["due_time"], truth["date_status"])
            deadlines["exact_correct" if precise else "wrong_detail"] += 1


def _check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise InterruptedError("공문 품질 검사를 취소했습니다.")


def score_files(annotations_path, receipts_path, *, cancel=None, progress=None):
    """Return aggregate counts, using the production receipt parser without invoking a provider."""
    _check_cancel(cancel)
    annotations = load_annotations(annotations_path)
    _check_cancel(cancel)
    groups = _load_runs(receipts_path, annotations)
    reports, done, total = [], 0, len(groups) * len(annotations)
    for (engine, version), receipts in sorted(groups.items()):
        report = _group_report(engine, version)
        coverage = report["coverage"]
        coverage["notices"] = len(annotations)
        coverage["recorded"] = len(receipts)
        for identifier, expected in annotations.items():
            _check_cancel(cancel)
            parsed = None
            if identifier not in receipts:
                coverage["missing"] += 1
            elif receipts[identifier] is None:
                coverage["no_response"] += 1
            else:
                try:
                    parsed = parse_receipt(receipts[identifier])
                except (ClaudeError, ValueError, TypeError, UnicodeError, RecursionError):
                    coverage["invalid"] += 1
                else:
                    coverage["valid"] += 1
            _grade_notice(report, expected, parsed)
            done += 1
            if progress is not None:
                progress(done, total)
        report["meets_minimum"] = coverage["valid"] + coverage["invalid"] >= MIN_NOTICES
        reports.append(report)
    _check_cancel(cancel)
    return dict(schema_version=1, provenance="caller_attested_real_redacted", minimum_notices=MIN_NOTICES,
                field_measurement="minimum_met" if any(group["meets_minimum"] for group in reports)
                else "insufficient_recorded_responses", notices_total=len(annotations), groups=reports)


def write_report(report, destination):
    """Save an aggregate report at a new path."""
    from .subscription_probe import write_report as publish_json

    publish_json(destination, report)


def main(argv=None):
    parser = argparse.ArgumentParser(description="기록된 공문 응답을 정답과 로컬에서 비교합니다.")
    parser.add_argument("--annotations", required=True, type=Path)
    parser.add_argument("--receipts", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        write_report(score_files(args.annotations, args.receipts), args.output)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    except OSError:
        print("선택한 파일을 읽거나 새 결과 파일을 저장할 수 없습니다.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
