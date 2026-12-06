"""Stable identifiers for locating settings and navigation controls in tests.

Tests must not find these controls by visible Korean text or tab index: visible wording and tab order are
expected to change. Every identifier below is an ``objectName`` set in product code
(see docs/qa/SETTINGS-NAV-REDESIGN.md, SN-00).
"""
NAV = ("dashboard", "calendar", "board", "daily", "briefing", "annual", "records", "review", "materials", "settings")
SETTINGS_TABS = ("general", "ai", "metadata")
PLAN_TABS = ("annual", "waiting", "repeat", "archive", "records")


def nav_action(window, key):
    """The navigation QAction (``nav.<key>``); ``.trigger()`` navigates like a click."""
    from PySide6.QtGui import QAction
    assert key in NAV, key
    action = window.findChild(QAction, f"nav.{key}")
    assert action is not None, key
    return action


def settings_tab(window):
    """Key of the visible settings tab, e.g. ``general`` or ``ai``."""
    return window.settings_page.currentWidget().objectName().removeprefix("settingsTab.")


def show_settings_tab(window, key):
    from PySide6.QtWidgets import QWidget
    assert key in SETTINGS_TABS, key
    window.settings_page.setCurrentWidget(window.settings_page.findChild(QWidget, f"settingsTab.{key}"))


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
