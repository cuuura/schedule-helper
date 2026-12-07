"""Measure the official Codex Windows app-server without a model turn or work data."""

import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory

from schedule_helper._claude_process import CliProcess, Deadline, open_executable
from schedule_helper._windows_signer import verify_publisher
from schedule_helper.codex import _run as _run_cli
from schedule_helper.codex_capabilities import inspect_restricted_session


VERSION = "0.174.0"
PUBLISHER = "OpenAI OpCo, LLC"
ASSET = "codex-x86_64-pc-windows-msvc.exe"
RELEASE_URL = f"https://github.com/openai/codex/releases/download/rust-v{VERSION}/{ASSET}.tar.gz"
ARCHIVE_DIGEST = "be31880752bd4c4936beb41cd803794f664a608e4f6e0a20a696e5c75dbb7ebc"
BINARY_DIGEST = "943ad74573ce3d54e8d052600ce1a43e2aeeba8b9622743915ec4505c94409c4"
MARKER = "schedulehelper_g1b_fixture"
METHODS = frozenset(("initialize", "initialized", "thread/start", "account/read", "config/read",
                     "configRequirements/read", "mcpServerStatus/list", "skills/list", "hooks/list",
                     "plugin/installed", "tools/list"))
BASE_CONFIG = 'web_search = "disabled"\n[features]\nshell_tool = false\napps = false\nhooks = false\n'


def _require(condition, message):
    if not condition:
        raise RuntimeError(message)


def _checked_asset(path, size, digest):
    _require(path.stat().st_size == size, "Official release asset size mismatch")
    with path.open("rb") as data:
        _require(file_digest(data, "sha256").hexdigest() == digest, "Official release asset SHA-256 mismatch")


def _download(root):
    archive = root / "codex.tar.gz"
    curl = Path(os.environ["SystemRoot"]) / "System32" / "curl.exe"
    subprocess.run([curl, "--disable", "--fail", "--silent", "--show-error", "--location", "--retry", "2",
                    "--max-time", "180", "--output", archive, RELEASE_URL], check=True, timeout=550)
    _checked_asset(archive, 128149324, ARCHIVE_DIGEST)
    binary = root / ASSET
    with tarfile.open(archive, "r:gz") as files:
        entries = [item for item in files if item.isfile() and Path(item.name).name in (ASSET, "codex.exe")]
        _require(len(entries) == 1, "Official archive lacks a single native CLI")
        with files.extractfile(entries[0]) as source, binary.open("xb") as destination:
            shutil.copyfileobj(source, destination)
    _checked_asset(binary, 377832240, BINARY_DIGEST)
    return binary


