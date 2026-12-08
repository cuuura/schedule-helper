"""Dates a Korean sentence names in full (year, month and day), shared by the date-grounding helpers."""

from datetime import date
import re


_DATE_IN_QUESTION = re.compile(r"(?<!\d)([0-9]{4})\s*[-./년]\s*([0-9]{1,2})\s*[-./월]\s*([0-9]{1,2})\s*일?(?!\d)")


def _mentioned_dates(question):
    for match in _DATE_IN_QUESTION.finditer(question):
        try:
            yield date(*map(int, match.groups())).isoformat()
        except ValueError:
            continue


