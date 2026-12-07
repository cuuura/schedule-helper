"""Apply the selected outbound policy to the exact payload before a CLI is started."""
from collections.abc import Mapping
from contextlib import closing
import json
import re
import sqlite3

from .workspace_settings import settings_table
from .ai_selection import CLAUDE, SELECTION_CHANGED, engine_label, engine_problem, selection_from_settings

POLICIES = (
    ("그대로 전송 (기본)", "plain"),
    ("감지한 민감정보 가림", "mask"),
    ("민감정보 확인 후 전송", "confirm"),
    ("가림 및 전송 확인", "mask_confirm"),
    ("외부 AI 전송 금지", "blocked"),
)
_MASK = "[민감정보 가림]"
_SEPARATOR = r"[\s\-‐‑–—−]*"
_PHONE_GAP = r"[\s\-‐‑–—−./]*"
_PATTERNS = (
    re.compile(rf"(?<!\d)\d{{6}}{_SEPARATOR}[1-8]\d{{6}}(?!\d)"),
    re.compile(rf"(?<!\d)(?:\+82{_SEPARATOR})?(?:01[016789]|0[2-6]\d?){_SEPARATOR}"
               rf"\d{{3,4}}{_SEPARATOR}\d{{4}}(?!\d)"),
    # International form without the trunk 0, a parenthesised area code, 070 numbers and dot or slash separators.
    re.compile(rf"(?<!\d)(?:\+82{_PHONE_GAP}\(?0?(?:1[016789]|[2-6]\d?|70)\)?|\(?0(?:1[016789]|[2-6]\d?|70)\)?)"
               rf"{_PHONE_GAP}\d{{3,4}}{_PHONE_GAP}\d{{4}}(?!\d)"),
    re.compile(rf"(?P<label>(?:계좌(?:번호)?|account(?: number)?)\s*[:：]?\s*)"
               rf"(?P<number>\d(?:{_SEPARATOR}\d){{8,17}})(?!\d)", re.IGNORECASE),
    re.compile(r"(?<![\w.+-])[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}(?![\w.-])"),
)


class TransmissionError(ValueError):
    """The current policy prevented starting an external request."""


def _inspect(value):
    if isinstance(value, str):
        count = 0
        for pattern in _PATTERNS:
            value, matched = pattern.subn(lambda match: (match.groupdict().get("label") or "") + _MASK, value)
            count += matched
        return value, count
    if isinstance(value, Mapping):
        output, count = {}, 0
        for key, field in value.items():
            output[key], hits = _inspect(field)
            count += hits
        return output, count
    if isinstance(value, (list, tuple)):
        fields = [_inspect(field) for field in value]
        return type(value)(field for field, _ in fields), sum(hits for _, hits in fields)
    return value, 0


def _prepare(mode, payload, images, *, cancel=None):
    images = tuple(images)
    if mode == "plain":
        return payload, images, 0, 0
    if mode == "blocked":
        raise TransmissionError("외부 AI 전송이 금지되어 있습니다. 직접 입력하거나 로컬 검색을 사용하세요.")
    if mode not in ("mask", "confirm", "mask_confirm"):
        raise TransmissionError("외부 AI 전송 설정을 확인해 주세요.")
    masking = mode in ("mask", "mask_confirm")
    redacted, count = _inspect(payload)
    image_hits = 0
    if images:
        from .capture_ocr import LocalOcrError, OcrSizeError, examine

        try:
            images, image_hits = examine(images, masking=masking, redact=_inspect, cancel=cancel)
        except OcrSizeError as error:
            raise TransmissionError(f"{error} 원본을 보내지 않았습니다. 본문을 텍스트로 추가하거나 직접 등록할 수 있습니다.") from error
        except LocalOcrError as error:
            raise TransmissionError(
                "로컬 OCR에서 캡처 글자를 충분히 확인할 수 없어 원본을 보내지 않았습니다. "
                "설정에서 Tesseract OCR과 판독 언어를 확인하세요. 본문을 텍스트로 추가하거나 직접 등록할 수 있습니다."
            ) from error
    return redacted if masking else payload, images, count, image_hits


def prepare(mode, payload, images=(), *, confirm=None):
    shown, images, hits, image_hits = _prepare(mode, payload, images)
    if mode in ("confirm", "mask_confirm") and (confirm is None or confirm(hits + image_hits, len(images)) is not True):
        raise TransmissionError("외부 AI로 보내지 않았습니다.")
    return shown, images


def _prepare_with_ocr_progress(parent, mode, payload, images):
    from concurrent.futures import Future
    from threading import Event, Thread

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QProgressBar, QVBoxLayout

    cancel = Event()
    result = Future()

    def work():
        try:
            result.set_result(_prepare(mode, payload, images, cancel=cancel))
        except Exception as error:
            result.set_exception(error)

    dialog = QDialog(parent)
    dialog.setWindowTitle("캡처 글자 읽는 중")
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel("이 PC에서 캡처 글자와 민감정보를 확인하고 있습니다."))
    progress = QProgressBar()
    progress.setRange(0, 0)
    layout.addWidget(progress)
    button = QDialogButtonBox(QDialogButtonBox.Cancel)
    button.button(QDialogButtonBox.Cancel).setText("취소")
    button.rejected.connect(dialog.reject)
    layout.addWidget(button)
    timer = QTimer(dialog)
    timer.timeout.connect(lambda: dialog.accept() if result.done() else None)
    timer.start(35)
    Thread(target=work, daemon=True).start()
    if dialog.exec() != QDialog.Accepted:
        cancel.set()
        raise TransmissionError("외부 AI로 보내지 않았습니다.")
    return result.result()


