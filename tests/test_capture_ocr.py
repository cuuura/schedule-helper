from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipIf, skipUnless
from unittest.mock import patch
import os
import subprocess
import sys

from schedule_helper.capture_ocr import (LocalOcrError, LocalOcrUnavailable, OcrLine, _redact_lines, _tesseract,
                                         examine, installed_languages, recognize)
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.transmission import TransmissionError, _inspect, authorize, prepare, set_policy

try:
    from PySide6.QtCore import QBuffer, QIODevice, QTimer, Qt
    from PySide6.QtGui import QFont, QImage, QPainter
    from PySide6.QtWidgets import QApplication, QLabel
except ImportError:
    QApplication = None


def reread(image):
    # Inspect all text returned by the real engine, even text it scores poorly.
    executable, tessdata, languages = _tesseract()
    with TemporaryDirectory() as folder:
        derived = Path(folder) / "derived.png"
        derived.write_bytes(image)
        response = subprocess.run(
            [str(executable), str(derived), "stdout", "--tessdata-dir", str(tessdata),
             "-l", "+".join(sorted(languages)), "--psm", "6"],
            capture_output=True, check=True, timeout=10,
        )
    return " ".join(response.stdout.decode("utf-8").casefold().split())


@skipIf(QApplication is None, "Qt requires PySide6")
class LocalCaptureTests(TestCase):
    @classmethod
    def setUpClass(cls):
        arguments = ["test"] if sys.platform == "win32" else ["test", "-platform", "offscreen"]
        cls.app = QApplication.instance() or QApplication(arguments)

    def make_capture(self, *, marker=False):
        image = QImage(1150, 320, QImage.Format_RGB32)
        image.fill(Qt.white)
        image.setText("private-test-only", "original PNG metadata marker")
        painter = QPainter(image)
        font = QFont("Arial")
        font.setPixelSize(40)
        painter.setFont(font)
        painter.drawText(60, 100, "Safety Inspection Report")
        painter.drawText(60, 180, "Call 010-1234-5678")
        painter.drawText(60, 260, "Mail person@example.invalid")
        if marker:
            painter.fillRect(1130, 300, 14, 14, Qt.blue)
        painter.end()
        buffer = QBuffer()
        buffer.open(QIODevice.WriteOnly)
        self.assertTrue(image.save(buffer, "PNG"))
        return "image/png", bytes(buffer.data())

    def test_mask_prepares_only_fresh_pixels_and_blocks_entire_mixed_input_on_failure(self):
        original = self.make_capture(marker=True)
        lines = (OcrLine("Safety Inspection Report", (60, 65, 446, 44)),
                 OcrLine("Call 010 - 1234 - 5678", (60, 148, 451, 39)),
                 OcrLine("Mail person @ example . invalid", (60, 217, 550, 45)))
        with patch("schedule_helper.capture_ocr.recognize", return_value=lines):
            _, prepared = prepare("mask", "본문", [original])
        self.assertNotEqual(prepared, (original,))
        self.assertEqual(prepared[0][0], "image/png")
        derived = QImage.fromData(prepared[0][1])
        self.assertFalse(derived.isNull())
        self.assertEqual(derived.textKeys(), [])
        self.assertNotIn(b"original PNG metadata marker", prepared[0][1])
        self.assertEqual(QImage.fromData(original[1]).pixel(1134, 305) & 0xffffff, 0x0000ff)
        self.assertEqual(derived.pixel(1134, 305) & 0xffffff, 0xffffff)
        with patch("schedule_helper.capture_ocr.recognize", side_effect=[lines, LocalOcrError()]):
            with self.assertRaisesRegex(TransmissionError, "원본을 보내지"):
                prepare("mask", "본문", [original, original])
        with patch("schedule_helper.capture_ocr.recognize", return_value=()):
            with self.assertRaises(TransmissionError):
                prepare("confirm", "본문", [original], confirm=lambda *_: self.fail("Unverified capture"))
        with patch("schedule_helper.capture_ocr.recognize", return_value=lines):
            with patch("PySide6.QtGui.QTextLayout.glyphRuns", return_value=[]):
                with self.assertRaises(TransmissionError):
                    prepare("mask", "본문", [original])

    def test_contact_tokens_split_across_ocr_lines_are_removed(self):
        lines = (OcrLine("Mail person@", (20, 20, 250, 20)),
                 OcrLine("example . invalid", (20, 40, 250, 20)),
                 OcrLine("Call 010-", (20, 60, 250, 20)),
                 OcrLine("1234-5678", (20, 80, 250, 20)),
                 OcrLine("Due 2028-05-12", (20, 100, 250, 20)))
        redacted, found = _redact_lines(lines, _inspect)
        self.assertEqual((redacted, found), (["Mail [REDACTED]", "Call [REDACTED]", "Due 2028-05-12"], 2))

    def test_cancelling_local_capture_check_prevents_preparation(self):
        from threading import Event

        original = self.make_capture()
        released = Event()
        with TemporaryDirectory() as folder, DesktopStore(Path(folder) / "workspace.sqlite3") as store:
            store.set_setting("ai_engine", "claude-code")
            source_id = store.create_source("보존할 원문")
            set_policy(store, "mask")
            def delayed_recognize(_, **_options):
                released.wait(2)
                raise LocalOcrError()
            def cancel():
                dialog = self.app.activeModalWidget()
                dialog.reject()
                released.set()
            with patch("schedule_helper.capture_ocr.recognize", side_effect=delayed_recognize):
                QTimer.singleShot(0, cancel)
                with self.assertRaisesRegex(TransmissionError, "보내지 않았습니다"):
                    authorize(store, None, "본문", [original], source_id=source_id,
                              source_revision=0, include_guard=True)
            self.assertEqual(store.source(source_id)["state"], "pending")

    def test_confirm_shows_actual_capture_and_ocr_findings(self):
        original = self.make_capture()
        with TemporaryDirectory() as folder, DesktopStore(Path(folder) / "workspace.sqlite3") as store:
            store.set_setting("ai_engine", "claude-code")
            for mode in ("confirm", "mask_confirm"):
                with self.subTest(mode=mode):
                    set_policy(store, mode)
                    shown = {}

                    def review():
                        dialog = self.app.activeModalWidget()
                        labels = dialog.findChildren(QLabel)
                        shown["notice"] = " ".join(label.text() for label in labels)
                        preview = next(label for label in labels if label.accessibleName() == "전송할 캡처 1")
                        shown["image"] = preview.pixmap().toImage().convertToFormat(QImage.Format_RGB32)
                        dialog.accept()

                    lines = (OcrLine("Call 010-1234-5678", (60, 148, 451, 39)),)
                    with patch("schedule_helper.capture_ocr.recognize", return_value=lines):
                        # Only the final review dialog is timed here. Local OCR uses the same worker in production.
                        timer = QTimer()
                        timer.setInterval(5)
                        def wait_for_review():
                            active = self.app.activeModalWidget()
                            if active and active.windowTitle() == "외부 AI 전송 확인":
                                timer.stop()
                                review()
                        timer.timeout.connect(wait_for_review)
                        timer.start()
                        _, images = authorize(store, None, "본문", [original])
                        timer.stop()
                    self.assertIn("캡처에서 1건", shown["notice"])
                    self.assertEqual(shown["image"],
                                     QImage.fromData(images[0][1]).convertToFormat(QImage.Format_RGB32))
                    self.assertEqual(images == (original,), mode == "confirm")

    @skipUnless(sys.platform == "win32" or (sys.platform.startswith("linux") and Path("/usr/bin/tesseract").is_file()),
                "Windows OCR or a locally installed Tesseract is required")
    def test_actual_local_ocr_rebuilds_capture_without_sensitive_tokens(self):
        fixture = Path(__file__).parent / "fixtures" / "synthetic-sensitive-capture.png"
        original = "image/png", fixture.read_bytes()
        raw = QImage.fromData(original[1])
        try:
            texts = [line.text for line in recognize(raw)]
        except LocalOcrUnavailable:
            if os.getenv("SCHEDULEHELPER_REQUIRE_TESSERACT") == "1":
                raise
            self.skipTest("No local Tesseract OCR installation or language data")
        if os.getenv("SCHEDULEHELPER_REQUIRE_TESSERACT") == "1":
            self.assertEqual(set(installed_languages()), {"영어", "한국어"})
        self.assertTrue(any("010-1234-5678" in line.replace(" ", "") for line in texts), texts)
        prepared, hits = examine([original], masking=True, redact=_inspect)
        self.assertEqual(hits, 2)
        output = reread(prepared[0][1])
        self.assertIn("safety inspection report", output)
        compact = output.replace(" ", "")
        for forbidden in ("010", "1234", "5678", "example"):
            self.assertNotIn(forbidden, compact)

    def test_korean_ocr_reads_title_and_detects_sensitive_phone(self):
        if "한국어" not in installed_languages():
            if os.getenv("SCHEDULEHELPER_REQUIRE_TESSERACT") == "1":
                self.fail("Korean OCR data missing from the configured Windows installation")
            self.skipTest("No local Korean OCR data")
        fixture = Path(__file__).parent / "fixtures" / "synthetic-sensitive-capture-ko.png"
        original = "image/png", fixture.read_bytes()
        title, *_ = recognize(QImage.fromData(original[1]))
        self.assertEqual(title.text.replace(" ", ""), "안전점검보고서")
        prepared, hits = examine([original], masking=True, redact=_inspect)
        self.assertEqual(hits, 1)
        self.assertNotEqual(prepared, (original,))
        output = reread(prepared[0][1]).replace(" ", "")
        self.assertIn("안전점검보고서", output)
        self.assertNotIn("01012345678", output.replace("-", ""))
