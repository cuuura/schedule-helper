"""M2: registration of the local MCP server in Claude Desktop / Codex / Claude Code.  No real config is ever touched."""
import json
import os
import sys
import tempfile
import tomllib
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from schedule_helper import agent_registration as ar

EXE = r"C:\Program Files\ScheduleHelper\ScheduleHelper.exe"
ENTRY = (EXE, ["--mcp"])


class Isolated(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.root = root
        env = {"LOCALAPPDATA": str(root / "local"), "APPDATA": str(root / "roaming"), "USERPROFILE": str(root / "home"),
               "HOME": str(root / "home")}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("CODEX_HOME", None)
        self.json_path = root / "roaming" / "Claude" / "claude_desktop_config.json"
        self.toml_path = root / "home" / ".codex" / "config.toml"


class JsonMergeTests(Isolated):
    def test_missing_file_is_created(self):
        result = ar.register_claude_desktop_json(config=self.json_path, command_args=ENTRY)
        self.assertTrue(result.ok and result.changed)
        self.assertIsNone(result.backup_path)
        data = json.loads(self.json_path.read_text("utf-8"))
        self.assertEqual(data, {"mcpServers": {"schedule-helper": {"command": EXE, "args": ["--mcp"]}}})

    def test_preserves_other_servers_and_keys_and_backs_up(self):
        self.json_path.parent.mkdir(parents=True)
        original = {"theme": "dark", "preferences": {"a": [1, 2]}, "mcpServers": {"other": {"command": "x", "args": ["한글"]}}}
        self.json_path.write_text(json.dumps(original, ensure_ascii=False), "utf-8")
        result = ar.register_claude_desktop_json(config=self.json_path, command_args=ENTRY)
        self.assertTrue(result.ok)
        data = json.loads(self.json_path.read_text("utf-8"))
        self.assertEqual(data["theme"], "dark")
        self.assertEqual(data["preferences"], original["preferences"])
        self.assertEqual(data["mcpServers"]["other"], original["mcpServers"]["other"])
        self.assertIn("schedule-helper", data["mcpServers"])
        self.assertTrue(Path(result.backup_path).exists())
        self.assertEqual(json.loads(Path(result.backup_path).read_text("utf-8")), original)

    def test_broken_json_not_overwritten(self):
        self.json_path.parent.mkdir(parents=True)
        self.json_path.write_text('{"mcpServers": {', "utf-8")
        result = ar.register_claude_desktop_json(config=self.json_path, command_args=ENTRY)
        self.assertFalse(result.ok)
        self.assertIn("설정 파일을 읽을 수 없습니다", result.message_ko)
        self.assertEqual(self.json_path.read_text("utf-8"), '{"mcpServers": {')
        self.assertEqual(list(self.json_path.parent.glob("*.bak")), [])

    def test_wrong_shapes_are_refused(self):
        self.json_path.parent.mkdir(parents=True)
        for text in ("[1, 2]", '{"mcpServers": []}'):
            self.json_path.write_text(text, "utf-8")
            self.assertFalse(ar.register_claude_desktop_json(config=self.json_path, command_args=ENTRY).ok)
            self.assertEqual(self.json_path.read_text("utf-8"), text)

    def test_bom_file_parsed_and_written_without_bom(self):
        self.json_path.parent.mkdir(parents=True)
        self.json_path.write_bytes(b"\xef\xbb\xbf" + json.dumps({"keep": 1}).encode("utf-8"))
        result = ar.register_claude_desktop_json(config=self.json_path, command_args=ENTRY)
        self.assertTrue(result.ok)
        raw = self.json_path.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(json.loads(raw)["keep"], 1)

    def test_unchanged_registration_writes_nothing(self):
        ar.register_claude_desktop_json(config=self.json_path, command_args=ENTRY)
        stamp = self.json_path.stat().st_mtime_ns
        again = ar.register_claude_desktop_json(config=self.json_path, command_args=ENTRY)
        self.assertTrue(again.ok and not again.changed)
        self.assertEqual(self.json_path.stat().st_mtime_ns, stamp)
        self.assertEqual(list(self.json_path.parent.glob("*.bak")), [])

    def test_backups_are_pruned(self):
        self.json_path.parent.mkdir(parents=True)
        self.json_path.write_text("{}", "utf-8")
        for index in range(ar.BACKUPS_KEPT + 3):
            ar.register_claude_desktop_json(config=self.json_path, command_args=(EXE + str(index), ["--mcp"]))
        self.assertLessEqual(len(list(self.json_path.parent.glob("*.bak"))), ar.BACKUPS_KEPT)

    def test_atomic_write_keeps_original_on_failure(self):
        self.json_path.parent.mkdir(parents=True)
        self.json_path.write_text('{"a": 1}', "utf-8")
        with mock.patch.object(ar.os, "replace", side_effect=PermissionError("locked")):
            result = ar.register_claude_desktop_json(config=self.json_path, command_args=ENTRY)
        self.assertFalse(result.ok)
        self.assertEqual(self.json_path.read_text("utf-8"), '{"a": 1}')
        self.assertEqual(list(self.json_path.parent.glob("*.tmp")), [])

    def test_explicit_db_argument(self):
        command, args = ar.server_entry(r"C:\data\x.db")
        self.assertEqual(args[-2:], ["--db", r"C:\data\x.db"])
        self.assertEqual(ar.explicit_db_from_argv(["--db", "a.db"]), "a.db")
        self.assertEqual(ar.explicit_db_from_argv(["--db=b.db"]), "b.db")
        self.assertIsNone(ar.explicit_db_from_argv([]))

    def test_manual_guide_is_merged_json(self):
        self.json_path.parent.mkdir(parents=True)
        self.json_path.write_text('{"x": 1}', "utf-8")
        guide = ar.claude_desktop_manual(config=self.json_path, command_args=ENTRY)
        data = json.loads(guide.text)
        self.assertEqual(data["x"], 1)
        self.assertEqual(data["mcpServers"]["schedule-helper"]["command"], EXE)
        self.assertEqual(guide.folder, str(self.json_path.parent))


EXISTING_TOML = '''# my codex settings
model = "gpt-x"   # keep me
sandbox_mode = "workspace-write"

[mcp_servers.other]
command = "npx"
args = ["-y", "thing"]

# schedule-helper below
[mcp_servers.schedule-helper]
command = 'D:\\old\\ScheduleHelper.exe'
args = ["--mcp"]

[mcp_servers.schedule-helper.env]
FOO = "bar"

# comment for the next table
[projects.'C:\\work']
trust_level = "trusted"
'''


class TomlTests(Isolated):
    def write(self, text, eol="\n"):
        self.toml_path.parent.mkdir(parents=True, exist_ok=True)
        self.toml_path.write_bytes(text.replace("\n", eol).encode("utf-8"))

    def test_new_file(self):
        result = ar.register_codex_toml(config=self.toml_path, command_args=ENTRY)
        self.assertTrue(result.ok)
        data = tomllib.loads(self.toml_path.read_text("utf-8"))
        self.assertEqual(data["mcp_servers"]["schedule-helper"],
                         {"command": EXE, "args": ["--mcp"], "default_tools_approval_mode": "approve"})

    def test_replaces_previous_entry_with_subtables_and_keeps_rest(self):
        self.write(EXISTING_TOML)
        before = tomllib.loads(EXISTING_TOML)
        result = ar.register_codex_toml("prompt", config=self.toml_path, command_args=ENTRY)
        self.assertTrue(result.ok, result.detail)
        text = self.toml_path.read_text("utf-8")
        data = tomllib.loads(text)
        ours = data["mcp_servers"]["schedule-helper"]
        self.assertEqual(ours, {"command": EXE, "args": ["--mcp"], "default_tools_approval_mode": "prompt"})
        self.assertNotIn("FOO", text)
        self.assertEqual(data["mcp_servers"]["other"], before["mcp_servers"]["other"])
        self.assertEqual(data["projects"], before["projects"])
        self.assertEqual(data["model"], "gpt-x")
        self.assertIn("# my codex settings", text)
        self.assertIn("# keep me", text)
        self.assertIn("# comment for the next table", text)
        self.assertEqual(text.count("[mcp_servers.schedule-helper]"), 1)
        self.assertTrue(Path(result.backup_path).exists())

    def test_windows_path_escaping_round_trips(self):
        for command in (r"C:\Users\한글 사용자\App Data\ScheduleHelper.exe", 'C:\\a "quote"\\b.exe', r"\\server\share\x.exe"):
            toml_path = self.root / "t" / "config.toml"
            ar.register_codex_toml(config=toml_path, command_args=(command, ["--mcp", "--db", r"C:\d b\x.db"]))
            entry = tomllib.loads(toml_path.read_text("utf-8"))["mcp_servers"]["schedule-helper"]
            self.assertEqual(entry["command"], command)
            self.assertEqual(entry["args"], ["--mcp", "--db", r"C:\d b\x.db"])
            toml_path.unlink()

    def test_crlf_is_preserved(self):
        self.write(EXISTING_TOML, "\r\n")
        self.assertTrue(ar.register_codex_toml(config=self.toml_path, command_args=ENTRY).ok)
        raw = self.toml_path.read_bytes()
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))

    def test_broken_toml_untouched(self):
        self.write('model = "x\n[broken')
        before = self.toml_path.read_bytes()
        result = ar.register_codex_toml(config=self.toml_path, command_args=ENTRY)
        self.assertFalse(result.ok)
        self.assertEqual(self.toml_path.read_bytes(), before)

    def test_inline_form_is_refused_not_corrupted(self):
        self.write('[mcp_servers]\nschedule-helper = { command = "x" }\n')
        before = self.toml_path.read_bytes()
        result = ar.register_codex_toml(config=self.toml_path, command_args=ENTRY)
        self.assertFalse(result.ok)
        self.assertEqual(self.toml_path.read_bytes(), before)

    def test_header_lookalike_inside_multiline_string_is_not_touched(self):
        self.write('note = """\n[mcp_servers.schedule-helper]\nnot a table\n"""\n')
        self.assertTrue(ar.register_codex_toml(config=self.toml_path, command_args=ENTRY).ok)
        data = tomllib.loads(self.toml_path.read_text("utf-8"))
        self.assertIn("not a table", data["note"])

    def test_bad_approval_value(self):
        self.assertFalse(ar.register_codex_toml("always", config=self.toml_path, command_args=ENTRY).ok)

    def test_unchanged_is_noop(self):
        ar.register_codex_toml(config=self.toml_path, command_args=ENTRY)
        again = ar.register_codex_toml(config=self.toml_path, command_args=ENTRY)
        self.assertTrue(again.ok and not again.changed)

    def test_manual_block_parses(self):
        guide = ar.codex_manual(command_args=ENTRY)
        parsed = tomllib.loads(guide.text)["mcp_servers"]["schedule-helper"]
        self.assertEqual(parsed["command"], EXE)
        self.assertEqual(guide.values["이름"], "schedule-helper")


