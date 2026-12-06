"""Run native Qt test modules in separate processes and report every failed module."""
from pathlib import Path
import subprocess
import sys


def main():
    if sys.prefix != sys.base_prefix:
        print("WARNING: A Windows virtual-environment launcher can exceed the Windows Job's one-process limit. "
              "Use standalone Python 3.12 for Windows acceptance testing.", file=sys.stderr, flush=True)
    modules = sorted(Path("tests").glob("test_*.py"))
    if not modules:
        raise SystemExit("No test modules found")
    failed = []
    for module in modules:
        print(f"Running {module.name}", flush=True)
        try:
            result = subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", module.name, "-v"],
                timeout=180,
            )
        except subprocess.TimeoutExpired:
            failed.append(f"{module.name} (180s timeout)")
        else:
            if result.returncode:
                failed.append(module.name)
    if failed:
        raise SystemExit("Failed test modules: " + ", ".join(failed))


if __name__ == "__main__":
    main()
