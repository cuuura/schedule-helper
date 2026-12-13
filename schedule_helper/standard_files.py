"""The standard CSV/TSV files of 업무일지 (annual_observations) and 학사 일정: which kind a file is, and the bundled templates.

No Qt.  The first-run window's "기존 자료 가져오기" page uses it to open either kind from one button and to hand out the
templates.  The templates are package data (``assets/templates``): the Windows build lists that folder in its PyInstaller
``--add-data`` so the installer carries it.
"""
from __future__ import annotations

import csv
import io
from pathlib import Path

from .academic_events import IMPORT_HEADERS
from .planning import _HEADERS

JOURNAL, ACADEMIC = "journal", "academic"
NAMES = {JOURNAL: "업무일지", ACADEMIC: "학사일정"}
TEMPLATE_DIR = Path(__file__).parent / "assets" / "templates"
_EXAMPLE_FILES = {JOURNAL: "journal-example.tsv", ACADEMIC: "academic-example.tsv"}
_DEFAULT_NAMES = {JOURNAL: "업무일지_양식", ACADEMIC: "학사일정_양식"}
MAX_BYTES = 4 * 1024 * 1024
JOURNAL_HEADER = _HEADERS[False]
COLUMNS = {JOURNAL: "업무명 · 관측일 · 구분 · 기준 학사일정",
           ACADEMIC: "일정명 · 날짜 (또는 일정명 · 시작일 · 종료일 · 종류 · 출처)"}


def delimiter_for(path) -> str:
    """The separator the importers use: a .csv file is comma separated, everything else is tab separated."""
    return "," if Path(path).suffix.lower() == ".csv" else "\t"


def detect_kind(text: str, delimiter: str = "\t") -> str | None:
    """``JOURNAL`` (4 columns: 업무명, 관측일, 구분, 기준 학사일정), ``ACADEMIC`` (2, 5 or 6 columns) or None when the columns match neither.

    A header row decides first; without one the column count of the first row does.  Nothing is validated beyond that: the
    importers' own preview reports a wrong date or an over-long name.
    """
    try:
        with io.StringIO(text.removeprefix("﻿"), newline="") as source:
            for fields in csv.reader(source, delimiter=delimiter, strict=True):
                fields = [item.strip() for item in fields]
                if not any(fields):
                    continue
                if tuple(fields) == JOURNAL_HEADER:
                    return JOURNAL
                if tuple(fields) in IMPORT_HEADERS:
                    return ACADEMIC
                if len(fields) == len(JOURNAL_HEADER):
                    return JOURNAL
                return ACADEMIC if len(fields) in (2, 5, 6) else None
    except csv.Error:
        return None
    return None


def read_standard_file(path) -> tuple[str, str | None]:
    """(text, kind) of a standard file; ValueError (Korean, short) when it is too large, unreadable or of no known layout."""
    path = Path(path)
    try:
        if path.stat().st_size > MAX_BYTES:
            raise ValueError("표준 CSV·TSV 파일은 최대 4MB입니다.")
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f"파일을 읽지 못했습니다. UTF-8로 저장한 CSV·TSV 파일인지 확인하세요. ({error})") from None
    kind = detect_kind(text, delimiter_for(path))
    if kind is None:
        raise ValueError("어느 표준 양식인지 알 수 없습니다. 업무일지는 4개 열(" + COLUMNS[JOURNAL] + "), 학사일정은 2개 또는 5개 열("
                         + COLUMNS[ACADEMIC] + ")이어야 합니다. 아래 '양식 받기'로 양식을 받아 보세요.")
    return text, kind


def default_file_name(kind: str, example: bool) -> str:
    return _DEFAULT_NAMES[kind] + ("_예시포함" if example else "") + ".tsv"


def template_text(kind: str, *, example: bool) -> str:
    """The template as saved: header only, or the header with the bundled example rows (read from the package data)."""
    source = (TEMPLATE_DIR / _EXAMPLE_FILES[kind]).read_bytes().decode("utf-8-sig")
    source = source.replace("\r\n", "\n").replace("\n", "\r\n")  # CRLF whatever the checkout did to the file
    if example:
        return source
    header = source.splitlines()[0]
    return header + "\r\n"


def save_template(kind: str, path, *, example: bool) -> Path:
    """Write the template as UTF-8 with a BOM (Excel opens Korean text correctly); the caller already confirmed an overwrite."""
    path = Path(path)
    path.write_text(template_text(kind, example=example), encoding="utf-8-sig", newline="")
    return path