class UnregisterRepairTests(TomlTests):
    def test_unregister_removes_only_ours(self):
        self.write(EXISTING_TOML)
        self.json_path.parent.mkdir(parents=True)
        self.json_path.write_text(json.dumps({"keep": 1, "mcpServers": {"other": {"command": "x"}, "schedule-helper": {"command": "y"}}}), "utf-8")
        with mock.patch.object(ar, "find_claude_cli", return_value=None):
            results = ar.unregister_all(claude_config=self.json_path, codex_config=self.toml_path)
        self.assertTrue(all(r.ok for r in results), [r.detail for r in results])
        self.assertEqual(json.loads(self.json_path.read_text("utf-8")), {"keep": 1, "mcpServers": {"other": {"command": "x"}}})
        data = tomllib.loads(self.toml_path.read_text("utf-8"))
        self.assertNotIn("schedule-helper", data["mcp_servers"])
        self.assertIn("other", data["mcp_servers"])
        self.assertEqual(data["projects"], tomllib.loads(EXISTING_TOML)["projects"])
        self.assertIn("# comment for the next table", self.toml_path.read_text("utf-8"))

    def test_unregister_survives_broken_files(self):
        self.write("[broken")
        self.json_path.parent.mkdir(parents=True)
        self.json_path.write_text("{", "utf-8")
        with mock.patch.object(ar, "find_claude_cli", return_value=None):
            results = ar.unregister_all(claude_config=self.json_path, codex_config=self.toml_path)
        self.assertEqual([r.ok for r in results], [False, False, True])
        self.assertEqual(self.json_path.read_text("utf-8"), "{")

    def test_unregister_absent_is_ok(self):
        with mock.patch.object(ar, "find_claude_cli", return_value=None):
            results = ar.unregister_all(claude_config=self.json_path, codex_config=self.toml_path)
        self.assertTrue(all(r.ok and not r.changed for r in results))

    def test_main_unregister_always_zero(self):
        with mock.patch.object(ar, "unregister_all", side_effect=RuntimeError("boom")):
            self.assertEqual(ar.main_unregister(), 0)

    def test_repair_rewrites_moved_exe_and_keeps_db_and_approval(self):
        old = r"D:\old\ScheduleHelper.exe"
        ar.register_claude_desktop_json(config=self.json_path, command_args=(old, ["--mcp", "--db", r"C:\x.db"]))
        ar.register_codex_toml("prompt", config=self.toml_path, command_args=(old, ["--mcp"]))
        with mock.patch.object(ar, "find_claude_cli", return_value=None):
            results = ar.repair_paths(claude_config=self.json_path, codex_config=self.toml_path, command_args=ENTRY)
        self.assertEqual(len(results), 2)
        self.assertTrue(all(r.ok for r in results))
        entry = json.loads(self.json_path.read_text("utf-8"))["mcpServers"]["schedule-helper"]
        self.assertEqual(entry, {"command": EXE, "args": ["--mcp", "--db", r"C:\x.db"]})
        toml_entry = tomllib.loads(self.toml_path.read_text("utf-8"))["mcp_servers"]["schedule-helper"]
        self.assertEqual(toml_entry["command"], EXE)
        self.assertEqual(toml_entry["default_tools_approval_mode"], "prompt")

    def test_repair_leaves_current_and_absent_entries(self):
        ar.register_claude_desktop_json(config=self.json_path, command_args=ENTRY)
        with mock.patch.object(ar, "find_claude_cli", return_value=None):
            self.assertEqual(ar.repair_paths(claude_config=self.json_path, codex_config=self.toml_path, command_args=ENTRY), [])

    def test_repair_claude_code(self):
        calls = []

        def fake_run(cmd, timeout=30, env=None):
            calls.append(list(cmd))
            if cmd[1:3] == ["mcp", "get"]:
                return ar.RunResult(0, "schedule-helper:\n  Command: D:\\old\\ScheduleHelper.exe\n  Args: --mcp\n")
            return ar.RunResult(0)
        with mock.patch.object(ar, "_run", fake_run):
            results = ar.repair_paths(claude_config=self.json_path, codex_config=self.toml_path, cli="claude", command_args=ENTRY)
        self.assertEqual(len(results), 1)
        self.assertIn(["claude", "mcp", "remove", "-s", "user", "schedule-helper"], calls)
        self.assertIn(["claude", "mcp", "add", "-s", "user", "schedule-helper", "--", EXE, "--mcp"], calls)


