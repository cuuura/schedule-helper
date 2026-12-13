"""Packaged advanced-settings screenshot and text contrast check."""

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QComboBox, QDateEdit, QKeySequenceEdit, QLineEdit, QRadioButton, QScrollArea,
    QSpinBox, QToolButton, QWidget,
)

from .qt_preferences import PreferencesPanel

_CONTROLS = (
    (QComboBox, "패널 높이"),
    (QSpinBox, "마우스를 올렸을 때 보이는 정도"),
    (QKeySequenceEdit, "패널 숨김 단축키"),
    (QLineEdit, "근무 종료 시각"),
    (QDateEdit, "근무 예외 날짜"),
)


def seed_dark_host(app):
    """Exercise dark input defaults without modifying the Windows profile."""
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    from . import theme

    dark = theme.TABLES["standard"]["dark"]
    palette = QPalette(app.palette())
    for role in (QPalette.Window, QPalette.Base, QPalette.AlternateBase, QPalette.Button):
        palette.setColor(role, QColor(dark["surface"]))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        palette.setColor(role, QColor(dark["ink"]))
    app.setPalette(palette)
    if app.palette().color(QPalette.Base).name() != dark["surface"]:
        raise RuntimeError("Could not seed dark input colors for the settings snapshot")


def open_advanced(window):
    area = window.screen().availableGeometry()
    size = window.size()
    size.setWidth(min(1080, area.width() - 28))
    size.setHeight(min(760, area.height() - 50))
    window.resize(size)
    QWidget.move(window, area.center() - window.rect().center())
    window.navigate("설정")
    window.show_settings_category("general")
    general = window.settings_page.currentWidget().findChild(QScrollArea, "preferencesScroll")
    panel = general.findChild(PreferencesPanel)
    # The panel and workday sections hold four of the five measured controls; the work card holds the fifth.
    for key in ("panel", "workday"):
        panel.findChild(QToolButton, f"prefs.sectionToggle.{key}").setChecked(True)
    # The work-end field is empty by design (설정 안 함) and then paints only its placeholder. Show typed text so the
    # contrast measurement sees real input; setText does not commit, so the fixture database is not changed.
    work_end = next(field for field in panel.findChildren(QLineEdit) if field.accessibleName() == "근무 종료 시각")
    if not work_end.text():
        work_end.setText("18:00")
    return general, panel


def _luminance(color):
    def linear(channel):
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4

    return sum(weight * linear(channel) for weight, channel in zip((0.2126, 0.7152, 0.0722), color.getRgbF()))


def _painted_text(control, background):
    # Sample the value interior, away from borders, arrows and separators.
    image = control.grab().toImage()
    scale = image.devicePixelRatio()
    x0, x1 = round(7 * scale), min(round(245 * scale), image.width() * 4 // 5)
    y0, y1 = image.height() // 4, image.height() * 3 // 4
    values = [_luminance(image.pixelColor(x, y)) for y in range(y0, y1) for x in range(x0, x1)]
    background_pixels = sum(abs(value - background) < 0.08 for value in values)
    dark_glyphs = sum((background + 0.05) / (value + 0.05) >= 4.5 for value in values)
    if not values or background_pixels < len(values) // 2 or dark_glyphs < 3:
        raise RuntimeError(f"Missing readable painted value for {control.metaObject().className()}")
    return dark_glyphs


def check_advanced(general, panel):
    group = panel.findChild(QWidget, "prefs.sectionBody.panel")
    general.verticalScrollBar().setValue(group.mapTo(general.widget(), QPoint()).y() - 8)
    ratios, painted = [], []
    visible = 0
    viewport = general.viewport()
    for field_type, name in _CONTROLS:
        field = next(field for field in panel.findChildren(field_type) if field.accessibleName() == name)
        editor = field.findChild(QLineEdit) or field
        palette = editor.palette()
        state = QPalette.Active if editor.isEnabled() else QPalette.Disabled
        background, ink = (_luminance(palette.color(state, role)) for role in (QPalette.Base, QPalette.Text))
        ratio = (background + 0.05) / (ink + 0.05)
        if ratio < 4.5:
            raise RuntimeError(f"Insufficient settings text contrast ({ratio:.2f}:1)")
        ratios.append(ratio)
        painted.append(_painted_text(editor, background))
        # The panel section is long (monitor picture, size steps), so each control is scrolled into view in turn.
        general.ensureWidgetVisible(field, 0, 24)
        center = field.mapTo(viewport, field.rect().center())
        visible += viewport.rect().contains(center)
    if visible < 3:
        raise RuntimeError("Advanced controls did not fit the captured settings viewport")
    print(f"advanced-contrast dark-input controls={len(ratios)} visible={visible} "
          f"minimum-ratio={min(ratios):.2f}:1 minimum-painted-ink={min(painted)}", flush=True)


def check_general(panel):
    # 평소 상태 appears only with 가장자리로 비키기; the default (화면 위에 띄우기) shows the other three groups.
    options = [option for option in panel.findChildren(QRadioButton, "preferenceOption") if option.isVisibleTo(panel)]
    selected = [option for option in options if option.isChecked()]
    if len(options) != 11 or len(selected) != 3 or len({option.property("preset") for option in selected}) != 3:
        raise RuntimeError("General settings did not render three selected presets in distinct groups")
    painted = []
    for option in options:
        if option.fontMetrics().horizontalAdvance(option.text()) + 16 > option.width():
            raise RuntimeError(f"General settings text was clipped: {option.accessibleName()}")
        image = option.grab().toImage()
        margin = round(6 * image.devicePixelRatio())
        width, height = image.width(), image.height()
        background = _luminance(image.pixelColor(width - margin - 1, height // 2))
        values = [_luminance(image.pixelColor(x, y)) for y in range(height // 4, height * 3 // 4)
                  for x in range(margin, width - margin)]
        legible = sum((max(value, background) + 0.05) / (min(value, background) + 0.05) >= 4.5 for value in values)
        if legible < 3:
            raise RuntimeError(f"Missing readable preset text: {option.accessibleName()}")
        painted.append(legible)
    print(f"general-contrast presets={len(options)} selected={len(selected)} minimum-painted-ink={min(painted)}", flush=True)
