"""One guard for every backup or restore job (automatic daily backup, manual backup, restore).

The workspace owns a single instance; the automatic scheduler and the 백업·복구 settings page both ask it before
starting a job. A second request is not queued: the caller reports ``BUSY_MESSAGE`` (or, for the scheduler, simply
tries again at its next tick) so no two snapshot jobs read or publish files at the same time. Only the GUI thread
touches it.
"""
from __future__ import annotations

BUSY_MESSAGE = "진행 중인 백업 또는 복원이 있습니다."


class BackupGuard:
    def __init__(self):
        self._owner: str | None = None

    @property
    def busy(self) -> bool:
        return self._owner is not None

    @property
    def owner(self) -> str | None:
        return self._owner

    def acquire(self, owner: str) -> bool:
        if self._owner is not None:
            return False
        self._owner = owner
        return True

    def release(self, owner: str) -> None:
        if self._owner == owner:
            self._owner = None
