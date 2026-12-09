"""Links of a task (source pages, forms, notices) kept apart from the memo.

Stored like the memo as one optional row per task: ``task_links(task_id, links)`` where ``links`` is a JSON list of
``{"url","label"}`` (kept in order).  One row per task lets the change history snapshot, undo and restore links through
the same generic task-table code as every other task field.  Only http(s) addresses are accepted: a link is opened with
the system browser, and ``file:`` or custom schemes would let a pasted text start a local program.
"""
from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

LINK_LIMIT = 10
URL_LIMIT = 2000
LABEL_LIMIT = 100
_SCHEMA = """CREATE TABLE IF NOT EXISTS task_links (
    task_id INTEGER PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
    links TEXT NOT NULL CHECK(length(links) BETWEEN 2 AND 60000)
)"""
_URL_IN_TEXT = re.compile(r"https?://[^\s<>\"'`　]+", re.IGNORECASE)
_TRAILING = ".,;:!?)]}>…·"
_LEADING_LABEL = re.compile(r"^\s*[\[(<]?([^\s:：\[\]()<>]{1,20})[\])>]?\s*[:：\-–—]?\s*$")


def has_table(db, name="task_links"):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def clean_url(value):
    """The stored form of one address; ValueError (Korean) when it is not an http(s) address."""
    if not isinstance(value, str):
        raise ValueError("링크 주소를 확인하세요.")
    text = value.strip()
    if not text:
        raise ValueError("링크 주소를 입력하세요.")
    if len(text) > URL_LIMIT:
        raise ValueError(f"링크 주소는 {URL_LIMIT:,}자까지 입력할 수 있습니다. (현재 {len(text):,}자)")
    if any(ord(char) < 33 or ord(char) == 127 for char in text):
        raise ValueError("링크 주소에는 공백이나 줄바꿈을 넣을 수 없습니다.")
    try:
        parts = urlsplit(text)
        host = parts.hostname
        parts.port  # noqa: B018 - raises ValueError for a bad port
    except ValueError:
        raise ValueError("올바른 링크 주소가 아닙니다. 예: https://example.ac.kr/notice/1") from None
    if parts.scheme.lower() not in ("http", "https") or not host:
        raise ValueError("http:// 또는 https://로 시작하는 웹 주소만 넣을 수 있습니다. 예: https://example.ac.kr/notice/1")
    return text


def clean_label(value):
    if value is None:
        return ""
    if not isinstance(value, str) or "\0" in value:
        raise ValueError("링크 이름을 확인하세요.")
    text = " ".join(value.split())
    if len(text) > LABEL_LIMIT:
        raise ValueError(f"링크 이름은 {LABEL_LIMIT}자까지 입력할 수 있습니다. (현재 {len(text)}자)")
    return text


def clean_links(value):
    """A validated list of ``{"url","label"}`` (same address once; empty names allowed).  Accepts None, strings and dicts."""
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise ValueError("링크는 목록으로 넘기세요.")
    result, seen = [], set()
    for item in value:
        if isinstance(item, str):
            item = {"url": item}
        if not isinstance(item, dict) or not set(item) <= {"url", "label"}:
            raise ValueError("링크는 url과 label(선택)로 넘기세요.")
        url = clean_url(item.get("url"))
        if url in seen:
            continue
        seen.add(url)
        result.append({"url": url, "label": clean_label(item.get("label"))})
    if len(result) > LINK_LIMIT:
        raise ValueError(f"링크는 업무마다 {LINK_LIMIT}개까지 넣을 수 있습니다. (현재 {len(result)}개)")
    return result


def decode(text):
    """The stored list of a ``task_links.links`` value (damaged data reads as no links, never raises)."""
    try:
        value = json.loads(text) if text else []
        return [{"url": str(item["url"]), "label": str(item.get("label") or "")} for item in value]
    except (ValueError, TypeError, KeyError, AttributeError):
        return []


def links_of(task):
    return list(task.get("links") or ())


def save_links(db, task_id, links):
    items = clean_links(links)
    if items:
        db.execute(_SCHEMA)
        db.execute("INSERT INTO task_links VALUES (?,?) ON CONFLICT(task_id) DO UPDATE SET links=excluded.links",
                   (task_id, json.dumps(items, ensure_ascii=False, separators=(",", ":"))))
        from .command_store import _ensure

        _ensure(db)  # the version trigger of the new table (idempotent)
    elif has_table(db):
        db.execute("DELETE FROM task_links WHERE task_id=?", (task_id,))


def display_text(link):
    return link["label"] or link["url"]


def memo_urls(memo):
    """The addresses written in a memo, in order and without repeats."""
    found = []
    for match in _URL_IN_TEXT.finditer(memo or ""):
        url = match.group().rstrip(_TRAILING)
        if url not in found:
            found.append(url)
    return found


def split_memo(memo, free=LINK_LIMIT, known=()):
    """Move the addresses of a memo out of it.

    Returns ``(memo_without_them, [{"url","label"}])``.  A line that held only an address (and a short caption such as
    ``출처:``) disappears, the caption becoming the link's name; other lines keep their text without the address.
    At most ``free`` new links are taken and the addresses that do not fit stay in the memo.  Invalid addresses (too long)
    stay too."""
    taken, kept, seen = [], [], set(known)
    for line in (memo or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        text, caption = line, ""
        for match in list(_URL_IN_TEXT.finditer(line)):
            url = match.group().rstrip(_TRAILING)
            try:
                clean_url(url)
            except ValueError:
                continue
            if url not in seen and len(taken) >= free:
                continue
            before = text[:text.index(match.group())] if match.group() in text else ""
            label = _LEADING_LABEL.match(before)
            if url not in seen:
                seen.add(url)
                taken.append({"url": url, "label": label.group(1) if label and not caption else ""})
            text = text.replace(match.group(), "", 1)
            caption = caption or (label.group(1) if label else "")
        if text != line:
            text = text.strip()
            if not text or _LEADING_LABEL.match(text):
                continue
        kept.append(text if text != line else line)
    return "\n".join(kept).strip(), taken
