"""Verify readable palettes and painted inputs after either Windows color scheme."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

try:
    from PySide6.QtCore import QCoreApplication, QEvent, Qt
    from PySide6.QtGui import QColor, QPalette
    from PySide6.QtWidgets import QApplication, QComboBox, QMenu, QPlainTextEdit, QRadioButton, QSpinBox, QTableWidget
except ImportError:
    QApplication = None


def luminance(color):
    def channel(value):
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    return sum(weight * channel(value) for weight, value in zip((0.2126, 0.7152, 0.0722), color.getRgbF()))


@unittest.skipIf(QApplication is None, "Qt requires PySide6")
class DesktopThemeTests(unittest.TestCase):
    def test_settings_widgets_stay_legible_in_dark_and_light_host_palettes(self):
        from schedule_helper.desktop import apply_theme
        from schedule_helper.desktop_store import DesktopStore
        from schedule_helper.qt_preferences import PreferencesPanel
        from schedule_helper.qt_subscription_probe import SubscriptionProbeDialog

        app = QApplication.instance() or QApplication(["theme-test", "-platform", "offscreen"])
        previous = app.palette(), app.styleSheet(), app.style().objectName(), app.styleHints().colorScheme()
        role, group = QPalette.ColorRole, QPalette.ColorGroup

        def check(widget, foreground, background, state=group.Active):
            palette = widget.palette()
            levels = sorted(luminance(palette.color(state, color)) for color in (foreground, background))
            self.assertGreaterEqual((levels[1] + 0.05) / (levels[0] + 0.05), 4.5, widget.metaObject().className())

        def check_painted_preset(option):
            image = option.grab().toImage()
            width, height = image.width(), image.height()
            margin = round(6 * image.devicePixelRatio())
            surface = luminance(image.pixelColor(width - margin - 1, height // 2))
            values = [luminance(image.pixelColor(x, y))
                      for y in range(height // 4, height * 3 // 4)
                      for x in range(margin, width - margin)]
            ratios = [((max(surface, ink) + 0.05) / (min(surface, ink) + 0.05)) for ink in values]
            self.assertGreaterEqual(sum(value >= 4.5 for value in ratios), 5, option.accessibleName())

        try:
            with TemporaryDirectory() as directory, DesktopStore(Path(directory) / "styles.sqlite") as store:
                for scheme, surface in ((Qt.ColorScheme.Dark, "#161616"), (Qt.ColorScheme.Light, "#ffffff")):
                    with self.subTest(scheme=scheme):
                        app.styleHints().setColorScheme(scheme)
                        host = QPalette(app.palette())
                        host.setColor(role.Window, QColor(surface))
                        host.setColor(role.Base, QColor(surface))
                        app.setPalette(host)
                        apply_theme(app)
                        panel = PreferencesPanel(store, lambda: None, ordinary_workspace=False)
                        diagnostics = SubscriptionProbeDialog(panel)
                        menu = QMenu(panel)
                        table = QTableWidget(1, 1, panel)
                        try:
                            combo = panel.findChild(QComboBox)
                            spin = panel.findChild(QSpinBox)
                            ink = diagnostics.findChild(QPlainTextEdit)
                            popup = combo.view()
                            for widget in (combo, spin, ink, popup, menu, table):
                                widget.ensurePolished()
                            for widget in (combo, spin, ink, popup, table):
                                check(widget, role.Text, role.Base)
                                check(widget, role.HighlightedText, role.Highlight)
                            check(menu, role.WindowText, role.Window)
                            spin.setEnabled(False)
                            check(spin, role.Text, role.Base, group.Disabled)
                            panel.resize(640, 600)
                            panel.show()
                            app.processEvents()
                            presets = panel.findChildren(QRadioButton)
                            for state in (True, False):
                                option = next(item for item in presets if item.isChecked() == state)
                                check_painted_preset(option)
                            option.setEnabled(False)
                            check_painted_preset(option)
                            ink.resize(260, 100)
                            ink.setPlainText("현장 공문 비교 집계")
                            screenshot = ink.grab().toImage()
                            self.assertGreater(luminance(screenshot.pixelColor(screenshot.width() // 2, screenshot.height() * 3 // 4)), 0.8)
                        finally:
                            panel.close()
                            panel.deleteLater()
                            QCoreApplication.sendPostedEvents(panel, QEvent.Type.DeferredDelete)
        finally:
            palette, style_sheet, style, scheme = previous
            app.styleHints().setColorScheme(scheme)
            app.setStyle(style)
            app.setPalette(palette)
            app.setStyleSheet(style_sheet)
