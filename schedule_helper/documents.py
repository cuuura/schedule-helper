"""Extract selected office, PDF and text documents entirely on the local machine."""

from datetime import datetime, timedelta
from io import BytesIO
import json
import math
import os
from pathlib import Path
import re
import csv
import stat
import sys
import unicodedata
from xml.etree import ElementTree as ET
import zipfile

from ._claude_process import CliProcess, Deadline, ProcessInterrupted

DOCUMENT_SUFFIXES = frozenset({".docx", ".hwpx", ".xlsx", ".pdf", ".hwp", ".txt", ".tsv", ".xls", ".doc", ".csv", ".md"})
MAX_DOCUMENT_BYTES = 20 * 1024 * 1024
MAX_TEXT = 7500
MAX_XML_ENTRY = 4 * 1024 * 1024
MAX_XML_TOTAL = 16 * 1024 * 1024
WORD = {"http://schemas.openxmlformats.org/wordprocessingml/2006/main",
        "http://purl.oclc.org/ooxml/wordprocessingml/main"}
SHEET = {"http://schemas.openxmlformats.org/spreadsheetml/2006/main",
         "http://purl.oclc.org/ooxml/spreadsheetml/main"}
REL = ("http://schemas.openxmlformats.org/officeDocument/2006/relationships",
       "http://purl.oclc.org/ooxml/officeDocument/relationships")
PACKAGE_REL = {"http://schemas.openxmlformats.org/package/2006/relationships",
               "http://purl.oclc.org/ooxml/package/relationships"}


def _valid_text(text):
    return all(ch in "\t\r\n" or unicodedata.category(ch) not in {"Cc", "Cs"} for ch in text)


def _tag(element):
    if element.tag.startswith("{"):
        return tuple(element.tag[1:].split("}", 1))
    return "", element.tag


def _matches(element, namespace, name):
    ns, label = _tag(element)
    return ns in namespace and label == name


def _children_of(element, namespace, name):
    return (item for item in element if _matches(item, namespace, name))


def _safe_archive_path(path):
    return (0 < len(path) <= 512 and "\\" not in path and ":" not in path and _valid_text(path)
            and not any(ch in "\t\r\n" for ch in path)
            and all(part not in {"", ".", ".."} for part in path.split("/")))


class _BoundedTree(ET.TreeBuilder):
    def __init__(self):
        super().__init__()
        self.depth = 0

    def start(self, tag, attrs):
        self.depth += 1
        if self.depth > 80:
            raise ValueError("XML nesting limit")
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)

    def doctype(self, *_):
        raise ValueError("Document type declarations are disabled")


class _OfficeZip:
    def __init__(self, archive):
        self.archive = archive
        self.entries = {}
        self.read = 0
        infos = archive.infolist()
        if len(infos) > 1536:
            raise ValueError("Archive entry limit")
        seen = set()
        for info in infos:
            name = info.orig_filename.rstrip("/")
            key = info.orig_filename.casefold()
            if not _safe_archive_path(name) or key in seen:
                raise ValueError("Unsafe archive path")
            if not info.is_dir():
                self.entries[name] = info
            seen.add(key)

    def xml(self, name):
        budget = min(MAX_XML_ENTRY, MAX_XML_TOTAL - self.read)
        info = self.entries.get(name)
        if info is None or not 0 < info.file_size <= budget or info.flag_bits & 1:
            raise ValueError("Missing, encrypted or oversized archive entry")
        with self.archive.open(info) as stream:
            raw = stream.read(budget + 1)
        if len(raw) != info.file_size:
            raise ValueError("Archive size does not match")
        self.read += len(raw)
        parser = ET.XMLParser(target=_BoundedTree())
        return ET.fromstring(raw, parser=parser)