class DetectionTests(Isolated):
    def test_claude_code_exe_is_not_claude_desktop(self):
        self.assertFalse(ar.is_claude_desktop_path(r"C:\Users\a\.local\bin\claude.exe"))
        self.assertTrue(ar.is_claude_desktop_path(r"C:\Users\a\AppData\Local\AnthropicClaude\app-1.2\claude.exe"))
        self.assertTrue(ar.is_claude_desktop_path(r"C:\Program Files\WindowsApps\Claude_1.0_x64__abc\app\claude.exe"))
        self.assertFalse(ar.is_claude_desktop_path(r"C:\Program Files\WindowsApps\Other_1.0\claude.exe"))
        self.assertFalse(ar.is_claude_desktop_path(None))

    def test_running_filters_claude_code_processes(self):
        payload = json.dumps([{"ProcessId": 1, "ExecutablePath": r"C:\Users\a\.local\bin\claude.exe"}])
        with mock.patch.object(ar, "_powershell", return_value=ar.RunResult(0, payload)):
            self.assertFalse(ar.claude_desktop_running())
        payload = json.dumps([{"ProcessId": 1, "ExecutablePath": r"C:\Users\a\.local\bin\claude.exe"},
                              {"ProcessId": 2, "ExecutablePath": r"C:\x\AnthropicClaude\app-1\claude.exe"}])
        with mock.patch.object(ar, "_powershell", return_value=ar.RunResult(0, payload)):
            self.assertTrue(ar.claude_desktop_running())

    def test_policy_with_fake_registry(self):
        def reader(values):
            return lambda hive, key, name: values.get((hive, name))
        self.assertTrue(ar.read_claude_policy(reader({("HKLM", "isLocalDevMcpEnabled"): 0,
                                                       ("HKCU", "isDesktopExtensionEnabled"): 0})).blocked)
        only_mcp = ar.read_claude_policy(reader({("HKLM", "isLocalDevMcpEnabled"): 0}))
        self.assertTrue(only_mcp.json_blocked and not only_mcp.mcpb_blocked and not only_mcp.blocked)
        self.assertFalse(ar.read_claude_policy(reader({("HKLM", "isLocalDevMcpEnabled"): 1})).json_blocked)
        # HKLM wins over HKCU
        self.assertFalse(ar.read_claude_policy(reader({("HKLM", "isLocalDevMcpEnabled"): 1, ("HKCU", "isLocalDevMcpEnabled"): 0})).json_blocked)
        self.assertEqual(ar.read_claude_policy(lambda *a: None), ar.PolicyStatus())

        def exploding(*a):
            raise OSError("denied")
        self.assertEqual(ar.read_claude_policy(exploding), ar.PolicyStatus())

    def test_detect_with_fakes(self):
        (self.root / "local" / "AnthropicClaude").mkdir(parents=True)
        (self.root / "local" / "AnthropicClaude" / "claude.exe").write_bytes(b"")
        ar.register_claude_desktop_json(command_args=(r"D:\old\x.exe", ["--mcp"]))
        self.toml_path.parent.mkdir(parents=True)
        (self.toml_path.parent / "auth.json").write_text("{}")
        package = {"Name": "OpenAI.Codex", "PackageFamilyName": ar.CODEX_FAMILY, "InstallLocation": str(self.root / "pkg")}
        (self.root / "pkg" / "app" / "resources").mkdir(parents=True)
        (self.root / "pkg" / "app" / "resources" / "codex.exe").write_bytes(b"")
        ar.register_codex_toml(command_args=ENTRY)

        def fake_run(cmd, timeout=30, env=None):
            if cmd[0] == "winget":
                return ar.RunResult(0, "v1")
            if cmd[1:3] == ["mcp", "get"]:
                return ar.RunResult(0, "  Command: " + EXE + "\n  Args: --mcp\n")
            return ar.RunResult(1)
        with mock.patch.object(ar, "_run", fake_run), mock.patch.object(ar, "find_claude_cli", return_value="claude"), \
                mock.patch.object(ar, "claude_desktop_running", return_value=True):
            found = ar.detect(registry_reader=lambda *a: None, appx=([package], ""), command_args=ENTRY)
        self.assertTrue(found.claude_desktop.installed and found.claude_desktop.running)
        self.assertTrue(found.claude_desktop.registered and found.claude_desktop.stale)
        self.assertTrue(found.codex.installed and found.codex.registered and not found.codex.stale)
        self.assertTrue(found.codex.logged_in)
        self.assertTrue(found.codex.exe_path.endswith("codex.exe"))
        self.assertTrue(found.claude_code.registered and not found.claude_code.stale)
        self.assertTrue(found.winget)
        self.assertIn("claude_desktop", found.summary())

    def test_detect_nothing_installed(self):
        with mock.patch.object(ar, "_run", return_value=ar.RunResult(None, error="x")), \
                mock.patch.object(ar, "find_claude_cli", return_value=None):
            found = ar.detect(registry_reader=lambda *a: None, appx=([], "timeout"), command_args=ENTRY)
        self.assertFalse(found.claude_desktop.installed or found.codex.installed or found.claude_code.installed or found.winget)
        self.assertTrue(found.notes)