def _policy_snapshot(db):
    values = dict(db.execute(f"SELECT key,value FROM {settings_table(db)} WHERE key IN "
                             "('transmission_policy','transmission_policy_revision','ai_engine','ai_engine_revision')"))
    return (values.get("transmission_policy", "plain"), values.get("transmission_policy_revision", "0"),
            selection_from_settings(values))


def set_policy(store, mode):
    if mode not in {value for _, value in POLICIES}:
        raise TransmissionError("외부 AI 전송 설정을 확인해 주세요.")
    with store._write() as db:
        if mode == store.get_setting("transmission_policy", "plain"):
            return
        store.set_setting("transmission_policy", mode)
        db.execute(f"""INSERT INTO {settings_table(db)}(key,value) VALUES ('transmission_policy_revision','1')
                   ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+1""")


def authorize(store, parent, payload, images=(), *, confirm_plain=False, scope="선택 내용",
              source_id=None, source_revision=None, still_current=None, include_guard=False, expected_engine=CLAUDE,
              expected_policy=None):
    """Confirm on the GUI thread and return the payload the worker may use."""
    snapshot = _policy_snapshot(store._connection)
    mode, revision, (engine, _) = snapshot
    if problem := engine_problem(engine, source_registration=source_id is not None):
        raise TransmissionError(problem)
    if engine != expected_engine:
        raise TransmissionError(SELECTION_CHANGED)
    if expected_policy is not None and mode != expected_policy:
        raise TransmissionError("전송 정책이 달라 요청을 보낼 수 없습니다.")
    images = tuple(images)

    def confirm(shown, images, count, image_hits):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QPixmap
        from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QPlainTextEdit,
                                       QScrollArea, QTabWidget, QVBoxLayout)

        engine_name = engine_label(engine)
        dialog = QDialog(parent)
        dialog.setWindowTitle("외부 AI 전송 확인")
        dialog.resize(640, 530)
        layout = QVBoxLayout(dialog)
        text = f"{engine_name} · {scope}\n전송 설정 버전 {revision}"
        if source_revision is not None:
            text += f" · 원본 버전 {source_revision}"
        if mode != "plain":
            text += f"\n감지한 민감정보 본문에서 {count}건"
            if images:
                text += f", 캡처에서 {image_hits}건"
            text += "."
        if mode == "mask_confirm":
            text += " 감지한 항목을 가렸습니다."
        if images:
            text += f"\n캡처 {len(images)}장"
            if mode == "plain":
                text += " · 그대로 전송"
            elif mode == "mask_confirm":
                text += " · 로컬 OCR로 다시 만든 이미지"
            else:
                text += " · 로컬 OCR로 확인한 원본 이미지"
        notice = QLabel(text)
        notice.setTextFormat(Qt.PlainText)
        notice.setWordWrap(True)
        layout.addWidget(notice)
        preview = QPlainTextEdit()
        preview.setAccessibleName("실제 전송할 텍스트")
        preview.setReadOnly(True)
        preview.setPlainText(shown if isinstance(shown, str) else json.dumps(shown, ensure_ascii=False, indent=2))
        layout.addWidget(preview, 1)
        if images:
            tabs = QTabWidget()
            for index, (mime, data) in enumerate(images, 1):
                pixmap = QPixmap()
                if not pixmap.loadFromData(data):
                    return False
                image = QLabel()
                image.setAccessibleName(f"전송할 캡처 {index}")
                image.setPixmap(pixmap)
                scroll = QScrollArea()
                scroll.setWidget(image)
                tabs.addTab(scroll, f"캡처 {index} · {mime} · {len(data):,}바이트")
            layout.addWidget(tabs, 2)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("이 자료 보내기")
        buttons.button(QDialogButtonBox.Ok).setAutoDefault(False)
        buttons.button(QDialogButtonBox.Cancel).setDefault(True)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        return dialog.exec() == QDialog.Accepted

    if images and mode in ("mask", "confirm", "mask_confirm"):
        shown, ready_images, hits, image_hits = _prepare_with_ocr_progress(parent, mode, payload, images)
    else:
        shown, ready_images, hits, image_hits = _prepare(mode, payload, images)
    if (mode in ("confirm", "mask_confirm") or (mode == "plain" and confirm_plain)) and not confirm(
            shown, ready_images, hits, image_hits):
        raise TransmissionError("외부 AI로 보내지 않았습니다.")
    prepared = shown, ready_images
    if snapshot != _policy_snapshot(store._connection) or (still_current is not None and not still_current()):
        raise TransmissionError("승인 중 원본이나 전송 설정이 바뀌었습니다. 다시 확인하세요.")
    if not include_guard:
        return prepared
    database = store.path.as_uri() + "?mode=ro"

    def current_for_send():
        try:
            with closing(sqlite3.connect(database, uri=True, timeout=2)) as db:
                db.execute("BEGIN")
                fresh = _policy_snapshot(db)
                if snapshot != fresh:
                    raise TransmissionError("전송 설정이 바뀌었습니다. 다시 요청하세요.")
                if source_id is not None:
                    current = db.execute("SELECT revision,state FROM ai_registration_requests WHERE id=?",
                                         (source_id,)).fetchone()
                    if current != (source_revision, "pending"):
                        raise TransmissionError("원본이 바뀌었습니다. 다시 분석하세요.")
        except sqlite3.Error as error:
            raise TransmissionError("전송 직전 원본과 정책을 확인할 수 없습니다.") from error

    return prepared[0], prepared[1], current_for_send
