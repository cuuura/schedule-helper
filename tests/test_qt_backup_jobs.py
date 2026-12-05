from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock, skipIf

from schedule_helper.desktop_store import DesktopStore

try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None


@skipIf(QApplication is None, "Qt requires PySide6")
class BackupJobsTests(TestCase):
    def test_completion_after_store_close_cannot_restart_backup_or_read_closed_store(self):
        from schedule_helper.desktop import KST, Workspace
        from schedule_helper.qt_backups import BackupJob

        app = QApplication.instance() or QApplication(["backup-jobs", "-platform", "offscreen"])
        with TemporaryDirectory() as directory:
            with DesktopStore(Path(directory) / "workspace.db") as store:
                window = Workspace(store)
                window.clock.stop()
                with mock.patch.object(BackupJob, "start") as start:
                    window._schedule_backup(datetime.now(KST))
                    start.assert_called_once()
                job = window.backup_job
                store.close()
                with mock.patch.object(window, "refresh") as refresh:
                    job.completed.emit(None, "")
                    app.processEvents()
                    refresh.assert_not_called()
                self.assertIsNone(window.backup_job)
                window.close()
