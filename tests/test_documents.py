from io import BytesIO
from pathlib import Path
from struct import pack, pack_into
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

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
        valid = self._parse("업무.csv", '업무,날짜\r\n"현장, 점검",2028-05-12\r\n'.encode())
        self.assertIn("현장, 점검\t2028-05-12", valid["extracted_text"])
        self.assertEqual(self._parse("오류.csv", b'a,b\n"broken')["status"], "unprocessed")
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
        free = 0xFFFFFFFF
        xls = Path(__file__).with_name("fixtures") / "legacy-schedule.xls"
        self.assertIn("구형 표 제출\t2028-05-12", self._parse("업무.xls", xls.read_bytes())["extracted_text"])

        original = "실습 제출 2028-05-12"
        content = original.encode("utf-16-le")
        word = bytearray(512)
        pack_into("<HH", word, 0, 0xA5EC, 0xC1)
        pack_into("<HH", word, 32, 0, 4)
        pack_into("<I", word, 48, len(original))
        pack_into("<H", word, 52, 34)
        pieces = pack("<IIHIH", 0, len(original), 0, 400, 0)
        table = b"\x02" + pack("<I", len(pieces)) + pieces
        pack_into("<II", word, 54+33*8, 0, len(table))
        word[400:400+len(content)] = content
        doc = compound_document((("Root Entry", 5, free, 1, b""), ("0Table", 2, 2, free, table),
                                 ("WordDocument", 2, free, free, word)))
        self.assertEqual(self._parse("구형.doc", doc)["extracted_text"], original)
        pack_into("<H", word, 10, 0x0100)
        encrypted = compound_document((("Root Entry", 5, free, 1, b""), ("0Table", 2, 2, free, table),
                                       ("WordDocument", 2, free, free, word)))
        self.assertEqual(self._parse("암호.doc", encrypted)["status"], "unprocessed")

        file_header = bytearray(256)
        file_header[:17] = b"HWP Document File"
        file_header[35] = 5
        section = pack("<I", 67 | len(content) << 20) + content
        hwp = compound_document((("Root Entry", 5, free, 1, b""), ("BodyText", 1, 2, 3, b""),
                                 ("FileHeader", 2, free, free, file_header), ("Section0", 2, free, free, section)))
        self.assertEqual(self._parse("구형.hwp", hwp)["extracted_text"], original)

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
