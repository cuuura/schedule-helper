"""Local OCR and reconstruction of a capture without any source pixels or metadata."""
from base64 import b64encode
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
import csv
import io
import json
import re
import subprocess
import sys
import unicodedata

from .claude import IMAGE_SIGNATURES, MAX_IMAGE_BYTES, MAX_IMAGE_TOTAL, MAX_IMAGES

_MAX_EDGE = 2600
_MAX_PIXELS = 5_000_000
_TIMEOUT = 9
_WINDOWS_TIMEOUT = 18
_MAX_LINES = 120
_MAX_TEXT = 16_000
_FORMATS = {"image/png": b"PNG", "image/jpeg": b"JPEG"}

# Windows PowerShell is an inbox component. Every path and command passed to it is
# fixed by the application. WinRT requires language resources installed locally.
_WINDOWS_OCR = r"""
$ErrorActionPreference = 'Stop'
[Console]::Error.WriteLine('OCR startup')
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[void][Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime]
[void][Windows.Security.Cryptography.CryptographicBuffer, Windows.Security.Cryptography, ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapPixelFormat, Windows.Foundation, ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapAlphaMode, Windows.Foundation, ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.SoftwareBitmap, Windows.Foundation, ContentType=WindowsRuntime]
[void][Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
[void][Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]
$extension = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function Await($operation, [Type]$type) {
    $task = $extension.MakeGenericMethod($type).Invoke($null, @($operation))
    if (-not $task.Wait(6000)) { exit 5 }
    return $task.GetAwaiter().GetResult()
}
[Console]::Error.WriteLine('OCR language')
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) { exit 4 }
function ReadCapture($name) {
    [Console]::Error.WriteLine('OCR memory stream')
    $path = [IO.Path]::Combine([Environment]::CurrentDirectory, $name)
    $bytes = [IO.File]::ReadAllBytes($path)
    $buffer = [Windows.Security.Cryptography.CryptographicBuffer]::CreateFromByteArray($bytes)
    $stream = [Windows.Storage.Streams.InMemoryRandomAccessStream]::new()
    try {
        [void](Await ($stream.WriteAsync($buffer)) ([uint32]))
        $stream.Seek(0)
        [Console]::Error.WriteLine('OCR bitmap')
        $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Await ($decoder.GetSoftwareBitmapAsync([Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8,
            [Windows.Graphics.Imaging.BitmapAlphaMode]::Ignore)) ([Windows.Graphics.Imaging.SoftwareBitmap])
        try {
            [Console]::Error.WriteLine('OCR recognition')
            $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
            foreach ($line in $result.Lines) {
                $left = $top = [double]::PositiveInfinity
                $right = $bottom = 0
                foreach ($word in $line.Words) {
                    $rect = $word.BoundingRect
                    $left = [Math]::Min($left, $rect.X)
                    $top = [Math]::Min($top, $rect.Y)
                    $right = [Math]::Max($right, $rect.X + $rect.Width)
                    $bottom = [Math]::Max($bottom, $rect.Y + $rect.Height)
                }
                if ($left -lt $right -and $top -lt $bottom) {
                    @{ text = $line.Text; rect = @([int]$left, [int]$top, [int]($right - $left), [int]($bottom - $top)) }
                }
            }
        } finally { $bitmap.Dispose() }
    } finally { $stream.Dispose() }
}
$rows = @{original = @(ReadCapture 'capture.png'); check = @(ReadCapture 'check.png')}
[Console]::Error.WriteLine('OCR result')
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
[Console]::WriteLine((ConvertTo-Json -InputObject $rows -Depth 5 -Compress))
"""


class LocalOcrError(ValueError):
    """Capture recognition failed locally or lacks enough evidence for transmission."""


class LocalOcrUnavailable(LocalOcrError):
    """No installed OCR engine or profile language can process the capture."""


@dataclass(frozen=True)
class OcrLine:
    text: str
    rect: tuple[int, int, int, int]


def _checked(lines, width, height):
    if not 0 < len(lines) <= _MAX_LINES or sum(len(line.text) for line in lines) > _MAX_TEXT:
        raise LocalOcrError()
    for line in lines:
        left, top, w, h = line.rect
        if (not line.text.strip() or min(left, top) < 0 or min(w, h) <= 0
                or left + w > width or top + h > height):
            raise LocalOcrError()
    return tuple(lines)


def _windows_lines(image, check, folder):
    import ctypes

    get_windows_dir = ctypes.windll.kernel32.GetSystemWindowsDirectoryW
    buf = ctypes.create_unicode_buffer(260)
    if not 0 < get_windows_dir(buf, len(buf)) < len(buf):
        raise LocalOcrError()
    system = Path(buf.value)
    shell = system / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if not shell.is_file():
        raise LocalOcrError()
    command = [str(shell), "-NoLogo", "-NoProfile", "-NonInteractive", "-MTA", "-EncodedCommand",
               b64encode(_WINDOWS_OCR.encode("utf-16-le")).decode("ascii")]
    try:
        result = subprocess.run(command, executable=shell, cwd=folder, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                env={"SystemRoot": str(system), "WINDIR": str(system),
                                     "TEMP": str(folder), "TMP": str(folder),
                                     "PSModulePath": str(shell.parent / "Modules")},
                                creationflags=subprocess.CREATE_NO_WINDOW, timeout=_WINDOWS_TIMEOUT)
    except subprocess.TimeoutExpired as error:
        raise LocalOcrError(_windows_stage(error.stderr)) from None
    if result.returncode == 4:
        raise LocalOcrUnavailable()
    if result.returncode:
        raise LocalOcrError(_windows_stage(result.stderr))
    document = json.loads(result.stdout.decode("utf-8"))
    recognized = []
    for key, raster in (("original", image), ("check", check)):
        lines = tuple(OcrLine(row["text"], tuple(row["rect"])) for row in document[key])
        recognized.append(_checked(lines, raster.width(), raster.height()))
    return recognized


