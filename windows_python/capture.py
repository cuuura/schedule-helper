"""Run the Windows GUI bundle against the synthetic database and check its PNGs."""
from __future__ import annotations

import os
from pathlib import Path
import struct
import subprocess
import sys


def main(executable: Path, database: Path, destination: Path) -> None:
    if not database.is_file():
        raise FileNotFoundError(database)
    destination.mkdir(parents=True, exist_ok=True)
    for screen in ("dashboard", "capture", "overlay", "settings", "advanced", "planning", "inbox", "reminder", "connection", "agent-notice", "materials", "history", "setup", "setup-ai", "records", "backup", "troubleshoot", "review-actions", "compact"):
        png = destination / f"ScheduleHelper-{screen}.png"
        log = database.parent / f"capture-{screen}.log"
        png.unlink(missing_ok=True)
        log.unlink(missing_ok=True)
        args = [str(executable.resolve()), "--db", str(database.resolve()),
                "--snapshot", screen, "--output", str(png.resolve())]
        diagnostic = ""
        try:
            run = subprocess.run(args, env={**os.environ, "SCHEDULEHELPER_SNAPSHOT_LOG": str(log.resolve()),
                                      "SCHEDULEHELPER_HOME": str((database.parent / "app-home").resolve())},
                                 timeout=45, check=False)
        finally:
            if log.is_file():
                diagnostic = log.read_text(encoding="utf-8", errors="replace")
                print(diagnostic, flush=True)
                if "Traceback (most recent call last):" in diagnostic:
                    raise RuntimeError(f"{screen}: unhandled exception while rendering the packaged GUI")
        if run.returncode:
            raise RuntimeError(f"{screen}: packaged GUI exited {run.returncode} (0x{run.returncode & 0xffffffff:08x})")
        if screen == "advanced" and "advanced-contrast dark-input controls=5" not in diagnostic:
            raise RuntimeError("advanced: packaged settings did not produce text contrast measurements")
        if screen == "settings" and "general-contrast presets=11 selected=3" not in diagnostic:
            raise RuntimeError("settings: packaged presets did not produce text contrast measurements")
        with png.open("rb") as image:
            header = image.read(24)
        if len(header) != 24 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
            raise ValueError(f"{screen}: invalid PNG")
        width, height = struct.unpack(">II", header[16:24])
        if not width or not height:
            raise ValueError(f"{screen}: empty image")
        print(f"{screen}: {width} × {height}", flush=True)


if __name__ == "__main__":
    main(*(Path(arg) for arg in sys.argv[1:]))
