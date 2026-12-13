"""Top navigation bar: grouped tabs, count badges and compact menus (docs/ux/settings-nav/README.md section 3).

Layout: 보기 (5 pages) | 계획·기록 (3 pages) ---- 확인함 · 미처리 자료함 | 설정.
Below ``NavigationBar.threshold`` logical pixels the two left groups collapse into "보기 ▾" and "계획·기록 ▾" menus
(the current page stays visible as a selected tab) and the right group shortens its labels without being hidden.
The threshold is measured from the widgets' own size hints, never hard-coded.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMenu, QSizePolicy, QToolButton

from . import shortcuts

VIEW_SECTIONS = ("통합 현황", "달력", "업무 진행판", "일자별 업무", "브리핑")
PLAN_SECTIONS = ("연간 업무", "업무 기록", "학사 일정")
INBOX_SECTIONS = ("확인함", "미처리 자료함")
SETTINGS_SECTION = "설정"
SHORT_TEXT = {"미처리 자료함": "미처리"}
FULL_TEXT = {}
MARGIN = 24  # logical pixels added to the measured width (bold checked tabs, badge digits)

NAVIGATION_STYLE = """
QFrame#navigation {background:@surface@;border-bottom:1px solid @line@;}
QFrame#navigation QToolButton {background:@surface@;color:@ink_soft@;border:0;border-bottom:3px solid transparent;border-radius:0;padding:9px 10px;}
QFrame#navigation QToolButton[badge="true"] {padding-right:34px;}
QFrame#navigation QToolButton::menu-indicator {image:none;width:0;}
QFrame#navigation QToolButton:checked {color:@nav_active~ink_strong~30@;border-bottom:3px solid @accent@;font-weight:bold;}
QFrame#navigation QToolButton:hover,QFrame#navigation QToolButton:focus {background:@surface_hover@;}
QFrame#navigation QToolButton:pressed {background:@surface_pressed@;}
QFrame#navSeparator {background:@line@;min-width:1px;max-width:1px;}
QLabel#navBadge {background:@danger_line@;color:@primary_ink@;border-radius:9px;font-size:8pt;font-weight:700;padding:0 5px;}
"""


class NavButton(QToolButton):
    """A tab button that can carry a red count pill on its right edge."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.badge = QLabel(self)
        self.badge.setObjectName("navBadge")
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.badge.setFixedHeight(18)
        self.badge.setMinimumWidth(18)
        self.badge.hide()

    def set_badge(self, count: int):
        shown = count > 0
        if shown:
            self.badge.setText("99+" if count > 99 else str(count))
            self.badge.adjustSize()
        self.badge.setVisible(shown)
        if self.property("badge") != shown:
            self.setProperty("badge", shown)
            self.style().unpolish(self)
            self.style().polish(self)
        self.updateGeometry()
        self._place_badge()

    def _place_badge(self):
        self.badge.move(self.width() - 10 - self.badge.width(), (self.height() - self.badge.height()) // 2 - 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_badge()


def _separator(parent):
    line = QFrame(parent)
    line.setObjectName("navSeparator")
    line.setFixedHeight(20)
    line.setAccessibleName("")
    return line


class NavigationBar(QFrame):
    """Owns the navigation QActions (``nav.<key>``) and the compact/wide presentation."""

    def __init__(self, window, keys: dict[str, str], navigate, key_of=None):
        """``key_of(shortcut id)`` gives the key now in force (the registry's default when omitted)."""
        super().__init__(window)
        self.setObjectName("navigation")
        self.setAccessibleName("화면 이동")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.keys = keys
        self._key_of = key_of or (lambda identifier: shortcuts.normalize(shortcuts.BY_ID[identifier].default))
        self.actions_by_name: dict[str, QAction] = {}
        self.buttons: dict[str, NavButton] = {}
        self.counts: dict[str, int] = {}
        self.compact = False
        self.current = ""
        self.hidden: set[str] = set()  # tabs switched off in the settings; the current page's tab stays visible
        self._needed = None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 10, 1)  # the frame's 1px bottom border stays visible
        layout.setSpacing(1)
        self._layout = layout
        self.view_menu = self._group_button("보기", "view", VIEW_SECTIONS, layout, window, navigate)
        self._separators = [_separator(self)]
        layout.addWidget(self._separators[0])
        self.plan_menu = self._group_button("계획·기록", "plan", PLAN_SECTIONS, layout, window, navigate)
        layout.addStretch(1)
        for name in INBOX_SECTIONS:
            self._tab(name, layout, window, navigate)
        self._separators.append(_separator(self))
        layout.addWidget(self._separators[1])
        self._tab(SETTINGS_SECTION, layout, window, navigate)
        self.group_names = {"보기": VIEW_SECTIONS, "계획·기록": PLAN_SECTIONS}
        self._shortcuts = []
        self._shortcut_target: dict = {}
        for name in VIEW_SECTIONS + PLAN_SECTIONS:
            self._shortcut(window, self._key_of(shortcuts.TAB_IDS[name]), name, navigate)
        self._shortcut(window, self._key_of(shortcuts.SETTINGS_ID), SETTINGS_SECTION, navigate)
        self._sync_tooltips()

    # -- construction -------------------------------------------------------------------------------------------
    def _tab(self, name, layout, window, navigate):
        key = self.keys[name]
        action = QAction(FULL_TEXT.get(name, name), window)
        action.setObjectName(f"nav.{key}")
        action.setCheckable(True)
        action.triggered.connect(lambda _=False, section=name: navigate(section))
        button = NavButton(self)
        button.setDefaultAction(action)
        button.setObjectName(f"nav.{key}")
        button.setAccessibleName(name)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        layout.addWidget(button)
        self.actions_by_name[name] = action
        self.buttons[name] = button
        return button

    def _group_button(self, caption, key, sections, layout, window, navigate):
        for name in sections:
            self._tab(name, layout, window, navigate)
        menu_button = QToolButton(self)
        menu_button.setObjectName(f"nav.group.{key}")
        menu_button.setText(f"{caption} ▾")
        menu_button.setAccessibleName(caption)
        menu_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(menu_button)
        menu.setObjectName(f"nav.group.{key}.menu")
        for name in sections:
            menu.addAction(self.actions_by_name[name])
        menu_button.setMenu(menu)
        menu_button.hide()
        layout.addWidget(menu_button)
        return menu_button

    def _shortcut(self, window, sequence, name, navigate):
        shortcut = QShortcut(QKeySequence(sequence), window)
        shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        shortcut.activated.connect(lambda section=name: navigate(section))
        self._shortcuts.append(shortcut)
        self._shortcut_target[shortcut] = name

    def _shortcut_id(self, name):
        return shortcuts.SETTINGS_ID if name == SETTINGS_SECTION else shortcuts.TAB_IDS[name]

    def _sync_tooltips(self):
        for name in VIEW_SECTIONS + PLAN_SECTIONS + (SETTINGS_SECTION,):
            key = shortcuts.display(self._key_of(self._shortcut_id(name)))
            self.buttons[name].setToolTip(f"{name} ({key})")

    def apply_keys(self, key_of=None):
        """Follow a changed shortcut setting: the keys of the QShortcuts and the tooltips."""
        if key_of is not None:
            self._key_of = key_of
        for shortcut, name in self._shortcut_target.items():
            key = QKeySequence(self._key_of(self._shortcut_id(name)))
            if shortcut.key() != key:
                shortcut.setKey(key)
        self._sync_tooltips()

    # -- state --------------------------------------------------------------------------------------------------
    def set_count(self, name: str, count: int):
        if self.counts.get(name) == count:
            return
        self.counts[name] = count
        self.buttons[name].set_badge(count)
        self._update_names(name)
        self._needed = None
        self._update_mode()

    def _update_names(self, name):
        count = self.counts.get(name, 0)
        self.buttons[name].setAccessibleName(f"{name}, {count}건" if count else name)

    def set_hidden(self, name: str, hidden: bool):
        """Hide or restore one tab (its shortcut and menu entry follow); the page itself is still reachable by navigate()."""
        if (name in self.hidden) == hidden:
            return
        self.hidden.symmetric_difference_update({name})
        for shortcut, target in self._shortcut_target.items():
            if target == name:
                shortcut.setEnabled(not hidden)
        self._needed = None
        self._apply(self.compact)
        self._update_mode()

    def _shown(self, name: str) -> bool:
        return name not in self.hidden or name == self.current

    def set_current(self, name: str):
        self.current = name
        for section, action in self.actions_by_name.items():
            action.setChecked(section == name)
        self._apply(self.compact)

    # -- measurement and mode -----------------------------------------------------------------------------------
    @property
    def threshold(self) -> int:
        """Logical width below which the bar collapses: measured width of the fully expanded row plus MARGIN."""
        if self._needed is None:
            self._needed = self._measure() + MARGIN
        return self._needed

    def _measure(self) -> int:
        """Width of every tab and the right group in one row, from the widgets' own size hints."""
        shortened = {name: self.actions_by_name[name].text() for name in SHORT_TEXT}
        for name in SHORT_TEXT:
            self.actions_by_name[name].setText(FULL_TEXT.get(name, name))
        widgets = [self.buttons[name] for name in VIEW_SECTIONS + PLAN_SECTIONS + INBOX_SECTIONS + (SETTINGS_SECTION,)
                   if name not in self.hidden]
        for widget in widgets + self._separators:
            widget.ensurePolished()
        widths = [widget.sizeHint().width() for widget in widgets] + [widget.sizeHint().width() for widget in self._separators]
        gaps = self._layout.spacing() * (len(widths) - 1)
        margins = self._layout.contentsMargins()
        for name, text in shortened.items():
            self.actions_by_name[name].setText(text)
        return sum(widths) + gaps + margins.left() + margins.right()

    def _apply(self, compact: bool):
        self.compact = compact
        self.setProperty("compact", compact)
        for name in self.actions_by_name:
            self.actions_by_name[name].setVisible(self._shown(name))  # also drops/restores the compact-menu entry
        for sections, menu_button in ((VIEW_SECTIONS, self.view_menu), (PLAN_SECTIONS, self.plan_menu)):
            for name in sections:
                self.buttons[name].setVisible(self._shown(name) and (not compact or name == self.current))
            menu_button.setVisible(compact)
        for name in SHORT_TEXT:
            self.actions_by_name[name].setText(SHORT_TEXT[name] if compact else FULL_TEXT.get(name, name))
        self.buttons["미처리 자료함"].setToolTip("미처리 자료함" if compact else "")
        self._layout.invalidate()

    def _update_mode(self):
        compact = self.width() < self.threshold
        if compact != self.compact:
            self._apply(compact)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_mode()

    def showEvent(self, event):
        super().showEvent(event)
        self._needed = None
        self._update_mode()

    def changeEvent(self, event):
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange, QEvent.Type.ApplicationFontChange):
            self._needed = None
        super().changeEvent(event)
