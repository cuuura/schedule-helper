"""Guard: every literal UI Automation name and AutomationId in packaged_ui_smoke.ps1 still exists in the product.

The packaged smoke needs the built EXE and a real desktop, so it cannot run in the regression suite. This test parses
the script statically and checks that
  * each literal Name looked up with Find-/Wait-/Press-Control, Get-/Wait-Window, Read-Chat (and the Name regex of the
    *ById helpers) occurs verbatim in schedule_helper/*.py, unless it is on the commented allowlist below;
  * each AutomationId used with the *ById helpers, Open-Section and Open-SettingsCategory is set as an objectName.

What it cannot catch: a string that exists in source but is not visible at the moment the script looks for it (hidden tab
bar, collapsed section, another settings category, compact navigation) and a wrong ControlType. Tab titles are the known
case: the 업무 기록 page has a single page and hides its tab bar, so no tab-item lookup is allowed at all.
"""
import os
import re
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
SMOKE = ROOT / "windows_python" / "packaged_ui_smoke.ps1"
SOURCE_DIR = ROOT / "schedule_helper"

# Names that cannot be found as a literal in schedule_helper/*.py. Every entry needs a reason.
ALLOWED_NAMES = {
    "": "empty name means 'any control of this type' (the only Edit of the dialog)",
    "초기화 시험 구분": "category seeded by windows_python/verify_workspace_reset.py, not product text",
    "합성 시설점검": "task title typed by the script itself (direct registration), not product text",
    "두 페이지를 한 공문으로 등록": "memo text typed by the script",
    "교육자료 배부 대상은 2학년입니다": "original text typed by the script",
    "원본 보관됨 · 캡처 2장": "' · '.join(['원본 보관됨', '캡처 2장']) in qt_input (checked separately below)",
    "원본 캡처 1": "f'원본 캡처 {idx}' in qt_input (checked separately below)",
    "원본 캡처 2": "f'원본 캡처 {idx}' in qt_input (checked separately below)",
    "미처리 자료함, 1건": "f'{name}, {count}건' in qt_navigation._update_names (checked separately below)",
    "원본 캡처 $Number": "f'원본 캡처 {idx}' in qt_input (checked separately below)",
}

# Tab titles of pages whose tab bar is hidden (PlanningPanel.select_section: 업무 기록 has one page).
HIDDEN_TAB_TITLES = ("검색·기록·보고",)

LOOKUP_CALL = re.compile(r"(?:Find|Wait|Press)-Control\s+\$\w+\s+(?P<name>'(?:[^']|'')*'|\"[^\"]*\")(?P<rest>[^\r\n]*)")
WINDOW_CALL = re.compile(r"(?:Get|Wait)-Window\s+(?P<name>'[^']*')")
BY_ID_CALL = re.compile(r"(?:Find|Wait|Press)-ControlById\s+\$\w+\s+(?P<id>'[^']*'|\"[^\"]*\")(?P<rest>[^\r\n]*)")
SECTION_CALL = re.compile(r"Open-Section\s+\$\w+\s+(?P<id>'[^']*')\s+(?P<name>'[^']*')(?:\s+(?P<regex>'[^']*'))?")
CATEGORY_CALL = re.compile(r"Open-SettingsCategory\s+\$\w+\s+(?P<key>'[^']*')\s+(?P<name>'[^']*')")
QUOTED = re.compile(r"'((?:[^']|'')*)'")


def smoke_text():
    lines = SMOKE.read_text(encoding="utf-8-sig").splitlines()
    return "\n".join(line for line in lines if not line.lstrip().startswith("#"))


def unquote(token):
    return token[1:-1].replace("''", "'")


def literal_fragments(pattern):
    """Plain-text pieces of a literal or regex name: anchors and escapes removed, split at regex syntax."""
    text = re.sub(r"\\([.\-·()])", r"\1", pattern.removeprefix("^").removesuffix("$"))
    text = re.sub(r"\{\d+(?:,\d*)?\}", "", text)
    pieces = re.split(r"\[[^\]]*\]|\\[a-zA-Z][*+?]?|[*+?|]", text)
    return [piece.strip() for piece in pieces if re.search(r"[가-힣A-Za-z]", piece)]


