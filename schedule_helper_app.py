import sys

if __name__ == "__main__":
    if sys.argv[1:] == ["--local-pdf-worker"]:
        from schedule_helper._pdf_worker import main
    else:
        from schedule_helper.desktop import main
    raise SystemExit(main())
