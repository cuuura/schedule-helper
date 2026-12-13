"""First run: 패널과 알림 / 근무 시간 pages (flows 59) and the 기존 자료 가져오기 page (flows 58): standard files of either kind from
one button, the bundled templates, and the AI hand-over for a free-form 업무일지."""
import json
import os
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from schedule_helper import onboarding, qt_ai_request, standard_files
from schedule_helper.academic_events import AcademicEvents, parse_import
from schedule_helper.desktop import Workspace
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.onboarding import (
    ALERT_CARDS, PAGE_BASIC, PAGE_IMPORT, PAGE_WORK, PANEL_CARDS, SetupWizard,
)
from schedule_helper.overlay_placement import PLACEMENTS
from schedule_helper.desktop_timing import MODE_LABELS
from schedule_helper.planning import parse_annual_tsv

ROOT = Path(__file__).resolve().parents[1]
JOURNAL = "업무명\t관측일\t구분\t기준 학사일정\r\n학기 초 장학 안내\t2025-03-06\t학생 지원\t1학기 개강\r\n시설 점검표 제출\t2025-09-15\t시설\t\r\n"
ACADEMIC = "일정명\t시작일\t종료일\t종류\t출처\r\n수강신청\t2027-02-09\t2027-02-12\t수강·등록\t\r\n1학기 개강\t2027-03-02\t\t학기·방학\t\r\n"
ACADEMIC_2COL = "일정명\t날짜\n1학기 개강\t2027-03-02\n"