class _Text:
    def __init__(self):
        self.parts = []
        self.size = 0
        self.partial = False

    def add(self, word):
        if not word:
            return
        if not _valid_text(word):
            raise ValueError("Control characters in material")
        space = MAX_TEXT - self.size
        if len(word) > space:
            self.partial = True
        fragment = word[:space]
        if fragment:
            self.parts.append(fragment)
            self.size += len(fragment)

    def line(self):
        if self.parts and not self.parts[-1].endswith("\n"):
            self.add("\n")

    def full(self):
        if self.size == MAX_TEXT:
            self.partial = True
            return True
        return False

    def result(self):
        return "".join(self.parts).strip(), self.partial


def _parse_paragraphs(root, in_namespace, text):
    for element in root.iter():
        ns, name = _tag(element)
        if not in_namespace(ns):
            continue
        if name == "p":
            text.line()
        elif name == "t":
            text.add(element.text)
        elif name == "tab":
            text.add("\t")
        elif name in {"br", "lineBreak"}:
            text.line()
        elif name in {"picture", "pic", "drawing", "pict", "object", "altChunk"}:
            text.partial = True
        if text.full():
            return


def _word(archive, text):
    root = archive.xml("word/document.xml")
    if not _matches(root, WORD, "document"):
        raise ValueError("Invalid word document")
    _parse_paragraphs(root, WORD.__contains__, text)


def _hancom(archive, text):
    sections = [(int(match[1]), name) for name in archive.entries
                if (match := re.fullmatch(r"Contents/section([0-9]{1,6})\.xml", name))]
    if not 0 < len(sections) <= 128 or len({index for index, _ in sections}) != len(sections):
        raise ValueError("Invalid Hancom sections")
    for _, name in sorted(sections):
        root = archive.xml(name)
        if _tag(root)[1] not in {"sec", "section"}:
            raise ValueError("Invalid Hancom section")
        _parse_paragraphs(root, lambda n: n.startswith("http://www.hancom.co.kr/hwpml/") and n.endswith("/paragraph"), text)
        if text.full():
            return


def _sheet_targets(relationships):
    result = {}
    if not _matches(relationships, PACKAGE_REL, "Relationships"):
        raise ValueError("Invalid workbook relationships")
    for element in _children_of(relationships, PACKAGE_REL, "Relationship"):
        if (element.get("TargetMode", "").lower() == "external"
            or element.get("Type") not in {ns + "/worksheet" for ns in REL}):
            continue
        target, key = element.get("Target", ""), element.get("Id")
        if not target or not key or any(c in target for c in ":\\%?#"):
            continue
        path = target[1:] if target.startswith("/") else "xl/" + target
        if not _safe_archive_path(path) or not path.startswith("xl/worksheets/") or not path.endswith(".xml"):
            continue
        if key in result:
            raise ValueError("Duplicate workbook relationship")
        result[key] = path
    return result


def _sheet_text(element):
    pieces = []
    for child in element:
        if _matches(child, SHEET, "t"):
            pieces.append(child.text or "")
        elif _matches(child, SHEET, "r"):
            pieces.extend(run.text or "" for run in _children_of(child, SHEET, "t"))
    return "".join(pieces)


def _column(reference, fallback):
    if not reference:
        return fallback
    matched = re.fullmatch(r"([A-Z]{1,3})[1-9][0-9]{0,6}", reference)
    if not matched:
        raise ValueError("Invalid spreadsheet reference")
    value = 0
    for letter in matched[1]:
        value = value * 26 + ord(letter) - 64
    if value > 16_384:
        raise ValueError("Sheet column limit")
    return value - 1


def _sheet_date(value, epoch_1904):
    try:
        serial = float(value)
        if not math.isfinite(serial) or serial < (0 if epoch_1904 else 1) or serial > 2_957_000:
            return value
        if not epoch_1904 and 60 <= serial < 61:
            return value
        if epoch_1904:
            moment = datetime(1904, 1, 1) + timedelta(days=serial)
        else:
            moment = datetime(1899, 12, 31) + timedelta(days=serial if serial < 60 else serial - 1)
        return moment.date().isoformat() if not (moment.hour or moment.minute or moment.second or moment.microsecond) else moment.isoformat(" ", timespec="seconds")
    except (ValueError, OverflowError):
        return value


