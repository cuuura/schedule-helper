"""A passive panel makes room for its own foreground windows only."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipIf
from unittest.mock import patch

try:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialog, QWidget
except ImportError:
    QApplication = None


@skipIf(QApplication is None, "Qt requires PySide6")
class WorkspaceYieldTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["overlay-workspace-yield", "-platform", "offscreen"])

    def make_windows(self):
        from schedule_helper.desktop import Workspace
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.qt_overlay import OverlayController

        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = DesktopStore(Path(folder.name) / "workspace.sqlite3")
        self.addCleanup(store.close)
        workspace = Workspace(store)
        self.addCleanup(workspace.close)
        with patch("schedule_helper.qt_overlay._WindowsInput", return_value=None):
            overlay = OverlayController(lambda: None, lambda: None, lambda _: None)
        self.addCleanup(overlay.close)
        workspace.attach_overlay(overlay)
        return workspace, overlay

    def assert_panel(self, overlay, *, header, body):
        self.assertEqual((overlay.header.isVisible(), overlay.body.isVisible()), (header, body))

    def test_new_setup_dialog_yields_before_a_click_then_restores_passively(self):
        from schedule_helper.onboarding import SetupWizard

        workspace, overlay = self.make_windows()
        wizard = SetupWizard(workspace)
        self.addCleanup(wizard.close)
        with patch.object(self.app, "activeWindow", return_value=None) as foreground:
            overlay.show()
            self.assert_panel(overlay, header=True, body=True)
            wizard.move(overlay.header.frameGeometry().topLeft())
            foreground.return_value = wizard
            wizard.show()
            self.app.processEvents()
            self.assert_panel(overlay, header=False, body=False)
            self.assertTrue(wizard.isVisible())
            external = QWidget()
            self.addCleanup(external.close)
            foreground.return_value = external
            QTest.qWait(120)
            self.assert_panel(overlay, header=True, body=True)
            self.assertFalse(overlay._editing)
            self.assertIs(self.app.activeWindow(), external)

    def test_restored_dashboard_yields_only_when_activated_and_never_overrides_manual_hide(self):
        workspace, overlay = self.make_windows()
        with patch.object(self.app, "activeWindow", return_value=None) as foreground:
            overlay.show()
            workspace.move(overlay.header.frameGeometry().topLeft() - QPoint(22, 22))
            foreground.return_value = workspace
            workspace.show()
            self.app.processEvents()
            self.assert_panel(overlay, header=False, body=False)
            overlay._toggle_visible()
            foreground.return_value = None
            workspace.showMinimized()
            self.app.processEvents()
            self.assert_panel(overlay, header=False, body=False)
            overlay._toggle_visible()
            self.assert_panel(overlay, header=True, body=True)
            # Losing foreground through minimize restores a temporarily yielded panel.
            workspace.showNormal()
            foreground.return_value = workspace
            overlay._poll_pointer()
            self.assert_panel(overlay, header=False, body=False)
            workspace.setWindowState(Qt.WindowState.WindowMinimized)
            self.app.processEvents()
            self.assert_panel(overlay, header=True, body=True)

    def test_nonoverlap_and_appbar_are_exempt_and_edge_keeps_user_intent(self):
        workspace, overlay = self.make_windows()
        dialog = QDialog(workspace)
        self.addCleanup(dialog.close)
        dialog.resize(64, 48)
        with patch.object(self.app, "activeWindow", return_value=None) as foreground:
            overlay.show()
            area = overlay.header.screen().availableGeometry()
            with patch("schedule_helper.qt_overlay.QCursor.pos", return_value=area.topLeft()):
                overlay.configure(replace(overlay._preferences, placement=1))
                dialog.move(area.topLeft())
                foreground.return_value = dialog
                dialog.show()
                self.app.processEvents()
                self.assert_panel(overlay, header=True, body=False)
                dialog.move(overlay.header.frameGeometry().topLeft())
                self.app.processEvents()
                self.assert_panel(overlay, header=False, body=False)
                # A successful native reservation must stay present.
                overlay._actual_placement = 2
                overlay._poll_pointer()
                self.assert_panel(overlay, header=True, body=True)
