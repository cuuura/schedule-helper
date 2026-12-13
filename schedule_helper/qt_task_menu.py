"""One right-click (context) menu for every list that shows tasks.

Every action calls the code the rest of the app already uses, so confirmations and the undo offer behave the
same as from the detail dialog, the board or the completion button:

* 완료 -> ``Workspace.complete`` (completion check and undo),
* 대기로 전환… -> ``Workspace.wait_task``,
* 상태 · 구분 · 완료 취소 -> ``operations.save_details`` (what the detail dialog saves), then ``offer_task_undo``,
* 중요도 -> ``operations.save_details`` with the importance level,
* 알림 미루기 -> the reminder engine's own snooze (``Workspace.snooze_panel_task``, as the panel's menu),
* 상세에서 마감 변경… -> the detail dialog with the focus on 실제 마감,
* 보관… -> ``PlanningStore.archive_task`` after a confirmation (the detail dialog's 이 업무 취소하기… is the same call with
  ``cancel=True``: a cancelled task is marked 취소 in the history and an annual one asks for a cancellation check, so
  the two stay separate and the labels say so).
"""
from __future__ import annotations

from sqlite3 import DatabaseError

from PySide6.QtCore import QElapsedTimer, QEvent, QObject, QPoint, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QAbstractItemView, QMenu, QMessageBox

MENU_NAME = "task.contextMenu"
_CLOSED = ("끝남", "완료")
_MOVABLE = ("할 일", "하는 중")


def _run(menu, point):
    """The one place a menu is shown (tests replace it)."""
    return menu.exec(point)


def _is_closed(task):
    return bool(task.get("completed_utc")) or task.get("status") in _CLOSED


def _task(store, ident):
    return next((row for row in store.tasks() if row["id"] == ident), None)


def _warn(host, error):
    QMessageBox.warning(host, "업무 변경", str(error))


def save_changes(host, ident, *, status=None, category=None, importance=None):
    """Save a status, category or importance change the way the detail dialog does; the undo offer follows."""
    from .operations import save_details, task_plan

    task = _task(host.store, ident)
    if task is None:
        host.refresh()
        return
    plan = task_plan(host.store, ident)
    details = {"internal_due": plan.get("internal_due") or "", "due_time": plan.get("due_time") or "",
               "condition": plan.get("condition", ""), "completion_check": plan.get("completion_check", ""),
               "priority": plan.get("priority", 0), "lead_days": plan.get("lead_days", 0),
               "anchor_task": plan.get("anchor_task"), "anchor_event": plan.get("anchor_event")}
    if "anchor_event_id" in plan:
        details["anchor_event_id"] = plan["anchor_event_id"]
    if importance is not None:  # the detail dialog keeps the 0..2 levels in the plan's priority, 낮음 only as importance
        details["importance"] = importance
        details["priority"] = importance if importance < 3 else 0
    try:
        transaction = save_details(
            host.store, task, task["title"], task["due"], details,
            task["category"] if category is None else category, task["recheck_date"], task["reminder_utc"],
            status=status or task["status"], recheck_time=task.get("recheck_time"))
    except (ValueError, RuntimeError, DatabaseError) as error:
        _warn(host, error)
        return
    if transaction and hasattr(host, "offer_task_undo"):
        host.offer_task_undo(transaction)
    host.refresh()


def edit_deadline(host, ident):
    from .qt_details import show_task

    task = _task(host.store, ident)
    if task is not None and show_task(host, host.store, task, focus="due"):
        host.refresh()


def archive(host, ident):
    from .command_store import CommandService
    from .planning import PlanningStore

    task = _task(host.store, ident)
    if task is None:
        host.refresh()
        return
    if QMessageBox.question(host, "업무 보관", f"'{task['title']}' 업무를 보관할까요?\n보관한 업무는 업무 기록의 "
                            "'보관된 업무'에서 되돌릴 수 있습니다.\n(취소로 기록하려면 상세 창의 '이 업무 취소하기…'를 쓰세요.)",
                            QMessageBox.Yes | QMessageBox.No,
                            QMessageBox.No) != QMessageBox.Yes:
        return
    commands = CommandService(host.store)
    prior = commands.recent_task_change(ident)
    try:
        done = PlanningStore(host.store).archive_task(ident)
    except (ValueError, RuntimeError, DatabaseError) as error:
        _warn(host, error)
        return
    if done:
        change = commands.recent_task_change(ident)
        if change and (not prior or prior["transaction"] != change["transaction"]):
            host.offer_task_undo(change["transaction"])
    host.refresh()