def _cell_text(cell, shared, styles, epoch_1904):
    kind = cell.get("t")
    if kind == "inlineStr":
        node = next(_children_of(cell, SHEET, "is"), None)
        return _sheet_text(node) if node is not None else ""
    node = next(_children_of(cell, SHEET, "v"), None)
    value = (node.text or "") if node is not None else ""
    if kind == "s":
        if not re.fullmatch(r"[0-9]{1,7}", value) or int(value) >= len(shared):
            raise ValueError("Invalid shared string index")
        return shared[int(value)]
    style = cell.get("s", "")
    if kind in (None, "n") and re.fullmatch(r"[0-9]{1,7}", style):
        index = int(style)
        if index < len(styles) and styles[index] in {"14", "15", "16", "17", "22"}:
            return _sheet_date(value, epoch_1904)
    return value


def _worksheet(worksheet, name, text, shared, styles, epoch_1904):
    if not _matches(worksheet, SHEET, "worksheet"):
        raise ValueError("Invalid worksheet")
    data = next(_children_of(worksheet, SHEET, "sheetData"), None)
    if data is None:
        return
    wrote_header = False
    for row in _children_of(data, SHEET, "row"):
        previous = written = -1
        for cell in _children_of(row, SHEET, "c"):
            column = _column(cell.get("r"), previous + 1)
            if column <= previous or column >= 16_384:
                raise ValueError("Invalid column order")
            previous = column
            value = _cell_text(cell, shared, styles, epoch_1904)
            if not value.strip():
                if next(_children_of(cell, SHEET, "f"), None) is not None:
                    text.partial = True
                continue
            if not wrote_header:
                text.line()
                text.add(f"[{name}]\n")
                wrote_header = True
            if column - max(written, 0) > 0:
                text.add("\t" * (column - max(written, 0)))
            text.add(value)
            written = column
            if text.full():
                return
        if written >= 0:
            text.line()
    if any(_tag(item)[1] in {"drawing", "oleObjects"} for item in worksheet):
        text.partial = True


def _workbook(archive, text):
    book = archive.xml("xl/workbook.xml")
    if not _matches(book, SHEET, "workbook"):
        raise ValueError("Invalid workbook")
    properties = next(_children_of(book, SHEET, "workbookPr"), None)
    epoch_1904 = properties is not None and properties.get("date1904") in {"1", "true"}
    group = next(_children_of(book, SHEET, "sheets"), None)
    sheets = list(_children_of(group, SHEET, "sheet")) if group is not None else []
    if not 0 < len(sheets) <= 128:
        raise ValueError("Workbook sheet limit")
    targets = _sheet_targets(archive.xml("xl/_rels/workbook.xml.rels"))
    shared = []
    if "xl/sharedStrings.xml" in archive.entries:
        shared = [_sheet_text(item) for item in _children_of(archive.xml("xl/sharedStrings.xml"), SHEET, "si")]
    styles = []
    if "xl/styles.xml" in archive.entries:
        formats = next(_children_of(archive.xml("xl/styles.xml"), SHEET, "cellXfs"), None)
        if formats is not None:
            styles = [item.get("numFmtId", "") for item in _children_of(formats, SHEET, "xf")]
    for sheet in sheets:
        key = sheet.get(f"{{{REL[0]}}}id") or sheet.get(f"{{{REL[1]}}}id")
        path = targets.get(key)
        if not path or path not in archive.entries:
            text.partial = True
            continue
        _worksheet(archive.xml(path), sheet.get("name", "시트"), text, shared, styles, epoch_1904)
        if text.full():
            return