def _windows_stage(stderr):
    phase = "Windows OCR process"
    stages = (b"OCR startup", b"OCR language", b"OCR memory stream", b"OCR bitmap",
              b"OCR recognition", b"OCR result")
    for line in (stderr or b"").splitlines():
        if line in stages:
            phase = line.decode("ascii")
    return f"Local capture recognition stopped at {phase}."


def _tesseract_lines(executable, image, path):
    languages = "eng"
    if tuple(Path("/usr/share").glob("tesseract-ocr/*/tessdata/kor.traineddata")):
        languages = "kor+eng"
    result = subprocess.run([str(executable), str(path), "stdout", "-l", languages, "--psm", "6", "tsv"],
                            executable=executable, cwd=path.parent, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                            env={"LANG": "C.UTF-8", "OMP_THREAD_LIMIT": "1"},
                            timeout=_TIMEOUT, check=True)
    words = defaultdict(list)
    for row in csv.DictReader(io.StringIO(result.stdout.decode("utf-8")), delimiter="\t", quoting=csv.QUOTE_NONE):
        if row["level"] != "5" or not row["text"].strip():
            continue
        if not 75 <= float(row["conf"]) <= 100:
            raise LocalOcrError()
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


def recognize(image):
    """Require matching text recognized at two raster sizes and plausible bounding boxes."""
    from PySide6.QtCore import Qt

    linux_ocr = Path("/usr/bin/tesseract")
    if sys.platform != "win32" and (not sys.platform.startswith("linux") or not linux_ocr.is_file()):
        raise LocalOcrUnavailable()
    check = image.scaled(int(image.width() * .92), int(image.height() * .92),
                         Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    try:
        with TemporaryDirectory(prefix="schedule-local-ocr-") as temporary:
            folder = Path(temporary)
            original_path = folder / "capture.png"
            check_path = folder / "check.png"
            if not image.save(str(original_path), "PNG") or not check.save(str(check_path), "PNG"):
                raise LocalOcrError()
            if sys.platform == "win32":
                original_lines, checked_lines = _windows_lines(image, check, folder)
            else:
                original_lines = _tesseract_lines(linux_ocr, image, original_path)
                checked_lines = _tesseract_lines(linux_ocr, check, check_path)
    except LocalOcrError:
        raise
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, OverflowError) as error:
        raise LocalOcrError() from error
    original_text = [_normalize(line.text) for line in original_lines]
    if original_text != [_normalize(line.text) for line in checked_lines]:
        raise LocalOcrError()
    return tuple(OcrLine(text, line.rect) for text, line in zip(original_text, original_lines))


def _read_image(mime, data):
    if (mime not in _FORMATS or not isinstance(data, bytes) or len(data) > MAX_IMAGE_BYTES
            or not data.startswith(IMAGE_SIGNATURES[mime])):
        raise LocalOcrError()
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QImage, QImageReader, QPainter

    buffer = QBuffer()
    buffer.setData(QByteArray(data))
    buffer.open(QIODevice.ReadOnly)
    reader = QImageReader(buffer, _FORMATS[mime])
    size = reader.size()
    if not (64 <= size.width() <= _MAX_EDGE and 32 <= size.height() <= _MAX_EDGE
            and size.width() * size.height() <= _MAX_PIXELS):
        raise LocalOcrError()
    decoded = reader.read()
    if decoded.isNull() or reader.imageCount() > 1:
        raise LocalOcrError()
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
    text = "\n".join(_SPACED_EMAIL.sub(lambda match: "".join(match[0].split()), _normalize(line.text)) for line in lines)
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
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QFont, QFontMetrics, QGuiApplication, QImage, QPainter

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
            x, y, _, h = line.rect
            font = QFont()
            font.setPixelSize(h)
            metrics = QFontMetrics(font)
            available = output.width() - x
            if metrics.horizontalAdvance(contents) > available:
                font.setPixelSize(max(1, int(h * available / metrics.horizontalAdvance(contents))))
            painter.setFont(font)
            painter.drawText(x, y + h, contents)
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
        lines = _checked(recognize(image), image.width(), image.height())
        text, hits = _redact_lines(lines, redact)
        count += hits
        prepared.append(_rebuild(image, lines, text) if masking else (mime, data))
    if sum(len(data) for _, data in prepared) > MAX_IMAGE_TOTAL:
        raise LocalOcrError()
    return tuple(prepared), count