def _complete(host, ident):
    """Workspace.complete finishes the task (asking only a deliberate 완료 확인 문구) and returns its change; the main
    window offers its own 변경 취소 for it, as the panel offers 되돌리기 for a panel completion."""
    host.complete(ident)


BOARD_STATES = ("할 일", "하는 중", "기다리는 중", "끝남")


def can_move(source, target):
    """Board drag and drop rules: any open task may go to another lane; a finished task may only be reopened
    (할 일 / 하는 중), like the menu's 완료 취소 (a finished task cannot wait)."""
    if source not in BOARD_STATES or target not in BOARD_STATES or source == target:
        return False
    return target in _MOVABLE if source == "끝남" else True


def move_task(host, ident, target):
    """Change a task's state to a board lane through the code the menu uses; True when the move was started.

    할 일 / 하는 중 (also reopening from 끝남): save_details; 기다리는 중: the 대기 dialog (dismissing it leaves the task
    where it is); 끝남: Workspace.complete (asks only a deliberate completion question). One undo is offered."""
    task = _task(host.store, ident)
    if task is None:
        host.refresh()
        return False
    if not can_move("끝남" if _is_closed(task) else task["status"], target):
        return False
    if target in _MOVABLE:
        save_changes(host, ident, status=target)
    elif target == "끝남":
        _complete(host, ident)
    else:
        from .command_store import CommandService

        commands = CommandService(host.store)
        prior = commands.recent_task_change(ident)
        host.wait_task(ident)
        change = commands.recent_task_change(ident)
        if change and (not prior or prior["transaction"] != change["transaction"]) and hasattr(host, "offer_task_undo"):
            host.offer_task_undo(change["transaction"])
    return True


def open_task_link(host, link):
    from .qt_details import open_link

    if not open_link(link["url"]):
        QMessageBox.information(host, "링크 열기", "기본 브라우저로 링크를 열지 못했습니다.")


def add_link_actions(menu, task, host):
    """링크 열기 for a task with links: one action, or a submenu listing every link."""
    links = task.get("links") or ()
    if len(links) == 1:
        link = links[0]
        action = menu.addAction("링크 열기", lambda link=link: open_task_link(host, link))
        action.setToolTip(link["label"] or link["url"])
        action.setObjectName("task.menu.links")
    elif links:
        sub = menu.addMenu("링크 열기")
        sub.setObjectName("task.menu.links")
        for link in links:
            caption = link["label"] or link["url"]
            sub.addAction(caption if len(caption) <= 60 else caption[:59] + "…",
                          lambda link=link: open_task_link(host, link)).setToolTip(link["url"])