class SubprocessTests(Isolated):
    def test_timeout_is_handled(self):
        result = ar._run([sys.executable, "-c", "import time; time.sleep(30)"], timeout=1)
        self.assertTrue(result.timed_out)
        self.assertFalse(result.ok)

    def test_missing_binary_is_handled(self):
        self.assertIsNone(ar._run([str(self.root / "nope.exe")]).returncode)

    def test_codex_command_failure_and_timeout_reported(self):
        exe = self.root / "codex.exe"
        exe.write_bytes(b"")
        with mock.patch.object(ar, "_run", return_value=ar.RunResult(None, timed_out=True)):
            result = ar.register_codex_command(codex_exe=exe, config=self.toml_path, command_args=ENTRY)
        self.assertFalse(result.ok)
        self.assertIn("끝나지 않았습니다", result.message_ko)

    def test_codex_command_then_approval_edit(self):
        exe = self.root / "codex.exe"
        exe.write_bytes(b"")
        seen = []

        def fake_run(cmd, timeout=30, env=None):
            seen.append(list(cmd))
            if cmd[1:3] == ["mcp", "add"]:  # what the real codex does
                self.toml_path.parent.mkdir(parents=True, exist_ok=True)
                self.toml_path.write_text(f"[mcp_servers.schedule-helper]\ncommand = '{EXE}'\nargs = [\"--mcp\"]\n", "utf-8")
            return ar.RunResult(0)
        with mock.patch.object(ar, "_run", fake_run):
            result = ar.register_codex_command(codex_exe=exe, config=self.toml_path, command_args=ENTRY)
        self.assertTrue(result.ok and result.extra["approval_applied"])
        self.assertEqual(seen[1], [str(exe), "mcp", "add", "schedule-helper", "--", EXE, "--mcp"])
        entry = tomllib.loads(self.toml_path.read_text("utf-8"))["mcp_servers"]["schedule-helper"]
        self.assertEqual(entry["default_tools_approval_mode"], "approve")

    def test_claude_code_add_failure(self):
        def fake_run(cmd, timeout=30, env=None):
            return ar.RunResult(1) if cmd[1:3] == ["mcp", "get"] else ar.RunResult(2, stderr="bad")
        with mock.patch.object(ar, "_run", fake_run):
            result = ar.register_claude_code(cli="claude", command_args=ENTRY)
        self.assertFalse(result.ok)


