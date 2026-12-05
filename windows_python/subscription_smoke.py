"""Run the shipped EXE against fixed offline cases and a signed-out official CLI."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from schedule_helper.claude import BINARIES, OFFICIAL_VERSION


def probe(executable, mode, report, expected_exit):
    run = subprocess.run(
        [executable, "--subscription-check", mode, "--report", report],
        cwd=report.parent, timeout=60, check=False,
    )
    if run.returncode != expected_exit:
        raise RuntimeError(f"{mode}: expected exit {expected_exit}, got {run.returncode}")
    return json.loads(report.read_text(encoding="utf-8"))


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
        binary = Path.home() / ".local" / "bin" / "claude.exe"
        absent = probe(executable, "--auth-only", root / "unavailable.json", 3)
        assert absent["subscription_check"] == "unavailable" and absent["source_cases_attempted"] == 0
        binary.parent.mkdir(parents=True, exist_ok=True)
        url = f"https://downloads.claude.ai/claude-code-releases/{OFFICIAL_VERSION}/win32-x64/claude.exe"
        staged = root / "official.exe"
        subprocess.run(["curl.exe", "--fail", "--silent", "--show-error", "--location", "--retry", "2",
                        "--max-time", "180", "--output", staged, url], check=True, timeout=560)
        size, digest = BINARIES[("win32","x64")]
        with staged.open("rb") as stream:
            assert staged.stat().st_size == size and hashlib.file_digest(stream,"sha256").hexdigest() == digest
        # A Windows rename refuses to overwrite a binary that appeared during the download.
        staged.rename(binary)
        try:
            logged_out = probe(executable, "--auth-only", root / "signed-out.json", 3)
            assert logged_out["subscription_check"] == "auth" and logged_out["source_cases_attempted"] == 0
        finally:
            binary.unlink()
        print("Packaged official Windows CLI distinguished missing installation from signed-out subscription", flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
