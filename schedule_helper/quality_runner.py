"""Capture actual Claude Code receipts from a separately prepared deidentified batch."""

import argparse
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
from tempfile import NamedTemporaryFile

from .claude import (
    ClaudeError, IMAGE_SIGNATURES, MAX_IMAGES, MAX_IMAGE_BYTES, MAX_IMAGE_TOTAL, MAX_RECEIPT_BYTES,
    _input, analyze_receipt, build_source_prompt, check_subscription, disable_ai_for_session, parse_receipt,
)
from .desktop_lock import database_lock

_CASE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,47}")
_VERSION = re.compile(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}(?:-(?:alpha|beta|rc)\.?[0-9]{1,6})?")
_IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
_MAX_CASES = 500
_MAX_MANIFEST_BYTES = 20 * 1024 * 1024
_MAX_CHECKPOINT_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True)
class CaptureCase:
    ident: str
    prompt: str
    images: tuple[tuple[Path, str, str], ...]


@dataclass(frozen=True)
class CaptureResult:
    status: str
    completed: int
    total: int


def _read_file(path, maximum):
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= maximum:
            raise ValueError("선택한 파일의 종류 또는 크기를 확인하세요.")
        data = stream.read(maximum + 1)
    if not 0 < len(data) <= maximum:
        raise ValueError("선택한 파일의 크기를 확인하세요.")
    return data


def _pairs(items):
    record = {}
    for key, value in items:
        if key in record:
            raise ValueError("JSON 항목 이름이 중복됩니다.")
        record[key] = value
    return record


def _read_json(path, maximum):
    try:
        return json.loads(_read_file(path, maximum).decode("utf-8-sig"), object_pairs_hook=_pairs)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("선택한 파일을 UTF-8 JSON으로 읽을 수 없습니다.") from None


def _encode(record):
    return json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _image(root, name):
    if (not isinstance(name, str) or "\\" in name or ":" in name
            or any(part in ("", ".", "..") for part in name.split("/"))):
        raise ValueError("이미지는 목록 파일의 폴더 아래에 있는 상대 경로로 지정하세요.")
    path = (root / name).resolve(strict=True)
    media = _IMAGE_TYPES.get(path.suffix.lower())
    if not path.is_relative_to(root) or media is None:
        raise ValueError("목록 파일의 폴더에 있는 PNG 또는 JPEG를 지정하세요.")
    data = _read_file(path, MAX_IMAGE_BYTES)
    if not data.startswith(IMAGE_SIGNATURES[media]) or (media == "image/jpeg" and not data.endswith(b"\xff\xd9")):
        raise ValueError("이미지의 파일 형식이 확장자와 일치하지 않습니다.")
    return (path, media, hashlib.sha256(data).hexdigest()), len(data)


def _load_manifest(manifest_path):
    manifest = _read_json(manifest_path, _MAX_MANIFEST_BYTES)
    if (not isinstance(manifest, dict) or set(manifest) != {"schema_version", "provenance", "notices"}
            or type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1
            or manifest["provenance"] != "real_redacted" or not isinstance(manifest["notices"], list)
            or not 1 <= len(manifest["notices"]) <= _MAX_CASES):
        raise ValueError(f"비식별 공문 1~{_MAX_CASES}개의 자료 목록을 선택하세요.")
    cases = []
    ids = set()
    digests = []
    for entry in manifest["notices"]:
        if not isinstance(entry, dict) or "id" not in entry or set(entry) - {"id", "text", "images"}:
            raise ValueError("공문 항목에는 id와 text 또는 images만 입력하세요.")
        ident, body, names = entry["id"], entry.get("text", ""), entry.get("images", [])
        if (not isinstance(ident, str) or not _CASE_ID.fullmatch(ident) or ident in ids
                or not isinstance(body, str) or not isinstance(names, list)
                or len(names) > MAX_IMAGES or not (body.strip() or names) or "\0" in body):
            raise ValueError("공문 ID, 본문 또는 이미지 목록을 확인하세요.")
        prompt = build_source_prompt("", [body] if body.strip() else [])
        _input(prompt, ())
        items = []
        total = 0
        for name in names:
            item, length = _image(manifest_path.parent, name)
            items.append(item)
            total += length
        if total > MAX_IMAGE_TOTAL:
            raise ValueError("공문 한 건의 이미지 합계는 20 MiB까지 전송할 수 있습니다.")
        ids.add(ident)
        cases.append(CaptureCase(ident, prompt, tuple(items)))
        digests.append((ident, prompt, [(media, digest) for _, media, digest in items]))
    return cases, hashlib.sha256(_encode(digests)).hexdigest()


def _checkpoint(path, ident, cases):
    if not path.exists():
        return None
    report = _read_json(path, _MAX_CHECKPOINT_BYTES)
    invalid = "기존 응답 파일이 선택한 자료 목록과 일치하지 않습니다. 새 응답 파일을 선택하세요."
    if (not isinstance(report, dict) or set(report) != {"schema_version", "runs"}
            or type(report["schema_version"]) is not int or report["schema_version"] != 1
            or not isinstance(report["runs"], list) or len(report["runs"]) != 1):
        raise ValueError(invalid)
    run = report["runs"][0]
    if (not isinstance(run, dict) or set(run) != {"engine", "version", "source", "input_sha256", "receipts"}
            or run["engine"] != "claude-code" or run["source"] != "recorded_cli"
            or not isinstance(run["version"], str) or not _VERSION.fullmatch(run["version"])
            or run["input_sha256"] != ident or not isinstance(run["receipts"], list)
            or len(run["receipts"]) > len(cases)):
        raise ValueError(invalid)
    for item, case in zip(run["receipts"], cases):
        if (not isinstance(item, dict) or set(item) != {"id", "response"} or item["id"] != case.ident
                or not _valid_raw(item["response"])):
            raise ValueError(invalid)
    return run


