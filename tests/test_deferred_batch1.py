"""DI-01..DI-05 (docs/qa/DEFERRED-IMPROVEMENTS.md, 묶음 1): remove one attachment, duplicate text/file, per-file state list, open original."""
import os
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QImage
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget
except ModuleNotFoundError:
    QApplication = None

from schedule_helper.desktop_store import DesktopStore


def picture(color=0xff3366cc, width=40, height=30):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(color)
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data)


def document(name, text="본문 마감 2027-03-03", status="extracted", detail="읽었습니다."):
    return {"file_name": name, "data": text.encode("utf-8"), "extracted_text": text if status != "unprocessed" else "",
            "status": status, "detail": detail}


def stored_files(store):
    root = store.path.parent / "attachments" / store.path.name
    return sorted(path.name for path in root.rglob("*") if path.is_file()) if root.exists() else []


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class DeferredBatch1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from schedule_helper.desktop import apply_theme
        cls.app = QApplication.instance() or QApplication(["deferred-1", "-platform", "offscreen"])
        apply_theme(cls.app)

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.files = self.folder / "files"
        self.files.mkdir()
        self.store = DesktopStore(self.folder / "di.sqlite3", file_attachments=True)
        self.addCleanup(self.store.close)
        self.clipboard = self.app.clipboard()
        self.addCleanup(self.clipboard.clear)

    def quick(self, source_id=None):
        from schedule_helper.qt_input import QuickInput
        dialog = QuickInput(self.store, source_id=source_id)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        return dialog

    def write(self, name, content, folder=None):
        path = (folder or self.files) / name
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        return path

    def attach(self, dialog, *paths):
        with patch("schedule_helper.qt_input.QFileDialog.getOpenFileNames",
                   return_value=([str(path) for path in paths], "")):
            dialog.attach()
        end = monotonic() + 20
        while dialog.attachment_job is not None and monotonic() < end:
            QTest.qWait(10)
        self.assertIsNone(dialog.attachment_job)

    def rows(self, dialog):
        return dialog.findChildren(QWidget, "quick.attachmentRow")

    def remove_buttons(self, dialog):
        return dialog.findChildren(QPushButton, "quick.attachmentRemove")

    # DI-01 -----------------------------------------------------------------------------------------------------
    def test_di01_store_removes_one_copied_image_and_its_stored_copy(self):
        first, second = picture(0xffaa0000), picture(0xff00aa00)
        source = self.store.create_source("본문", [("image/png", first), ("image/png", second)],
                                          documents=[document("a.txt", "가")])
        self.assertEqual(len(stored_files(self.store)), 3)
        self.assertTrue(self.store.remove_source_attachment(source, "image", 0))
        record = self.store.source(source)
        self.assertEqual([data for _, data in record["images"]], [second])
        self.assertEqual(len(record["documents"]), 1)
        self.assertEqual(sorted((f["kind"], f["position"]) for f in record["attachment_files"]),
                         [("document", 0), ("image", 0)])
        self.assertEqual(len(stored_files(self.store)), 2)

    def test_di01_store_removes_documents_and_keeps_the_source_when_the_last_goes(self):
        source = self.store.create_source("", documents=[document("a.txt", "가"), document("b.txt", "나")])
        self.assertTrue(self.store.remove_source_attachment(source, "document", 0))
        self.assertEqual([d["file_name"] for d in self.store.source(source)["documents"]], ["b.txt"])
        self.assertTrue(self.store.remove_source_attachment(source, "document", 0))
        record = self.store.source(source)
        self.assertIsNotNone(record)
        self.assertEqual((record["state"], record["documents"]), ("pending", []))
        self.assertFalse(self.store.remove_source_attachment(source, "document", 0))

    def test_di01_linked_original_is_only_unlinked(self):
        self.store.set_setting("source_retention", "path")
        path = self.write("연결.txt", "연결 본문")
        source = self.store.create_source("", documents=[document("연결.txt", "연결 본문")],
                                          attachment_paths={("document", 0): path})
        self.assertEqual(self.store.source(source)["attachment_files"][0]["mode"], "path")
        self.assertTrue(self.store.remove_source_attachment(source, "document", 0))
        self.assertTrue(path.exists())
        self.assertEqual(self.store.source(source)["attachment_files"], [])

    def test_di01_refused_after_analysis_or_when_the_source_changed(self):
        source = self.store.create_source("본문", documents=[document("a.txt")])
        revision = self.store.source(source)["revision"]
        self.assertFalse(self.store.remove_source_attachment(source, "document", 0, expected_revision=revision + 5))
        self.store._connection.execute("UPDATE ai_registration_requests SET state='ready' WHERE id=?", (source,))
        self.store._connection.commit()
        self.assertFalse(self.store.remove_source_attachment(source, "document", 0))
        self.assertEqual(len(self.store.source(source)["documents"]), 1)

    def test_di01_each_thumbnail_and_document_row_has_a_remove_button(self):
        source = self.store.create_source("", [("image/png", picture(0xffaa0000)), ("image/png", picture(0xff00aa00))],
                                          documents=[document("a.txt", "가")])
        dialog = self.quick(source)
        self.assertEqual(len(dialog.findChildren(QPushButton, "quick.thumbRemove")), 2)
        self.assertEqual(len(self.rows(dialog)), 3)
        self.assertEqual(len(self.remove_buttons(dialog)), 3)
        self.assertTrue(all(b.isEnabled() for b in self.remove_buttons(dialog)))
        dialog.findChildren(QPushButton, "quick.thumbRemove")[0].click()
        self.assertEqual(len(self.store.source(source)["images"]), 1)
        self.assertEqual(len(dialog.findChildren(QPushButton, "quick.thumbRemove")), 1)
        self.assertEqual(len(self.rows(dialog)), 2)
        document_row = next(row for row in self.rows(dialog) if "문서" in " ".join(
            label.text() for label in row.findChildren(QLabel)))
        document_row.findChild(QPushButton, "quick.attachmentRemove").click()
        self.assertEqual(self.store.source(source)["documents"], [])
        self.assertEqual(self.store.source(source)["state"], "pending")
        self.assertIn("뺐습니다", dialog.message.text())

    def test_di01_remove_is_disabled_with_a_reason_while_analyzing_or_after_results(self):
        source = self.store.create_source("", documents=[document("a.txt")])
        dialog = self.quick(source)
        dialog.cancel = threading.Event()
        dialog.reload()
        button = self.remove_buttons(dialog)[0]
        self.assertFalse(button.isEnabled())
        self.assertIn("분석 중", button.toolTip())
        dialog.cancel = None
        self.store._connection.execute("UPDATE ai_registration_requests SET state='ready' WHERE id=?", (source,))
        self.store._connection.commit()
        dialog.reload()
        button = self.remove_buttons(dialog)[0]
        self.assertFalse(button.isEnabled())
        self.assertIn("분석 결과", button.toolTip())

    # DI-02 -----------------------------------------------------------------------------------------------------
    def test_di02_store_refuses_the_same_text_after_whitespace_normalisation(self):
        from schedule_helper.desktop_store import DuplicateSourceError
        source = self.store.create_source("12월 5일까지   명단 제출")
        with self.assertRaises(DuplicateSourceError) as caught:
            self.store.append_source(source, "12월 5일까지\n명단 제출 ")
        self.assertIn("같은 글이 이미 있습니다", str(caught.exception))
        self.assertTrue(self.store.append_source(source, "다른 글"))
        with self.assertRaises(DuplicateSourceError):
            self.store.append_source(source, "다른   글")
        self.assertEqual(self.store.source(source)["input"], "12월 5일까지   명단 제출\n\n다른 글")

    def test_di02_pasting_the_same_text_again_shows_the_notice(self):
        dialog = self.quick()
        self.assertTrue(dialog.add(text="회의록 제출 12월 9일"))
        self.clipboard.setText("회의록 제출   12월 9일\n")
        dialog.paste_button.setFocus()
        dialog.paste()
        self.assertEqual(dialog.message.text(), "같은 글이 이미 있습니다")
        self.assertEqual(self.store.source(dialog.source_id)["input"], "회의록 제출 12월 9일")
        self.assertFalse(dialog.add(text="회의록 제출 12월 9일"))

    # DI-03 -----------------------------------------------------------------------------------------------------
    def test_di03_store_refuses_the_same_file_without_using_the_limit(self):
        from schedule_helper.desktop_store import DuplicateSourceError
        docs = [document(f"{n}.txt", f"내용{n}") for n in range(4)]
        source = self.store.create_source("", documents=docs)
        with self.assertRaises(DuplicateSourceError) as caught:
            self.store.append_source(source, documents=[document("복사본.txt", "내용2")])
        self.assertEqual(str(caught.exception), "같은 파일이 이미 있습니다 · 복사본.txt")
        shot = picture()
        other = self.store.create_source("", [("image/png", shot)])
        with self.assertRaises(DuplicateSourceError):
            self.store.append_source(other, images=[("image/png", shot)])
        self.assertEqual(len(self.store.source(other)["images"]), 1)

    def test_di03_attaching_the_same_file_twice_adds_nothing_the_second_time(self):
        first = self.write("공문.txt", "공문 본문 마감 2027-04-04")
        copy = self.write("공문 사본.txt", "공문 본문 마감 2027-04-04")
        dialog = self.quick()
        self.attach(dialog, first)
        self.attach(dialog, copy)
        self.assertEqual(len(self.store.source(dialog.source_id)["documents"]), 1)
        self.assertIn("같은 파일이 이미 있습니다 · 공문 사본.txt", dialog.message.text())
        self.assertIn("1개 미저장", dialog.message.text())
        shot = self.write("a.png", picture())
        self.attach(dialog, shot)
        self.attach(dialog, self.write("b.png", picture()))
        self.assertEqual(len(self.store.source(dialog.source_id)["images"]), 1)
        self.assertIn("같은 파일이 이미 있습니다 · b.png", dialog.message.text())

    # DI-04 -----------------------------------------------------------------------------------------------------
    def labels(self, dialog):
        return [" ".join(label.text() for label in row.findChildren(QLabel)) for row in self.rows(dialog)]

    def test_di04_one_line_per_attachment_with_read_state(self):
        source = self.store.create_source("", [("image/png", picture())], documents=[
            document("읽음.txt", "가"), document("일부.txt", "나", "partial", "앞쪽 3쪽만 읽었습니다."),
            document("못읽음.pdf", "다", "unprocessed", "글자를 읽을 수 없습니다.")])
        dialog = self.quick(source)
        lines = self.labels(dialog)
        self.assertEqual(len(lines), 4)
        self.assertTrue(any("읽음.txt" in l and "문서" in l and l.endswith("읽음") for l in lines), lines)
        self.assertTrue(any("일부.txt" in l and "일부 읽음" in l for l in lines), lines)
        self.assertTrue(any("못읽음.pdf" in l and "읽지 못함" in l for l in lines), lines)
        self.assertTrue(any("캡처" in l and l.endswith("읽음") for l in lines), lines)
        tips = [row.toolTip() + " ".join(label.toolTip() for label in row.findChildren(QLabel)) for row in self.rows(dialog)]
        self.assertTrue(any("앞쪽 3쪽만" in tip for tip in tips))
        self.assertTrue(any("글자를 읽을 수 없습니다" in tip for tip in tips))

    def test_di04_changed_and_disconnected_links_say_what_to_do(self):
        self.store.set_setting("source_retention", "path")
        linked = self.folder / "linked"
        linked.mkdir()
        text = self.write("변경.txt", "원래 본문", linked)
        shot = self.write("끊김.png", picture(), linked)
        dialog = self.quick()
        self.attach(dialog, text, shot)
        source = dialog.source_id
        dialog.close()
        text.write_text("바뀐 본문", encoding="utf-8")
        shot.rename(linked / "옮김.png")
        dialog = self.quick(source)
        lines = self.labels(dialog)
        self.assertTrue(any("변경.txt" in l and l.endswith("변경됨") for l in lines), lines)
        self.assertTrue(any("끊김.png" in l and l.endswith("연결 끊김") for l in lines), lines)
        tips = " ".join(row.toolTip() + " ".join(label.toolTip() for label in row.findChildren(QLabel))
                        for row in self.rows(dialog))
        self.assertIn("다시 연결", tips)
        self.assertIn("처리 제외", tips)

    def test_di04_list_stays_visible_after_analysis_and_is_empty_without_files(self):
        source = self.store.create_source("", documents=[document("a.txt")])
        self.store._connection.execute("UPDATE ai_registration_requests SET state='ready' WHERE id=?", (source,))
        self.store._connection.commit()
        self.assertEqual(len(self.labels(self.quick(source))), 1)
        self.assertEqual(self.labels(self.quick()), [])

    # DI-05 -----------------------------------------------------------------------------------------------------
    def view(self, source):
        from schedule_helper.qt_details import source_view
        view = source_view(self.store.source(source), self.store)
        self.addCleanup(view.close)
        return view

    def open_buttons(self, view):
        return [b for b in view.findChildren(QPushButton) if b.text() == "열기"]

    def test_di05_copied_original_is_exported_to_a_temp_folder_and_opened(self):
        source = self.store.create_source("", [("image/png", picture())], documents=[document("공문.txt", "공문 본문")])
        opened = []
        view = self.view(source)
        buttons = self.open_buttons(view)
        self.assertEqual(len(buttons), 2)
        with patch("schedule_helper.qt_details.open_with_default_app", lambda path: opened.append(Path(path)) or True):
            for button in buttons:
                button.click()
        self.assertEqual(len(opened), 2)
        by_name = {path.name: path for path in opened}
        self.assertEqual(by_name["공문.txt"].read_text(encoding="utf-8"), "공문 본문")
        self.assertTrue(any(name.endswith(".png") for name in by_name))
        import tempfile
        for path in opened:
            self.assertTrue(path.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()), path)
            self.assertFalse(path.resolve().is_relative_to(self.store.path.parent.resolve()), path)

    def test_di05_linked_original_opens_the_linked_path_and_shows_it(self):
        self.store.set_setting("source_retention", "path")
        path = self.write("연결 공문.txt", "연결 본문")
        source = self.store.create_source("", documents=[document("연결 공문.txt", "연결 본문")],
                                          attachment_paths={("document", 0): path})
        view = self.view(source)
        self.assertTrue(any(str(path.absolute()) in label.text() for label in view.findChildren(QLabel)))
        opened = []
        with patch("schedule_helper.qt_details.open_with_default_app", lambda target: opened.append(Path(target)) or True):
            self.open_buttons(view)[0].click()
        self.assertEqual(opened, [path.absolute()])

    def test_di05_unopenable_originals_explain_why_in_korean(self):
        self.store.set_setting("source_retention", "path")
        path = self.write("바뀜.txt", "원래")
        gone = self.write("없음.txt", "사라질 글")
        source = self.store.create_source("", documents=[document("바뀜.txt", "원래"), document("없음.txt", "사라질 글")],
                                          attachment_paths={("document", 0): path, ("document", 1): gone})
        path.write_text("바뀌었다", encoding="utf-8")
        gone.unlink()
        view = self.view(source)
        shown = []
        with patch("schedule_helper.qt_details.open_with_default_app", lambda target: shown.append("열림") or True), \
                patch("schedule_helper.qt_details.QMessageBox.information", lambda *args: shown.append(args[-1])):
            for button in self.open_buttons(view):
                button.click()
        self.assertNotIn("열림", shown)
        self.assertEqual(len(shown), 2)
        self.assertTrue(any("바뀌" in text for text in shown), shown)
        self.assertTrue(any("찾을 수 없" in text for text in shown), shown)

    def test_di05_a_refusal_by_windows_is_reported(self):
        source = self.store.create_source("", documents=[document("공문.txt", "본문")])
        view = self.view(source)
        shown = []
        with patch("schedule_helper.qt_details.open_with_default_app", lambda target: False), \
                patch("schedule_helper.qt_details.QMessageBox.information", lambda *args: shown.append(args[-1])):
            self.open_buttons(view)[0].click()
        self.assertEqual(len(shown), 1)
        self.assertIn("기본 프로그램", shown[0])


if __name__ == "__main__":
    unittest.main()
