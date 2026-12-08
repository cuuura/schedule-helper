"""Run the shipped EXE against fixed offline cases and a signed-out official CLI."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from schedule_helper.claude import SUBSCRIPTION_LOGIN_ARGS

# Every release is accepted through the Windows publisher signature; the sizes and digests only check each download.
BASELINE_VERSION = "2.1.332"
BASELINE = (403083424, "e6652f9170a07df45f1db3e0520f1df0f7b385181ff74f70f49398a67b5fd320")
SIGNED_UPDATE_VERSION = "2.1.337"
SIGNED_UPDATE_SIZE = 381035680
SIGNED_UPDATE_SHA256 = "22c67de30d21ccd540329b9c81d045f023338be79ebfbce700be8656bae44a9a"
SIGNED_OLDER_VERSION = "2.1.311"
SIGNED_OLDER_SIZE = 298870432
SIGNED_OLDER_SHA256 = "966f4b2ce962298f5dee6a942e8c47c8f97392e69e728e622319a98b259c0680"


def profile_environment(profile):
    """Give each packaged probe a fresh local configuration and native CLI search path."""
    appdata = profile / "AppData"
    for directory in (appdata / "Local", appdata / "Roaming", profile / "Temp"):
        directory.mkdir(parents=True)
    names = ("SystemRoot", "SystemDrive", "WINDIR", "ProgramFiles", "ProgramW6432", "ProgramData", "COMSPEC",
             "PYTHONUTF8", "PYTHONFAULTHANDLER")
    env = {name: os.environ[name] for name in names if name in os.environ}
    env.update(
        HOME=str(profile), USERPROFILE=str(profile), APPDATA=str(appdata / "Roaming"),
        LOCALAPPDATA=str(appdata / "Local"), TEMP=str(profile / "Temp"), TMP=str(profile / "Temp"),
        PATH=str(Path(env["SystemRoot"]) / "System32"), DISABLE_AUTOUPDATER="1", DO_NOT_TRACK="1",
    )
    return env


def probe(executable, mode, report, expected_exit, *, env=None):
    run = subprocess.run(
        [executable, "--subscription-check", mode, "--report", report],
        cwd=report.parent, timeout=120, check=False, env=env,
    )
    if run.returncode != expected_exit:
        try:
            details = json.loads(report.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            details = {}
        if not isinstance(details, dict):
            details = {}
        raise RuntimeError(f"{mode}: expected exit {expected_exit}, got {run.returncode}; "
                           f"auth={details.get('subscription_check')!r}, "
                           f"source_attempts={details.get('source_cases_attempted')!r}")
    return json.loads(report.read_text(encoding="utf-8"))


def verify_signed_out(executable, root, binary, version, expected, *, env):
    url = f"https://downloads.claude.ai/claude-code-releases/{version}/win32-x64/claude.exe"
    staged = root / f"claude-{version}.exe"
    curl = Path(env["SystemRoot"]) / "System32" / "curl.exe"
    subprocess.run([curl, "--disable", "--fail", "--silent", "--show-error", "--location", "--retry", "2",
                    "--max-time", "180", "--output", staged, url], check=True, timeout=560)
    size, digest = expected
    with staged.open("rb") as stream:
        assert staged.stat().st_size == size and hashlib.file_digest(stream, "sha256").hexdigest() == digest
    staged.rename(binary)  # Both paths are inside this test's private directory.
    help_env = {name: value for name, value in env.items() if name != "CLAUDE_CONFIG_DIR"}
    login_help = subprocess.run([binary, *SUBSCRIPTION_LOGIN_ARGS, "--help"], cwd=root, env=help_env,
                                capture_output=True, check=True, timeout=30)
    assert b"--claudeai" in login_help.stdout
    # The read-only check must prove the profile signed out before registration is attempted.
    for mode in ("--auth-only", "--registration-only"):
        report = probe(executable, mode, root / f"{version}-{mode[2:]}.json", 3, env=env)
        if (report.get("subscription_check"), report.get("source_cases_attempted")) != ("auth", 0):
            raise AssertionError(f"{version} {mode}: expected signed-out auth with zero source attempts")
        if report.get("cli_version") != version:
            raise AssertionError(f"{version} {mode}: installed version was not retained")
        config = env.get("CLAUDE_CONFIG_DIR")
        if report.get("custom_config_ignored") is not bool(config):
            raise AssertionError(f"{version} {mode}: ignored custom profile indicator is incorrect")
        if config and Path(config).name in json.dumps(report, ensure_ascii=False):
            raise AssertionError(f"{version} {mode}: report contained the custom profile path")
    print(f"Packaged Claude {version} reported its version and signed-out state before sending any fixture", flush=True)


def main(executable):
    executable = Path(executable).resolve(strict=True)
    # Do not let a Windows sharing violation on a private executable hide the probe's result.
    with tempfile.TemporaryDirectory(prefix="ScheduleHelper 구독 검사 ", ignore_cleanup_errors=True) as location:
        root = Path(location)
        home = root / "Native Profile"
        env = profile_environment(home)
        offline = probe(executable, "--offline", root / "offline.json", 0, env=env)
        assert offline["source_cases_attempted"] == 0
        assert offline["text"]["valid_receipts"] == 20 and offline["image"]["valid_receipts"] == 5
        assert offline["deadline_details"]["explicit_times"]["correct"] == 9
        conditions = offline["deadline_details"]["grounded_condition_phrases"]
        assert (conditions["correct"], conditions["total"], conditions["missing"]) == (8, 13, 5)
        print("Packaged offline scorer validated 20 notices and 5 image cases", flush=True)

        binary = home / ".local" / "bin" / "claude.exe"
        absent = probe(executable, "--auth-only", root / "unavailable.json", 3, env=env)
        assert absent["subscription_check"] == "unavailable" and absent["source_cases_attempted"] == 0
        binary.parent.mkdir(parents=True, exist_ok=True)
        verify_signed_out(executable, root, binary, BASELINE_VERSION, BASELINE, env=env)

        # A PATH installation must take the same production signer and auth checks.
        path_home = root / "PATH Profile"
        path_env = profile_environment(path_home)
        path_env["CLAUDE_CONFIG_DIR"] = str(root / "fixture-custom-config-profile")
        external = path_home / "WinGet Links"
        external.mkdir()
        path_env["PATH"] = os.pathsep.join((str(external), path_env["PATH"]))
        shim = external / "claude.cmd"
        shim.write_text("@exit /b 99\n", encoding="ascii")
        wrapped = probe(executable, "--auth-only", root / "shim-only.json", 3, env=path_env)
        assert wrapped["subscription_check"] == "native_required" and wrapped["source_cases_attempted"] == 0
        verify_signed_out(executable, root, external / "claude.exe", SIGNED_UPDATE_VERSION,
                          (SIGNED_UPDATE_SIZE, SIGNED_UPDATE_SHA256), env=path_env)

        older_home = root / "Older Profile"
        older_env = profile_environment(older_home)
        older_binary = older_home / ".local" / "bin" / "claude.exe"
        older_binary.parent.mkdir(parents=True)
        verify_signed_out(executable, root, older_binary, SIGNED_OLDER_VERSION,
                          (SIGNED_OLDER_SIZE, SIGNED_OLDER_SHA256), env=older_env)


if __name__ == "__main__":
    main(sys.argv[1])
