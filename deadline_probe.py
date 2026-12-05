"""Probe date-only deadline boundaries with a synthetic date and UTC offset."""

from datetime import date, datetime, time, timedelta, timezone


def deadline_times(
    due_date: date, work_end: time, local_offset: timezone
) -> tuple[datetime, datetime | None]:
    overdue_at = datetime.combine(due_date, work_end, local_offset)
    warning_at = datetime.combine(due_date, time(17), local_offset)
    return overdue_at, warning_at if warning_at < overdue_at else None


def status_at(now: datetime, overdue_at: datetime, warning_at: datetime | None) -> str:
    if now >= overdue_at:
        return "overdue"
    if warning_at is not None and now >= warning_at:
        return "warning"
    return "pending"


def run() -> None:
    due_date = date(2026, 12, 7)
    local_offset = timezone(timedelta(hours=9))
    before_at_after = (timedelta(seconds=-1), timedelta(0), timedelta(seconds=1))
    cases = (
        (
            time(16, 30),
            ("pending", "overdue", "overdue"),
            ("overdue", "overdue", "overdue"),
            None,
        ),
        (
            time(17),
            ("pending", "overdue", "overdue"),
            ("pending", "overdue", "overdue"),
            None,
        ),
        (
            time(18),
            ("warning", "overdue", "overdue"),
            ("pending", "warning", "warning"),
            datetime(2026, 12, 7, 8, tzinfo=timezone.utc),
        ),
    )

    for work_end, expected_at_end, expected_at_17, expected_warning in cases:
        overdue_at, warning_at = deadline_times(due_date, work_end, local_offset)
        if warning_at != expected_warning:
            raise AssertionError(f"Unexpected warning time for work ending at {work_end}")

        for boundary, expected_states in ((work_end, expected_at_end), (time(17), expected_at_17)):
            local_boundary = datetime.combine(due_date, boundary, local_offset)
            utc_boundary = local_boundary.astimezone(timezone.utc)
            actual_states = tuple(
                status_at(utc_boundary + delta, overdue_at, warning_at) for delta in before_at_after
            )
            if actual_states != expected_states:
                raise AssertionError(
                    f"Work end {work_end}, boundary {boundary}: "
                    f"expected {expected_states}, got {actual_states}"
                )

        print(f"PASS local work end {work_end:%H:%M} (UTC+09:00): state and warning boundaries")


if __name__ == "__main__":
    run()
