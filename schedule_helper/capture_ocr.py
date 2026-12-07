"""Local OCR and reconstruction of a capture without any source pixels or metadata."""
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
import csv
import io
import math
import os
import re
import sys
import unicodedata

from ._claude_process import CliProcess, Deadline, ProcessInterrupted
from .claude import IMAGE_SIGNATURES, MAX_IMAGE_BYTES, MAX_IMAGE_TOTAL, MAX_IMAGES

_MAX_EDGE = 2600
_MAX_PIXELS = 5_000_000
_TIMEOUT = 9
_MAX_LINES = 120
_MAX_TEXT = 16_000
_FORMATS = {"image/png": b"PNG", "image/jpeg": b"JPEG"}

_OCR_LANGUAGE_NAMES = {"kor": "한국어", "eng": "영어"}


class LocalOcrError(ValueError):
    """Capture recognition failed locally or lacks enough evidence for transmission."""


class LocalOcrUnavailable(LocalOcrError):
    """No installed OCR engine or profile language can process the capture."""


class OcrSizeError(LocalOcrError):
    """The capture is too small (or too elongated) to read; the text tells the user why."""


@dataclass(frozen=True)
class OcrLine:
    text: str
    rect: tuple[int, int, int, int]


def _checked(lines, width, height):
    if not 0 < len(lines) <= _MAX_LINES or sum(len(line.text) for line in lines) > _MAX_TEXT:
        raise LocalOcrError("Local OCR returned no text or exceeded the text limit.")
    for line in lines:
        left, top, w, h = line.rect
        if (not line.text.strip() or min(left, top) < 0 or min(w, h) <= 0
                or left + w > width or top + h > height):
            raise LocalOcrError("Local OCR returned invalid text geometry.")
    return tuple(lines)


def _program_files():
    import ctypes
    from uuid import UUID

    # SHGetKnownFolderPath uses the OS location, independent of a user-edited environment.
    folder = (ctypes.c_byte * 16).from_buffer_copy(UUID("905e63b6-c1bf-494e-b29c-65b732d3d21a").bytes_le)
    location = ctypes.c_wchar_p()
    shell = ctypes.WinDLL("shell32")
    free = ctypes.WinDLL("ole32").CoTaskMemFree
    free.argtypes = (ctypes.c_void_p,)
    try:
        if shell.SHGetKnownFolderPath(ctypes.byref(folder), 0, None, ctypes.byref(location)) != 0 or not location.value:
            raise LocalOcrUnavailable()
        return Path(location.value).resolve(strict=True)
    finally:
        free(location)


def _tesseract():
    if sys.platform == "win32":
        installation = _program_files() / "Tesseract-OCR"
        executable = installation / "tesseract.exe"
        tessdata = installation / "tessdata"
        if any(path.resolve() != path or path.is_junction() for path in (installation, executable, tessdata)):
            raise LocalOcrUnavailable()
    elif sys.platform.startswith("linux"):
        executable = Path("/usr/bin/tesseract")
        folders = sorted(Path("/usr/share").glob("tesseract-ocr/*/tessdata"), reverse=True)
        if not folders:
            raise LocalOcrUnavailable()
        tessdata = folders[0]
    else:
        raise LocalOcrUnavailable()
    if not executable.is_file() or not tessdata.is_dir():
        raise LocalOcrUnavailable()
    languages = tuple(lang for lang in _OCR_LANGUAGE_NAMES if (tessdata / f"{lang}.traineddata").is_file())
    if not languages:
        raise LocalOcrUnavailable()
    return executable, tessdata, languages


def installed_languages():
    """Report installed language resources without starting the OCR executable."""
    try:
        return tuple(_OCR_LANGUAGE_NAMES[code] for code in _tesseract()[2])
    except (OSError, LocalOcrError):
        return ()


