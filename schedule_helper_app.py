import sys


def run():
    if sys.argv[1:] == ["--local-pdf-worker"]:
        from schedule_helper._pdf_worker import main
    elif len(sys.argv) == 3 and sys.argv[1] == "--local-document-worker":
        from schedule_helper._pdf_worker import main

        return main(sys.argv[2])
    elif sys.argv[1:2] == ["--subscription-check"]:
        from schedule_helper.subscription_probe import main

        return main(sys.argv[2:])
    elif sys.argv[1:2] == ["--mcp"]:
        from schedule_helper.mcp_server import main

        return main(sys.argv[2:])
    elif sys.argv[1:2] == ["--mcp-unregister"]:
        # Called by the uninstaller: no Qt, silent, never fails the uninstall.
        from schedule_helper.agent_registration import main_unregister

        return main_unregister()
    elif sys.argv[1:2] == ["--quality-capture"]:
        from schedule_helper.quality_runner import main

        return main(sys.argv[2:])
    else:
        from schedule_helper.desktop import main
    return main()


if __name__ == "__main__":
    import os

    diagnostic = os.environ.get("SCHEDULEHELPER_SNAPSHOT_LOG")
    if diagnostic and sys.argv[1:2] not in (["--local-pdf-worker"], ["--local-document-worker"], ["--subscription-check"], ["--quality-capture"], ["--mcp"], ["--mcp-unregister"]):
        import faulthandler
        from contextlib import ExitStack, redirect_stderr, redirect_stdout

        with open(diagnostic, "w", encoding="utf-8", buffering=1) as log:
            with ExitStack() as streams:
                if "--snapshot" in sys.argv[1:]:
                    streams.enter_context(redirect_stderr(log))
                    streams.enter_context(redirect_stdout(log))
                faulthandler.enable(file=log)
                try:
                    print("Starting packaged GUI", file=log, flush=True)
                    code = run()
                    print(f"GUI finished with status {code}", file=log, flush=True)
                except Exception:
                    import traceback
                    traceback.print_exc(file=log)
                    code = 1
                finally:
                    faulthandler.disable()
            raise SystemExit(code)
    raise SystemExit(run())
