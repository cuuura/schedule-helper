"""Score synthetic document image results without calling an engine."""

import argparse
from datetime import date
import json
from pathlib import Path


ANSWERS = Path(__file__).with_name("poc2_fixtures") / "answers.json"
FIELDS = ("document_number", "deadline")


def read_results(path, expected_ids):
    records = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(records, list):
        raise ValueError("Expected a list of result objects")

    results = {}
    for record in records:
        if not isinstance(record, dict) or set(record) != {"id", *FIELDS}:
            raise ValueError("Each result must contain id, document_number, and deadline")
        case_id = record["id"]
        if not isinstance(case_id, str) or case_id not in expected_ids or case_id in results:
            raise ValueError(f"Unknown or duplicate case: {case_id!r}")
        for field in FIELDS:
            value = record[field]
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(f"{case_id}: {field} must be a nonempty string or null")
        deadline = record["deadline"]
        if deadline is not None and date.fromisoformat(deadline).isoformat() != deadline:
            raise ValueError(f"{case_id}: deadline must be in YYYY-MM-DD format")
        results[case_id] = record

    missing = expected_ids - results.keys()
    if missing:
        raise ValueError(f"Missing cases: {', '.join(sorted(missing))}")
    return results


def score(answers, results):
    report = {"cases": len(answers)}
    for field in FIELDS:
        readable = [case for case in answers if case[field] is not None]
        report[field] = {
            "correct": sum(results[case["id"]][field] == case[field] for case in readable),
            "total": len(readable),
            "false_values_when_absent": sum(
                case[field] is None and results[case["id"]][field] is not None
                for case in answers
            ),
        }

    unreadable = [case for case in answers if case["unreadable"]]
    report["unreadable"] = {
        "total": len(unreadable),
        "false_deadlines": sum(results[case["id"]]["deadline"] is not None for case in unreadable),
    }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, help="JSON array of normalized engine observations")
    args = parser.parse_args()

    try:
        answers = json.loads(ANSWERS.read_text(encoding="utf-8"))
        results = read_results(args.results, {case["id"] for case in answers})
    except (OSError, ValueError) as error:
        parser.error(str(error))

    report = score(answers, results)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(report["unreadable"]["false_deadlines"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
