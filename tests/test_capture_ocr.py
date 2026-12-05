from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipIf, skipUnless
from unittest.mock import patch
import sys

from schedule_helper.capture_ocr import LocalOcrError, OcrLine, examine, recognize
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.transmission import TransmissionError, _inspect, authorize, prepare, set_policy

try:
    from PySide6.QtCore import QBuffer, QIODevice, QTimer, Qt
    from PySide6.QtGui import QFont, QImage, QPainter
    from PySide6.QtWidgets import QApplication, QLabel
except ImportError:
    QApplication = None


@skipIf(QApplication is None, "Qt requires PySide6")
class LocalCaptureTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["test", "-platform", "offscreen"])

    def make_capture(self):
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
        painter.end()
        buffer = QBuffer()
        buffer.open(QIODevice.WriteOnly)
        self.assertTrue(image.save(buffer, "PNG"))
        return "image/png", bytes(buffer.data())

    def test_mask_prepares_only_fresh_pixels_and_blocks_entire_mixed_input_on_failure(self):
        original = self.make_capture()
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
        with patch("schedule_helper.capture_ocr.recognize", side_effect=[lines, LocalOcrError()]):
            with self.assertRaisesRegex(TransmissionError, "원본을 보내지"):
                prepare("mask", "본문", [original, original])
        with patch("schedule_helper.capture_ocr.recognize", return_value=()):
            with self.assertRaises(TransmissionError):
                prepare("confirm", "본문", [original], confirm=lambda *_: self.fail("Unverified capture"))

    def test_confirm_shows_actual_capture_and_ocr_findings(self):
        original = self.make_capture()
        with TemporaryDirectory() as folder, DesktopStore(Path(folder) / "workspace.sqlite3") as store:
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
        original = self.make_capture()
        raw = QImage.fromData(original[1])
        texts = [line.text for line in recognize(raw)]
        self.assertTrue(any("010-1234-5678" in line for line in texts), texts)
        prepared, hits = examine([original], masking=True, redact=_inspect)
        self.assertEqual(hits, 2)
        derived = QImage.fromData(prepared[0][1])
        output = " ".join(line.text for line in recognize(derived))
        self.assertIn("Safety Inspection Report", output)
        self.assertNotIn("1234", output)
        self.assertNotIn("5678", output)
        self.assertNotIn("example", output)