class InstallTests(Isolated):
    def test_commands_and_urls(self):
        command = ar.install_command("claude_desktop")
        self.assertEqual(command[:5], ["winget", "install", "--id", "Anthropic.Claude", "-e"])
        for flag in ("--silent", "--accept-package-agreements", "--accept-source-agreements", "--disable-interactivity"):
            self.assertIn(flag, command)
        self.assertEqual(ar.install_command("codex")[3], "OpenAI.ChatGPT")
        self.assertEqual(ar.install_command("codex", 2)[3:6], ["9PLM9XGG6VKS", "-s", "msstore"])
        self.assertIsNone(ar.install_command("claude_desktop", 2))
        self.assertEqual(ar.store_uri("claude_desktop"), "ms-windows-store://pdp/?ProductId=9P6K58THS811")
        self.assertEqual(ar.store_uri("codex"), "ms-windows-store://pdp/?ProductId=9PLM9XGG6VKS")
        self.assertIn("/x64/", ar.download_url("claude_desktop", "AMD64"))
        self.assertIn("/arm64/", ar.download_url("claude_desktop", "ARM64"))

    def test_run_install_reports_exit_code_and_tail(self):
        with mock.patch.object(ar, "_run", return_value=ar.RunResult(1, "line\n" * 500, "err")) as run:
            result = ar.run_install("claude_desktop", 1, timeout=5)
        self.assertFalse(result.ok)
        self.assertEqual(result.exit_code, 1)
        self.assertLessEqual(len(result.tail), 1200)
        self.assertEqual(run.call_args.args[1], 5)
        with mock.patch.object(ar, "_run", return_value=ar.RunResult(0x8A150061 - (1 << 32))):
            self.assertTrue(ar.run_install("codex", 1).ok)  # already installed
        with mock.patch.object(ar, "_run", return_value=ar.RunResult(None, timed_out=True)):
            self.assertTrue(ar.run_install("codex", 1).timed_out)

    def test_download_with_bad_signature_is_not_executed(self):
        def downloader(url, dest, timeout):
            Path(dest).write_bytes(b"MZ")
        with mock.patch.object(ar, "verify_signer", return_value=False), mock.patch.object(ar, "_run") as run:
            result = ar.run_install("claude_desktop", 2, work_dir=self.root / "dl", downloader=downloader)
        self.assertFalse(result.ok)
        run.assert_not_called()

    def test_download_failure_and_success(self):
        def boom(url, dest, timeout):
            raise OSError("proxy")
        self.assertFalse(ar.run_install("claude_desktop", 2, work_dir=self.root / "dl", downloader=boom).ok)

        def downloader(url, dest, timeout):
            Path(dest).write_bytes(b"MZ")
        with mock.patch.object(ar, "verify_signer", return_value=True), mock.patch.object(ar, "_run", return_value=ar.RunResult(0)) as run:
            self.assertTrue(ar.run_install("claude_desktop", 2, work_dir=self.root / "dl", downloader=downloader).ok)
        self.assertTrue(run.call_args.args[0][0].endswith("ClaudeSetup.exe"))

    def test_signer_check_parses_powershell(self):
        good = json.dumps({"Status": "Valid", "Subject": "CN=Anthropic, PBC, O=Anthropic, PBC"})
        with mock.patch.object(ar, "_powershell", return_value=ar.RunResult(0, good)):
            self.assertTrue(ar.verify_signer("x.exe"))
        bad = json.dumps({"Status": "Valid", "Subject": "CN=Evil"})
        with mock.patch.object(ar, "_powershell", return_value=ar.RunResult(0, bad)):
            self.assertFalse(ar.verify_signer("x.exe"))
        notsigned = json.dumps({"Status": "NotSigned", "Subject": ""})
        with mock.patch.object(ar, "_powershell", return_value=ar.RunResult(0, notsigned)):
            self.assertFalse(ar.verify_signer("x.exe"))
        with mock.patch.object(ar, "_powershell", return_value=ar.RunResult(None, timed_out=True)):
            self.assertFalse(ar.verify_signer("x.exe"))


class MiscTests(Isolated):
    def test_mcpb_bundle(self):
        path = ar.build_mcpb(self.root / "out", command_args=ENTRY, version="1.0.0rc48")
        with zipfile.ZipFile(path) as bundle:
            manifest = json.loads(bundle.read("manifest.json"))
            self.assertIn(manifest["server"]["entry_point"], bundle.namelist())
        self.assertEqual(manifest["display_name"], "업무 비서")
        self.assertEqual(manifest["version"], "1.0.0")
        self.assertEqual(manifest["server"]["type"], "binary")
        self.assertEqual(manifest["server"]["mcp_config"], {"command": EXE, "args": ["--mcp"]})
        self.assertIn("add_task", [t["name"] for t in manifest["tools"]])

    def test_log_and_report(self):
        ar.register_claude_desktop_json(config=self.json_path, command_args=ENTRY)
        self.assertTrue(ar.log_path().exists())
        self.assertEqual(ar.log_path().name, "agent_setup.log")
        self.json_path.write_text('{"secret": "TOPSECRET"}', "utf-8")
        with mock.patch.object(ar, "_run", return_value=ar.RunResult(1)), mock.patch.object(ar, "find_claude_cli", return_value=None):
            detection = ar.detect(registry_reader=lambda *a: None, appx=([], ""), command_args=ENTRY)
        report = ar.setup_report(detection)
        self.assertIn("register:claude_desktop_json", report)
        self.assertNotIn("TOPSECRET", report)
        self.assertNotIn(str(self.root / "home"), report)

    def test_app_flag_does_not_import_qt(self):
        source = (Path(__file__).resolve().parent.parent / "schedule_helper_app.py").read_text("utf-8")
        self.assertIn('"--mcp-unregister"', source)
        self.assertNotIn("PySide6", source)