def _tesseract_lines(executable, tessdata, languages, image, path, cancel):
    command = [str(executable), str(path), "stdout", "--tessdata-dir", str(tessdata),
               "-l", "+".join(sorted(languages)), "--psm", "6", "-c", "tessedit_create_tsv=1"]
    env = {"LANG": "C.UTF-8", "OMP_THREAD_LIMIT": "1"}
    if sys.platform == "win32":
        env.update({key: os.environ[key] for key in ("SystemRoot", "WINDIR") if key in os.environ})
    output = bytearray()
    with CliProcess(command, executable, path.parent, env, Deadline(_TIMEOUT, cancel),
                    memory_limit=512 * 1024 * 1024) as session:
        session.send(None)
        while (line := session.read()) is not None:
            output.extend(line)
            if len(output) > 512 * 1024:
                raise LocalOcrError()
        if session.wait() != 0:
            raise LocalOcrError()
    words = defaultdict(list)
    for row in csv.DictReader(io.StringIO(output.decode("utf-8")), delimiter="\t", quoting=csv.QUOTE_NONE):
        if row["level"] != "5" or not row["text"].strip():
            continue
        confidence = float(row["conf"])
        if not 75 <= confidence <= 100:
            raster = "original" if path.name == "capture.png" else "second"
            raise LocalOcrError(f"Local OCR confidence {confidence:.1f} outside 75–100 on the {raster} raster.")
        key = (row["block_num"], row["par_num"], row["line_num"])
        rect = tuple(int(row[key]) for key in ("left", "top", "width", "height"))
        words[key].append((row["text"], rect))
    lines = []
    for line in words.values():
        x = min(word[1][0] for word in line)
        y = min(word[1][1] for word in line)
        right = max(left + width for _, (left, _, width, _) in line)
        bottom = max(top + height for _, (_, top, _, height) in line)
        lines.append(OcrLine(" ".join(word[0] for word in line), (x, y, right - x, bottom - y)))
    return _checked(lines, image.width(), image.height())


def _normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).split())