def _valid_raw(raw):
    try:
        return isinstance(raw, str) and "\0" not in raw and 0 < len(raw.encode("utf-8")) <= MAX_RECEIPT_BYTES
    except UnicodeEncodeError:
        return False


def _write_checkpoint(path, run, *, new=False):
    data = _encode({"schema_version": 1, "runs": [run]})
    if len(data) > _MAX_CHECKPOINT_BYTES:
        raise ValueError("응답 파일의 최대 크기는 64 MiB입니다.")
    with NamedTemporaryFile(dir=path.parent, prefix=".schedule-quality-", delete=False) as handle:
        staged = Path(handle.name)
        try:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            handle.close()
            staged.unlink(missing_ok=True)
            raise
    try:
        if not new:
            os.replace(staged, path)
        elif os.name == "nt":
            staged.rename(path)
        else:
            os.link(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def _attachments(case):
    items = []
    for path, media, digest in case.images:
        data = _read_file(path, MAX_IMAGE_BYTES)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("자료 검증 후 이미지가 변경되었습니다. 목록을 다시 확인하세요.")
        items.append((media, data))
    return tuple(items)


def capture(manifest, output, *, confirm_deidentified=False, timeout=150.0, cancel=None, progress=None):
    """Only verified CLI calls supply results. Save each receipt durably before moving on."""
    if confirm_deidentified is not True:
        raise ValueError("외부로 전송할 자료의 비식별 처리와 Claude 구독 사용에 동의해야 합니다.")
    if not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("사례당 분석 제한 시간을 확인하세요.")
    manifest = Path(manifest).expanduser().resolve(strict=True)
    target = Path(output).expanduser()
    target = target.parent.resolve(strict=True) / target.name
    if target.is_symlink() or target.resolve() == manifest or target.suffix.lower() != ".json":
        raise ValueError("자료 목록과 다른 JSON 응답 파일을 선택하세요.")
    cases, digest = _load_manifest(manifest)
    with database_lock(target):
        run = _checkpoint(target, digest, cases)
        completed = len(run["receipts"]) if run else 0

        def result(status):
            return CaptureResult(status, completed, len(cases))

        if completed == len(cases):
            return result("complete")
        if cancel is not None and cancel.is_set():
            return result("cancelled")
        try:
            version = check_subscription(timeout=min(timeout, 30.0), cancel=cancel)
        except ClaudeError as error:
            return result(error.code)
        if version is None or not _VERSION.fullmatch(version):
            return result("unsupported_cli")
        if run is None:
            run = {"engine": "claude-code", "version": version, "source": "recorded_cli",
                   "input_sha256": digest, "receipts": []}
            _write_checkpoint(target, run, new=True)
        elif version != run["version"]:
            raise ValueError("기록된 CLI 버전이 현재 버전과 다릅니다. 새 응답 파일을 선택하세요.")

        for case in cases[completed:]:
            if cancel is not None and cancel.is_set():
                return result("cancelled")
            try:
                raw = analyze_receipt(case.prompt, _attachments(case), timeout=timeout, cancel=cancel,
                                      required_version=version)
            except ClaudeError as error:
                return result(error.code)
            if cancel is not None and cancel.is_set():
                return result("cancelled")
            if not _valid_raw(raw):
                return result("invalid_response")
            run["receipts"].append({"id": case.ident, "response": raw})
            _write_checkpoint(target, run)
            completed += 1
            if progress is not None:
                progress(completed, len(cases))
            try:
                parse_receipt(raw)
            except ClaudeError as error:
                disable_ai_for_session(error.code)
                return result(error.code)
        return result("complete")


class _CancelFile:
    def __init__(self, path):
        self.path = path

    def is_set(self):
        return self.path is not None and self.path.exists()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path, help="Separate deidentified material list with notices.")
    parser.add_argument("--output", required=True, type=Path, help="New or matching resumable receipt JSON.")
    parser.add_argument("--confirm-deidentified", action="store_true",
                        help="Confirm review of redaction and authorize transmission using Claude subscription quota.")
    parser.add_argument("--cancel-file", type=Path, help="Create this flag file to cooperatively cancel the active request.")
    parser.add_argument("--timeout", type=float, default=150.0, help="Analysis time limit in seconds per notice.")
    args = parser.parse_args(argv)
    try:
        status = capture(args.manifest, args.output, confirm_deidentified=args.confirm_deidentified,
                         timeout=args.timeout, cancel=_CancelFile(args.cancel_file))
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if sys.stdout is not None:
        print(json.dumps(vars(status), ensure_ascii=True))
    return {"complete": 0, "cancelled": 130}.get(status.status, 1)


if __name__ == "__main__":
    raise SystemExit(main())