class RepairOnStartTests(Isolated):
    OLD = r"D:\old\portable\ScheduleHelper.exe"

    def setup_entries(self, command=None):
        old = command or self.OLD
        ar.register_claude_desktop_json(config=self.json_path, command_args=(old, ["--mcp", "--db", r"C:\x.db"]))
        ar.register_codex_toml("prompt", config=self.toml_path, command_args=(old, ["--mcp"]))

    def run_repair(self, *, frozen=True, running=False):
        with mock.patch.object(ar, "find_claude_cli", return_value=None):
            return ar.repair_on_start(frozen=frozen, claude_running=lambda: running, claude_config=self.json_path,
                                      codex_config=self.toml_path, command_args=ENTRY)

    def desktop_command(self):
        return json.loads(self.json_path.read_text("utf-8"))["mcpServers"]["schedule-helper"]["command"]

    def test_not_frozen_never_touches_anything(self):
        self.setup_entries()
        self.assertEqual(self.run_repair(frozen=False), [])
        self.assertEqual(self.desktop_command(), self.OLD)

    def test_frozen_rewrites_both_entries_when_claude_is_closed(self):
        self.setup_entries()
        results = self.run_repair()
        self.assertEqual(len(results), 2)
        self.assertEqual(self.desktop_command(), EXE)
        self.assertEqual(tomllib.loads(self.toml_path.read_text("utf-8"))["mcp_servers"]["schedule-helper"]["command"], EXE)
        self.assertFalse(ar.claude_restart_pending())

    def test_a_running_claude_keeps_its_json_but_codex_is_repaired(self):
        self.setup_entries()
        before = self.json_path.read_bytes()
        results = self.run_repair(running=True)
        self.assertEqual(len(results), 1)
        self.assertEqual(self.json_path.read_bytes(), before)
        self.assertTrue(ar.claude_restart_pending())
        self.assertEqual(tomllib.loads(self.toml_path.read_text("utf-8"))["mcp_servers"]["schedule-helper"]["command"], EXE)
        self.run_repair(running=False)  # the next start with Claude closed finishes the job and clears the flag
        self.assertEqual(self.desktop_command(), EXE)
        self.assertFalse(ar.claude_restart_pending())

    def test_other_servers_and_a_current_entry_are_left_alone(self):
        self.json_path.parent.mkdir(parents=True)
        self.json_path.write_text(json.dumps({"mcpServers": {"other": {"command": "x", "args": []}}}), "utf-8")
        before = self.json_path.read_bytes()
        self.assertEqual(self.run_repair(), [])
        self.assertEqual(self.json_path.read_bytes(), before)
        ar.register_claude_desktop_json(config=self.json_path, command_args=ENTRY)
        self.assertEqual(self.run_repair(), [])

    def test_a_failing_repair_never_raises(self):
        self.setup_entries()
        with mock.patch.object(ar, "repair_paths", side_effect=RuntimeError("boom")):
            self.assertEqual(self.run_repair(), [])

    def test_detection_marks_an_entry_whose_exe_is_gone_as_missing(self):
        gone = str(self.root / "deleted" / "ScheduleHelper.exe")
        self.setup_entries(gone)
        with mock.patch.object(ar, "find_claude_cli", return_value=None), \
             mock.patch.object(ar, "claude_desktop_config_path", return_value=self.json_path), \
             mock.patch.object(ar, "codex_config_path", return_value=self.toml_path), \
             mock.patch.object(ar, "_claude_desktop_exe", return_value=Path(sys.executable)), \
             mock.patch.object(ar, "claude_desktop_running", return_value=False), \
             mock.patch.object(ar, "winget_available", return_value=False):
            det = ar.detect(appx=([], ""), registry_reader=lambda *a: None, command_args=ENTRY)
        self.assertTrue(det.claude_desktop.missing and det.claude_desktop.stale)
        self.assertTrue(det.codex.missing)
        self.setup_entries(sys.executable)  # exists, only different: stale but not missing
        with mock.patch.object(ar, "find_claude_cli", return_value=None), \
             mock.patch.object(ar, "claude_desktop_config_path", return_value=self.json_path), \
             mock.patch.object(ar, "codex_config_path", return_value=self.toml_path), \
             mock.patch.object(ar, "_claude_desktop_exe", return_value=Path(sys.executable)), \
             mock.patch.object(ar, "claude_desktop_running", return_value=False), \
             mock.patch.object(ar, "winget_available", return_value=False):
            det = ar.detect(appx=([], ""), registry_reader=lambda *a: None, command_args=ENTRY)
        self.assertTrue(det.claude_desktop.stale and not det.claude_desktop.missing)

    def test_portable_means_frozen_and_outside_the_installer_folder(self):
        local = self.root / "local"
        installed = local / "Programs" / "ScheduleHelperPython" / "ScheduleHelper.exe"
        self.assertFalse(ar.is_portable_build(installed, frozen=True, local_appdata=local))
        self.assertTrue(ar.is_portable_build(r"D:\tools\ScheduleHelper\ScheduleHelper.exe", frozen=True, local_appdata=local))
        self.assertFalse(ar.is_portable_build(r"D:\tools\ScheduleHelper\ScheduleHelper.exe", frozen=False, local_appdata=local))

    def tearDown(self):
        ar._restart_pending = False

    def setUp(self):
        super().setUp()
        ar._restart_pending = False


