"""Right-click (and Menu key / Shift+F10) menus for the 확인함 and 미처리 자료함 lists.

Same behaviour as :mod:`qt_task_menu` (which these reuse: row is selected first, ``_run`` shows the menu), but the rows are
review entries or saved materials. Every item calls the code of the row's own action button, so confirmations stay.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMenu

from . import qt_task_menu
from .qt_task_menu import TaskMenuController

REVIEW_MENU_NAME = "review.contextMenu"
INBOX_MENU_NAME = "inbox.contextMenu"


class ListMenuController(TaskMenuController):
    """``build(ident, view)`` returns the menu of a row (or None); ``resolve(index)`` returns the row's id or None."""

    def __init__(self, view, build, resolve):
        self._build = build
        super().__init__(view, None, resolve)

    @property
    def host(self):
        return self.view

    def _show(self, index, point):
        ident = self._resolve(index) if index.isValid() else None
        if ident is None:
            return False
        self.view.setCurrentIndex(index)
        menu = self._build(ident, self.view)
        if menu is None:
            return False
        qt_task_menu._run(menu, point)
        return True

    def _keyboard(self):
        index = self.view.currentIndex()
        if not index.isValid() or self._resolve(index) is None:
            return False  # another menu (the task menu of the same list) may own this row
        return super()._keyboard()


def review_ident(index):
    value = index.data(Qt.ItemDataRole.UserRole)
    return value if isinstance(value, str) and value.startswith("review/") else None


def build_review_menu(host, ident):
    """The 확인함 row's actions: the buttons of the area below the list, or opening the row for the kinds handled elsewhere."""
    position = int(ident.split("/")[1])
    if position >= len(host.review_items):
        return None
    review = host.review_items[position]
    item = host.entries.currentItem()
    host._sync_review_actions(force=True)  # the area below the list is for this row now
    actions = host.review_actions
    menu = QMenu(host.entries)
    menu.setObjectName(REVIEW_MENU_NAME)
    menu.setAccessibleName("확인함 메뉴 · " + (review["title"] or review["caption"]).splitlines()[0])
    kind = review["kind"]
    if kind == "waiting":
        for text, name in (("계속 대기", "keep"), ("이전 상태 복귀", "restore"), ("완료", "complete")):
            menu.addAction(text, lambda text=text: actions._resolve_waiting(text)).setObjectName("review.menu." + name)
    elif kind == "habit":
        menu.addAction("확인…", actions._confirm_habit).setObjectName("review.menu.confirm")
        menu.addAction("제외", actions._dismiss_habit).setObjectName("review.menu.dismiss")
    elif kind == "annual":
        for text, name, choice in (("올해도 진행", "proceed", "올해도 진행"), ("날짜 바꿔 등록…", "dates", "날짜 바꿔 등록"),
                                   ("나중에", "later", "아직 모름"), ("올해 해당 없음", "skip", "올해 해당 없음")):
            menu.addAction(text, lambda choice=choice: actions._decide_annual(choice)).setObjectName("review.menu." + name)
        menu.addSeparator()
        opener = menu.addAction("연간 업무 탭에서 보기", lambda: host.open_row(item))
        opener.setObjectName("review.menu.open")
    else:
        opener = menu.addAction("열기", lambda: host.open_row(item))
        opener.setObjectName("review.menu.open")
        menu.setDefaultAction(opener)
    return menu


def install_review_menu(host):
    """Give the 확인함 list (``host.entries``, shared with the task lists) its menu; task rows keep the task menu."""
    return ListMenuController(host.entries, lambda ident, view: build_review_menu(host, ident), review_ident)
