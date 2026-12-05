"""SQLite storage for manually managed ScheduleHelper tasks."""

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from os import PathLike
from types import TracebackType


@dataclass(frozen=True)
class Task:
    id: int
    title: str
    created_at: datetime
    reminder_at: datetime | None
    completed_at: datetime | None


class TaskStore:
    """Persist tasks in a local SQLite database using a managed connection."""

    def __init__(self, path: str | PathLike[str]) -> None:
        self._connection = sqlite3.connect(path)
        self._connection.row_factory = sqlite3.Row
        try:
            self._connection.execute(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    id INTEGER PRIMARY KEY,
                    title TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    reminder_at TEXT,
                    completed_at TEXT
                )
                """
            )
        except BaseException:
            self._connection.close()
            raise

    def __enter__(self) -> "TaskStore":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._connection.close()

    def add(self, title: str, *, reminder_at: datetime | None = None) -> Task:
        """Add an open task, accepting a reminder with an explicit UTC offset."""
        title = title.strip()
        if not title:
            raise ValueError("Task title must not be blank")
        if reminder_at is not None:
            if reminder_at.utcoffset() is None:
                raise ValueError("Reminder time must include a UTC offset")
            try:
                reminder_at = reminder_at.astimezone(timezone.utc)
            except OverflowError as error:
                raise ValueError(
                    "Reminder time is outside the supported UTC range"
                ) from error

        created_at = datetime.now(timezone.utc)
        with self._connection:
            cursor = self._connection.execute(
                "INSERT INTO tasks (title, created_at, reminder_at) VALUES (?, ?, ?)",
                (
                    title,
                    created_at.isoformat(),
                    reminder_at.isoformat() if reminder_at is not None else None,
                ),
            )
        return Task(cursor.lastrowid, title, created_at, reminder_at, None)

    def list_tasks(self, *, include_completed: bool = False) -> list[Task]:
        """List tasks in creation order, showing open tasks by default."""
        rows = self._connection.execute(
            "SELECT * FROM tasks WHERE completed_at IS NULL OR ? ORDER BY id",
            (include_completed,),
        )
        return [_task_from_row(row) for row in rows]

    def complete(self, task_id: int) -> Task | None:
        """Complete an existing task, preserving its original completion time."""
        if not 0 < task_id <= 2**63 - 1:
            return None

        with self._connection:
            self._connection.execute(
                "UPDATE tasks SET completed_at = ? "
                "WHERE id = ? AND completed_at IS NULL",
                (datetime.now(timezone.utc).isoformat(), task_id),
            )
            row = self._connection.execute(
                "SELECT * FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
        return _task_from_row(row) if row is not None else None


def _task_from_row(row: sqlite3.Row) -> Task:
    reminder_at = row["reminder_at"]
    completed_at = row["completed_at"]
    return Task(
        id=row["id"],
        title=row["title"],
        created_at=datetime.fromisoformat(row["created_at"]),
        reminder_at=(
            datetime.fromisoformat(reminder_at) if reminder_at is not None else None
        ),
        completed_at=(
            datetime.fromisoformat(completed_at) if completed_at is not None else None
        ),
    )
