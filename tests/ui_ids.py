"""Stable identifiers for locating settings and navigation controls in tests.

Tests must not find these controls by visible Korean text or tab index: visible wording and tab order are
expected to change. Every identifier below is an ``objectName`` set in product code
(see docs/qa/SETTINGS-NAV-REDESIGN.md, SN-00).
"""
NAV = ("dashboard", "calendar", "board", "daily", "briefing", "annual", "records", "academic", "review", "materials", "settings")
SETTINGS_CATEGORIES = ("general", "sync", "categories", "habits", "academic", "ai", "backup", "troubleshoot")
PLAN_TABS = ("annual", "repeat", "records")


def nav_action(window, key):
    """The navigation QAction (``nav.<key>``); ``.trigger()`` navigates like a click."""
    from PySide6.QtGui import QAction
    assert key in NAV, key
    action = window.findChild(QAction, f"nav.{key}")
    assert action is not None, key
    return action


def settings_category(window):
    """Key of the open settings category, e.g. ``general`` or ``ai`` (the page ``settingsPage.<key>``)."""
    return window.settings_page.currentWidget().objectName().removeprefix("settingsPage.")


def show_settings_category(window, key):
    """Click the category button ``settingsCat.<key>`` (a real button with its own AutomationId)."""
    from PySide6.QtWidgets import QPushButton
    assert key in SETTINGS_CATEGORIES, key
    category = window.findChild(QPushButton, f"settingsCat.{key}")
    assert category is not None, key
    category.click()


def expand_section(window, key):
    """Expand a collapsible general-settings section (``notify``, ``panel`` or ``workday``)."""
    from PySide6.QtWidgets import QToolButton
    toggle = window.findChild(QToolButton, f"prefs.sectionToggle.{key}")
    assert toggle is not None, key
    if not toggle.isChecked():
        toggle.click()
    return toggle


def plan_tab(window):
    return window.plan_panel.current_tab_key()


def button(root, name):
    from PySide6.QtWidgets import QPushButton
    found = root.findChild(QPushButton, name)
    assert found is not None, name
    return found


def preset_option(panel, preset_key, index):
    """Radio button of a general-settings preset, e.g. ``("notificationMode", 0)``."""
    from PySide6.QtWidgets import QRadioButton
    for option in panel.findChildren(QRadioButton, "preferenceOption"):
        if option.property("presetKey") == preset_key and option.property("choiceIndex") == index:
            return option
    raise AssertionError((preset_key, index))