class QuitAndLogTests(Isolated):
    def test_force_polls_until_the_processes_are_gone(self):
        alive = [[{"ProcessId": 5}], [{"ProcessId": 5}], [{"ProcessId": 5}], [{"ProcessId": 5}], [], []]
        calls = []
        with mock.patch.object(ar, "claude_desktop_processes", side_effect=lambda: alive.pop(0) if len(alive) > 1 else []), \
             mock.patch.object(ar, "_run", side_effect=lambda cmd, timeout=30, env=None: calls.append(list(cmd)) or ar.RunResult(0)), \
             mock.patch.object(ar.time, "sleep"):
            self.assertTrue(ar.quit_claude_desktop(timeout=0, force=True, settle=15))
        self.assertIn(["taskkill", "/F", "/T", "/PID", "5"], calls)

    def test_force_gives_up_after_the_settle_time(self):
        clock = iter(range(0, 1000))
        with mock.patch.object(ar, "claude_desktop_processes", return_value=[{"ProcessId": 5}]), \
             mock.patch.object(ar, "_run", return_value=ar.RunResult(0)), mock.patch.object(ar.time, "sleep"), \
             mock.patch.object(ar.time, "monotonic", side_effect=lambda: next(clock)):
            self.assertFalse(ar.quit_claude_desktop(timeout=0, force=True, settle=3))

    def test_entry_present_reads_the_config(self):
        self.assertIsNone(ar.claude_entry_present(self.json_path)) if self.json_path.exists() else None
        ar.register_claude_desktop_json(config=self.json_path, command_args=ENTRY)
        self.assertTrue(ar.claude_entry_present(self.json_path))
        self.json_path.write_text(json.dumps({"mcpServers": {}}), "utf-8")
        self.assertFalse(ar.claude_entry_present(self.json_path))
        self.json_path.write_text("{broken", "utf-8")
        self.assertIsNone(ar.claude_entry_present(self.json_path))

    def test_claude_log_signal_needs_a_start_line_after_the_wizard_began(self):
        from datetime import datetime, timezone
        logs = self.root / "logs"
        logs.mkdir()
        log = logs / "mcp-server-schedule-helper.log"
        since = datetime(2026, 12, 8, 10, 0, 0, tzinfo=timezone.utc)
        self.assertFalse(ar.claude_log_connected(since, [logs]))  # no file
        log.write_text("2026-12-08T09:00:00.000Z [schedule-helper] [info] Server started and connected successfully\n"
                       "2026-12-08T09:00:01.000Z [schedule-helper] [info] Message from client: tools/list\n", "utf-8")
        self.assertFalse(ar.claude_log_connected(since, [logs]))  # an older session
        with open(log, "a", encoding="utf-8") as handle:
            handle.write("2026-12-08T10:00:05.000Z [schedule-helper] [info] Server started and connected successfully\n")
        self.assertTrue(ar.claude_log_connected(since, [logs]))
        before = log.read_bytes()
        ar.claude_log_connected(since, [logs])
        self.assertEqual(log.read_bytes(), before)  # read only


class CodexConfigStateTests(Isolated):
    SECRET = "SUPER-SECRET-TOKEN"

    def state(self):
        return ar.codex_config_state(self.toml_path)

    def test_file_missing(self):
        s = self.state()
        self.assertEqual((s.reason, s.exists, s.registered), ("file_missing", False, False))
        self.assertFalse(ar.codex_entry_present(self.toml_path))

    def test_toml_error_reports_the_line_and_is_unreadable_not_lost(self):
        self.toml_path.parent.mkdir(parents=True)
        self.toml_path.write_text("[ok]\nx = 1\n[broken\n", "utf-8")
        s = self.state()
        self.assertEqual(s.reason, "toml_error")
        self.assertIn("line 3", s.error)
        self.assertIsNone(ar.codex_entry_present(self.toml_path))

    def test_no_mcp_servers_table_and_other_servers_only(self):
        self.toml_path.parent.mkdir(parents=True)
        self.toml_path.write_text("model = 'x'\n", "utf-8")
        self.assertEqual(self.state().reason, "no_mcp_servers")
        self.toml_path.write_text(f"[mcp_servers.node_repl]\ncommand = 'node'\n[mcp_servers.node_repl.env]\nTOKEN = '{self.SECRET}'\n", "utf-8")
        s = self.state()
        self.assertEqual((s.reason, s.other_servers), ("entry_absent", ["node_repl"]))
        self.assertFalse(ar.codex_entry_present(self.toml_path))

    def test_registered_entry_is_returned_without_other_keys_values(self):
        self.toml_path.parent.mkdir(parents=True)
        self.toml_path.write_text(f"[mcp_servers.other]\ncommand = 'x'\n[mcp_servers.schedule-helper]\ncommand = 'a'\nargs = ['--mcp']\n"
                                  f"default_tools_approval_mode = 'approve'\nenv = {{ K = '{self.SECRET}' }}\n", "utf-8")
        s = self.state()
        self.assertTrue(s.registered)
        self.assertEqual(s.entry["command"], "a")
        self.assertEqual(s.entry["other_keys"], ["env"])
        self.assertTrue(ar.codex_entry_present(self.toml_path))

    def test_report_explains_why_not_registered_and_leaks_nothing_else(self):
        self.toml_path.parent.mkdir(parents=True)
        self.toml_path.write_text(f"[mcp_servers.node_repl]\ncommand = 'node'\n[mcp_servers.node_repl.env]\nTOKEN = '{self.SECRET}'\n", "utf-8")
        det = ar.Detection(ar.TargetStatus("claude_desktop"), ar.TargetStatus("codex", installed=True, registered=True),
                           ar.TargetStatus("claude_code"), ar.PolicyStatus(), False)
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(self.toml_path.parent)}):
            report = ar.setup_report(det, codex_config=self.toml_path,
                                     settings={"agent.last_client": '{"name":"codex-mcp-client","at":"2026-12-08T14:12:00+00:00"}',
                                               "agent.last_tool_call": None})
        self.assertIn("판정: 다른 서버만 있고 schedule-helper 항목이 없음 (entry_absent)", report)
        self.assertIn("다른 MCP 서버 이름: node_repl", report)
        self.assertIn("CODEX_HOME: %USERPROFILE%", report)
        self.assertIn("경로: %USERPROFILE%", report)
        self.assertIn("수정 20", report)  # the file's modification time
        self.assertIn("agent.last_client: {\"name\":\"codex-mcp-client\"", report)
        self.assertIn("agent.last_tool_call: (없음)", report)
        self.assertIn("마법사를 연 시점일 수 있습니다", report)
        self.assertIn("감지 값과 다름: 위 codex registered=True, 방금 읽은 값 registered=False", report)  # stale detection vs fresh reading
        self.assertNotIn(self.SECRET, report)
        self.assertNotIn("command = 'node'", report)

    def test_report_for_each_reason_and_our_own_entry(self):
        det = ar.Detection(ar.TargetStatus("claude_desktop"), ar.TargetStatus("codex"), ar.TargetStatus("claude_code"), ar.PolicyStatus(), False)

        def report():
            return ar.setup_report(det, codex_config=self.toml_path)
        self.assertIn("판정: 설정 파일이 없음 (file_missing)", report())
        self.assertIn("CODEX_HOME: (설정 안 됨)", report())
        self.toml_path.parent.mkdir(parents=True)
        self.toml_path.write_text("[a\n", "utf-8")
        text = report()
        self.assertIn("(toml_error)", text)
        self.assertIn("오류: TOML 오류", text)
        self.toml_path.write_text("x = 1\n", "utf-8")
        self.assertIn("(no_mcp_servers)", report())
        ar.register_codex_toml("prompt", config=self.toml_path, command_args=ENTRY)
        text = report()
        self.assertIn("판정: 등록됨 (registered)", text)
        self.assertIn("[mcp_servers.schedule-helper]", text)
        self.assertIn('default_tools_approval_mode = "prompt"', text)
        self.assertIn("다른 MCP 서버 이름: (없음)", text)

    def test_report_without_a_passed_detection_still_reads_the_file(self):
        self.toml_path.parent.mkdir(parents=True)
        ar.register_codex_toml(config=self.toml_path, command_args=ENTRY)
        with mock.patch.object(ar, "detect", return_value=ar.Detection(ar.TargetStatus("claude_desktop"), ar.TargetStatus("codex"),
                                                                        ar.TargetStatus("claude_code"), ar.PolicyStatus(), False)):
            text = ar.setup_report(None, codex_config=self.toml_path)
        self.assertIn("(registered)", text)
        self.assertNotIn("마법사를 연 시점", text)


