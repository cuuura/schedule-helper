"""Command-line wrapper for the packaged subscription acceptance probe."""

from schedule_helper.subscription_probe import load_fixtures, main, measure, run_probe, write_report

if __name__ == "__main__":
    raise SystemExit(main())
