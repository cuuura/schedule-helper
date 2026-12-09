"""RC59: AI connection page and wizard defects of the 2026-12-09 UI audit (UA-10, 13, 13a, 15)."""
import os
import re
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).parent))
try:
    from PySide6.QtCore import QEvent, QSize, Qt
    from PySide6.QtGui import QAction, QContextMenuEvent
    from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton, QWizard
except ImportError:
    QApplication = None

from test_qt_agent_connection import Base, MemStore

ROOT = Path(__file__).resolve().parent.parent
JARGON = ("config.toml", "종료 코드", "오류 코드", "0x8A", "TOML", "MCP 서버", "mcpb", "claude mcp", "winget", "codex 명령")


def visible_texts(widget):
    texts = [label.text() for label in widget.findChildren(QLabel) if label.isVisibleTo(widget)]
    texts += [button.text() for button in widget.findChildren(QPushButton) if button.isVisibleTo(widget)]
    return "\n".join(texts)


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class CardStateTests(Base):
    """UA-13: a card never offers 연결 해제 for something that is not connected."""

    def test_stale_card_says_it_needs_registering_again_and_offers_to_erase_the_old_entry(self):
        page, _, _ = self.page(self.det(claude=dict(installed=True, registered=True, stale=True)))
        card = page.cards[self.m.CLAUDE]
        self.assertEqual(card.chip.text(), "다시 등록 필요")
        self.assertEqual(card.primary.text(), "다시 등록")
        self.assertTrue(card.primary.isVisibleTo(page))
        self.assertTrue(card.disconnect_button.isVisibleTo(page))
        self.assertEqual(card.disconnect_button.text(), "등록 지우기")
        self.assertNotIn("연결 안 됨", card.chip.text())
        self.assertEqual(page.status_summary(), "다시 등록 필요")

    def test_not_registered_card_has_no_disconnect(self):
        page, _, _ = self.page(self.det(claude=dict(installed=True), codex=dict(installed=True, logged_in=True)))
        for card in page.cards.values():
            self.assertEqual(card.chip.text(), "연결 안 됨")
            self.assertFalse(card.disconnect_button.isVisibleTo(page))
            self.assertFalse(card.reregister.isVisibleTo(page))

    def test_connected_card_keeps_the_plain_disconnect(self):
        page, _, _ = self.page(self.det(claude=dict(installed=True, registered=True)))
        card = page.cards[self.m.CLAUDE]
        self.assertEqual(card.disconnect_button.text(), "연결 해제")
        card.disconnect_button.click()
        self.assertIn("연결을 해제", card.confirm_text.text())


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class ApprovalPlacementTests(Base):
    """UA-13a: the approval choice belongs to the ChatGPT(Codex) card."""

    def test_choice_lives_in_the_codex_card_with_a_clear_title(self):
        page, _, _ = self.page(self.det(claude=dict(installed=True, registered=True),
                                        codex=dict(installed=True, logged_in=True)))
        codex = page.cards[self.m.CODEX]
        self.assertTrue(codex.extra.isAncestorOf(page.approve_button))
        self.assertTrue(codex.extra.isVisibleTo(page))
        self.assertIn("ChatGPT(Codex)가 업무를 바꿀 때 묻기", visible_texts(codex))
        self.assertNotIn("AI가 바꿀 때", visible_texts(page))
        self.assertTrue(page.approve_button.text().startswith("✓ "))  # the selection is not colour only
        page.set_approval("prompt")
        self.assertTrue(page.prompt_button.text().startswith("✓ "))
        self.assertFalse(page.approve_button.text().startswith("✓ "))

    def test_hidden_when_codex_is_not_installed(self):
        page, _, _ = self.page(self.det(claude=dict(installed=True, registered=True)))
        self.assertFalse(page.cards[self.m.CODEX].extra.isVisibleTo(page))
        self.assertNotIn("묻기", visible_texts(page))
        self.assertNotIn("AI가 바꿀 때", visible_texts(page))

    def test_guide_button_is_called_연결_안내(self):
        page, _, _ = self.page()
        self.assertEqual(page.guide_button.text(), "연결 안내")


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class WizardFitTests(Base):
    """UA-10: the wizard fits the available area; the step bar and the bottom buttons stay in view."""

    def tearDown(self):
        from schedule_helper import window_fit
        window_fit.AVAILABLE_OVERRIDE = None

    def test_wizard_fits_910x512(self):
        from schedule_helper import window_fit
        window_fit.AVAILABLE_OVERRIDE = QSize(910, 512)
        det = self.det(codex=dict(installed=True, logged_in=True))
        wiz, _, _ = self.wizard("codex", detection=det)
        wiz.register_rows[0].set_state("failed", "설정 파일을 읽을 수 없습니다")
        wiz._register_action(3)  # the tallest page: manual registration with the code box
        wiz.show()
        self.app.processEvents()
        self.assertLessEqual(wiz.height(), 512 - 40)
        self.assertLessEqual(wiz.width(), 910 - 14)
        rect = wiz.rect()
        for widget in (wiz.stepbar, wiz.later_button, wiz.report_button):
            top_left = widget.mapTo(wiz, widget.rect().topLeft())
            bottom_right = widget.mapTo(wiz, widget.rect().bottomRight())
            self.assertTrue(rect.contains(top_left) and rect.contains(bottom_right), widget.objectName())
        body = wiz.stack.parentWidget().parentWidget()  # the scroll area's viewport holds the stack
        self.assertGreater(body.height(), 80)

    def test_every_step_is_no_taller_than_the_area(self):
        from schedule_helper import window_fit
        window_fit.AVAILABLE_OVERRIDE = QSize(910, 512)
        for target in (self.m.CLAUDE, self.m.CODEX):
            wiz, _, _ = self.wizard(target, detection=self.det(claude=dict(installed=True), codex=dict(installed=True, logged_in=True)))
            wiz.show()
            for step in (self.m.STEP_INSTALL, self.m.STEP_LOGIN, self.m.STEP_REGISTER, self.m.STEP_VERIFY, self.m.STEP_USAGE):
                wiz._goto(step)
                self.app.processEvents()
                self.assertLessEqual(wiz.height(), 472, (target, step))

    def test_roomy_screen_keeps_the_designed_size(self):
        from schedule_helper import window_fit
        window_fit.AVAILABLE_OVERRIDE = QSize(1920, 1040)
        wiz, _, _ = self.wizard()
        self.assertEqual((wiz.width(), wiz.height()), (680, 640))


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class PlainFailureTests(Base):
    """UA-15: what happened and what to do in plain Korean; technical text only under 자세히 and in the report."""

    def test_install_failure_hides_the_code_behind_details(self):
        m, reg = self.m, self.reg
        backend = m.PreviewBackend(self.det())
        backend.install_results = [reg.InstallResult(False, -1978335215, ""), reg.InstallResult(False, None, "", timed_out=True)]
        wiz, _, _ = self.wizard(backend=backend)
        wiz.show()
        row = wiz.install_rows[0]
        shown = visible_texts(wiz)
        for word in JARGON:
            self.assertNotIn(word, shown, word)
        self.assertTrue(row.more.isVisibleTo(wiz))
        self.assertFalse(row.detail.isVisibleTo(wiz))
        row.more.click()
        self.assertIn("0x8A150011", row.detail.text())
        self.assertTrue(row.detail.isVisibleTo(wiz))
        self.assertIn("0x8A150011", " ".join(str(c) for c in backend.log_lines))  # reaches the problem report

    def test_register_failure_and_manual_guides_use_plain_words(self):
        m, reg = self.m, self.reg
        det = self.det(codex=dict(installed=True, logged_in=True))
        backend = m.PreviewBackend(det)
        backend.register_results = [reg.RegResult(False, "codex_toml", "설정 파일을 읽을 수 없습니다", detail="C:\\x\\config.toml: denied"),
                                    reg.RegResult(False, "codex_command", "ChatGPT 앱의 자동 등록이 끝나지 않았습니다", detail="종료 코드 1: boom")]
        wiz, _, _ = self.wizard("codex", backend=backend)
        wiz.show()
        wiz.register_rows[0].button.click()
        wiz.register_rows[1].button.click()
        for word in JARGON:
            self.assertNotIn(word, visible_texts(wiz), word)
        self.assertIn("종료 코드 1", wiz.register_rows[1].detail.text())
        wiz.register_rows[2].button.click()
        self.assertNotIn("MCP 서버", visible_texts(wiz.guide_box))
        wiz.register_rows[3].button.click()
        self.assertNotIn("MCP 서버", visible_texts(wiz.guide_box))
        self.assertNotIn("config.toml", visible_texts(wiz.guide_box))

    def test_row_texts_are_free_of_jargon(self):
        for target in (self.m.CLAUDE, self.m.CODEX, self.m.CLAUDE_CODE):
            for spec in self.m._install_specs(target) + self.m._register_specs(target):
                for field in ("title", "sub"):
                    for word in JARGON:
                        self.assertNotIn(word, spec[field], (target, spec["title"], word))

    def test_real_registration_messages_are_plain(self):
        text = (ROOT / "schedule_helper" / "agent_registration.py").read_text(encoding="utf-8")
        for line in re.findall(r'_fail\(method, f?"([^"]+)"', text):
            for word in ("종료 코드", "명령이", "codex 실행"):
                self.assertNotIn(word, line)

    def test_code_box_fits_its_text(self):
        det = self.det(codex=dict(installed=True, logged_in=True))
        wiz, _, _ = self.wizard("codex", detection=det)
        wiz._register_action(3)
        from PySide6.QtWidgets import QPlainTextEdit
        box = wiz.guide_box.findChild(QPlainTextEdit)
        self.assertEqual(box.verticalScrollBarPolicy(), Qt.ScrollBarPolicy.ScrollBarAlwaysOff)


if __name__ == "__main__":
    unittest.main()
