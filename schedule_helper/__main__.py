"""Command-line interface for local tasks and reminders."""

import argparse
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import sys

from .store import Task, TaskStore


def parse_timestamp(value: str) -> datetime:
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() is not None:
            return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        pass
    raise argparse.ArgumentTypeError(
        "날짜와 시각에 시간대 오프셋을 포함하세요 (예: 2026-12-07T09:00:00+09:00)."
    )


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m schedule_helper", description="로컬 업무와 알림을 관리합니다."
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=Path("~/.schedule-helper/tasks.sqlite3"),
        help="SQLite 파일 경로 (기본값: ~/.schedule-helper/tasks.sqlite3)",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    add = commands.add_parser("add", help="업무 추가")
    add.add_argument("title", help="업무 제목")
    add.add_argument("--reminder-at", type=parse_timestamp, help="시간대 오프셋을 포함한 ISO 8601 알림 시각")

    listing = commands.add_parser("list", help="업무 목록")
    listing.add_argument("--all", action="store_true", help="완료된 업무 포함")

    complete = commands.add_parser("complete", help="업무 완료")
    complete.add_argument("task_id", type=int, help="목록에 표시된 업무 ID")

    reminders = commands.add_parser("reminders", help="알림 시각이 지난 미완료 업무 조회")
    reminders.add_argument(
        "--now", type=parse_timestamp,
        help="시간대 오프셋을 포함한 조회 기준 시각 (기본값: 현재 시각)",
    )
    return parser


def format_task(task: Task) -> str:
    status = "완료" if task.completed_at is not None else "미완료"
    line = f"{task.id} [{status}] {task.title}"
    if task.reminder_at is not None:
        line += f" (알림 {task.reminder_at.isoformat()})"
    return line


def main(argv: Sequence[str] | None = None) -> int:
    parser = make_parser()
    args = parser.parse_args(argv)
    if args.command == "add" and not args.title.strip():
        parser.error("업무 제목을 입력하세요.")

    try:
        db_path = args.db.expanduser()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with TaskStore(db_path) as store:
            if args.command == "add":
                print(f"업무 추가 · {format_task(store.add(args.title, reminder_at=args.reminder_at))}")
                return 0

            if args.command == "complete":
                task = store.complete(args.task_id)
                if task is None:
                    print(
                        f"업무를 찾을 수 없습니다 (ID {args.task_id}). list --all로 업무 ID를 확인하세요.",
                        file=sys.stderr,
                    )
                    return 1
                print(f"업무 완료 · {format_task(task)}")
                return 0

            if args.command == "list":
                tasks = store.list_tasks(include_completed=args.all)
                empty = "표시할 업무가 없습니다."
            else:
                now = args.now or datetime.now(timezone.utc)
                due = (
                    task for task in store.list_tasks()
                    if task.reminder_at is not None and task.reminder_at <= now
                )
                tasks = sorted(due, key=lambda task: (task.reminder_at or now, task.id))
                empty = "확인할 알림이 없습니다."

            if tasks:
                for task in tasks:
                    print(format_task(task))
            else:
                print(empty)
    except (OSError, sqlite3.Error, ValueError, RuntimeError) as error:
        print(f"업무를 처리할 수 없습니다. {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
