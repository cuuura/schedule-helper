"""Run the shipped EXE against fixed offline cases and a signed-out official CLI."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from schedule_helper.claude import BINARIES, OFFICIAL_VERSION, SUBSCRIPTION_LOGIN_ARGS

# The baseline takes the pinned-hash path. This version exercises Windows publisher verification.
SIGNED_UPDATE_VERSION = "2.1.337"
SIGNED_UPDATE_SIZE = 381035680
SIGNED_UPDATE_SHA256 = "22c67de30d21ccd540329b9c81d045f023338be79ebfbce700be8656bae44a9a"


def probe(executable, mode, report, expected_exit, *, env=None):
    run = subprocess.run(
        [executable, "--subscription-check", mode, "--report", report],
        cwd=report.parent, timeout=120, check=False, env=env,
    )
    if run.returncode != expected_exit:
        raise RuntimeError(f"{mode}: expected exit {expected_exit}, got {run.returncode}")
    return json.loads(report.read_text(encoding="utf-8"))


def verify_signed_out(executable, root, binary, version, expected, *, env):
    url = f"https://downloads.claude.ai/claude-code-releases/{version}/win32-x64/claude.exe"
    staged = root / f"claude-{version}.exe"
    subprocess.run(["curl.exe", "--fail", "--silent", "--show-error", "--location", "--retry", "2",
                    "--max-time", "180", "--output", staged, url], check=True, timeout=560)
    size, digest = expected
    with staged.open("rb") as stream:
        assert staged.stat().st_size == size and hashlib.file_digest(stream, "sha256").hexdigest() == digest
    staged.rename(binary)  # Windows rename refuses to overwrite an existing installation.
    try:
        login_help = subprocess.run([binary, *SUBSCRIPTION_LOGIN_ARGS, "--help"], cwd=root,
                                    capture_output=True, check=True, timeout=30)
        assert b"--claudeai" in login_help.stdout
        for mode in ("--auth-only", "--registration-only"):
            report = probe(executable, mode, root / f"{version}-{mode[2:]}.json", 3, env=env)
            outcome = (report.get("subscription_check"), report.get("source_cases_attempted"))
            if outcome != ("auth", 0):
                raise AssertionError(f"{version} {mode}: expected signed-out auth before submission, observed {outcome}")
    finally:
        binary.unlink()
    print(f"Packaged Claude {version} detected signed-out state before sending any fixture", flush=True)


def main(executable):
    executable = Path(executable).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="ScheduleHelper 구독 검사 ") as location:
        root = Path(location)
        offline = probe(executable, "--offline", root / "offline.json", 0)
        assert offline["source_cases_attempted"] == 0
        assert offline["text"]["valid_receipts"] == 20 and offline["image"]["valid_receipts"] == 5
        assert offline["deadline_details"]["explicit_times"]["correct"] == 9
        assert offline["deadline_details"]["grounded_condition_phrases"]["correct"] == 13
        print("Packaged offline scorer validated 20 notices and 5 image cases", flush=True)

        # A fresh CI user has no Claude installation. Exercise the same path as an end user.
        system = str(Path(os.environ["SystemRoot"]) / "System32")
        env = dict(os.environ, PATH=system)
        binary = Path.home() / ".local" / "bin" / "claude.exe"
        absent = probe(executable, "--auth-only", root / "unavailable.json", 3, env=env)
        assert absent["subscription_check"] == "unavailable" and absent["source_cases_attempted"] == 0
        binary.parent.mkdir(parents=True, exist_ok=True)
        verify_signed_out(executable, root, binary, OFFICIAL_VERSION, BINARIES[("win32", "x64")], env=env)

        # A PATH installation must take the same production signer and auth checks.
        external = root / "WinGet Links"
        external.mkdir()
        env["PATH"] = os.pathsep.join((str(external), system))
        shim = external / "claude.cmd"
        shim.write_text("@exit /b 99\n", encoding="ascii")
        wrapped = probe(executable, "--auth-only", root / "shim-only.json", 3, env=env)
        assert wrapped["subscription_check"] == "native_required" and wrapped["source_cases_attempted"] == 0
        verify_signed_out(executable, root, external / "claude.exe", SIGNED_UPDATE_VERSION,
                          (SIGNED_UPDATE_SIZE, SIGNED_UPDATE_SHA256), env=env)


if __name__ == "__main__":
    main(sys.argv[1])
