"""SN-00 guard: settings and navigation controls are located by stable identifiers, not visible text or tab index.

Visible wording and tab order are expected to change in the settings/navigation redesign. Tests, the snapshot
helper and the packaged UI smoke script must therefore use ``objectName`` values (see ``tests/ui_ids.py``).
Assertions that check user-facing wording on purpose (``assertIn("...", label.text())``) are not lookups and are
not flagged.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Visible strings from docs/qa/SETTINGS-NAV-REDESIGN.md SN-00 / docs/ux/settings-nav/README.md section 8, plus the
# other settings and navigation captions the tests used to search for.
VISIBLE = (
    "AI 연결·등록", "세부 설정", "업무 구분·습관", "검색·기록·보고", "직접 등록", "업무 데이터 초기화…",
    "상시 패널 세부 설정", "＋  빠른 입력", "원본 사본 정리 다시 시도", "구분 추가…", "패널 설정 저장",
    "조용하게", "일반적으로", "AI 대화", "이 화면 기본값으로", "되돌리기",
)
LOOKUP = re.compile(r"\.(?:text|title|windowTitle)\(\)\s*==|tabText\(")
INDEX = re.compile(
    r"settings_page\.(?:setCurrentIndex|currentIndex|tabText|widget)\(|"
    r"plan_panel\.tabs\.(?:setCurrentIndex|currentIndex)\(|panel\.tabs\.(?:setCurrentIndex|currentIndex)\(|"
    r"\.links\[")
PS_LOOKUP = re.compile(r"(?:Press|Wait|Find)-Control\s")
PS_VISIBLE = ("세부 설정", "업무 데이터 초기화…", "AI 대화", "Codex 사용", "Claude Code 사용", "Codex 연결 확인",
              "Claude 진단 도구…", "합성 공문 등록 시험…", "빠른 입력")
PS_NAVIGATION = re.compile(r"(?:Press|Wait|Find)-Control\s.*\$navigation")


def python_violations(path, text):
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        if LOOKUP.search(line) and any(caption in line for caption in VISIBLE):
            found.append(f"{path}:{number}: control found by visible text: {line.strip()}")
        if INDEX.search(line):
            found.append(f"{path}:{number}: settings/plan/navigation found by tab index or links[]: {line.strip()}")
    return found


def powershell_violations(path, text):
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        if PS_NAVIGATION.search(line) or (PS_LOOKUP.search(line) and any(f"'{caption}" in line for caption in PS_VISIBLE)):
            found.append(f"{path}:{number}: UI Automation lookup by Name instead of AutomationId: {line.strip()}")
    return found


class UiIdentifierGuardTests(unittest.TestCase):
    def test_guard_recognises_old_lookups(self):
        self.assertTrue(python_violations("x", 'next(b for b in p.findChildren(QPushButton) if b.text() == "세부 설정")'))
        self.assertTrue(python_violations("x", 'self.assertEqual(window.settings_page.tabText(1), "AI 연결·등록")'))
        self.assertTrue(python_violations("x", 'window.settings_page.setCurrentIndex(1)'))
        self.assertTrue(python_violations("x", 'window.links["설정"].trigger()'))
        self.assertFalse(python_violations("x", 'self.assertIn("AI 연결·등록", dialog.guidance.text())'))
        self.assertTrue(powershell_violations("x", "Press-Control $window '설정' $navigation"))
        self.assertTrue(powershell_violations("x", "Press-Control $window 'AI 대화' $button"))
        self.assertFalse(powershell_violations("x", "Press-ControlById $window 'masthead.chat' $button '^AI 대화$'"))

    def test_tests_and_snapshot_helper_use_identifiers(self):
        sources = [*sorted((ROOT / "tests").glob("*.py")), ROOT / "schedule_helper" / "_advanced_snapshot.py"]
        found = []
        for path in sources:
            if path.name in (Path(__file__).name, "test_ui_identifiers.py"):  # the latter pins id -> visible text
                continue
            found += python_violations(path.relative_to(ROOT), path.read_text(encoding="utf-8"))
        self.assertEqual(found, [])

    def test_packaged_smoke_script_uses_automation_ids_for_settings_and_navigation(self):
        path = ROOT / "windows_python" / "packaged_ui_smoke.ps1"
        found = powershell_violations(path.relative_to(ROOT), path.read_text(encoding="utf-8-sig"))
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
