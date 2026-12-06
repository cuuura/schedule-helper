from io import BytesIO
from pathlib import Path
from struct import pack, pack_into
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile
from zlib import compress

from schedule_helper.documents import MAX_DOCUMENT_BYTES, read_document


def pdf(page):
    bodies = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(page) + page + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    output = BytesIO()
    output.write(b"%PDF-1.4\n")
    offsets = []
    for index, body in enumerate(bodies, 1):
        offsets.append(output.tell())
        output.write(b"%d 0 obj\n" % index + body + b"\nendobj\n")
    xref = output.tell()
    output.write(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets:
        output.write(b"%010d 00000 n \n" % offset)
    output.write(b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref)
    return output.getvalue()


def compound_document(nodes):
    """Build a minimal CFB v3 fixture with standard-size streams and no mini FAT."""
    free, end = 0xFFFFFFFF, 0xFFFFFFFE
    header = bytearray(512)
    header[:8] = bytes.fromhex("D0CF11E0A1B11AE1")
    pack_into("<5H", header, 24, 0x3E, 3, 0xFFFE, 9, 6)
    pack_into("<9I", header, 40, 0, 1, 0, 0, 4096, end, 0, end, 0)
    pack_into("<109I", header, 76, 1, *([free] * 108))
    directory = bytearray(512)
    fat = [end, 0xFFFFFFFD]
    content = []
    for index, (name, kind, right, child, data) in enumerate(nodes):
        offset = index * 128
        label = (name + "\0").encode("utf-16-le")
        directory[offset:offset+len(label)] = label
        pack_into("<HBBIII", directory, offset+64, len(label), kind, 1, free, right, child)
        first = len(fat) if data else end
        pack_into("<III", directory, offset+116, first, 4096 if data else 0, 0)
        if data:
            content.append(data.ljust(4096, b"\0"))
            fat.extend([*range(first+1, first+8), end])
    return bytes(header) + bytes(directory) + pack("<128I", *fat, *([free]*(128-len(fat)))) + b"".join(content)


def legacy_word(body, flags=0, version=0xC1):
    free = 0xFFFFFFFF
    content = body.encode("utf-16-le")
    word = bytearray(512)
    pack_into("<HH", word, 0, 0xA5EC, version)
    pack_into("<H", word, 10, flags)
    pack_into("<HH", word, 32, 0, 4)
    pack_into("<I", word, 48, len(content) // 2)
    pack_into("<H", word, 52, 34)
    pieces = pack("<IIHIH", 0, len(content) // 2, 0, 400, 0)
    table = b"\x02" + pack("<I", len(pieces)) + pieces
    pack_into("<II", word, 54 + 33 * 8, 0, len(table))
    word[400:400 + len(content)] = content
    return compound_document((("Root Entry", 5, free, 1, b""), ("0Table", 2, 2, free, table),
                              ("WordDocument", 2, free, free, word)))


def hwp_record(tag, content, level=0):
    return pack("<I", tag | level << 10 | len(content) << 20) + content


def legacy_hwp(section, flags=0):
    free = 0xFFFFFFFF
    header = bytearray(256)
    header[:17] = b"HWP Document File"
    header[35] = 5
    pack_into("<I", header, 36, flags | 1)
    return compound_document((("Root Entry", 5, free, 1, b""), ("BodyText", 1, 2, 3, b""),
                              ("FileHeader", 2, free, free, header),
                              ("Section0", 2, free, free, compress(section, wbits=-15))))


class LocalDocumentTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)

    def _parse(self, name, data):
        path = self.base / name
        path.write_bytes(data)
        result = read_document(path)
        self.assertEqual(result["data"], data)
        self.assertEqual(result["file_name"], name)
        return result

    def _zip(self, name, entries):
        data = BytesIO()
        with ZipFile(data, "w") as archive:
            for path, payload in entries.items():
                archive.writestr(path, payload)
        return self._parse(name, data.getvalue())

    def test_text_and_legacy_fallback(self):
        self.assertEqual(self._parse("원문.txt", "한글 원문".encode("utf-8-sig"))["extracted_text"], "한글 원문")
        self.assertIn("업무\t날짜", self._parse("표.tsv", "업무\t날짜\n제출\t2028-05-01".encode("cp949"))["extracted_text"])
        self.assertEqual(self._parse("스캔.hwp", b"mock-binary")["status"], "unprocessed")
        self.assertEqual(self._parse("길다.txt", ("가" * 8000).encode())["status"], "partial")

    def test_csv_and_markdown_keep_plain_text_and_preserve_bad_csv(self):
        valid = self._parse("업무.csv", '업무,날짜\r\n"현장,\r\n점검",2028-05-12\r\n'.encode())
        self.assertIn("현장, 점검\t2028-05-12", valid["extracted_text"])
        self.assertEqual(self._parse("오류.csv", b'a,b\n"broken')["status"], "unprocessed")
        bad_width = self._parse("열 불일치.csv", b"task,date\none,2028-05-12\ntwo,extra,2028-06-12")
        self.assertEqual((bad_width["status"], bad_width["extracted_text"]), ("unprocessed", ""))
        self.assertIn("열 수", bad_width["detail"])
        clipped = b"task,date\n" + b"item,2028-05-12\n" * 520
        late_error = self._parse("미리보기 뒤 열 불일치.csv", clipped + b"other,,2028-06-12\n")
        self.assertEqual((late_error["status"], late_error["extracted_text"]), ("unprocessed", ""))
        source = b"# Note\n![image](https://example.invalid/link)"
        self.assertEqual(self._parse("note.md", source)["extracted_text"], source.decode())

    def test_structured_csv_validates_all_rows_before_applying(self):
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.planning import PlanningStore

        with DesktopStore(self.base / "annual.sqlite3") as store:
            planning = PlanningStore(store)
            with self.assertRaises(ValueError):
                planning.import_annual('일정명,날짜\n"원본, 제목",2028-05-12\n오류,2028-02-30', True, delimiter=",")
            self.assertEqual(store._connection.execute("SELECT count(*) FROM academic_events").fetchone()[0], 0)
            self.assertEqual(planning.import_annual('일정명,날짜\n"원본, 제목",2028-05-12', True, delimiter=","), 1)

    def test_extraction_from_real_biff_and_bounded_word_hwp_streams(self):
        xls = Path(__file__).with_name("fixtures") / "legacy-schedule.xls"
        self.assertIn("구형 표 제출\t2028-05-12", self._parse("업무.xls", xls.read_bytes())["extracted_text"])

        original = "실습 제출 2028-05-12"
        content = original.encode("utf-16-le")
        doc = legacy_word(original)
        self.assertEqual(self._parse("구형.doc", doc)["extracted_text"], original)
        self.assertIn("지원 형식", self._parse("구버전.doc", legacy_word(original, version=0x65))["detail"])
        self.assertIn("손상", self._parse("손상.doc", doc[:800])["detail"])
        hwp = legacy_hwp(hwp_record(67, content))
        self.assertEqual(self._parse("구형.hwp", hwp)["extracted_text"], original)

        for name, data in (("암호.doc", legacy_word(original, flags=0x0100)),
                           ("암호.hwp", legacy_hwp(hwp_record(67, content), flags=2))):
            locked = self._parse(name, data)
            self.assertEqual((locked["status"], locked["extracted_text"]), ("unprocessed", ""))
            self.assertIn("암호로 잠긴", locked["detail"])

    def test_legacy_tables_with_unknown_boundaries_never_emit_task_deadline_matches(self):
        pieces = ("확인서 취합", "2028-05-12", "결과보고서 제출", "2028-05-19")
        word = legacy_word("\x07".join(pieces) + "\x07")
        paragraphs = b"".join(hwp_record(67, part.encode("utf-16-le")) for part in pieces)
        hwp = legacy_hwp(hwp_record(71, b" lbt") + hwp_record(77, bytes(24)) + paragraphs)
        for name, data in (("기한표.doc", word), ("기한표.hwp", hwp)):
            with self.subTest(name=name):
                result = self._parse(name, data)
                self.assertEqual((result["status"], result["extracted_text"]), ("unprocessed", ""))
                self.assertIn("표의 행과 열을 확인하지 못했습니다", result["detail"])
                self.assertIn("캡처", result["detail"])

        def paragraph(text):
            return hwp_record(66, bytes(22)) + hwp_record(67, text.encode("utf-16-le"), level=1)

        wrapped_table = (paragraph("표의 제목") + hwp_record(71, b" lbt", level=1)
                         + hwp_record(77, bytes(24), level=2)
                         + hwp_record(67, "2028-05-12".encode("utf-16-le"), level=3))
        sections = paragraph("공문 앞 본문") + wrapped_table + paragraph("공문 뒤 본문")
        result = self._parse("본문과 표.hwp", legacy_hwp(sections))
        self.assertEqual((result["status"], result["extracted_text"]), ("partial", "공문 앞 본문\n공문 뒤 본문"))
        self.assertIn("표의 행과 열을 확인하지 못했습니다", result["detail"])

    def test_xls_both_date_systems_and_nonexistent_1900_leap_day(self):
        xls = Path(__file__).with_name("fixtures") / "legacy-schedule.xls"
        data = xls.read_bytes()
        # BIFF DATEMODE payload and the date cell's RK integer encoding in this fixture.
        mode_record = pack("<HHH", 0x0022, 2, 0)
        self.assertEqual(data.count(mode_record), 1)
        shifted = data.replace(mode_record, pack("<HHH", 0x0022, 2, 1), 1)
        self.assertIn("구형 표 제출\t2032-05-13", self._parse("1904 업무.xls", shifted)["extracted_text"])
        encoded_date = pack("<I", 46885 << 2 | 2)
        self.assertEqual(data.count(encoded_date), 1)
        invalid = self._parse("1900 윤년 오류.xls", data.replace(encoded_date, pack("<I", 60 << 2 | 2), 1))
        self.assertEqual(invalid["status"], "partial")
        self.assertEqual(invalid["extracted_text"].splitlines()[1].rstrip(), "구형 표 제출")

    def test_legacy_table_markers_are_detected_after_preview_limit(self):
        from unittest.mock import patch

        from schedule_helper import _pdf_worker

        long_title = "확인서 취합 2028-05-12" + " " * 55
        word = legacy_word(long_title + "\x07")
        hw_body = (hwp_record(66, bytes(22)) + hwp_record(67, long_title.encode("utf-16-le"), level=1)
                   + hwp_record(71, b" lbt", level=1) + hwp_record(77, bytes(24), level=2))
        with patch.object(_pdf_worker, "MAX_TEXT", 24):
            with self.assertRaisesRegex(ValueError, "^table$"):
                _pdf_worker.extract_legacy(word, ".doc")
            extracted, partial, reason = _pdf_worker.extract_legacy(legacy_hwp(hw_body), ".hwp")
        self.assertEqual((extracted, partial, reason), ("", True, "table"))
        # These UTF-16 bytes contain 07 00 only across the boundary between two characters.
        ordinary = "제출\u0701\u0100"
        self.assertEqual(_pdf_worker.extract_legacy(legacy_word(ordinary), ".doc")[0], ordinary)

    def test_docx_and_hwpx_order(self):
        namespace = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        root = f'<w:document xmlns:w="{namespace}"><w:body><w:p><w:r><w:t>안전 점검</w:t><w:tab/><w:t>2028-05-12</w:t></w:r></w:p></w:body></w:document>'
        self.assertEqual(self._zip("업무.docx", {"word/document.xml": root})["extracted_text"], "안전 점검\t2028-05-12")
        section = lambda title: f'<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph"><hp:p><hp:run><hp:t>{title}</hp:t></hp:run></hp:p></hs:sec>'
        out = self._zip("공문.hwpx", {
            "Contents/section10.xml": section("두 번째"),
            "Contents/section2.xml": section("첫 번째"),
        })
        self.assertEqual(out["extracted_text"], "첫 번째\n두 번째")

    def test_document_tables_preserve_rows_and_withhold_merged_cells(self):
        samples = ("업무", "기한"), ("교수 확인서\n취합", "2028-05-12"), ("결과보고서 제출", "2028-05-19")
        expected = "본문\n업무\t기한\n교수 확인서 취합\t2028-05-12\n결과보고서 제출\t2028-05-19\n후속 안내"
        for extension, ns, path, root, names, merge in (
            ("docx", "http://schemas.openxmlformats.org/wordprocessingml/2006/main", "word/document.xml", "document",
             ("tbl", "tr", "tc"), '<n:tcPr><n:vMerge/></n:tcPr>'),
            ("hwpx", "http://www.hancom.co.kr/hwpml/2011/paragraph", "Contents/section0.xml", "sec",
             ("tbl", "tr", "tc"), '<n:cellSpan rowSpan="2" colSpan="1"/>'),
        ):
            with self.subTest(extension=extension):
                table, row, cell = names

                def paragraph(value):
                    return "".join(f"<n:p><n:t>{part}</n:t></n:p>" for part in value.splitlines())

                rows = "".join(f"<n:{row}>" + "".join(f"<n:{cell}>{paragraph(value)}</n:{cell}>" for value in values)
                               + f"</n:{row}>" for values in samples)
                markup = f'<n:{root} xmlns:n="{ns}">{paragraph("본문")}<n:{table}>{rows}</n:{table}>{paragraph("후속 안내")}</n:{root}>'
                self.assertEqual(self._zip(f"업무.{extension}", {path: markup})["extracted_text"], expected)
                merged = markup.replace(f"<n:{cell}>", f"<n:{cell}>{merge}", 1)
                result = self._zip(f"복합 표.{extension}", {path: merged})
                self.assertEqual((result["status"], result["extracted_text"]), ("partial", "본문\n후속 안내"))
                self.assertIn("표", result["detail"])

    def test_sheet_values_dates_and_external_relationship(self):
        ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        package = "http://schemas.openxmlformats.org/package/2006/relationships"
        result = self._zip("계획.xlsx", {
            "xl/workbook.xml": f'<workbook xmlns="{ns}" xmlns:r="{rel}"><sheets><sheet name="업무" r:id="saved"/><sheet name="외부" r:id="remote"/></sheets></workbook>',
            "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{package}"><Relationship Id="saved" Type="{rel}/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="remote" Type="{rel}/worksheet" TargetMode="External" Target="https://example.invalid/remote"/></Relationships>',
            "xl/worksheets/sheet1.xml": f'<worksheet xmlns="{ns}"><sheetData><row><c r="A1" t="s"><v>0</v></c><c r="C1" s="0"><v>61</v></c><c r="D1"><f>12+30</f><v>42</v></c></row></sheetData></worksheet>',
            "xl/sharedStrings.xml": f'<sst xmlns="{ns}"><si><r><t>검토표</t></r><r><t> 제출</t></r></si></sst>',
            "xl/styles.xml": f'<styleSheet xmlns="{ns}"><cellXfs><xf numFmtId="14"/></cellXfs></styleSheet>',
        })
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["extracted_text"], "[업무]\n검토표 제출\t\t1900-03-01\t42")

    def test_pdf_text_and_image_only(self):
        text = self._parse("공문.pdf", pdf(b"BT /F1 14 Tf 45 155 Td (Synthetic due 2028-05-12) Tj ET"))
        self.assertEqual(text["status"], "extracted")
        self.assertIn("Synthetic due 2028-05-12", text["extracted_text"])
        scanned = self._parse("스캔.pdf", pdf(b"q 1 0 0 1 80 80 cm BI /W 1 /H 1 /CS /RGB /BPC 8 ID ABC EI Q"))
        self.assertEqual(scanned["status"], "unprocessed")

    def test_encrypted_pdf_is_reported_separately_from_corrupt_or_scanned_pdf(self):
        from pypdf import PdfReader, PdfWriter

        data = pdf(b"BT /F1 14 Tf 45 155 Td (Synthetic due 2028-05-12) Tj ET")
        writer = PdfWriter(clone_from=PdfReader(BytesIO(data)))
        writer.encrypt("synthetic-password")
        output = BytesIO()
        writer.write(output)
        result = self._parse("암호.pdf", output.getvalue())
        self.assertEqual((result["status"], result["extracted_text"]), ("unprocessed", ""))
        self.assertIn("암호로 잠긴", result["detail"])
        self.assertIn("손상", self._parse("손상.pdf", data[:25])["detail"])

    def test_packaged_pdf_worker_success_shape_keeps_original_contract(self):
        import json
        import subprocess
        import sys

        app = Path(__file__).resolve().parents[1] / "schedule_helper_app.py"
        data = pdf(b"BT /F1 14 Tf 45 155 Td (Packaged 2028-05-12) Tj ET")
        output = subprocess.run([sys.executable, str(app), "--local-pdf-worker"], input=data,
                                capture_output=True, check=True, timeout=15)
        self.assertEqual(json.loads(output.stdout), {"text": "Packaged 2028-05-12", "partial": False})

    def test_no_dtd_traversal_or_oversized_documents(self):
        ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        valid = f'<document xmlns="{ns}"><p><t>본문</t></p></document>'
        for bad in (
            {"../other.txt": "should not be written", "word/document.xml": valid},
            {"word/document.xml": f'<!DOCTYPE document [<!ENTITY x "bad">]><document xmlns="{ns}"><t>&x;</t></document>'},
            {"word/document.xml": f'<document xmlns="{ns}">' + "<d>" * 100 + "</d>" * 100 + "</document>"},
        ):
            self.assertEqual(self._zip("문서.docx", bad)["status"], "unprocessed")
        huge = self.base / "oversized.txt"
        with huge.open("wb") as file:
            file.truncate(MAX_DOCUMENT_BYTES + 1)
        with self.assertRaises(ValueError):
            read_document(huge)


if __name__ == "__main__":
    unittest.main()