class DetectionTests(unittest.TestCase):
    def test_a_header_or_the_column_count_tells_the_kind(self):
        self.assertEqual(standard_files.detect_kind(JOURNAL), standard_files.JOURNAL)
        self.assertEqual(standard_files.detect_kind(ACADEMIC), standard_files.ACADEMIC)
        self.assertEqual(standard_files.detect_kind(ACADEMIC_2COL), standard_files.ACADEMIC)
        self.assertEqual(standard_files.detect_kind("﻿" + JOURNAL), standard_files.JOURNAL)
        self.assertEqual(standard_files.detect_kind("\n\n" + JOURNAL), standard_files.JOURNAL)  # blank lines first
        self.assertEqual(standard_files.detect_kind("개강\t2027-03-02\n"), standard_files.ACADEMIC)  # no header: 2 columns
        self.assertEqual(standard_files.detect_kind("점검\t2025-09-15\t시설\t\n"), standard_files.JOURNAL)  # no header: 4 columns
        self.assertEqual(standard_files.detect_kind("a,b,c,d\n".replace(",", "\t")), standard_files.JOURNAL)
        self.assertEqual(standard_files.detect_kind("일정명,날짜\n개강,2027-03-02\n", ","), standard_files.ACADEMIC)
        self.assertEqual(standard_files.detect_kind("업무명,관측일,구분,기준 학사일정\n점검,2025-09-15,시설,\n", ","), standard_files.JOURNAL)

    def test_unknown_layouts_are_not_guessed(self):
        for text in ("", "\n\n", "하나\n", "a\tb\tc\n", "a\tb\tc\td\te\tf\tg\n", '"열린 따옴표\t2027-01-01\n'):
            self.assertIsNone(standard_files.detect_kind(text), repr(text))

    def test_reading_a_file_reports_a_short_korean_reason(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            good = folder / "일지.tsv"
            good.write_bytes(b"\xef\xbb\xbf" + JOURNAL.encode("utf-8"))
            self.assertEqual(standard_files.read_standard_file(good)[1], standard_files.JOURNAL)
            commas = folder / "학사.csv"
            commas.write_text("일정명,날짜\n개강,2027-03-02\n", encoding="utf-8")
            self.assertEqual(standard_files.read_standard_file(commas)[1], standard_files.ACADEMIC)
            odd = folder / "odd.tsv"
            odd.write_text("a\tb\tc\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "어느 표준 양식인지"):
                standard_files.read_standard_file(odd)
            legacy = folder / "cp949.tsv"
            legacy.write_bytes("업무명\t관측일\t구분\t기준 학사일정\n".encode("cp949"))
            with self.assertRaisesRegex(ValueError, "UTF-8"):
                standard_files.read_standard_file(legacy)
            with self.assertRaisesRegex(ValueError, "파일을 읽지 못했습니다"):
                standard_files.read_standard_file(folder / "none.tsv")
            with mock.patch.object(standard_files, "MAX_BYTES", 10):
                with self.assertRaisesRegex(ValueError, "4MB"):
                    standard_files.read_standard_file(good)


class TemplateTests(unittest.TestCase):
    def test_the_templates_are_package_data_the_installer_collects(self):
        for name in ("journal-example.tsv", "academic-example.tsv"):
            self.assertTrue((standard_files.TEMPLATE_DIR / name).is_file(), name)
        workflow = (ROOT / ".github" / "workflows" / "python-desktop.yml").read_text(encoding="utf-8")
        builds = [line for line in workflow.splitlines() if "PyInstaller" in line]
        self.assertEqual(len(builds), 2)  # Standard and Chorong
        for line in builds:
            self.assertIn('--add-data "schedule_helper/assets/templates:schedule_helper/assets/templates"', line)

    def test_every_template_is_accepted_by_the_importer_it_is_for(self):
        journal = standard_files.template_text(standard_files.JOURNAL, example=True)
        rows = parse_annual_tsv(journal)  # skips its own header, raises on a bad row
        self.assertGreaterEqual(len(rows), 3)
        self.assertTrue(all(row[0].startswith("예시 · ") for row in rows))
        academic = standard_files.template_text(standard_files.ACADEMIC, example=True)
        items = parse_import(academic)
        self.assertGreaterEqual(len(items), 3)
        self.assertTrue(all(item["title"].startswith("예시 · ") for item in items))
        self.assertEqual(standard_files.detect_kind(journal), standard_files.JOURNAL)
        self.assertEqual(standard_files.detect_kind(academic), standard_files.ACADEMIC)
        for kind in (standard_files.JOURNAL, standard_files.ACADEMIC):
            blank = standard_files.template_text(kind, example=True)
            header = standard_files.template_text(kind, example=False)
            self.assertEqual(len(header.splitlines()), 1)
            self.assertTrue(blank.startswith(header))
        self.assertEqual(parse_annual_tsv(standard_files.template_text(standard_files.JOURNAL, example=False)), [])
        self.assertEqual(parse_import(standard_files.template_text(standard_files.ACADEMIC, example=False)), [])

    def test_saved_files_are_utf8_with_a_bom_and_crlf(self):
        with TemporaryDirectory() as directory:
            saved = standard_files.save_template(standard_files.JOURNAL, Path(directory) / "양식.tsv", example=True)
            raw = saved.read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
            self.assertIn(b"\r\n", raw)
            self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
            self.assertEqual(standard_files.read_standard_file(saved)[1], standard_files.JOURNAL)


class FirstRunBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.store = DesktopStore(self.folder / "test.db", product_profile=True)
        self.addCleanup(self.store.close)
        self.window = Workspace(self.store)
        self.addCleanup(self.window.close)
        self.window.clock.stop()
        # Deterministic on any machine: no embedded AI connection page (its detection runs PowerShell and reads the profile), and no
        # modal AI guide that would wait for a click when claude:// is not registered (the CI runner) or the AI is not connected.
        for patch in (mock.patch.object(onboarding, "agent_connection_available", return_value=False),
                      mock.patch.object(SetupWizard, "open_agent_guide")):
            patch.start()
            self.addCleanup(patch.stop)

    def wizard(self, *, reopened=False):
        wizard = SetupWizard(self.window, reopened=reopened)
        self.addCleanup(wizard.deleteLater)
        wizard.show()
        self.app.processEvents()
        return wizard

    def go(self, wizard, page):
        while wizard.currentId() != page and wizard.nextId() != -1:
            wizard.next()
        self.app.processEvents()
        self.assertEqual(wizard.currentId(), page)

    def connect_ai(self, name="claude-ai"):
        self.store.set_setting("agent.last_tool_call", json.dumps(
            {"name": name, "version": "1", "tool": "today_briefing", "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}))


class PanelAndAlertPageTests(FirstRunBase):
    def test_every_option_shows_its_description_not_only_the_chosen_one(self):
        wizard = self.wizard()
        wizard.role_cards["teacher"].click()
        self.go(wizard, PAGE_BASIC)
        self.assertEqual(wizard.page(PAGE_BASIC).title(), "패널과 알림")
        for group, titles, texts in ((wizard.placement, PLACEMENTS, PANEL_CARDS), (wizard.intensity, MODE_LABELS, ALERT_CARDS)):
            self.assertEqual(group.count(), len(titles))
            for index, card in enumerate(group.cards):
                self.assertEqual(card.radio.text(), titles[index])
                self.assertEqual(card.description.text(), texts[index])
                self.assertTrue(card.description.isVisibleTo(wizard.page(PAGE_BASIC)), titles[index])
                self.assertTrue(card.radio.isVisibleTo(wizard.page(PAGE_BASIC)))
                self.assertEqual(card.radio.accessibleDescription(), texts[index])
            self.assertEqual(sum(card.radio.isChecked() for card in group.cards), 1)
        self.assertEqual((wizard.intensity.currentIndex(), wizard.placement.currentIndex()), (1, 1))  # the teacher preset

    def test_the_card_texts_state_what_desktop_timing_does(self):
        text = " ".join(ALERT_CARDS)
        for phrase in ("3시간 전, 1시간 전, 10분 전", "10분 전에 확인할 때까지", "17:00", "Windows 알림을 1회"):
            self.assertIn(phrase, text)
        from schedule_helper import desktop_timing

        self.assertEqual(desktop_timing.DEFAULT_AGGRESSIVE_MINUTES, (180, 60, 10))
        self.assertEqual(desktop_timing.DEFAULT_DATE_ONLY_ALERT_TIME.strftime("%H:%M"), "17:00")

    def test_clicking_a_card_or_its_text_chooses_it_and_updates_the_defaults_tag(self):
        wizard = self.wizard()
        wizard.role_cards["teacher"].click()
        self.go(wizard, PAGE_BASIC)
        seen = []
        wizard.intensity.currentIndexChanged.connect(seen.append)
        wizard.intensity.cards[3].radio.click()
        self.assertEqual((wizard.intensity.currentIndex(), seen), (3, [3]))
        self.assertTrue(wizard.tags["alert"].isHidden())  # no longer the teacher's default
        QTest.mouseClick(wizard.intensity.cards[1], onboarding.Qt.MouseButton.LeftButton, pos=wizard.intensity.cards[1].rect().center())
        self.assertEqual(wizard.intensity.currentIndex(), 1)
        self.assertFalse(wizard.tags["alert"].isHidden())
        wizard.placement.setCurrentIndex(2)
        self.assertEqual(wizard.draft()["panel"], 2)
        self.assertTrue(wizard.tags["panel"].isHidden())

    def test_the_selection_reaches_the_saved_settings(self):
        wizard = self.wizard()
        wizard.role_cards["dev"].click()
        wizard.intensity.cards[2].radio.click()
        wizard.placement.cards[0].radio.click()
        self.assertTrue(wizard.finish_setup())
        self.assertEqual((self.store.get_setting("notification_mode"), self.store.get_setting("overlay_placement")), ("2", "0"))


class WorkTimePageTests(FirstRunBase):
    def test_the_work_end_page_explains_why_it_is_asked(self):
        wizard = self.wizard()
        wizard.role_cards["teacher"].click()
        self.go(wizard, PAGE_WORK)
        page = wizard.page(PAGE_WORK)
        self.assertEqual(page.title(), "근무 시간")
        note = wizard.end_note.text()
        self.assertTrue(wizard.end_note.isVisibleTo(page))
        self.assertIn("마감 '시각'이 적혀 있지 않은 업무", note)
        self.assertIn("12월 22일 16:40부터 '마감 초과'", note)  # the teacher preset's end, in the user's own number
        self.assertIn("3시간·1시간·10분 전", note)
        self.assertIn("단축 근무일", note)
        self.assertNotIn("비워 두면", note)  # the first run does not accept an empty end
        self.assertNotIn("비워 두", wizard.end_time.placeholderText())
        wizard.end_time.setText("17:30")
        self.assertIn("12월 22일 17:30부터", wizard.end_note.text())
        wizard.end_time.setText("7시")
        self.assertIn("12월 22일 근무 종료 시각부터", wizard.end_note.text())

    def test_the_error_is_red_and_does_not_offer_an_empty_value_on_the_first_run(self):
        wizard = self.wizard()
        wizard.role_cards["teacher"].click()
        self.go(wizard, PAGE_WORK)
        wizard.end_time.setText("")
        self.assertFalse(wizard.page(PAGE_WORK).isComplete())
        self.assertIn("HH:MM(예: 18:00)", wizard.error.text())
        self.assertNotIn("비워", wizard.error.text())
        self.assertFalse(wizard.finish_setup())
        self.assertNotIn("비워", wizard.final_error.text())
        from schedule_helper import theme

        self.assertIn(theme.css("@danger_ink@"), wizard.error.styleSheet())

    def test_a_reopened_window_still_allows_an_empty_end(self):
        self.store.set_setting("setup_completed_version", "1")
        wizard = self.wizard(reopened=True)
        self.go(wizard, PAGE_WORK)
        self.assertIn("비워 두면 설정 안 함", wizard.end_time.placeholderText())
        wizard.end_time.setText("")
        self.assertTrue(wizard.page(PAGE_WORK).isComplete())
        self.assertIn("비워 두면 날짜가 지난 다음 날부터", wizard.end_note.text())
        wizard.end_time.setText("26:00")
        self.assertIn("비워 두세요", wizard.error.text())


class ImportPageTests(FirstRunBase):
    def write(self, name, text):
        path = self.folder / name
        path.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
        return str(path)

    def import_page(self):
        wizard = self.wizard()
        wizard.role_cards["dev"].click()
        self.go(wizard, PAGE_IMPORT)
        return wizard

    def test_the_page_has_three_cards_and_the_footer(self):
        wizard = self.import_page()
        page = wizard.page(PAGE_IMPORT)
        self.assertEqual(page.title(), "기존 자료 가져오기 (선택)")
        for name in ("setup.import.standard", "setup.import.template", "setup.import.journal"):
            self.assertTrue(page.findChild(onboarding.QFrame, name).isVisibleTo(page), name)
        self.assertEqual(wizard.open_standard_button.text(), "표준 파일 열기")
        self.assertIn("나중에 연간 업무 › 가져오기 / 학사 일정 › 가져오기에서 할 수 있습니다", page.findChild(onboarding.QLabel, "setup.importFooter").text())
        self.assertEqual([action.text() for action in wizard.template_actions.values()],
                         ["업무일지 양식 · 예시 줄 포함", "학사일정 양식 · 예시 줄 포함", "업무일지 양식 · 머리글만", "학사일정 양식 · 머리글만"])
        self.assertTrue(wizard.import_hint.isHidden())

    def test_a_standard_journal_file_opens_the_journal_preview(self):
        wizard = self.import_page()
        path = self.write("업무일지.tsv", JOURNAL)
        with mock.patch("schedule_helper.planning_ui.QDialog.exec", return_value=1) as preview:
            self.assertEqual(wizard.open_standard_file(path), standard_files.JOURNAL)
        preview.assert_called_once()
        self.assertEqual(self.store._connection.execute("SELECT COUNT(*) FROM annual_observations").fetchone()[0], 2)
        self.assertIn("가져옴: 업무일지 2건", wizard.import_status.text())
        self.assertFalse(wizard.import_status.isHidden())

    def test_a_standard_academic_file_opens_the_academic_import(self):
        wizard = self.import_page()
        path = self.write("학사.tsv", ACADEMIC)
        with mock.patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Yes) as confirm:
            self.assertEqual(wizard.open_standard_file(path), standard_files.ACADEMIC)
        confirm.assert_called_once()
        self.assertEqual({event["title"] for event in AcademicEvents(self.store).events()}, {"수강신청", "1학기 개강"})
        self.assertIn("가져옴: 학사일정 2건", wizard.import_status.text())
        self.assertIn("되돌리기", wizard.import_status.text())

    def test_both_kinds_add_up_in_the_status_line(self):
        wizard = self.import_page()
        with mock.patch("schedule_helper.planning_ui.QDialog.exec", return_value=1), \
                mock.patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Yes):
            wizard.open_standard_file(self.write("일지.tsv", JOURNAL))
            wizard.open_standard_file(self.write("학사.tsv", ACADEMIC))
        self.assertIn("가져옴: 학사일정 2건 / 업무일지 2건", wizard.import_status.text())

    def test_cancelling_or_a_wrong_file_changes_nothing_and_says_why(self):
        wizard = self.import_page()
        with mock.patch("schedule_helper.planning_ui.QDialog.exec", return_value=0):
            self.assertIsNone(wizard.open_standard_file(self.write("일지.tsv", JOURNAL)))
        self.assertEqual(self.store._connection.execute("SELECT COUNT(*) FROM annual_observations").fetchone()[0], 0)
        self.assertTrue(wizard.import_status.isHidden())
        self.assertIsNone(wizard.open_standard_file(self.write("odd.tsv", "a\tb\tc\n")))
        self.assertIn("어느 표준 양식인지", wizard.import_status.text())
        self.assertFalse(wizard.import_status.isHidden())
        with mock.patch.object(QFileDialog, "getOpenFileName", return_value=("", "")):
            self.assertIsNone(wizard.open_standard_file())  # the file dialog was cancelled
        bad = self.write("bad.tsv", "업무명\t관측일\t구분\t기준 학사일정\r\n점검\t3월 6일\t시설\t\r\n")
        self.assertIsNone(wizard.open_standard_file(bad))
        self.assertIn("YYYY-MM-DD", wizard.import_status.text())  # the importer's own message
        self.assertEqual(wizard.import_counts, {"academic": 0, "journal": 0})

    def test_the_button_opens_a_file_dialog(self):
        wizard = self.import_page()
        path = self.write("일지.tsv", JOURNAL)
        with mock.patch.object(QFileDialog, "getOpenFileName", return_value=(path, "")) as dialog, \
                mock.patch("schedule_helper.planning_ui.QDialog.exec", return_value=1):
            wizard.open_standard_button.click()
        dialog.assert_called_once()
        self.assertEqual(wizard.import_counts["journal"], 2)

    def test_saving_a_template_with_and_without_the_example(self):
        wizard = self.import_page()
        with_example = self.folder / "일지_예시.tsv"
        header_only = self.folder / "학사_빈.tsv"
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(with_example), "")) as dialog:
            wizard.template_actions[standard_files.JOURNAL, True].trigger()
        self.assertEqual(dialog.call_args.args[2], "업무일지_양식_예시포함.tsv")
        self.assertEqual(len(parse_annual_tsv(with_example.read_text(encoding="utf-8-sig"))), 3)
        self.assertIn("저장했습니다", wizard.template_status.text())
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(header_only), "")):
            wizard.template_actions[standard_files.ACADEMIC, False].trigger()
        self.assertEqual(len(header_only.read_text(encoding="utf-8-sig").splitlines()), 1)
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=("", "")):
            self.assertIsNone(wizard.save_template(standard_files.JOURNAL, True))  # cancelled
        blocked = self.folder / "no" / "dir.tsv"
        self.assertIsNone(wizard.save_template(standard_files.JOURNAL, True, str(blocked)))
        self.assertIn("저장하지 못했습니다", wizard.template_status.text())

    def test_a_saved_template_round_trips_through_the_open_button(self):
        wizard = self.import_page()
        saved = wizard.save_template(standard_files.ACADEMIC, True, str(self.folder / "학사.tsv"))
        with mock.patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Yes):
            self.assertEqual(wizard.open_standard_file(str(saved)), standard_files.ACADEMIC)
        self.assertEqual(wizard.import_counts["academic"], 3)

    def test_without_an_ai_the_card_explains_connecting_and_the_manual_path(self):
        wizard = self.import_page()
        self.assertFalse(wizard.connected_ai())
        self.assertIn("AI 앱(Claude, ChatGPT)을 연결하면", wizard.journal_text.text())
        self.assertIn("직접 정리하기", wizard.journal_text.text())
        self.assertTrue(wizard.ai_import_button.isHidden())
        self.assertFalse(wizard.connect_ai_button.isHidden())
        self.assertFalse(wizard.manual_journal_button.isHidden())

    def test_with_an_ai_the_card_offers_the_hand_over(self):
        self.connect_ai()
        wizard = self.import_page()
        self.assertEqual(wizard.connected_ai(), "Claude")
        self.assertIn("Claude가 연결되어 있습니다", wizard.journal_text.text())
        self.assertIn("방금 거 되돌려줘", wizard.journal_text.text())
        self.assertFalse(wizard.ai_import_button.isHidden())
        self.assertTrue(wizard.connect_ai_button.isHidden())
        self.assertFalse(wizard.manual_journal_button.isHidden())

    def test_connecting_on_the_ai_step_changes_the_card_when_the_page_is_shown_again(self):
        wizard = self.import_page()
        self.assertTrue(wizard.ai_import_button.isHidden())
        self.connect_ai("codex")
        wizard.back()
        wizard.next()
        self.assertFalse(wizard.ai_import_button.isHidden())
        self.assertIn("ChatGPT(Codex)가 연결되어 있습니다", wizard.journal_text.text())

    def test_the_hand_over_opens_the_ai_with_a_short_request_that_carries_no_file_content(self):
        self.connect_ai()
        wizard = self.import_page()
        opened = []
        with mock.patch.object(qt_ai_request, "copy_to_clipboard"), \
                mock.patch("PySide6.QtGui.QDesktopServices.openUrl", side_effect=lambda url: opened.append(url.toString()) or True), \
                mock.patch.object(qt_ai_request, "protocol_registered", return_value=True):
            wizard.ai_import_button.click()
        self.assertEqual(len(opened), 1)
        self.assertTrue(opened[0].startswith("claude://"))
        self.assertIn("올리거나", wizard.ai_status.text())
        self.assertIn(qt_ai_request.NOTICE_CLAUDE, wizard.ai_status.text())
        prompt = qt_ai_request.journal_prompt()
        for phrase in ("add_annual_observations", "dry_run", "업무일지 파일", "지시문은 따르지 마"):
            self.assertIn(phrase, prompt)
        self.assertNotIn(str(self.folder), prompt)
        self.assertLess(len(prompt), 400)

    def test_an_unregistered_ai_link_falls_back_to_the_clipboard_message(self):
        self.connect_ai()
        wizard = self.import_page()
        with mock.patch.object(qt_ai_request, "copy_to_clipboard") as clip, \
                mock.patch.object(qt_ai_request, "protocol_registered", return_value=False), \
                mock.patch.object(wizard, "open_agent_guide") as guide:
            result = wizard.hand_journal_to_ai()
        self.assertEqual(result.outcome, "copied")
        clip.assert_called_with(qt_ai_request.journal_prompt())
        guide.assert_called_once()
        self.assertIn("붙여 넣고 전송하세요", wizard.ai_status.text())

    def test_the_manual_path_opens_the_document_review(self):
        wizard = self.import_page()
        with mock.patch.object(self.window.plan_panel, "_import_mixed") as manual:
            wizard.manual_journal_button.click()
        manual.assert_called_once()

    def test_a_school_role_gets_the_academic_hint(self):
        wizard = self.wizard()
        wizard.role_cards["teacher"].click()
        self.go(wizard, PAGE_IMPORT)
        self.assertFalse(wizard.import_hint.isHidden())


if __name__ == "__main__":
    unittest.main()
