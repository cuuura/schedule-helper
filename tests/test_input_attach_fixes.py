"""IA-01..IA-20 (docs/qa/INPUT-ATTACH-FIXES.md): text limits, paste, attachments, drag and drop, OCR size, manual dates, original sources."""
import os
import shutil
import subprocess
import threading
import unittest
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QMimeData, QPoint, QPointF, Qt, QTimer, QUrl
    from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDropEvent, QImage
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QFileDialog, QFrame, QLabel, QLineEdit,
                                   QMessageBox, QPushButton)
except ModuleNotFoundError:
    QApplication = None

from schedule_helper.desktop_store import MAX_MEMO, MAX_SOURCE_TEXT, DesktopStore

KOREAN_HELP = "경로와 권한을 확인하세요"


def encode(image, fmt):
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, fmt)
    return bytes(data)


def picture(width=40, height=30, fmt="PNG"):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(0xff3366cc)
    return encode(image, fmt)


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class InputAttachFixesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from schedule_helper.desktop import apply_theme
        cls.app = QApplication.instance() or QApplication(["input-attach-fixes", "-platform", "offscreen"])
        apply_theme(cls.app)

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.files = self.folder / "files"
        self.files.mkdir()
        self.store = DesktopStore(self.folder / "ia.sqlite3", file_attachments=True)
        self.addCleanup(self.store.close)
        self.clipboard = self.app.clipboard()
        self.addCleanup(self.clipboard.clear)

    # helpers ---------------------------------------------------------------------------------------------------
    def quick(self, source_id=None):
        from schedule_helper.qt_input import QuickInput
        dialog = QuickInput(self.store, source_id=source_id)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        return dialog

    def wait(self, dialog, timeout=20):
        end = monotonic() + timeout
        while dialog.attachment_job is not None and monotonic() < end:
            QTest.qWait(10)
        self.assertIsNone(dialog.attachment_job)

    def attach(self, dialog, *paths):
        with patch("schedule_helper.qt_input.QFileDialog.getOpenFileNames",
                   return_value=([str(path) for path in paths], "")) as dialogue:
            dialog.attach()
        self.wait(dialog)
        return dialogue

    def paste(self, dialog):
        """The [붙여넣기] button path: the entry does not hold the focus."""
        dialog.paste_button.setFocus()
        dialog.paste()

    def write(self, name, content=b"", folder=None):
        path = (folder or self.files) / name
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        return path

    def record(self, dialog):
        return self.store.source(dialog.source_id)

    def answer(self, label):
        """Click the button named ``label`` of the next modal message box."""
        clicked = []

        def click():
            box = QApplication.activeModalWidget()
            if isinstance(box, QMessageBox):
                for candidate in box.buttons():
                    if candidate.text().replace("&", "") == label:
                        clicked.append(candidate.text())
                        candidate.click()
                        return
                box.reject()
        QTimer.singleShot(60, click)
        return clicked

    # IA-01 -----------------------------------------------------------------------------------------------------
    def test_ia01_entry_limits_equal_store_limits(self):
        dialog = self.quick()
        self.assertEqual(dialog.typed.maxLength(), MAX_SOURCE_TEXT)
        self.assertEqual(dialog.memo.maxLength(), MAX_MEMO)
        dialog.typed.insert("가" * 9000)
        self.assertEqual(len(dialog.typed.text()), MAX_SOURCE_TEXT)
        dialog.memo.insert("나" * 2500)
        self.assertEqual(len(dialog.memo.text()), MAX_MEMO)

    def _unsaveable(self):
        source = self.store.create_source("가" * 7990)
        dialog = self.quick(source)
        dialog.typed.setText("나" * 100)
        return dialog

    def test_ia01_closing_with_an_unsavable_text_asks_and_cancel_keeps_it(self):
        dialog = self._unsaveable()
        clicked = self.answer("취소")
        dialog.reject()
        QTest.qWait(150)
        self.assertEqual(clicked, ["취소"])
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.typed.text(), "나" * 100)
        dialog.typed.clear()

    def test_ia01_closing_with_an_unsavable_text_can_discard_it(self):
        dialog = self._unsaveable()
        clicked = self.answer("버리고 닫기")
        dialog.reject()
        QTest.qWait(150)
        self.assertEqual(clicked, ["버리고 닫기"])
        self.assertFalse(dialog.isVisible())
        self.assertEqual(self.store.source(dialog.source_id)["input"], "가" * 7990)

    # IA-02 -----------------------------------------------------------------------------------------------------
    def test_ia02_limit_messages_show_counts_and_the_right_particle(self):
        dialog = self.quick()
        self.clipboard.setText("가" * 9000)
        self.paste(dialog)
        self.assertIn("원문은 8,000자까지 저장됩니다(지금 9,000자).", dialog.message.text())
        self.assertIsNone(dialog.source_id)
        dialog.paste_button.clearFocus()
        dialog.typed.setFocus()
        QTest.keyClick(dialog.typed, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        self.assertIn("원문은 8,000자까지 저장됩니다(지금 9,000자).", dialog.message.text())
        self.assertEqual(dialog.typed.text(), "")
        source = self.store.create_source("가" * 8000)
        dialog = self.quick(source)
        self.assertFalse(dialog.add(text="나" * 100))
        self.assertIn("8,000자", dialog.message.text())
        self.assertIn("합치면 8,102자", dialog.message.text())
        with self.assertRaises(ValueError) as problem:
            self.store.create_source("메모 시험", memo="다" * 2001)
        self.assertIn("메모는 2,000자까지 저장됩니다(지금 2,001자).", str(problem.exception))

    # IA-03 -----------------------------------------------------------------------------------------------------
    def _text_and_image(self, text):
        mime = QMimeData()
        mime.setText(text)
        image = QImage()
        image.loadFromData(picture())
        mime.setImageData(image)
        self.clipboard.setMimeData(mime)

    def test_ia03_text_wins_over_an_image_in_the_clipboard(self):
        dialog = self.quick()
        self._text_and_image("업무\t마감 2027-01-05")
        self.paste(dialog)
        record = self.record(dialog)
        self.assertEqual((record["input"], len(record["images"])), ("업무\t마감 2027-01-05", 0))

    def test_ia03_ctrl_v_in_the_entry_takes_the_text_not_the_capture(self):
        dialog = self.quick()
        self._text_and_image("한 줄 업무")
        QTest.keyClick(dialog.typed, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(dialog.typed.text(), "한 줄 업무")
        self.assertIsNone(dialog.source_id)
        dialog.typed.clear()
        self._text_and_image("여러 줄\n업무")
        QTest.keyClick(dialog.typed, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        record = self.record(dialog)
        self.assertEqual((record["input"], len(record["images"])), ("여러 줄\n업무", 0))

    def test_ia03_blank_text_leaves_the_image_as_the_capture(self):
        dialog = self.quick()
        self._text_and_image("  \n ")
        dialog.paste()
        self.assertEqual((self.record(dialog)["input"], len(self.record(dialog)["images"])), ("", 1))
        other = self.quick()
        mime = QMimeData()
        image = QImage()
        image.loadFromData(picture())
        mime.setImageData(image)
        self.clipboard.setMimeData(mime)
        QTest.keyClick(other.typed, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(len(self.record(other)["images"]), 1)

    # IA-04 -----------------------------------------------------------------------------------------------------
    def test_ia04_pasted_files_are_attached_not_typed_as_a_path(self):
        dialog = self.quick()
        first = self.write("공문_시행.txt", "시행일 2027-03-02 제출")
        second = self.write("둘째 안내.md", "마감 2027-04-01")
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(first)), QUrl.fromLocalFile(str(second))])
        self.clipboard.setMimeData(mime)
        self.paste(dialog)
        self.wait(dialog)
        record = self.record(dialog)
        self.assertEqual(record["input"], "")
        self.assertEqual([item["file_name"] for item in record["documents"]], ["공문_시행.txt", "둘째 안내.md"])

    def test_ia04_ctrl_v_with_files_in_the_entry_attaches_them(self):
        dialog = self.quick()
        first = self.write("공문_시행.txt", "시행일 2027-03-02 제출")
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(first))])
        self.clipboard.setMimeData(mime)
        QTest.keyClick(dialog.typed, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        self.wait(dialog)
        self.assertEqual(dialog.typed.text(), "")
        self.assertEqual(len(self.record(dialog)["documents"]), 1)

    # IA-05 -----------------------------------------------------------------------------------------------------
    def test_ia05_adding_during_analysis_gives_the_same_notice(self):
        dialog = self.quick()
        dialog.cancel = threading.Event()
        self.addCleanup(setattr, dialog, "cancel", None)
        notice = "분석이 끝난 뒤 자료를 추가하세요."
        with patch("schedule_helper.qt_input.QFileDialog.getOpenFileNames", return_value=([], "")) as chooser:
            dialog.message.setText("")
            dialog.attach()
            self.assertEqual(dialog.message.text(), notice)
            chooser.assert_not_called()
        dialog.message.setText("")
        self.clipboard.setText("붙여넣는 글")
        self.paste(dialog)
        self.assertEqual(dialog.message.text(), notice)
        dialog.message.setText("")
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(self.write("a.txt", "본문")))])
        self.clipboard.setMimeData(mime)
        self.paste(dialog)
        self.assertEqual(dialog.message.text(), notice)

    # IA-06 -----------------------------------------------------------------------------------------------------
    def _drag(self, widget, mime, kind="enter"):
        args = (Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        if kind == "drop":  # Qt delivers a drop only to a widget that accepted the drag entering it
            self._drag(widget, mime)
        event = QDragEnterEvent(QPoint(5, 5), *args) if kind == "enter" else QDropEvent(QPointF(5, 5), *args)
        event.ignore()
        QApplication.sendEvent(widget, event)
        return event

    def _urls(self, *paths):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
        return mime

    def test_ia06_every_part_of_the_window_accepts_a_dragged_file_and_shows_it(self):
        dialog = self.quick()
        mime = self._urls(self.write("끌기.txt", "본문"))
        for widget in (dialog, dialog.typed, dialog.memo, dialog.original, dialog.original.viewport()):
            event = self._drag(widget, mime)
            self.assertTrue(event.isAccepted(), widget)
        self.assertIs(dialog.property("dropping"), True)
        QApplication.sendEvent(dialog.typed, QDragLeaveEvent())
        self.assertFalse(dialog.property("dropping"))

    def test_ia06_dropped_files_use_the_attach_path(self):
        dialog = self.quick()
        one = self.write("끌기 하나.txt", "본문 하나 마감 2027-05-05")
        two = self.write("끌기 둘.md", "본문 둘")
        shot = self.write("끌기.png", picture())
        for target, files in ((dialog.typed, (one,)), (dialog.original.viewport(), (two, shot))):
            event = self._drag(target, self._urls(*files), "drop")
            self.assertTrue(event.isAccepted())
            self.wait(dialog)
        record = self.record(dialog)
        self.assertEqual(record["input"], "")
        self.assertEqual([item["file_name"] for item in record["documents"]], ["끌기 하나.txt", "끌기 둘.md"])
        self.assertEqual(len(record["images"]), 1)
        self.assertFalse(dialog.property("dropping"))

    def test_ia06_unsupported_formats_are_explained(self):
        dialog = self.quick()
        sheet = self.write("그림.webp", b"RIFF")
        self._drag(dialog.original.viewport(), self._urls(sheet), "drop")
        self.assertIsNone(dialog.attachment_job)
        self.assertIsNone(dialog.source_id)
        self.assertIn("지원하지 않는 형식", dialog.message.text())
        self.assertIn(".docx", dialog.message.text())

    def test_ia06_dropped_text_becomes_the_source_and_analysis_blocks_drops(self):
        dialog = self.quick()
        mime = QMimeData()
        mime.setText("끌어 놓은 글")
        self._drag(dialog.original.viewport(), mime, "drop")
        self.assertEqual(self.record(dialog)["input"], "끌어 놓은 글")
        dialog.cancel = threading.Event()
        self.addCleanup(setattr, dialog, "cancel", None)
        dialog.message.setText("")
        self._drag(dialog, self._urls(self.write("분석 중.txt", "본문")), "drop")
        self.assertEqual(dialog.message.text(), "분석이 끝난 뒤 자료를 추가하세요.")
        self.assertEqual(len(self.record(dialog)["documents"]), 0)

    # IA-07 -----------------------------------------------------------------------------------------------------
    def test_ia07_a_failed_file_does_not_stop_the_rest(self):
        dialog = self.quick()
        good = self.write("정상.txt", "정상 본문")
        empty = self.write("empty.txt", b"")
        after = self.write("뒤 파일.md", "뒤 본문")
        self.attach(dialog, good, empty, after)
        record = self.record(dialog)
        self.assertEqual([item["file_name"] for item in record["documents"]], ["정상.txt", "뒤 파일.md"])
        self.assertIn("파일 2개 저장 · 1개 미저장", dialog.message.text())
        self.assertIn("empty.txt · 빈 파일입니다.", dialog.message.text())

    def test_ia07_limits_are_counted_per_kind(self):
        dialog = self.quick()
        documents = [self.write(f"문서{index}.txt", f"문서 본문 {index}") for index in range(5)]
        shot = self.write("뒤 캡처.png", picture())
        self.attach(dialog, *documents, shot)
        record = self.record(dialog)
        self.assertEqual((len(record["documents"]), len(record["images"])), (4, 1))
        self.assertIn("파일 5개 저장 · 1개 미저장", dialog.message.text())
        self.assertIn("문서4.txt · 자료마다", dialog.message.text())

    # IA-08 -----------------------------------------------------------------------------------------------------
    def test_ia08_format_follows_content_and_trailing_bytes_are_tolerated(self):
        from schedule_helper.desktop_store import _images
        jpeg = picture(fmt="JPEG")
        self.assertEqual(len(_images([("image/jpeg", jpeg + b"\0\0\0")])), 1)
        with self.assertRaises(ValueError):
            _images([("image/jpeg", b"\xff\xd8\xff nonsense")])
        dialog = self.quick()
        trailing = self.write("꼬리 있는 사진.jpg", jpeg + b"\0\0\0")
        fake = self.write("이름만 jpg.jpg", picture())
        broken = self.write("깨진 그림.png", b"not a picture at all")
        self.attach(dialog, trailing, fake, broken)
        record = self.record(dialog)
        self.assertEqual([media for media, _ in record["images"]], ["image/jpeg", "image/png"])
        self.assertIn("파일 2개 저장 · 1개 미저장", dialog.message.text())
        self.assertIn("깨진 그림.png · 그림 파일을 읽을 수 없습니다", dialog.message.text())

    # IA-09 / IA-10 ---------------------------------------------------------------------------------------------
    def _long_file(self, content):
        folder = top = self.folder / ("긴경로폴더" * 5)
        self.addCleanup(shutil.rmtree, "\\\\?\\" + str(top), True)
        while len(str(folder)) < 280:
            folder = folder / ("긴경로폴더" * 5)
        extended = "\\\\?\\" + str(folder)
        os.makedirs(extended, exist_ok=True)
        path = folder / "긴 경로 공문.txt"
        with open("\\\\?\\" + str(path), "wb") as stream:
            stream.write(content)
        self.assertGreater(len(str(path)), 260)
        return path

    def test_ia09_a_path_over_260_characters_is_read(self):
        from schedule_helper.documents import read_document
        path = self._long_file("긴 경로 본문 마감 2027-06-06".encode("utf-8"))
        self.assertIn("2027-06-06", read_document(path)["extracted_text"])
        dialog = self.quick()
        self.attach(dialog, path)
        self.assertEqual([item["file_name"] for item in self.record(dialog)["documents"]], ["긴 경로 공문.txt"])

    def test_ia09_unopenable_files_get_a_korean_reason(self):
        dialog = self.quick()
        self.attach(dialog, self.files / "없는 공문.txt", self.files / "없는 그림.png")
        text = dialog.message.text()
        self.assertIn("없는 공문.txt · 파일을 열 수 없습니다. " + KOREAN_HELP, text)
        self.assertIn("없는 그림.png · 파일을 열 수 없습니다. " + KOREAN_HELP, text)
        self.assertNotIn("Errno", text)
        self.assertNotIn("\\\\", text)

    def test_ia10_empty_file_message_differs_from_the_size_limit(self):
        from schedule_helper.documents import read_document
        with self.assertRaises(ValueError) as empty:
            read_document(self.write("비어 있음.txt", b""))
        self.assertEqual(str(empty.exception), "빈 파일입니다.")
        big = self.files / "큰 파일.txt"
        with big.open("wb") as stream:
            stream.truncate(21 * 1024 * 1024)
        with self.assertRaises(ValueError) as large:
            read_document(big)
        self.assertIn("20 MiB", str(large.exception))

    # IA-11 -----------------------------------------------------------------------------------------------------
    def test_ia11_file_filter_has_all_files_and_unsupported_names_are_refused_with_the_list(self):
        dialog = self.quick()
        sheet = self.write("발표.pptx", b"PK")
        chooser = self.attach(dialog, sheet)
        filters = chooser.call_args.args[-1]
        self.assertIn("지원 형식", filters)
        self.assertIn("모든 파일 (*.*)", filters)
        self.assertIn("지원하지 않는 형식", dialog.message.text())
        self.assertIn("발표.pptx", dialog.message.text())
        self.assertIn(".docx", dialog.message.text())
        self.assertIsNone(dialog.source_id)

    # IA-12 -----------------------------------------------------------------------------------------------------
    def _junction(self):
        real = self.folder / "실제 폴더"
        real.mkdir()
        (real / "연결 공문.txt").write_text("연결 공문 마감 2027-07-07", encoding="utf-8")
        link = self.folder / "정션"
        result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(real)], capture_output=True)
        if result.returncode:
            self.skipTest("a directory junction cannot be created here")
        self.addCleanup(lambda: os.rmdir(link))
        return link / "연결 공문.txt"

    def test_ia12_link_mode_failure_names_the_way_out(self):
        path = self._junction()
        self.store.set_setting("source_retention", "path")
        dialog = self.quick()
        self.attach(dialog, path)
        self.assertIn("재분석 지점", dialog.message.text())
        self.assertIn("설정 › 백업·복구의 원본 보관을 '복사'로 바꾸면 추가할 수 있습니다", dialog.message.text())
        self.assertEqual(self.store.get_setting("source_retention"), "path")

    # IA-13 / IA-14 ---------------------------------------------------------------------------------------------
    def test_ia13_large_captures_are_scaled_down_and_small_ones_explained(self):
        from schedule_helper import capture_ocr
        for width, height in ((3840, 2160), (2600, 2000)):
            image = capture_ocr._read_image("image/png", picture(width, height))
            self.assertLessEqual(max(image.width(), image.height()), capture_ocr._MAX_EDGE)
            self.assertLessEqual(image.width() * image.height(), capture_ocr._MAX_PIXELS)
            self.assertAlmostEqual(image.width() / image.height(), width / height, delta=0.01)
        self.assertEqual(capture_ocr._read_image("image/png", picture(1920, 1080)).size().toTuple(), (1920, 1080))
        with self.assertRaises(capture_ocr.LocalOcrError) as small:
            capture_ocr._read_image("image/png", picture(500, 28))
        self.assertEqual(str(small.exception), "캡처가 너무 작습니다(최소 64×32픽셀).")

    def test_ia13_only_a_missing_ocr_shows_the_install_notice(self):
        from schedule_helper import capture_ocr, transmission
        with self.assertRaises(transmission.TransmissionError) as small:
            transmission._prepare("confirm", {"text": "x"}, [("image/png", picture(500, 28))])
        self.assertIn("캡처가 너무 작습니다(최소 64×32픽셀)", str(small.exception))
        self.assertNotIn("Tesseract", str(small.exception))
        seen = []

        def recognize(image, cancel=None):
            seen.append(image.size().toTuple())
            return (capture_ocr.OcrLine("공문", (1, 1, 30, 20)),)
        with patch.object(capture_ocr, "recognize", recognize):
            _, images, _, _ = transmission._prepare("confirm", {"text": "x"}, [("image/png", picture(3840, 2160))])
        self.assertEqual(len(images), 1)
        self.assertLessEqual(max(seen[0]), capture_ocr._MAX_EDGE)
        with patch.object(capture_ocr, "recognize", side_effect=capture_ocr.LocalOcrUnavailable()):
            with self.assertRaises(transmission.TransmissionError) as missing:
                transmission._prepare("confirm", {"text": "x"}, [("image/png", picture(800, 600))])
        self.assertIn("Tesseract", str(missing.exception))

    def test_ia14_progress_window_is_titled_as_progress(self):
        from schedule_helper import transmission
        titles = []
        QTimer.singleShot(0, lambda: titles.append(QApplication.activeModalWidget().windowTitle()))
        with patch.object(transmission, "_prepare", return_value=({}, (), 0, 0)):
            transmission._prepare_with_ocr_progress(None, "confirm", {}, ())
        self.assertEqual(titles, ["캡처 글자 읽는 중"])

    # IA-15 / IA-16 ---------------------------------------------------------------------------------------------
    def _register(self, title, due, confirm=None):
        """Run ``manual_fields`` with the fields filled in and Save pressed; returns (result, error text, question)."""
        from schedule_helper import qt_input
        seen = {}

        def drive():
            box = QApplication.activeModalWidget()
            fields = box.findChildren(QLineEdit)
            fields[0].setText(title)
            fields[1].setText(due)
            box.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()
            if box.isVisible():
                seen["error"] = [label.text() for label in box.findChildren(QLabel) if label.text()]
                box.reject()
        QTimer.singleShot(0, drive)
        asked = []

        def question(parent, caption, text, *args, **kwargs):
            asked.append(text)
            return QMessageBox.StandardButton.Yes if confirm else QMessageBox.StandardButton.No
        with patch.object(qt_input.QMessageBox, "question", staticmethod(question)):
            result = qt_input.manual_fields(None)
        return result, seen.get("error", []), asked

    def test_ia15_years_outside_the_window_are_refused_below_the_field(self):
        from schedule_helper.display_text import current_day
        year = current_day().year
        for value in ("2020-01-01", "0001-01-01", "9999-12-31", f"{year - 2}-12-31", f"{year + 6}-01-01"):
            result, errors, asked = self._register("제출", value)
            self.assertIsNone(result, value)
            self.assertTrue(any(f"{year - 1}" in text and f"{year + 5}" in text for text in errors), (value, errors))
            self.assertEqual(asked, [])
        for value in (f"{year - 1}-01-01", f"{year + 5}-12-31"):
            ok, _, _ = self._register("제출", value, confirm=True)
            self.assertEqual(ok, ("제출", value))

    def test_ia15_a_past_date_in_range_asks_before_registering(self):
        from schedule_helper.display_text import current_day
        past = (current_day() - timedelta(days=3)).isoformat()
        result, _, asked = self._register("지난 일", past, confirm=False)
        self.assertIsNone(result)
        self.assertEqual(asked, ["이미 지난 날짜입니다. 이대로 등록할까요?"])
        result, _, asked = self._register("지난 일", past, confirm=True)
        self.assertEqual((result, asked), (("지난 일", past), ["이미 지난 날짜입니다. 이대로 등록할까요?"]))
        future = (current_day() + timedelta(days=3)).isoformat()
        result, _, asked = self._register("앞으로", future)
        self.assertEqual((result, asked), (("앞으로", future), []))

    def test_ia16_cancelling_manual_registration_tells_where_the_text_went(self):
        dialog = self.quick()
        dialog.typed.setText("12월 25일까지 학생 명단 제출")
        with patch("schedule_helper.qt_input.manual_fields", return_value=None):
            dialog.manual_task()
        self.assertEqual(dialog.typed.text(), "")
        self.assertEqual(self.store.source(dialog.source_id)["state"], "pending")
        self.assertIn("입력한 글은 미처리 자료함에 저장했습니다", dialog.message.text())
        other = self.quick()
        with patch("schedule_helper.qt_input.manual_fields", return_value=None):
            other.manual_task()
        self.assertNotIn("미처리 자료함에 저장했습니다", other.message.text())

    # IA-17 .. IA-20 --------------------------------------------------------------------------------------------
    def _linked(self):
        """A path-mode source with a text and a capture, then the text edited and the capture moved away."""
        self.store.set_setting("source_retention", "path")
        linked = self.folder / "linked"
        linked.mkdir()
        text = self.write("연결 문서.txt", "연결 문서 마감 2027-07-07", linked)
        shot = self.write("연결 캡처.png", picture(), linked)
        dialog = self.quick()
        self.attach(dialog, text, shot)
        source = dialog.source_id
        self.assertEqual(len(self.store.source(source)["attachment_files"]), 2)
        dialog.close()
        text.write_text("연결 문서 마감 2027-08-08 (수정됨)", encoding="utf-8")
        shot.rename(linked / "옮김.png")
        return source

    def test_ia17_broken_originals_are_counted_and_listed_on_open(self):
        source = self._linked()
        dialog = self.quick(source)
        self.assertIn("캡처 1장", dialog.source_metadata.text())
        self.assertIn("문서 1개", dialog.source_metadata.text())
        broken = dialog.findChild(QLabel, "quick.brokenSources")
        self.assertIsNotNone(broken)
        self.assertTrue(broken.isVisible())
        self.assertEqual(broken.text(), "변경되었거나 연결이 끊긴 원본 2개 · 원본·공문 정보에서 확인")
        healthy = self.store.create_source("연결 없는 자료")
        self.assertFalse(self.quick(healthy).findChild(QLabel, "quick.brokenSources").isVisible())

    def test_ia18_changed_original_blocks_analysis_with_the_way_out(self):
        source = self._linked()
        dialog = self.quick(source)
        dialog.start()
        self.assertIn("원래 파일로 되돌리거나, 이 자료를 처리 제외한 뒤 파일을 다시 추가하세요.", dialog.message.text())

    def test_ia19_stored_original_views_offer_the_relink_and_copy_buttons(self):
        from schedule_helper import qt_details
        source = self._linked()
        shown = []
        original = qt_details.source_view

        def recorder(record, store=None, **kwargs):
            shown.append(store)
            return original(record, store, **kwargs)
        with patch("schedule_helper.qt_details.source_view", recorder), patch("schedule_helper.qt_inbox.source_view", recorder), \
                patch.object(QDialog, "exec", lambda self: 0):
            from schedule_helper.planning_ui import PlanningPanel
            panel = PlanningPanel(self.store, lambda: None)
            self.addCleanup(panel.close)
            with patch("schedule_helper.planning_ui._selected", return_value={"kind": "원본", "id": source}):
                panel._open_record()
            from schedule_helper.qt_inbox import MaterialsInbox
            inbox = MaterialsInbox(self.store, lambda *_: None)
            self.addCleanup(inbox.close)
            inbox.view_source(source)
        self.assertEqual(shown, [self.store, self.store])
        view = original(self.store.source(source), self.store)
        self.assertIn("원본 다시 연결…", [button.text() for button in view.findChildren(QPushButton)])

    def test_ia20_each_state_names_the_next_step(self):
        from schedule_helper.qt_details import source_view
        source = self._linked()
        view = source_view(self.store.source(source), self.store)
        labels = [label.text() for label in view.findChildren(QLabel)]
        changed = next(text for text in labels if "원본 내용 변경" in text)
        self.assertIn("처리 제외", changed)
        self.assertIn("다시 연결", changed)
        gone = next(text for text in labels if "연결할 수 없음" in text)
        self.assertIn("다시 연결", gone)
        self.assertIn("처리 제외", gone)
        self.store.set_setting("source_retention", "extracted")
        text = self.write("원본 설정 시험.txt", "본문")
        dialog = self.quick()
        self.attach(dialog, text)
        self.store.dismiss_source(dialog.source_id)
        view = source_view(self.store.source(dialog.source_id), self.store)
        labels = [label.text() for label in view.findChildren(QLabel)]
        extracted = [text for text in labels if "추출 정보만 보관" in text]
        self.assertTrue(extracted)
        self.assertIn("다시 추가", extracted[0])


if __name__ == "__main__":
    unittest.main()
