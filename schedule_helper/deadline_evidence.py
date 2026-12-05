"""Validate optional deadline facts before exposing them as reviewed proposals."""

import re
import unicodedata

from .task_chat import _mentioned_dates

DETAIL_KEYS = {"due_time", "due_time_evidence", "condition"}
_CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
_CLOCK_QUOTE = re.compile(
    r"(?<![0-9:+-])(?:(오전|오후)\s*)?([0-9]{1,2})\s*(?::\s*([0-9]{2})(?![0-9:])|시(?:\s*([0-9]{1,2})\s*분)?)"
)
_ZONE = re.compile(
    r"\b(?:UTC|GMT)\s*(?:[+-][0-9]{1,2}(?::?[0-9]{2})?)?|"
    r"(?<![\w-])[+-][0-9]{2}:?[0-9]{2}|(?<=[0-9]:[0-9]{2})[+-][0-9]{2}:?[0-9]{2}|"
    r"\b(?:PST|PDT|EST|EDT|CET|CEST|JST|CST)\b", re.I,
)
_DEADLINE = re.compile(r"제출|기한|마감|까지|접수|회신|도착|소인|deadline|\bdue\b|\bsubmit|\breceiv|\bby\b", re.I)


def normalize_details(proposal):
    due_time = proposal.get("due_time")
    evidence = _quote(proposal.get("due_time_evidence"))
    condition = _quote(proposal.get("condition"))
    if due_time is not None and (
        not isinstance(due_time, str) or not _CLOCK.fullmatch(due_time)
        or proposal.get("date_status") != "explicit" or not proposal.get("due_date") or evidence is None
    ):
        raise ValueError("명시된 날짜와 시각 근거를 확인하세요.")
    if due_time is None and evidence is not None:
        raise ValueError("마감 시각이 없는 제안에는 시각 근거를 넣을 수 없습니다.")
    if due_time is None and condition is None:
        return None
    return dict(due_time=due_time, due_time_evidence=evidence, condition=condition)


def _quote(value):
    if value is None:
        return None
    if (not isinstance(value, str) or not value.strip() or len(value) > 300 or any(
        char not in "\t\r\n" and unicodedata.category(char) in {"Cc", "Cf", "Cs"}
        for char in value
    )):
        raise ValueError("일정 근거 문구를 확인하세요.")
    return " ".join(value.split())


def _time_supported(due, due_time, evidence):
    if not evidence or set(_mentioned_dates(evidence)) != {due} or not (_DEADLINE.search(evidence) or "|" in evidence):
        return False
    for zone in _ZONE.finditer(evidence):
        label = re.sub(r"\s+", "", zone[0].upper())
        if label not in {"+09:00", "+0900", "UTC+09:00", "GMT+09:00", "UTC+0900", "GMT+0900", "JST"}:
            return False
    times = set()
    for item in _CLOCK_QUOTE.finditer(evidence):
        marker, hour, colon_min, korean_min = item.groups()
        if re.match(r"\s*(부터|이후|시작|개시)", evidence[item.end():]):
            return False
        hour = int(hour)
        minute = int(colon_min or korean_min or 0)
        if minute >= 60 or hour >= 24 or (marker and not 1 <= hour <= 12):
            return False
        if marker:
            hour = hour % 12 + (12 if marker == "오후" else 0)
        times.add(f"{hour:02}:{minute:02}")
    return times == {due_time}


def _table_time_grounded(source, due, evidence):
    lines = source.splitlines()
    for index, line in enumerate(lines):
        if evidence not in " ".join(line.split()):
            continue
        cells = line.split("|")
        due_columns = [column for column, cell in enumerate(cells) if due in _mentioned_dates(cell)]
        if len(cells) < 2 or len(due_columns) != 1:
            continue
        for previous in reversed(lines[max(0, index - 10):index]):
            headings = previous.split("|")
            if len(headings) != len(cells):
                break
            if _DEADLINE.search(headings[due_columns[0]]) and not list(_mentioned_dates(headings[due_columns[0]])):
                return True
    return False


def ground_details(details, due, originals, has_images):
    """Retain supported facts, or explicitly unverified image quotes for review."""
    due_time = details["due_time"]
    evidence = details["due_time_evidence"]
    condition = details["condition"]
    normalized_sources = [" ".join(text.split()) for text in originals if text]
    time_plausible = due_time is not None and _time_supported(due, due_time, evidence)
    time_grounded = time_plausible and (
        any(evidence in source for source in normalized_sources) if _DEADLINE.search(evidence)
        else any(_table_time_grounded(source, due, evidence) for source in originals)
    )
    condition_grounded = condition is not None and any(condition in source for source in normalized_sources)
    if not (time_grounded or (has_images and time_plausible)):
        due_time = evidence = None
    if not (condition_grounded or has_images):
        condition = None
    return dict(due_time=due_time, due_time_evidence=evidence, condition=condition,
                time_grounded=time_grounded, condition_grounded=condition_grounded, details_need_review=True)