def product_source():
    return "\n".join(path.read_text(encoding="utf-8") for path in sorted(SOURCE_DIR.glob("*.py")))


def object_name_patterns(source):
    """Every string that product code can use as an objectName: literals and f-string templates."""
    literals = set(re.findall(r"""["']([A-Za-z][\w]*(?:\.[\w]+)+)["']""", source))
    templates = [re.compile("^" + re.sub(r"\\\{[^}]*\\\}", r"[\\w]+", re.escape(text)) + "$")
                 for text in re.findall(r"""f["']([A-Za-z][\w.]*\{[^"']*\}[\w.{}]*)["']""", source)]
    return literals, templates


class PackagedSmokeStringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = smoke_text()
        cls.source = product_source()

    def names(self):
        found = []
        for match in LOOKUP_CALL.finditer(self.text):
            found.append(("Control", unquote(match["name"])))
        for pattern in (WINDOW_CALL,):
            found += [("Window/Chat", unquote(m["name"])) for m in pattern.finditer(self.text)]
        for match in BY_ID_CALL.finditer(self.text):
            # Syntax: <id> <ControlType variable> [<Name regex>]; the regex is the quoted token right after the type.
            regex = re.match(r"\s*\$\w+\s+('(?:[^']|'')*')", match["rest"])
            if regex:
                found.append(("NameRegex", unquote(regex.group(1))))
        for match in SECTION_CALL.finditer(self.text):
            found.append(("Section", unquote(match["name"])))
            if match["regex"]:
                found.append(("NameRegex", unquote(match["regex"])))
        for match in CATEGORY_CALL.finditer(self.text):
            found.append(("Category", unquote(match["name"])))
        return found

    def test_the_parser_finds_the_expected_calls(self):
        names = {name for _, name in self.names()}
        for expected in ("근무 종료 시각", "^AI 연결 안 됨$", "^입력함에 보관$", "^직접 등록하려면",
                         "업무 기록", "^업무 기록 보기$", "문제 해결", "AI 연결", "업무 습관"):
            self.assertIn(expected, names)
        self.assertGreater(len(names), 25)
        self.assertGreater(len(BY_ID_CALL.findall(self.text)), 8)

    def test_every_literal_name_exists_in_product_source(self):
        missing = []
        for kind, name in self.names():
            if name in ALLOWED_NAMES or (kind != "NameRegex" and name.startswith("^") and name.removeprefix("^") in ALLOWED_NAMES):
                continue
            fragments = literal_fragments(name)
            for fragment in fragments:
                if fragment not in self.source and fragment not in ALLOWED_NAMES:
                    missing.append((kind, name, fragment))
        self.assertEqual(missing, [], "UI Automation name no longer present in schedule_helper/*.py")

    def test_dynamic_names_still_have_their_producers(self):
        self.assertIn('f"{name}, {count}건"', self.source)
        self.assertIn('f"원본 캡처 {idx}"', self.source)
        self.assertIn('" · ".join(["원본 보관됨", *amounts])', self.source)
        self.assertIn('f"{self.view_month.year}년 {self.view_month.month}월"', self.source)
        for name in ("미처리 자료함, 1건", "원본 캡처 $Number"):
            self.assertIn(name, ALLOWED_NAMES)

    def test_the_script_no_longer_drives_any_ai_surface(self):
        """M4 removed chat, analysis and the engine settings; the packaged smoke must not look for them (no live Codex scenario)."""
        for gone in ("masthead.chat", "Ask-Chat", "Read-Chat", "CodexPeriod", "AllowSyntheticTransmission",
                     "Claude Code로", "Codex로", "quick.chat", "ai.useCodex", "ai.claudeCheck"):
            used = [line for line in self.text.splitlines() if gone in line and "throw" not in line and "foreach" not in line
                    and "removed" not in line]
            self.assertEqual(used, [], gone)
        for workflow in (ROOT / ".github" / "workflows").glob("*.yml"):
            body = workflow.read_text(encoding="utf-8")
            self.assertNotIn("-Scenario CodexPeriod", body)
            self.assertNotIn("subscription_smoke", body)

    def test_allowlist_entries_are_actually_used(self):
        used = {name.removeprefix("^").removesuffix("$") for name in re.findall(r"'([^']*)'", self.text)}
        used |= {name.removeprefix("^").removesuffix("$") for _, name in self.names()} | {"원본 캡처 $Number"}
        stale = [name for name in ALLOWED_NAMES if name not in used]
        self.assertEqual(stale, [])

    def test_every_automation_id_is_an_object_name(self):
        from ui_ids import NAV, SETTINGS_CATEGORIES

        literals, templates = object_name_patterns(self.source)
        ids = [unquote(m["id"]) for m in BY_ID_CALL.finditer(self.text)]
        ids += [unquote(m["id"]) for m in SECTION_CALL.finditer(self.text)]
        ids += [f"settingsCat.{unquote(m['key'])}" for m in CATEGORY_CALL.finditer(self.text)]
        ids += ["records.kind", "nav.group.view", "nav.group.plan"]  # the script builds "nav.group.$group" at run time
        ids = [identifier for identifier in ids if "$" not in identifier]
        self.assertGreater(len(set(ids)), 15)
        unknown = []
        for identifier in sorted(set(ids)):
            known = identifier in literals or any(template.match(identifier) for template in templates)
            if identifier.startswith("nav.") and not identifier.startswith("nav.group."):
                known = known and identifier.removeprefix("nav.") in NAV
            if identifier.startswith("settingsCat."):
                known = known and identifier.removeprefix("settingsCat.") in SETTINGS_CATEGORIES
            if not known:
                unknown.append(identifier)
        self.assertEqual(unknown, [], "AutomationId is not an objectName in schedule_helper")
        self.assertRegex(self.source, r'record_kind\.setObjectName\("records\.kind"\)')
        # Open-Section's own key tables (group menus) must list real navigation keys.
        for key in re.findall(r"'(\w+)'", " ".join(re.findall(r"@\(([^)]*)\)", self.text.split("function Open-Section")[1].split("}")[0]))):
            self.assertIn(key, NAV)

    def test_quick_input_and_title_controls_the_smoke_presses_exist_and_are_enabled(self):
        """UI Automation lookups in the smoke skip disabled controls, so only enabled ones may be pressed or awaited."""
        import tempfile

        from PySide6.QtWidgets import QApplication
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.qt_input import QuickInput

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder, DesktopStore(Path(folder) / "q.sqlite3") as store:
            store.create_source("공문 원문")
            dialog = QuickInput(store, source_id=1)
            dialog.show()
            app.processEvents()
            try:
                self.assertEqual(dialog.store_button.objectName(), "quick.submit")
                self.assertEqual(dialog.store_button.text(), "입력함에 보관")
                self.assertTrue(dialog.store_button.isEnabled())
                self.assertEqual(dialog.typed.objectName(), "quick.originalInput")
                self.assertEqual(dialog.typed.accessibleName(), "직접 입력할 원문")
                self.assertEqual(dialog.memo.accessibleName(), "자료 메모")
                self.assertEqual(dialog.original.accessibleName(), "보관할 원문")
                self.assertTrue(dialog.memo.isVisibleTo(dialog), "an opened inbox item starts with 자세히 expanded")
            finally:
                dialog.close()
                dialog.deleteLater()
            # A new input starts compact: the memo is behind 자세히 (objectName quick.details), which the smoke presses
            # only while the memo is hidden (Open-QuickDetails), and Ctrl+Enter keeps the source (Enter sends to the AI).
            fresh = QuickInput(store)
            fresh.show()
            app.processEvents()
            try:
                self.assertEqual(fresh.details_button.objectName(), "quick.details")
                self.assertTrue(fresh.details_button.accessibleName().startswith("자세히"))
                self.assertFalse(fresh.memo.isVisibleTo(fresh))
                fresh.details_button.click()
                app.processEvents()
                self.assertTrue(fresh.memo.isVisibleTo(fresh))
                self.assertEqual(fresh.details_button.accessibleName()[:3], "자세히")
            finally:
                fresh.close()
                fresh.deleteLater()
        self.assertIn("^{ENTER}", self.text)
        self.assertIn("Open-QuickDetails", self.text)

    def test_open_section_menu_order_matches_the_navigation_groups(self):
        from schedule_helper.desktop import NAV_KEYS
        from schedule_helper.qt_navigation import PLAN_SECTIONS, VIEW_SECTIONS

        body = self.text.split("function Open-Section")[1].split("\n}")[0]
        groups = dict(re.findall(r"(view|plan) = @\(([^)]*)\)", body))
        for group, sections in (("view", VIEW_SECTIONS), ("plan", PLAN_SECTIONS)):
            self.assertEqual(re.findall(r"'(\w+)'", groups[group]), [NAV_KEYS[name] for name in sections], group)

    def test_smoke_never_looks_for_tab_items(self):
        """A single-page section hides its tab bar, so a tab-item lookup there can never succeed (rc19 CI failure)."""
        for match in LOOKUP_CALL.finditer(self.text):
            name = unquote(match["name"])
            self.assertNotIn(name, HIDDEN_TAB_TITLES, match.group(0))
            self.assertNotRegex(match["rest"], r"\$tab\b", match.group(0))
        self.assertNotIn("TabItem", self.text.replace("$tab = [System.Windows.Automation.ControlType]::TabItem", ""))

    def test_the_hidden_tab_titles_belong_to_a_page_without_a_tab_bar(self):
        from PySide6.QtWidgets import QApplication
        from tempfile import TemporaryDirectory
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.planning_ui import PlanningPanel

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as directory:
            store = DesktopStore(Path(directory) / "tabs.db")
            try:
                panel = PlanningPanel(store, lambda: None)
                titles = [panel.tabs.tabText(i) for i in range(panel.tabs.count())]
                for title in HIDDEN_TAB_TITLES:
                    self.assertIn(title, titles)
                panel.select_section("업무 기록")
                self.assertTrue(panel.tabs.tabBar().isHidden())
                panel.deleteLater()
            finally:
                store.close()
        del app

    def test_guard_would_have_caught_the_rc19_expectation(self):
        old = "[void](Wait-Control $window '검색·기록·보고' $tab)"
        match = LOOKUP_CALL.search(old)
        self.assertIsNotNone(match)
        self.assertIn(unquote(match["name"]), HIDDEN_TAB_TITLES)
        self.assertRegex(match["rest"], r"\$tab\b")
        removed = self.source.replace("검색·기록·보고", "")
        self.assertNotIn("검색·기록·보고", removed)  # a removed title also fails test_every_literal_name_exists_in_product_source


    def test_package_smoke_window_titles_exist_in_product_source(self):
        """windows_python/package_smoke.py waits for exact window titles (RC50 failed on a renamed first-run title)."""
        script = (ROOT / "windows_python" / "package_smoke.py").read_text(encoding="utf-8")
        titles = re.findall(r"wait_for_window\(\w+,\s*\"([^\"]+)\"\)", script)
        titles += re.findall(r"^FIRST_RUN_TITLE = \"([^\"]+)\"", script, re.M)  # LEGACY_FIRST_RUN_TITLE is 0.8.5 text
        self.assertIn("첫 실행 · 시작 안내", titles)
        for title in titles:
            self.assertIn(title, self.source, f"package_smoke.py waits for a window title the product no longer has: {title}")


if __name__ == "__main__":
    unittest.main()