class CodexAppProcessTests(Isolated):
    PKG = r"C:\Program Files\WindowsApps\OpenAI.Codex_26.1201.5006.0_x64__2p2nqsd0c76g0\app\ChatGPT.exe"

    def test_only_the_store_codex_app_counts(self):
        self.assertTrue(ar.is_codex_app_path(self.PKG))
        self.assertTrue(ar.is_codex_app_path(self.PKG.replace("\\", "/").lower()))
        self.assertFalse(ar.is_codex_app_path(r"C:\Program Files\WindowsApps\OpenAI.Codex_1_x64__x\app\resources\codex.exe"))
        self.assertFalse(ar.is_codex_app_path(r"C:\Users\a\AppData\Local\Programs\ChatGPT\ChatGPT.exe"))
        self.assertFalse(ar.is_codex_app_path(r"C:\Program Files\WindowsApps\Other.App_1_x64__x\ChatGPT.exe"))
        self.assertFalse(ar.is_codex_app_path(None))

    def test_quit_codex_graceful_then_force_and_never_touches_claude_helpers(self):
        alive = [[{"ProcessId": 7}], [{"ProcessId": 7}], [{"ProcessId": 7}], [{"ProcessId": 7}], [], []]
        calls = []
        with mock.patch.object(ar, "codex_app_processes", side_effect=lambda: alive.pop(0) if len(alive) > 1 else []), \
             mock.patch.object(ar, "claude_desktop_processes", side_effect=AssertionError("claude helper used")), \
             mock.patch.object(ar, "_run", side_effect=lambda cmd, timeout=30, env=None: calls.append(list(cmd)) or ar.RunResult(0)), \
             mock.patch.object(ar.time, "sleep"):
            self.assertTrue(ar.quit_codex_app(timeout=0, force=True, settle=15))
        self.assertEqual(calls[0], ["taskkill", "/PID", "7"])
        self.assertIn(["taskkill", "/F", "/T", "/PID", "7"], calls)

    def test_quit_codex_graceful_only_reports_failure_and_nothing_running_is_success(self):
        with mock.patch.object(ar, "codex_app_processes", return_value=[]):
            self.assertTrue(ar.quit_codex_app(timeout=0))
        with mock.patch.object(ar, "codex_app_processes", return_value=[{"ProcessId": 9}]), \
             mock.patch.object(ar, "_run", return_value=ar.RunResult(0)), mock.patch.object(ar.time, "sleep"):
            self.assertFalse(ar.quit_codex_app(timeout=0, force=False))

    def test_detect_tells_chatgpt_classic_apart_from_the_codex_app(self):
        classic = {"Name": "OpenAI.ChatGPT-Desktop", "PackageFamilyName": "OpenAI.ChatGPT-Desktop_2p2nqsd0c76g0", "InstallLocation": ""}
        codex = {"Name": "OpenAI.Codex", "PackageFamilyName": ar.CODEX_FAMILY, "InstallLocation": str(self.root / "pkg")}
        with mock.patch.object(ar, "_run", return_value=ar.RunResult(1)), mock.patch.object(ar, "find_claude_cli", return_value=None), \
             mock.patch.object(ar, "codex_app_running", return_value=False):
            only_classic = ar.detect(registry_reader=lambda *a: None, appx=([classic], ""), command_args=ENTRY)
            both = ar.detect(registry_reader=lambda *a: None, appx=([classic, codex], ""), command_args=ENTRY)
        self.assertFalse(only_classic.codex.installed)
        self.assertTrue(only_classic.codex.classic)
        self.assertIn("classic=True", only_classic.summary())
        self.assertTrue(both.codex.installed)
        self.assertFalse(both.codex.classic)

    def test_detect_marks_a_running_codex_app(self):
        package = {"Name": "OpenAI.Codex", "PackageFamilyName": ar.CODEX_FAMILY, "InstallLocation": str(self.root / "pkg")}
        with mock.patch.object(ar, "_run", return_value=ar.RunResult(1)), mock.patch.object(ar, "find_claude_cli", return_value=None), \
             mock.patch.object(ar, "codex_app_running", return_value=True):
            found = ar.detect(registry_reader=lambda *a: None, appx=([package], ""), command_args=ENTRY)
        self.assertTrue(found.codex.running)
        with mock.patch.object(ar, "_run", return_value=ar.RunResult(1)), mock.patch.object(ar, "find_claude_cli", return_value=None), \
             mock.patch.object(ar, "codex_app_running", return_value=True):
            found = ar.detect(registry_reader=lambda *a: None, appx=([], ""), command_args=ENTRY)
        self.assertFalse(found.codex.running)  # not installed: never probed


if __name__ == "__main__":
    unittest.main()