def recognize(image, *, cancel=None):
    """Require matching text on two renders and plausible bounding boxes."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage

    width, height = image.width(), image.height()
    if min(width, height) <= 0:
        raise LocalOcrError("Local OCR raster has no pixels.")
    factor = min(1.12, _MAX_EDGE / max(width, height), math.sqrt(_MAX_PIXELS / (width * height)))
    if factor > 1.01:
        check = image.scaled(int(width * factor), int(height * factor), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    else:
        check = image.convertToFormat(QImage.Format_Grayscale8)
    try:
        executable, tessdata, languages = _tesseract()
        with TemporaryDirectory(prefix="schedule-local-ocr-") as temporary:
            folder = Path(temporary)
            original_path = folder / "capture.png"
            check_path = folder / "check.png"
            if not image.save(str(original_path), "PNG") or not check.save(str(check_path), "PNG"):
                raise LocalOcrError()
            original_lines = _tesseract_lines(executable, tessdata, languages, image, original_path, cancel)
            checked_lines = _tesseract_lines(executable, tessdata, languages, check, check_path, cancel)
    except LocalOcrError:
        raise
    except ProcessInterrupted as error:
        raise LocalOcrError(f"Local OCR worker stopped ({error.code}).") from None
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        raise LocalOcrError("Local OCR could not process the capture.") from None
    original_text = [_normalize(line.text) for line in original_lines]
    if original_text != [_normalize(line.text) for line in checked_lines]:
        raise LocalOcrError("Local OCR text did not match on the second raster.")
    return tuple(OcrLine(text, line.rect) for text, line in zip(original_text, original_lines))


def _read_image(mime, data):
    if (mime not in _FORMATS or not isinstance(data, bytes) or len(data) > MAX_IMAGE_BYTES
            or not data.startswith(IMAGE_SIGNATURES[mime])):
        raise LocalOcrError()
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize, Qt
    from PySide6.QtGui import QImage, QImageReader, QPainter

    buffer = QBuffer()
    buffer.setData(QByteArray(data))
    buffer.open(QIODevice.ReadOnly)
    reader = QImageReader(buffer, _FORMATS[mime])
    size = reader.size()
    if not size.isValid():
        raise LocalOcrError()
    if size.width() < 64 or size.height() < 32:
        raise OcrSizeError("캡처가 너무 작습니다(최소 64×32픽셀).")
    if max(size.width(), size.height()) > _MAX_EDGE or size.width() * size.height() > _MAX_PIXELS:
        scale = min(_MAX_EDGE / size.width(), _MAX_EDGE / size.height(), math.sqrt(_MAX_PIXELS / (size.width() * size.height())))
        size = QSize(int(size.width() * scale), int(size.height() * scale))
        if size.width() < 64 or size.height() < 32:
            raise OcrSizeError("캡처가 너무 길어 줄이면 글자를 읽을 수 없습니다.")
        reader.setScaledSize(size)
    decoded = reader.read()
    if decoded.isNull() or reader.imageCount() > 1:
        raise LocalOcrError()
    if decoded.size() != size:
        decoded = decoded.scaled(size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    # Normalize onto white pixels and omit any EXIF, comments, and embedded profiles.
    image = QImage(size, QImage.Format_RGB32)
    if image.isNull():
        raise LocalOcrError()
    image.fill(0xffffffff)
    painter = QPainter(image)
    painter.drawImage(0, 0, decoded)
    painter.end()
    return image


_SPACED_EMAIL = re.compile(r"[\w.+-]+\s*@\s*[\w-]+(?:\s*\.\s*[\w-]+)+")
# OCR can miss separators or a label. Treat long numeric runs conservatively.
_ID_RUN = re.compile(r"(?<![\w.])[\dOIil|](?:[ \-‐‑–—−().]*[\dOIil|]){6,}(?!\w)")
_DATE = re.compile(r"[12]\d{3}[-.]\d{1,2}[-.]\d{1,2}")
_MASK = "[민감정보 가림]"


def _redact_lines(lines, redact):
    text = "\n".join(_normalize(line.text) for line in lines)
    text = _SPACED_EMAIL.sub(lambda match: "".join(match[0].split()), text)
    text, matches = redact(text)

    def redact_number(match):
        nonlocal matches
        if _DATE.fullmatch(match[0]) or sum(char.isdecimal() for char in match[0]) < 4:
            return match[0]
        matches += 1
        return _MASK
    text = _ID_RUN.sub(redact_number, text)
    return text.replace(_MASK, "[REDACTED]").splitlines(), matches


def _rebuild(image, lines, text):
    from PySide6.QtCore import QBuffer, QIODevice, QPointF
    from PySide6.QtGui import QFontDatabase, QFontMetrics, QGuiApplication, QImage, QPainter, QTextLayout, QTextOption

    # Allow wrapped identifiers to collapse into a single marker without retaining their positions.
    if QGuiApplication.instance() is None:
        raise LocalOcrError()
    output = QImage(image.size(), QImage.Format_RGB32)
    if output.isNull():
        raise LocalOcrError()
    output.fill(0xffffffff)
    painter = QPainter(output)
    try:
        for line, contents in zip(lines, text):
            if not contents.strip():
                continue
            x, y, _, h = line.rect
            font = QFontDatabase.systemFont(QFontDatabase.GeneralFont)
            font.setPixelSize(h)
            metrics = QFontMetrics(font)
            available = output.width() - x
            if metrics.horizontalAdvance(contents) > available:
                font.setPixelSize(max(1, int(h * available / metrics.horizontalAdvance(contents))))
            # Qt's fallback fonts may supply missing characters. Validate the shaped glyphs
            # before drawing so an unavailable script never becomes empty boxes in the payload.
            layout = QTextLayout(contents, font)
            text_options = QTextOption()
            text_options.setWrapMode(QTextOption.NoWrap)
            layout.setTextOption(text_options)
            layout.beginLayout()
            shaped = layout.createLine()
            shaped.setLineWidth(available + 1)
            layout.endLayout()
            runs = layout.glyphRuns()
            if not runs or any(not run.rawFont().isValid() or 0 in run.glyphIndexes() for run in runs):
                raise LocalOcrError("Local OCR could not draw readable text with the installed fonts.")
            layout.draw(painter, QPointF(x, y + h - shaped.ascent()))
    finally:
        painter.end()
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    if not output.save(buffer, "PNG") or buffer.size() > MAX_IMAGE_BYTES:
        raise LocalOcrError()
    return "image/png", bytes(buffer.data())


def examine(images, *, masking, redact, cancel=None):
    if len(images) > MAX_IMAGES or sum(len(data) for _, data in images) > MAX_IMAGE_TOTAL:
        raise LocalOcrError()
    prepared = []
    count = 0
    for mime, data in images:
        if cancel is not None and cancel.is_set():
            raise LocalOcrError()
        image = _read_image(mime, data)
        lines = _checked(recognize(image, cancel=cancel), image.width(), image.height())
        text, hits = _redact_lines(lines, redact)
        count += hits
        prepared.append(_rebuild(image, lines, text) if masking else (mime, data))
    if sum(len(data) for _, data in prepared) > MAX_IMAGE_TOTAL:
        raise LocalOcrError()
    return tuple(prepared), count