def _decode_plain(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp949")


def _read_binary_document(data, extension):
    worker = Path(__file__).with_name("_pdf_worker.py").resolve()
    command = [sys.executable, "--local-document-worker", extension] if getattr(sys, "frozen", False) else [
        sys.executable, "-I", "-B", str(worker), extension,
    ]
    env_names = ("SystemRoot", "WINDIR", "SystemDrive", "TEMP", "TMP") if os.name == "nt" else ("LANG", "LC_ALL")
    env = {name: os.environ[name] for name in env_names if name in os.environ}
    with CliProcess(command, sys.executable, None, env, Deadline(15, None),
                    memory_limit=512 * 1024 * 1024) as session:
        session.send(data)
        session.send(None)
        line = session.read()
        if line is None or session.read() is not None or session.wait() != 0:
            return "", False
    result = json.loads(line.decode("utf-8"))
    if (not isinstance(result, dict) or set(result) != {"text", "partial"}
        or not isinstance(result["text"], str) or len(result["text"]) > MAX_TEXT or not _valid_text(result["text"])
        or not isinstance(result["partial"], bool)):
        return "", False
    return result["text"], result["partial"]


def _csv_text(data, capture):
    from io import StringIO

    decoded = _decode_plain(data)
    if not _valid_text(decoded):
        raise ValueError("Invalid CSV character")
    width = None
    for index, fields in enumerate(csv.reader(StringIO(decoded, newline=""), strict=True)):
        if not fields:
            continue
        if width is None:
            width = len(fields)
        if len(fields) != width or len(fields) > 128 or any(len(field) > 7500 for field in fields):
            raise ValueError("Invalid CSV row")
        if index >= 4096 or capture.full():
            capture.partial = True
            break
        capture.add("\t".join(" ".join(field.split()) for field in fields))
        capture.line()


def read_document(path):
    """Capture original file bytes and a bounded, explicit extraction state."""
    path = Path(path)
    name, suffix = path.name, path.suffix.lower()
    if suffix not in DOCUMENT_SUFFIXES or len(name) > 255 or "\\" in name or not _valid_text(name) or any(
        char in name for char in "\t\r\n"
    ):
        raise ValueError("지원하는 문서와 파일 이름을 확인하세요.")
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_DOCUMENT_BYTES:
            raise ValueError("문서는 20 MiB 이하의 일반 파일이어야 합니다.")
        data = source.read(MAX_DOCUMENT_BYTES + 1)
        if not 0 < len(data) <= MAX_DOCUMENT_BYTES:
            raise ValueError("문서는 20 MiB 이하의 일반 파일이어야 합니다.")

    detail = "읽을 수 있는 본문을 찾지 못했습니다. 필요한 부분을 캡처해 추가하세요."
    extracted, partial = "", False
    try:
        if suffix in {".hwp", ".xls", ".doc", ".pdf"}:
            extracted, partial = _read_binary_document(data, suffix)
            detail = f"{suffix[1:].upper()} 원본을 보관했습니다. 암호·지원하지 않는 형식·읽을 수 없는 페이지는 캡처해 추가하세요."
        else:
            capture = _Text()
            if suffix in {".txt", ".tsv", ".md"}:
                capture.add(_decode_plain(data))
            elif suffix == ".csv":
                _csv_text(data, capture)
            else:
                with zipfile.ZipFile(BytesIO(data)) as zipped:
                    {".docx": _word, ".hwpx": _hancom, ".xlsx": _workbook}[suffix](_OfficeZip(zipped), capture)
            extracted, partial = capture.result()
    except (OSError, ValueError, ET.ParseError, RuntimeError, csv.Error, zipfile.BadZipFile, ProcessInterrupted):
        detail = "본문 읽기에 실패해 원본을 보관했습니다. 필요한 부분을 캡처해 추가하세요."
    status = "unprocessed"
    if extracted.strip():
        status = "partial" if partial else "extracted"
        detail = ("일부 본문을 읽었습니다. 누락된 영역을 캡처해 추가하세요." if partial else "이 PC에서 본문을 읽었습니다.")
    return dict(file_name=name, data=data, extracted_text=extracted, status=status, detail=detail)
