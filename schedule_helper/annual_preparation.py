"""Preserve the nominal preparation date accepted when an annual task is created."""

from datetime import date


def has_annual_preparations(database) -> bool:
    return database.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='annual_preparations'"
    ).fetchone() is not None


def ensure_annual_preparations(database) -> None:
    database.execute("""
        CREATE TABLE IF NOT EXISTS annual_preparations (
            task_id INTEGER PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
            preparation_date TEXT NOT NULL
        )
    """)


def save_annual_preparation(database, task_id: int, nominal: date) -> None:
    ensure_annual_preparations(database)
    database.execute("INSERT INTO annual_preparations(task_id,preparation_date) VALUES (?,?)",
                     (task_id, nominal.isoformat()))
