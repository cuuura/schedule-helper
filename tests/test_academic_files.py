"""P5 of docs/design/ACADEMIC-EVENTS.md: importing, exporting and auto-classifying 학사 일정 (AE-79..AE-84, AE-89)."""
from academic_support import *  # noqa: F401,F403
from academic_support import Base, event, TODAY, S1, YES, WINTER, MIDTERM, CLOSURE, ENROLL


class FileTests(Base):
    def test_ae79_import_five_columns_with_auto_kinds_and_source_then_the_same_file_again(self):
        window = self.workspace()
        panel = self.tab(window)
        text = ("일정명\t시작일\t종료일\t종류\t출처\r\n"
                "2027학년도 1학기 개강\t2027-03-02\t\t\thttps://example.edu/a\r\n"
                "봄 계절학기\t2027-06-21\t2027-07-16\t학기·방학\t\r\n"
                "성적 이의신청\t2027-06-24\t2027-06-25\t\t\r\n"
                "개교기념일\t2027-05-25\t\t공휴일·휴업\t\r\n"
                "신정\t2027-01-01\t\t공휴일·휴업\t\r\n")
        path = Path(self.temp_dir()) / "academic.tsv"
        path.write_bytes(text.encode("utf-8-sig"))
        asked = []
        with mock.patch.object(QFileDialog, "getOpenFileName", lambda *a, **k: (str(path), "")), \
                mock.patch.object(QMessageBox, "exec", lambda box: asked.append((box.text(), box.detailedText())) or YES):
            panel.import_button.click()
        events = {e["title"]: e for e in AcademicEvents(self.store).events()}
        self.assertEqual(set(events), {"2027학년도 1학기 개강", "봄 계절학기", "성적 이의신청", "개교기념일"})  # 신정 is a legal holiday already
        self.assertEqual(events["2027학년도 1학기 개강"]["kind"], "학기·방학")
        self.assertEqual(events["성적 이의신청"]["kind"], "성적·시험")
        self.assertEqual(events["2027학년도 1학기 개강"]["source_url"], "https://example.edu/a")
        self.assertEqual({e["origin"] for e in events.values()}, {"file"})
        self.assertIn("추가 4건", asked[0][0])
        self.assertIn("건너뜀 1건", asked[0][0])
        self.assertIn("신정", asked[0][1])
        self.assertIn("가져왔습니다", panel.feedback.text())
        # again: nothing changes and nothing can be undone
        with mock.patch.object(QFileDialog, "getOpenFileName", lambda *a, **k: (str(path), "")), \
                mock.patch.object(QMessageBox, "exec", lambda box: asked.append(box.text()) or YES):
            panel.import_button.click()
        self.assertEqual(len(AcademicEvents(self.store).events()), 4)
        self.assertIn("변화 없음 4건", asked[-1])
        self.assertFalse(panel.undo_button.isEnabled())

    def test_ae80_import_undo_removes_the_whole_file_in_one_step(self):
        window = self.workspace()
        panel = self.tab(window)
        path = Path(self.temp_dir()) / "old.tsv"
        path.write_bytes("일정명\t날짜\r\n동기방학\t2026-12-21\r\n수강신청\t2027-02-09\r\n졸업식\t2027-02-25\r\n".encode("utf-8"))
        with mock.patch.object(QFileDialog, "getOpenFileName", lambda *a, **k: (str(path), "")), \
                mock.patch.object(QMessageBox, "exec", lambda box: YES):
            panel.import_button.click()
        self.assertEqual({e["title"]: e["kind"] for e in AcademicEvents(self.store).events()},
                         {"동기방학": "학기·방학", "수강신청": "수강·등록", "졸업식": "행사"})
        panel.undo_button.click()
        self.assertEqual(AcademicEvents(self.store).events(), [])

    def test_ae81_bad_files_say_the_line_and_change_nothing(self):
        window = self.workspace()
        panel = self.tab(window)
        for text, message in (("a\tb\tc\r\n", "1번째 줄: 열은 2개"), ("동기방학\t2026-13-40\r\n", "1번째 줄"),
                              ("개강\t2027-03-02\r\n행사\t2027-04-02\t2027-03-01\t\t\r\n", "2번째 줄"),
                              ("개강\t2027-03-02\t\t없는종류\t\r\n", "알 수 없는 종류"), ("", "가져올 행이 없습니다")):
            path = Path(self.temp_dir()) / "bad.tsv"
            path.write_bytes(text.encode("utf-8"))
            with mock.patch.object(QFileDialog, "getOpenFileName", lambda *a, **k: (str(path), "")):
                panel.import_button.click()
            self.assertIn(message, panel.feedback.text())
        self.assertEqual(AcademicEvents(self.store).events(), [])

    def test_ae82_export_writes_what_the_list_shows_and_the_import_reads_it_back(self):
        self.seed(dict(WINTER, source_url="https://example.edu/c", memo="월·화\t탭 포함"), MIDTERM)
        window = self.workspace()
        panel = self.tab(window)
        panel.year.setCurrentIndex(0)
        panel.kind.setCurrentIndex(panel.kind.findData("학기·방학"))
        path = Path(self.temp_dir()) / "out.tsv"
        with mock.patch.object(QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), "")):
            panel.export_button.click()
        text = path.read_bytes().decode("utf-8-sig")
        self.assertTrue(text.startswith("일정명\t시작일\t종료일\t종류\t출처\t메모\r\n"))
        self.assertNotIn("중간고사", text)
        items = ae.parse_import(text)
        self.assertEqual([(i["title"], i["start"], i["end"], i["kind"], i["source_url"], i["memo"]) for i in items],
                         [("동기방학", "2026-12-21", "2027-02-28", "학기·방학", "https://example.edu/c", "월·화\t탭 포함")])
        panel.kind.setCurrentIndex(0)
        with mock.patch.object(QFileDialog, "getSaveFileName", lambda *a, **k: (str(path.with_suffix(".csv")), "")):
            panel.export_button.click()
        self.assertEqual(len(ae.parse_import(path.with_suffix(".csv").read_bytes().decode("utf-8-sig"), ",")), 2)

    def test_ae83_template_file_has_the_five_columns_and_is_never_overwritten(self):
        window = self.workspace()
        panel = self.tab(window)
        path = Path(self.temp_dir()) / "form.tsv"
        with mock.patch.object(QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), "")):
            panel.template_button.click()
            self.assertEqual(path.read_bytes().decode("utf-8-sig"), "일정명\t시작일\t종료일\t종류\t출처\r\n")
            panel.template_button.click()
        self.assertIn("양식을 저장하지 못했습니다", panel.feedback.text())

    def test_ae84_auto_classification_changes_only_what_differs_and_can_be_undone(self):
        self.seed({"title": "중간고사", "start": "2027-04-19", "kind": "기타"}, {"title": "입학식", "start": "2027-03-02", "kind": "행사"},
                  {"title": "수강정정", "start": "2027-03-03", "kind": "기타"}, {"title": "무엇이든", "start": "2027-03-04", "kind": "행사"})
        window = self.workspace()
        panel = self.tab(window)
        panel.year.setCurrentIndex(0)
        with self.yes():
            panel.classify_button.click()  # nothing selected: the 기타 rows only
        kinds = {e["title"]: e["kind"] for e in AcademicEvents(self.store).events()}
        self.assertEqual(kinds, {"중간고사": "성적·시험", "입학식": "행사", "수강정정": "수강·등록", "무엇이든": "행사"})
        self.assertIn("2건의 종류를 바꿨습니다", panel.feedback.text())
        panel.undo_button.click()
        self.assertEqual({e["title"]: e["kind"] for e in AcademicEvents(self.store).events()}["중간고사"], "기타")
        panel.select_event(self.event_id("무엇이든"))
        with self.yes():
            panel.classify_button.click()  # a chosen row is reclassified even though it has a kind
        self.assertEqual({e["title"]: e["kind"] for e in AcademicEvents(self.store).events()}["무엇이든"], "기타")

    def test_ae89_parse_import_accepts_both_layouts_and_names_the_bad_line(self):
        rows = ae.parse_import("﻿일정명\t날짜\r\n개강\t2027-03-02\r\n\r\n종강\t2027-06-18\r\n")
        self.assertEqual([(r["title"], r["start"]) for r in rows], [("개강", "2027-03-02"), ("종강", "2027-06-18")])
        full = ae.parse_import("개강,2027-03-02,,자동,https://x.y,메모\n", ",")
        self.assertEqual((full[0]["kind"], full[0]["source_url"], full[0]["memo"]), (None, "https://x.y", "메모"))
        with self.assertRaisesRegex(ValueError, "2번째 줄"):
            ae.parse_import("개강\t2027-03-02\n개강\t2027/03/02\n")
        with self.assertRaisesRegex(ValueError, "500건"):
            ae.parse_import("".join(f"행사{i}\t2027-03-01\n" for i in range(501)))
