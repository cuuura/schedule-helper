"""M5 (docs/qa/MCP-CLEANUP.md): the app-run Claude/Codex analysis engine is gone and nothing refers to it any more."""
import ast
from pathlib import Path
import sys
from unittest import TestCase
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
DELETED = (
    "claude", "codex", "ai_cli", "codex_registration", "codex_login", "background_analysis", "ai_trace", "ai_diagnostics",
    "ai_selection", "subscription_probe", "registration_probe", "transmission", "capture_ocr", "sample_replay",
    "quality_runner", "field_quality", "historical_log", "command_contract", "workspace_habit_commands",
)
SOURCES = [*sorted((ROOT / "schedule_helper").glob("*.py")), *sorted((ROOT / "windows_python").glob("*.py")),
           ROOT / "schedule_helper_app.py"]


def imported_names(path):
    """Every module name a file imports, relative imports resolved against the schedule_helper package."""
    names = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                base = "schedule_helper" + ("." + base if base else "")
            names.append(base)
            names.extend(f"{base}.{alias.name}" for alias in node.names)
    return names


class DeletedEngineTests(TestCase):
    def test_deleted_modules_are_gone_from_the_package_and_the_repository_root(self):
        for name in DELETED:
            with self.subTest(module=name):
                self.assertFalse((ROOT / "schedule_helper" / f"{name}.py").exists())
        self.assertFalse((ROOT / "subscription_probe.py").exists())
        self.assertFalse((ROOT / "windows_python" / "live_registration_acceptance.py").exists())

    def test_no_module_imports_a_deleted_module(self):
        deleted = {f"schedule_helper.{name}" for name in DELETED} | {"subscription_probe"}
        for path in SOURCES:
            with self.subTest(path=path.name):
                self.assertFalse([name for name in imported_names(path) if name in deleted], path.name)

    def test_every_remaining_module_still_imports(self):
        import importlib
        import pkgutil

        import schedule_helper

        for module in pkgutil.iter_modules(schedule_helper.__path__):
            with self.subTest(module=module.name):
                importlib.import_module(f"schedule_helper.{module.name}")


class EntryPointTests(TestCase):
    def dispatch(self, argv, target, name):
        import schedule_helper_app

        with patch.object(sys, "argv", ["ScheduleHelper.exe", *argv]), patch(target, return_value=41, create=False) as main:
            self.assertEqual(schedule_helper_app.run(), 41, name)
        return main

    def test_mcp_server_entry(self):
        main = self.dispatch(["--mcp", "--db", "x.db"], "schedule_helper.mcp_server.main", "--mcp")
        main.assert_called_once_with(["--db", "x.db"])

    def test_uninstaller_entry(self):
        self.dispatch(["--mcp-unregister"], "schedule_helper.agent_registration.main_unregister", "--mcp-unregister")

    def test_local_document_workers(self):
        self.dispatch(["--local-pdf-worker"], "schedule_helper._pdf_worker.main", "--local-pdf-worker")
        main = self.dispatch(["--local-document-worker", "job.json"], "schedule_helper._pdf_worker.main", "--local-document-worker")
        main.assert_called_once_with("job.json")

    def test_removed_cli_flags_no_longer_have_their_own_entry(self):
        for flag in ("--subscription-check", "--quality-capture"):
            with self.subTest(flag=flag):
                self.dispatch([flag], "schedule_helper.desktop.main", flag)
