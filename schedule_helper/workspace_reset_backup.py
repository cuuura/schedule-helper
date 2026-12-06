"""Create the local recovery copy required before resetting work data."""
from contextlib import closing, nullcontext
from datetime import datetime
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import attachments
from .planning import KST, PlanningStore
from .working_database import validate_workspace_snapshot


def create_reset_backup(store, *, storage_locked=False, now=None) -> Path:
    """Publish a verified snapshot. Final reset calls this before any destructive write.

    The reset caller already holds the attachment storage lock and a SQLite write
    reservation. The existing backup implementation reads through a separate connection.
    """
    directory = PlanningStore(store).backup_directory
    day = (now or datetime.now(KST)).astimezone(KST).date()
    destination = directory / f"automatic-{day.isoformat()}-reset-{uuid4().hex}.sqlite3"
    lock = nullcontext() if storage_locked else attachments.storage_lock(store.path)
    with lock:
        if directory.resolve() != directory:
            raise OSError("자동 백업 폴더에 링크나 재분석 경로가 있습니다.")
        directory.mkdir(exist_ok=True)
        with TemporaryDirectory(prefix=".schedule-reset-", dir=directory) as location:
            staged = Path(location) / "snapshot.sqlite3"
            PlanningStore.copy_database(store.path, staged)
            with closing(sqlite3.connect(staged.as_uri() + "?mode=ro", uri=True, timeout=5)) as backup:
                validate_workspace_snapshot(backup, full=True)
            with staged.open("r+b") as stream:
                os.fsync(stream.fileno())
            if directory.resolve() != directory:
                raise OSError("자동 백업 폴더가 변경되었습니다.")
            # Publish without replacing any existing backup with the same name.
            if os.name == "nt":
                staged.rename(destination)
            else:
                os.link(staged, destination)
                fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
    return destination
