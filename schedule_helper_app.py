import sys


def run():
    if sys.argv[1:] == ["--local-pdf-worker"]:
        from schedule_helper._pdf_worker import main
    else:
        from schedule_helper.desktop import main
    return main()


if __name__ == "__main__":
    import os

    diagnostic = os.environ.get("SCHEDULEHELPER_SNAPSHOT_LOG")
    if diagnostic and "--snapshot" in sys.argv[1:]:
        import faulthandler
        from contextlib import redirect_stderr, redirect_stdout

        with open(diagnostic, "w", encoding="utf-8", buffering=1) as log:
            with redirect_stderr(log), redirect_stdout(log):
                faulthandler.enable(file=log)
                try:
                    print("Starting packaged GUI snapshot", flush=True)
                    code = run()
                    print(f"GUI snapshot finished with status {code}", flush=True)
                except Exception:
                    import traceback
                    traceback.print_exc(file=log)
                    code = 1
                finally:
                    faulthandler.disable()
            raise SystemExit(code)
    raise SystemExit(run())