def _profile(root, marked):
    project, home = root / "project", root / "profile"
    binaries = root / "bin"
    local, roaming, temp, codex_home = home / "Local", home / "Roaming", root / "Temp", home / ".codex"
    for folder in (project, binaries, local, roaming, temp, codex_home):
        folder.mkdir(parents=True)
    config = BASE_CONFIG
    if marked:
        marker = str(binaries / "fixture-never-execute.exe")
        config += f'\n[mcp_servers.{MARKER}]\nenabled = false\ncommand = {json.dumps(marker)}\n'
        (codex_home / "AGENTS.md").write_text(f"# {MARKER}\nSynthetic metadata marker.\n", encoding="utf-8")
        (project / "AGENTS.md").write_text(f"# {MARKER}\nSynthetic project instructions.\n", encoding="utf-8")
        skill = project / ".agents" / "skills" / MARKER
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(f"---\nname: {MARKER}\ndescription: Synthetic metadata fixture\n---\n", encoding="utf-8")
        hooks = {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": marker}]}]}}
        (codex_home / "hooks.json").write_text(json.dumps(hooks), encoding="utf-8")
    (codex_home / "config.toml").write_text(config, encoding="utf-8")
    names = ("SystemRoot", "SystemDrive", "WINDIR", "ProgramFiles", "ProgramW6432", "ProgramData", "COMSPEC")
    env = {name: os.environ[name] for name in names if name in os.environ}
    system_path = str(Path(env["SystemRoot"]) / "System32") if "SystemRoot" in env else "/usr/bin:/bin"
    env.update(HOME=str(home), USERPROFILE=str(home), LOCALAPPDATA=str(local), APPDATA=str(roaming),
               CODEX_HOME=str(codex_home), TEMP=str(temp), TMP=str(temp), PATH=system_path,
               CODEX_TELEMETRY_DISABLED="1", DO_NOT_TRACK="1")
    return project, env


def _metadata_notification(message):
    name = message.get("method")
    _require("id" not in message and isinstance(name, str) and not name.startswith(("turn/", "item/")),
             "Unexpected server action or execution notification")


def _rpc(process, method, params=None, ident=None):
    _require(method in METHODS, "Only allowlisted metadata requests can be sent")
    request = {"method": method}
    if ident is not None:
        request["id"] = ident
    if params is not None:
        request["params"] = params
    process.send((json.dumps(request) + "\n").encode("utf-8"))
    if ident is None:
        return None
    for _ in range(256):
        line = process.read()
        _require(line is not None, f"App-server closed before {method}")
        message = json.loads(line)
        _require(isinstance(message, dict), f"Non-object app-server response to {method}")
        if "method" in message:
            _metadata_notification(message)
            continue
        _require(type(message.get("id")) is int and message["id"] == ident and
                 ("result" in message) != ("error" in message), f"Invalid app-server response to {method}")
        if method == "tools/list":
            return message
        _require(isinstance(message.get("result"), dict), f"App-server metadata request failed: {method}")
        return message["result"]
    raise RuntimeError(f"Too many notifications while awaiting {method}")


def _schema(binary, project, env, destination, experimental):
    destination.mkdir()
    command = [str(binary), "app-server", "generate-json-schema", "--out", str(destination)]
    if experimental:
        command.append("--experimental")
    with CliProcess(command, str(binary), project, env, Deadline(75, None)) as process:
        process.send(None)
        while process.read() is not None:
            pass
        _require(process.wait() == 0, "Official app-server schema generation failed")
    schema = json.loads((destination / "ClientRequest.json").read_text(encoding="utf-8"))
    methods = {name for variant in schema["oneOf"] for name in variant["properties"]["method"]["enum"]}
    _require(METHODS - {"initialized", "tools/list"} <= methods, "Expected metadata RPCs are absent from schema")
    return {"request_methods": len(methods), "complete_inventory_method_observed": "tools/list" in methods}


def _items(response, field):
    _require(isinstance(response[field], list), f"Invalid metadata array: {field}")
    return response[field]


def _count_groups(response, field):
    return sum(len(_items(group, field)) for group in _items(response, "data"))


def _inspect_profile(binary, project, env):
    command = [str(binary), "app-server", "--listen", "stdio://"]
    with CliProcess(command, str(binary), project, env, Deadline(90, None)) as server:
        _rpc(server, "initialize", {"clientInfo": {"name": "schedulehelper_g1b", "version": "1.0.0"},
                                   "capabilities": {"experimentalApi": True}}, 1)
        _rpc(server, "initialized")
        thread = _rpc(server, "thread/start", {"cwd": str(project), "ephemeral": True, "sandbox": "read-only",
                                             "approvalPolicy": "never", "dynamicTools": []}, 2)
        thread_id = thread["thread"]["id"]
        _require(isinstance(thread_id, str) and thread_id and thread["thread"]["turns"] == [],
                 "Session is missing or contains turns")
        _require(thread["thread"]["ephemeral"] is True and thread["approvalPolicy"] == "never",
                 "Session did not apply the requested ephemeral or approval state")
        mcp = _rpc(server, "mcpServerStatus/list", {"threadId": thread_id}, 3)
        _require(not mcp["nextCursor"], "MCP metadata is paginated unexpectedly")
        skills = _rpc(server, "skills/list", {"cwds": [str(project)]}, 4)
        tools = _rpc(server, "tools/list", {"threadId": thread_id}, 5)
        hooks = _rpc(server, "hooks/list", {"threadId": thread_id}, 6)
        plugins = _rpc(server, "plugin/installed", {"cwds": [str(project)]}, 7)
        config = _rpc(server, "config/read", {"cwd": str(project), "includeLayers": True}, 8)
        requirements = _rpc(server, "configRequirements/read", {}, 9)
        account = _rpc(server, "account/read", {"refreshToken": False}, 10)
        server.send(None)
        # An orderly EOF is required separately from the process-tree cleanup performed by CliProcess.
        for _ in range(256):
            line = server.read()
            if line is None:
                break
            message = json.loads(line)
            _require(isinstance(message, dict), "Non-object app-server shutdown message")
            _metadata_notification(message)
        else:
            raise RuntimeError("Too many app-server shutdown messages")
        _require(server.wait() == 0, "App-server did not shut down cleanly after metadata")

    _require(account.get("account") is None and type(account.get("requiresOpenaiAuth")) is bool,
             "Fresh fixture profile is authenticated or account status was not reported")
    _require(isinstance(config["layers"], list) and isinstance(config["origins"], dict), "Missing configuration metadata")
    error = tools.get("error")
    _require(isinstance(error, dict), "Full inventory unexpectedly returned a result; reassess the pinned capability")
    code, message = error.get("code"), error.get("message")
    unsupported = (code == -32601 and isinstance(message, str) and "method not found" in message.lower() or
                   code == -32600 and isinstance(message, str) and "unknown variant `tools/list`" in message)
    _require(unsupported, "Full inventory request failed for a reason other than an unsupported method")
    mcp_servers = _items(mcp, "data")
    _require(all(isinstance(item["tools"], dict) for item in mcp_servers), "Invalid MCP tool maps")
    return {
        "status": "blocked_full_inventory_unsupported", "full_inventory_error_code": code,
        "ephemeral": True, "approval_policy_never": True,
        "read_only_sandbox": thread["sandbox"].get("type") == "readOnly", "turns_observed": 0,
        "instruction_sources": len(_items(thread, "instructionSources")),
        "mcp_servers": len(mcp_servers), "mcp_tools": sum(len(item["tools"]) for item in mcp_servers),
        "mcp_resources": _count_groups(mcp, "resources"), "mcp_resource_templates": _count_groups(mcp, "resourceTemplates"),
        "skills": _count_groups(skills, "skills"), "skill_errors": _count_groups(skills, "errors"),
        "hook_definitions": _count_groups(hooks, "hooks"), "hook_errors": _count_groups(hooks, "errors"),
        "installed_plugins": sum(len(_items(item, "plugins")) for item in _items(plugins, "marketplaces")),
        "plugin_marketplace_errors": len(plugins.get("marketplaceLoadErrors", [])),
        "config_layers": len(config["layers"]), "config_origins": len(config["origins"]),
        "marked_mcp_config_observed": any(MARKER in name for name in config["origins"]),
        "marked_skill_observed": any(skill["name"] == MARKER for group in skills["data"] for skill in group["skills"]),
        "config_requirements_present": requirements["requirements"] is not None,
        "account_signed_in": False, "requires_openai_auth": account["requiresOpenaiAuth"],
    }


def inspect_registration(binary, root, *, synthetic_routing=False):
    """Exercise the production restrictions without credentials, material or a model turn."""
    with TemporaryDirectory(dir=root) as location:
        work = Path(location)
        profile = work / "registration-profile"
        profile.mkdir()
        inspect_restricted_session(binary, profile, work, Deadline(90, None))
    result = {"outcome": "signed_out_capability_check", "version": VERSION, "binary_sha256": BINARY_DIGEST,
              "source_payloads_sent": 0, "model_turns_requested": 0, "live_registration_verified": False}
    if synthetic_routing:
        from . import codex_preflight_auth_smoke
        result["synthetic_account_routing"] = codex_preflight_auth_smoke.run(binary)
    return result


def run(report_path, *, registration=False, synthetic_routing=False, synthetic_turns=False):
    _require(sys.platform == "win32", "Windows is required to verify the official CLI publisher")
    with TemporaryDirectory(prefix="ScheduleHelper-Codex-Metadata-", ignore_cleanup_errors=True) as directory:
        root = Path(directory)
        binary = _download(root)
        clean, clean_env = _profile(root / "clean", False)
        marked, marked_env = _profile(root / "marked", True)
        with open_executable(binary):
            _require(verify_publisher(binary, PUBLISHER, root, clean_env, Deadline(120, None)),
                     "Official Authenticode publisher was not verified")
            version_code, version_lines = _run_cli(binary, ["--version"], clean, clean_env, Deadline(30, None))
            observed = [line.strip() for line in version_lines if line.strip().startswith("codex-cli ")]
            _require(version_code == 0 and observed == [f"codex-cli {VERSION}"], "Exact CLI version was not confirmed")
            login_code, login_lines = _run_cli(binary, ["login", "status"], clean, clean_env, Deadline(30, None))
            _require(login_code == 1 and "Not logged in" in {line.strip() for line in login_lines},
                     "Isolated CLI signed-out state was not confirmed")
            if registration:
                result = inspect_registration(binary, root, synthetic_routing=synthetic_routing)
                with report_path.open("x", encoding="utf-8") as report:
                    json.dump(result, report, indent=2)
                print(json.dumps(result, indent=2))
                if synthetic_turns:
                    from . import codex_turn_contract_smoke
                    codex_turn_contract_smoke.run(binary)
                return
            schemas = {name: _schema(binary, clean, clean_env, root / name, option)
                       for name, option in (("public", False), ("experimental", True))}
            _require(not any(item["complete_inventory_method_observed"] for item in schemas.values()),
                     "An official schema now advertises full inventory; reassess before classifying as blocked")
            profiles = {"clean": _inspect_profile(binary, clean, clean_env),
                        "marked": _inspect_profile(binary, marked, marked_env)}
        _require(not profiles["clean"]["marked_mcp_config_observed"] and profiles["marked"]["marked_mcp_config_observed"],
                 "Clean/marked configuration fixture was not distinguished")
        result = {"outcome": "measured_blocked", "version": VERSION, "publisher": PUBLISHER,
                  "binary_sha256": BINARY_DIGEST, "model_turns_requested": 0, "source_payloads_sent": 0,
                  "schemas": schemas, "profiles": profiles}
        encoded = json.dumps(result, indent=2) + "\n"
        with report_path.open("x", encoding="utf-8") as report:
            report.write(encoded)
        print(encoded, end="")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--registration-capabilities", action="store_true",
                        help="Test the production registration restrictions with a signed-out profile")
    parser.add_argument("--synthetic-account-routing", action="store_true",
                        help="Also check account routing with a disposable synthetic account and loopback responder")
    parser.add_argument("--synthetic-turns", action="store_true",
                        help="Run separate text, image and response diagnostics against loopback after the preflight")
    args = parser.parse_args()
    if (args.synthetic_account_routing or args.synthetic_turns) and not args.registration_capabilities:
        parser.error("Synthetic registration checks require --registration-capabilities")
    run(args.report, registration=args.registration_capabilities, synthetic_routing=args.synthetic_account_routing,
        synthetic_turns=args.synthetic_turns)