def build_menu(host, ident, parent=None):
    """The menu for one task, with only the items valid for its state; None when the task is gone."""
    task = _task(host.store, ident)
    if task is None:
        return None
    closed = _is_closed(task)
    menu = QMenu(parent or host)
    menu.setObjectName(MENU_NAME)
    menu.setAccessibleName("업무 메뉴 · " + task["title"])
    opener = menu.addAction("상세 열기", lambda: host.detail(ident))
    opener.setObjectName("task.menu.open")
    menu.setDefaultAction(opener)
    add_link_actions(menu, task, host)
    menu.addSeparator()
    if closed:
        menu.addAction("완료 취소", lambda: save_changes(host, ident, status="할 일")).setObjectName("task.menu.reopen")
    else:
        menu.addAction("완료", lambda: _complete(host, ident)).setObjectName("task.menu.complete")
        waiting = task["status"] == "기다리는 중"
        menu.addAction("대기 재확인 다시 설정…" if waiting else "대기로 전환…",
                       lambda: host.wait_task(ident)).setObjectName("task.menu.wait")
        moves = [state for state in _MOVABLE if state != task["status"]]
        if len(moves) == 1:  # one entry: no submenu, one click
            state = moves[0]
            menu.addAction(state + "으로" if state == "하는 중" else state + "로",
                           lambda state=state: save_changes(host, ident, status=state)).setObjectName(
                "task.menu.status." + state)
        elif moves:
            sub = menu.addMenu("상태")
            sub.setObjectName("task.menu.status")
            for state in moves:
                sub.addAction(state, lambda state=state: save_changes(host, ident, status=state)).setObjectName(
                    "task.menu.status." + state)
        action = menu.addAction("상세에서 마감 변경…", lambda: edit_deadline(host, ident))
        action.setObjectName("task.menu.due")
        action.setToolTip("상세 창을 열고 실제 마감 칸으로 이동합니다.")
    sub = menu.addMenu("구분 변경")
    sub.setObjectName("task.menu.category")
    names = [("미분류", "")] + [(row["name"], row["name"]) for row in host.store.categories()]
    for text, value in names:
        action = sub.addAction(text, lambda value=value: save_changes(host, ident, category=value))
        action.setCheckable(True)
        action.setChecked(value == (task["category"] or ""))
        action.setObjectName("task.menu.category." + (value or "none"))
    from .task_semantics import IMPORTANCE_LABELS

    sub = menu.addMenu("중요도")
    sub.setObjectName("task.menu.importance")
    current = task.get("importance", 0)
    for level, label in enumerate(IMPORTANCE_LABELS):
        action = sub.addAction(label, lambda level=level: save_changes(host, ident, importance=level))
        action.setCheckable(True)
        action.setChecked(level == current)
        action.setObjectName("task.menu.importance.%d" % level)
    if not closed and hasattr(host, "snooze_panel_task"):
        sub = menu.addMenu("알림 미루기")
        sub.setObjectName("panel.menu.snooze")
        sub.addAction("1시간 뒤", lambda: host.snooze_panel_task(ident, "hour")).setObjectName("panel.menu.snooze.hour")
        sub.addAction("내일 아침", lambda: host.snooze_panel_task(ident, "morning")).setObjectName(
            "panel.menu.snooze.morning")
    menu.addSeparator()
    action = menu.addAction("보관… (취소는 상세에서)", lambda: archive(host, ident))
    action.setObjectName("task.menu.archive")
    action.setToolTip("업무 기록의 '보관된 업무'로 옮깁니다. 취소로 남기려면 상세 창의 '이 업무 취소하기…'를 쓰세요.")
    return menu


def _default_resolve(index):
    value = index.data(Qt.ItemDataRole.UserRole)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


class TaskMenuController(QObject):
    """Right click (selects the row first) and Menu key / Shift+F10 (on the current row) for one view."""

    def __init__(self, view, host, resolve=_default_resolve, builder=None):
        super().__init__(view)
        self.view, self._host, self._resolve = view, host, resolve
        self._builder = builder or build_menu
        self._last = QElapsedTimer()
        view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        view.customContextMenuRequested.connect(self._mouse)
        view.installEventFilter(self)

    @property
    def host(self):
        return self._host() if callable(self._host) else self._host

    def _show(self, index, point):
        host = self.host
        ident = self._resolve(index) if index.isValid() else None
        if host is None or ident is None:
            return False
        if hasattr(self.view, "selectRow"):
            self.view.selectRow(index.row())
        self.view.setCurrentIndex(index)
        menu = self._builder(host, ident, self.view)
        if menu is None:
            host.refresh()
            return False
        _run(menu, point)
        return True

    def _mouse(self, position):
        self._show(self.view.indexAt(position), self.view.viewport().mapToGlobal(position))

    def _keyboard(self):
        if self._last.isValid() and self._last.elapsed() < 300:
            return True  # the key press and the platform's context-menu event are one request
        index = self.view.currentIndex()
        if not index.isValid():
            return False
        rect = self.view.visualRect(index)
        self._last.start()
        self._show(index, self.view.viewport().mapToGlobal(QPoint(rect.left() + 24, rect.bottom())))
        return True

    def eventFilter(self, watched, event):
        if watched is self.view:
            kind = event.type()
            if kind == QEvent.Type.KeyPress and (
                    event.key() == Qt.Key.Key_Menu
                    or (event.key() == Qt.Key.Key_F10 and event.modifiers() == Qt.KeyboardModifier.ShiftModifier)):
                return self._keyboard()
            if kind == QEvent.Type.ContextMenu and isinstance(event, QContextMenuEvent) \
                    and event.reason() == QContextMenuEvent.Reason.Keyboard:
                return self._keyboard()
        return False


def install(view: QAbstractItemView, host, resolve=_default_resolve, builder=None):
    """Give ``view`` the task menu. ``host`` is the Workspace (or a callable returning it); ``resolve(index)``
    returns the task id of a row, or None for rows that are not tasks. ``builder(host, ident, parent)`` makes the menu
    when a row can be something else than a task (the day popup's 학사 일정 rows)."""
    return TaskMenuController(view, host, resolve, builder)
