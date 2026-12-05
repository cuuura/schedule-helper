"""The always-on desktop panel and its Windows input boundary."""

from __future__ import annotations

import ctypes
import sys
from collections.abc import Callable, Iterable, Mapping
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, QPoint, QRect, QTimer, Qt
from PySide6.QtGui import QCursor, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from .overlay_placement import (DEFAULT_HOTKEY, OverlaySettings, WindowsAppBar,
                                hotkey_native, hotkey_text, select_tasks)

_TEAL = "#14685D"
_PANEL_WIDTH = 352
_PANEL_HEIGHT = 420
_HEADER_HEIGHT = 48
_GROUPS = ("마감 초과", "알림 도달", "24시간 이내", "미리 챙길 일", "기다리는 중", "마감일 없음")
_TOOL_FLAGS = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint

_STYLE = """
QWidget#overlayHeader { background: #14685d; color: white; border-radius: 8px; }
QWidget#overlayBody, QWidget#overlayAlert { background: #f8fbf9; border: 1px solid #c9dfd8; border-radius: 8px; }
QLabel#countChip { background: #25796d; color: white; border-radius: 9px; padding: 3px 8px; }
QWidget#overlayHeader[urgent="true"], QWidget#overlayBody[urgent="true"] { border: 2px solid #e8a744; }
QLabel#countChip[urgent="true"] { background: #ffe5b2; color: #663805; }
QPushButton#headerAction { background: transparent; color: white; border: none; padding: 5px 4px; text-align: left; font-weight: 700; }
QPushButton#dashboard { background: #25796d; color: white; border: none; border-radius: 5px; padding: 5px 8px; }
QPushButton#dashboard:hover, QPushButton#headerAction:hover { background: #307f73; }
QWidget#taskList, QScrollArea#taskScroll { background: transparent; border: none; }
QLabel#groupTitle { color: #37534d; font-weight: 700; padding: 7px 1px 2px 1px; }
QFrame#taskCard { background: white; border: 1px solid #dce9e4; border-radius: 6px; }
QFrame#taskCard[tone="late"] { background: #fff0ed; border-color: #efcbc3; border-left: 3px solid #a74432; }
QFrame#taskCard[tone="soon"] { background: #fff7e7; border-color: #f1dfb8; border-left: 3px solid #9c601b; }
QLabel#taskTitle { color: #1a2d27; font-weight: 650; }
QLabel#taskMeta, QLabel#empty { color: #48655d; }
QLabel#taskMeta[tone="late"] { color: #912f23; }
QLabel#taskMeta[tone="soon"] { color: #865217; }
QLabel#recommendedStart { color: #626c67; }
QWidget#overlayFooter { background: #e6f2ed; border-radius: 6px; }
QPushButton#footerAction, QPushButton#completeAction { color: #145d51; background: white; border: 1px solid #c3dcd3; border-radius: 5px; padding: 4px 8px; }
QPushButton#footerAction:hover, QPushButton#completeAction:hover { background: #edf8f3; }
QPushButton#footerAction:focus, QPushButton#completeAction:focus { border-color: #14685d; }
"""


def _text(value: str, name: str = "", *, wrap: bool = False) -> QLabel:
    label = QLabel(value)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setObjectName(name)
    label.setWordWrap(wrap)
    return label


def _button(text: str, name: str, action: Callable[[], Any]) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    button.clicked.connect(action)
    return button


class _WindowsInput:
    """Only the HWND styles, activation and global shortcuts use Win32."""

    _EX_STYLE = -20
    _TRANSPARENT = 0x00000020
    _TOOL = 0x00000080
    _APP_WINDOW = 0x00040000
    _LAYERED = 0x00080000
    _NO_ACTIVATE = 0x08000000
    _FRAME_WITHOUT_ACTIVATION = 0x0037

    def __init__(self) -> None:
        win = self.win = ctypes.WinDLL("user32", use_last_error=True)
        hwnd = wintypes.HWND
        signatures = (
            ("GetWindowLongW", (hwnd, ctypes.c_int), wintypes.LONG),
            ("SetWindowLongW", (hwnd, ctypes.c_int, wintypes.LONG), wintypes.LONG),
            ("SetWindowPos", (hwnd, hwnd, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT), wintypes.BOOL),
            ("ShowWindow", (hwnd, ctypes.c_int), wintypes.BOOL),
            ("GetForegroundWindow", (), hwnd),
            ("SetForegroundWindow", (hwnd,), wintypes.BOOL),
            ("IsWindowVisible", (hwnd,), wintypes.BOOL),
            ("GetWindowThreadProcessId", (hwnd, ctypes.POINTER(wintypes.DWORD)), wintypes.DWORD),
            ("RegisterHotKey", (hwnd, ctypes.c_int, wintypes.UINT, wintypes.UINT), wintypes.BOOL),
            ("UnregisterHotKey", (hwnd, ctypes.c_int), wintypes.BOOL),
        )
        for name, argtypes, restype in signatures:
            member = getattr(win, name)
            member.argtypes = argtypes
            member.restype = restype

    def style(self, hwnd: int, *, passive: bool, transparent: bool = False) -> None:
        old = self.win.GetWindowLongW(hwnd, self._EX_STYLE)
        value = (old | self._TOOL) & ~(self._APP_WINDOW | self._TRANSPARENT | self._NO_ACTIVATE)
        if passive:
            value |= self._NO_ACTIVATE
        if transparent:
            value |= self._LAYERED | self._TRANSPARENT
        if value != old:
            self.win.SetWindowLongW(hwnd, self._EX_STYLE, value)
            self.win.SetWindowPos(hwnd, None, 0, 0, 0, 0, self._FRAME_WITHOUT_ACTIVATION)

    def foreground(self) -> int:
        return int(self.win.GetForegroundWindow() or 0)

    def identity(self, hwnd: int) -> tuple[int, int]:
        process = wintypes.DWORD()
        thread = self.win.GetWindowThreadProcessId(hwnd, ctypes.byref(process))
        return int(thread), int(process.value)

    def restore(self, hwnd: int, identity: tuple[int, int] | None = None) -> None:
        if hwnd and self.win.IsWindowVisible(hwnd) and (identity is None or identity == self.identity(hwnd)):
            self.win.SetForegroundWindow(hwnd)


class _WindowsEvents(QAbstractNativeEventFilter):
    def __init__(self, controller: OverlayController) -> None:
        super().__init__()
        self.controller = controller

    def nativeEventFilter(self, event_type: bytes, message: Any) -> tuple[bool, int]:
        if event_type not in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            return False, 0
        event = wintypes.MSG.from_address(int(message))
        if event.hWnd != self.controller._hotkey_window and event.message == 0x0312:
            return False, 0
        if event.message == 0x0312:
            callback = self.controller._hotkeys.get(int(event.wParam))
            if callback is not None:
                QTimer.singleShot(0, callback)
                return True, 0
        if event.message == 0x0218 and event.hWnd == self.controller._hotkey_window and event.wParam == 0x0012:
            callback = self.controller._after_resume
            if callback is not None:
                QTimer.singleShot(0, callback)
        hwnd = int(event.hWnd or 0)
        appbar = self.controller._appbar
        if appbar is not None and hwnd == self.controller._hotkey_window:
            if appbar.callback and event.message == appbar.callback and event.wParam == 1:
                self.controller._queue_placement()
            if appbar.taskbar_created and event.message == appbar.taskbar_created:
                appbar.forget()
                self.controller._queue_placement()
        if hwnd and self.controller._passive_window(hwnd):
            if event.message == 0x0021:
                return True, 3  # MA_NOACTIVATE; do not consume the button click.
            if event.message == 0x0006 and event.wParam & 0xFFFF:
                prior = int(event.lParam) or self.controller._showing_from
                QTimer.singleShot(0, lambda: self.controller._restore_if_taken(prior))
        return False, 0


class OverlayController(QObject):
    """Own two top-level windows. complete_task receives the original task ID."""

    def __init__(self, open_dashboard: Callable[[], Any], open_quick: Callable[[], Any],
                 complete_task: Callable[[Any], Any], *, settings: Any = None,
                 open_review: Callable[[], Any] | None = None, open_pending: Callable[[], Any] | None = None,
                 open_task: Callable[[int], Any] | None = None, wait_task: Callable[[int], Any] | None = None) -> None:
        app = QApplication.instance()
        if app is None:
            raise RuntimeError("Create a QApplication before the overlay.")
        super().__init__(app)
        self._app = app
        self._open_dashboard = open_dashboard
        self._open_quick = open_quick
        self._complete_task = complete_task
        self._open_task = open_task
        self._wait_task = wait_task
        self._windows = _WindowsInput() if sys.platform == "win32" else None
        self._appbar = WindowsAppBar(self._windows.win) if self._windows else None
        self._settings_store = settings
        self._preferences = OverlaySettings.read(settings)
        self._actual_placement = 0
        self._queued_placement = False
        self._placing = False
        self._previous_area = None
        self._hide_fallback = None
        self._events = _WindowsEvents(self) if self._windows else None
        self._installed = False
        self._hotkey_window = 0
        self._body_hwnd = 0
        self._alert_hwnd = 0
        self._hotkeys: dict[int, Callable[[], Any]] = {}
        self._fallbacks: list[QShortcut] = []
        self._editing = False
        self._visible = False
        self._hovered = False
        self._showing_from = 0
        self._previous = (0, None)
        self._snapshot: tuple[tuple[Any, str, str, str, int, str], ...] = ()
        self._urgent_count = 0
        self._complete_buttons: list[QPushButton] = []
        self._alert: QWidget | None = None
        self._tray: QSystemTrayIcon | None = None
        self._tray_unconfirmed: Callable[[], Any] | None = None
        self._after_resume: Callable[[], Any] | None = None
        self._screen = None
        self._recovery: tuple[int, int, int, int] = (0, 0, 0, 0)
        self._inactive_interval: tuple[datetime, datetime] | None = None
        self._acknowledge: Callable[[], Any] | None = None

        self.header = self._window("업무 비서 · 오버레이 헤더", "overlayHeader")
        self.header.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus, True)
        head = QHBoxLayout(self.header)
        head.setContentsMargins(11, 5, 9, 5)
        head.setSpacing(8)
        self._heading = _button("업무 비서", "headerAction", self._toggle_edit)
        self._heading.setAccessibleDescription("패널 조작 모드 전환")
        self._heading.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._heading.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        head.addWidget(self._heading)
        self._count = _text("미완료 0", "countChip")
        head.addWidget(self._count)
        dashboard = _button("≡", "dashboard", self._visit_dashboard)
        dashboard.setAccessibleName("대시보드 열기")
        dashboard.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        head.addWidget(dashboard)

        self.body = self._window("업무 비서 · 오버레이 본문", "overlayBody")
        layout = QVBoxLayout(self.body)
        layout.setContentsMargins(11, 8, 11, 10)
        layout.setSpacing(8)
        scroll = QScrollArea()
        scroll.setAccessibleName("오버레이 업무")
        scroll.setObjectName("taskScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._cards = QWidget()
        self._cards.setObjectName("taskList")
        self._card_layout = QVBoxLayout(self._cards)
        self._card_layout.setContentsMargins(0, 0, 2, 1)
        self._card_layout.setSpacing(5)
        scroll.setWidget(self._cards)
        layout.addWidget(scroll, 1)
        footer = QWidget()
        footer.setObjectName("overlayFooter")
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(7, 5, 7, 5)
        actions = QHBoxLayout()
        self._waiting = _text("대기 0")
        actions.addWidget(self._waiting)
        actions.addStretch()
        self._quick_button = _button("빠른 입력…", "footerAction", self._visit_quick)
        actions.addWidget(self._quick_button)
        self._recovery_button = _button("복구 요약…", "footerAction", self.open_recovery)
        self._recovery_button.hide()
        actions.addWidget(self._recovery_button)
        footer_layout.addLayout(actions)
        queues = QHBoxLayout()
        self._queue_buttons = {}
        for name, action in (("확인함", open_review), ("미처리 자료함", open_pending)):
            if action is not None:
                control = _button(f"{name} 0", "footerAction", lambda _checked=False, callback=action: self._visit(callback))
                control.setAccessibleName(name)
                queues.addWidget(control)
                self._queue_buttons[name] = control
        if self._queue_buttons:
            footer_layout.addLayout(queues)
        layout.addWidget(footer)

        escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self.body)
        escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        escape.activated.connect(lambda: self._leave_edit(True))
        self._timer = QTimer(self)
        self._timer.setInterval(90)
        self._timer.timeout.connect(self._poll_pointer)
        self._app.aboutToQuit.connect(self.close)
        self._app.screenRemoved.connect(lambda *_: self._queue_placement())
        self._app.screenAdded.connect(lambda *_: self._queue_placement())
        self._draw_tasks()

    @staticmethod
    def _window(accessible_name: str, object_name: str) -> QWidget:
        window = QWidget(None, _TOOL_FLAGS)
        window.setObjectName(object_name)
        window.setWindowTitle(accessible_name)
        window.setAccessibleName(accessible_name)
        window.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        window.setStyleSheet(_STYLE)
        return window

    def show(self) -> None:
        if self._visible:
            return
        if not self._installed:
            self._install_shortcuts()
        self._screen = self._app.screenAt(QCursor.pos()) or self._app.primaryScreen()
        self._place()
        self._showing_from = self._windows.foreground() if self._windows else 0
        try:
            self._set_input(False)
            self.header.show()
            if self._actual_placement != 1:
                self.body.show()
            if self._windows:
                self._set_input(False)
                if self._actual_placement != 1:
                    self._windows.win.ShowWindow(self._body_hwnd, 4)
                self._windows.win.ShowWindow(self._hotkey_window, 4)
                self._restore_if_taken(self._showing_from)
        finally:
            self._showing_from = 0
        self._visible = True
        self._timer.start()
        self._poll_pointer()

    def hide(self) -> None:
        self._leave_edit(True)
        if self._appbar:
            self._appbar.remove()
        self._timer.stop()
        self.header.hide()
        self.body.hide()
        self._visible = False

    def close(self) -> None:
        self.hide()
        for hotkey in self._hotkeys:
            if self._windows:
                self._windows.win.UnregisterHotKey(self._hotkey_window, hotkey)
        self._hotkeys.clear()
        self._hotkey_window = 0
        self._body_hwnd = 0
        self._alert_hwnd = 0
        for shortcut in self._fallbacks:
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        self._fallbacks.clear()
        self._hide_fallback = None
        if self._installed and self._events is not None:
            self._app.removeNativeEventFilter(self._events)
        self._installed = False
        self.header.close()
        self.body.close()
        self._release_tray()
        if self._alert is not None:
            self._alert.close()
            self._alert.deleteLater()
            self._alert = None

    def _install_shortcuts(self) -> None:
        if self._events is not None:
            self._hotkey_window = int(self.header.winId())
            self._body_hwnd = int(self.body.winId())
            self._app.installNativeEventFilter(self._events)
        if self._windows and self._windows.win.RegisterHotKey(self._hotkey_window, 0x245, 0x4002, 0x20):
            self._hotkeys[0x245] = self._visit_quick
        else:
            shortcut = QShortcut(QKeySequence("Ctrl+Space"), self.header)
            shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
            shortcut.activated.connect(self._visit_quick)
            self._fallbacks.append(shortcut)
        if not self._register_hide(self._preferences.hotkey):
            if not self._register_hide(DEFAULT_HOTKEY):
                self._make_hide_fallback(self._preferences.hotkey)
            self._heading.setAccessibleDescription("지정한 전역 숨김 단축키를 등록하지 못했습니다.")
        self._installed = True

    def _make_hide_fallback(self, encoded: int) -> None:
        sequence = hotkey_text(encoded)
        if sequence:
            shortcut = QShortcut(QKeySequence(sequence), self.header)
            shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
            shortcut.activated.connect(self._toggle_visible)
            self._fallbacks.append(shortcut)
            self._hide_fallback = shortcut

    def _remove_hide_shortcut(self) -> None:
        if 0x246 in self._hotkeys:
            self._windows.win.UnregisterHotKey(self._hotkey_window, 0x246)
            self._hotkeys.pop(0x246)
        if self._hide_fallback is not None:
            self._hide_fallback.setEnabled(False)
            self._fallbacks.remove(self._hide_fallback)
            self._hide_fallback.deleteLater()
            self._hide_fallback = None

    def _register_hide(self, encoded: int) -> bool:
        if self._windows:
            modifiers, key = hotkey_native(encoded)
            if not self._windows.win.RegisterHotKey(self._hotkey_window, 0x246, modifiers, key):
                return False
            self._hotkeys[0x246] = self._toggle_visible
        else:
            self._make_hide_fallback(encoded)
        return True

    def configure(self, requested: OverlaySettings) -> None:
        before = self._preferences
        hotkey_changed = before.hotkey != requested.hotkey and self._installed
        if hotkey_changed:
            self._remove_hide_shortcut()
            if not self._register_hide(requested.hotkey):
                if not self._register_hide(before.hotkey):
                    self._make_hide_fallback(before.hotkey)
                raise ValueError("다른 프로그램이 사용 중인 단축키입니다.")
        self._preferences = requested
        if self._visible and (before.placement, before.side) != (requested.placement, requested.side):
            if not self._place():
                self._preferences = before
                if hotkey_changed:
                    self._remove_hide_shortcut()
                    if not self._register_hide(before.hotkey):
                        self._make_hide_fallback(before.hotkey)
                self._place()
                raise ValueError("Windows 작업 영역을 확보하지 못했습니다.")
            self._poll_pointer()
        if before.content != requested.content:
            self._draw_tasks()

    def _toggle_visible(self) -> None:
        self.hide() if self._visible else self.show()

    def set_resume_callback(self, callback: Callable[[], Any]) -> None:
        self._after_resume = callback

    def _queue_placement(self) -> None:
        if self._queued_placement or self._placing or not self._visible:
            return
        self._queued_placement = True
        def apply():
            self._queued_placement = False
            if self._visible:
                self._poll_pointer()
                if self._preferences.placement == 2:
                    self._place()
        QTimer.singleShot(0, apply)

    def _place(self) -> bool:
        if self._placing:
            return True
        self._placing = True
        try:
            return self._apply_placement()
        finally:
            self._placing = False

    def _apply_placement(self) -> bool:
        requested = self._preferences.placement
        if self._appbar and requested != 2:
            self._appbar.remove()
        if requested == 2 and self._appbar:
            if not self._appbar.registered:
                self._place_floating(0)
            scale = self._screen.devicePixelRatio()
            reserved = self._appbar.reserve(self._hotkey_window, self._preferences.side, round(_PANEL_WIDTH * scale))
            if reserved:
                x, y, width, height = reserved
                head = min(round(_HEADER_HEIGHT * scale), max(1, height - 1))
                if self._appbar.place(self._hotkey_window, x, y, width, head) and self._appbar.place(
                        self._body_hwnd, x, y + head, width, max(1, height - head)):
                    self._actual_placement = 2
                    self._heading.setAccessibleDescription("Windows 작업 영역을 확보한 패널")
                    return True
            self._appbar.remove()
        if requested == 2:
            self._heading.setAccessibleDescription("작업 영역 확보를 사용할 수 없어 오버레이로 표시했습니다.")
        self._actual_placement = requested if requested != 2 else 0
        self._place_floating(self._actual_placement)
        return requested != 2

    def _place_floating(self, mode: int) -> None:
        area = self._screen.availableGeometry()
        self._previous_area = area
        width = min(_PANEL_WIDTH, area.width())
        header_height = min(_HEADER_HEIGHT, max(1, area.height() // 4))
        body_height = min(_PANEL_HEIGHT, max(1, area.height() - header_height - 24))
        margin = 0 if mode == 1 else 16
        if self._preferences.side == "left":
            x = min(area.right() + 1 - width, area.left() + margin)
        else:
            x = max(area.left(), area.right() + 1 - width - margin)
        y = min(area.top() + 16, area.bottom() + 1 - header_height - body_height)
        self.header.setGeometry(x, y, width, header_height)
        self.body.setGeometry(x, y + header_height, width, body_height)

    def _passive_window(self, hwnd: int) -> bool:
        # winId() can create a window and synchronously dispatch another native
        # event. Only compare cached handles inside the application-wide filter.
        return bool(hwnd) and (hwnd == self._hotkey_window or hwnd == self._alert_hwnd
                               or (not self._editing and hwnd == self._body_hwnd))

    def _restore_if_taken(self, prior: int) -> None:
        if self._windows is not None and not self._passive_window(prior) and self._passive_window(self._windows.foreground()):
            self._windows.restore(prior)

    def _set_input(self, editing: bool) -> None:
        self.body.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, not editing)
        self.body.setWindowOpacity(0.99 if self._windows else 1.0)
        self._hovered = False
        if self._windows:
            self._windows.style(int(self.header.winId()), passive=True)
            self._windows.style(int(self.body.winId()), passive=not editing, transparent=not editing)
        else:
            geometry, visible = self.body.geometry(), self.body.isVisible()
            self.body.setWindowFlag(Qt.WindowType.WindowTransparentForInput, not editing)
            self.body.setGeometry(geometry)
            if visible:
                self.body.show()
        self._quick_button.setEnabled(editing)
        self._recovery_button.setEnabled(editing)

    def _poll_pointer(self) -> None:
        if not self._visible:
            return
        if self._screen not in self._app.screens():
            if self._appbar:
                self._appbar.remove()
            self._screen = self._app.screenAt(QCursor.pos()) or self._app.primaryScreen()
            self._place()
        elif self._actual_placement != 2 and self._previous_area != self._screen.availableGeometry():
            self._place()
        cursor = QCursor.pos()
        should_show = (self._actual_placement != 1 or self._editing or self.header.frameGeometry().contains(cursor) or
                       (self.body.isVisible() and self.body.frameGeometry().contains(cursor)))
        if should_show and not self.body.isVisible():
            self.body.show()
            if self._windows and not self._editing:
                self._windows.win.ShowWindow(self._body_hwnd, 4)
        elif not should_show and self.body.isVisible():
            self.body.hide()
        hovered = self.body.isVisible() and not self._editing and self.body.frameGeometry().contains(cursor)
        if hovered != self._hovered:
            self._hovered = hovered
            self.body.setWindowOpacity(0.15 if hovered else (0.99 if self._windows else 1.0))
            if self._windows:
                self._windows.style(int(self.body.winId()), passive=True, transparent=True)

    def _toggle_edit(self) -> None:
        if self._editing:
            self._leave_edit(True)
            return
        if self._windows:
            prior = self._windows.foreground()
            if prior and not self._passive_window(prior):
                self._previous = prior, self._windows.identity(prior)
        self._editing = True
        self._heading.setText("조작 중 · Esc로 닫기")
        self._set_input(True)
        if not self.body.isVisible():
            self.body.show()
        self._draw_tasks()
        self.body.activateWindow()
        if self._windows:
            self._windows.win.SetForegroundWindow(int(self.body.winId()))
        (self._complete_buttons[0] if self._complete_buttons else self._quick_button).setFocus()

    def _leave_edit(self, restore_focus: bool) -> None:
        if not self._editing:
            return
        was_foreground = bool(self._windows and self._windows.foreground() == int(self.body.winId()))
        self._editing = False
        self._heading.setText("업무 비서")
        self._set_input(False)
        self._draw_tasks()
        if restore_focus and was_foreground and self._windows:
            self._windows.restore(*self._previous)
        self._previous = 0, None
        self._poll_pointer()

    def _visit_dashboard(self) -> None:
        self._visit(self._open_dashboard)

    def _visit_quick(self) -> None:
        self._visit(self._open_quick)

    def _visit(self, action: Callable[[], Any]) -> None:
        self._leave_edit(False)
        action()

    def set_queue_counts(self, review: int, pending: int) -> None:
        for name, count in (("확인함", review), ("미처리 자료함", pending)):
            control = self._queue_buttons.get(name)
            if control is not None:
                control.setText(f"{name} {count}")
                control.setAccessibleDescription(f"{count}건")

    def update(self, tasks: Iterable[Mapping[str, Any]]) -> None:
        if self._settings_store is not None:
            current = OverlaySettings.read(self._settings_store)
            if current != self._preferences:
                try:
                    self.configure(current)
                except ValueError as error:
                    self._heading.setAccessibleDescription(str(error))
        active = [task for task in tasks if task.get("status") not in {"완료", "끝남", "취소", "보관"}]
        snapshot = tuple((task["id"], str(task["title"]), str(task.get("due") or ""), str(task.get("status") or ""),
                          int(task.get("priority") or 0), str(task.get("recommended_start") or "")) for task in active)
        urgent = sum(bool(task.get("urgent_alert")) for task in active)
        if urgent != self._urgent_count:
            self._urgent_count = urgent
            for widget in (self.header, self.body, self._count):
                widget.setProperty("urgent", urgent > 0)
                widget.style().unpolish(widget)
                widget.style().polish(widget)
                widget.update()
        if snapshot != self._snapshot:
            self._snapshot = snapshot
            self._draw_tasks()
        count = f"미완료 {len(self._snapshot)}"
        self._count.setText(f"{count} · 임박 {urgent}" if urgent else count)

    @staticmethod
    def _group(due: str, status: str, recommended_start: str = "") -> int:
        if "초과" in status:
            return 0
        if "알림 도달" in status:
            return 1
        if any(word in status for word in ("임박", "24시간", "1시간", "사전 경고")):
            return 2
        if "대기" in status or "기다리는" in status:
            return 4
        return 3 if due or recommended_start else 5

    def _draw_tasks(self) -> None:
        focused = QApplication.focusWidget()
        selected = focused.property("taskId") if focused in self._complete_buttons else None
        self._complete_buttons.clear()
        while self._card_layout.count():
            item = self._card_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        shown = select_tasks(self._snapshot, self._preferences.content, self._group)
        groups: list[list[tuple[Any, str, str, str, int, str]]] = [[] for _ in _GROUPS]
        for task in shown:
            groups[self._group(task[2], task[3], task[5])].append(task)
        self._waiting.setText(f"대기 {sum('대기' in task[3] or '기다리는' in task[3] for task in self._snapshot)}")
        if not shown:
            self._card_layout.addWidget(_text("표시할 업무가 없습니다." if self._snapshot else "미완료 업무가 없습니다.", "empty"))
        for number, items in enumerate(groups):
            if not items:
                continue
            self._card_layout.addWidget(_text(f"{_GROUPS[number]} {len(items)}", "groupTitle"))
            tone = "late" if number == 0 else "soon" if number <= 2 else "normal"
            for identifier, title, due, status, _, recommended_start in items:
                self._card_layout.addWidget(self._task_card(identifier, title, due, status, tone, recommended_start))
        self._card_layout.addStretch()
        if selected is not None:
            for button in self._complete_buttons:
                if button.property("taskId") == selected:
                    button.setFocus()
                    break

    def _task_card(self, identifier: Any, title: str, due: str, status: str, tone: str, recommended_start: str) -> QFrame:
        card = QFrame()
        card.setObjectName("taskCard")
        card.setProperty("tone", tone)
        row = QHBoxLayout(card)
        row.setContentsMargins(9, 6, 8, 6)
        labels = QVBoxLayout()
        labels.setSpacing(2)
        labels.addWidget(_text(title, "taskTitle", wrap=True))
        if due:
            try:
                has_time = "T" in due or " " in due
                parsed = datetime.fromisoformat(due)
                due = parsed.date().isoformat()
                if has_time:
                    due += parsed.strftime(" %H:%M")
            except ValueError:
                pass
        description = " · ".join(part for part in (due, status) if part)
        if description:
            meta = _text(description, "taskMeta", wrap=True)
            meta.setProperty("tone", tone)
            labels.addWidget(meta)
        if recommended_start:
            labels.addWidget(_text(f"권장 착수 · {recommended_start}", "recommendedStart", wrap=True))
        row.addLayout(labels, 1)
        if self._editing:
            complete = _button("완료…", "completeAction", lambda: self._complete_task(identifier))
            complete.setProperty("taskId", identifier)
            complete.setAccessibleName(f"{title} 완료")
            self._complete_buttons.append(complete)
            actions = QHBoxLayout()
            actions.addWidget(complete)
            if self._wait_task:
                actions.addWidget(_button("대기…", "completeAction", lambda: self._wait_task(identifier)))
            if self._open_task:
                actions.addWidget(_button("상세", "completeAction", lambda: self._open_task(identifier)))
            actions.addStretch()
            labels.addLayout(actions)
        return card

    def show_recovery(self, missed: int = 0, unknown: int = 0, rechecks: int = 0, occurrences: int = 0,
                      *, acknowledge: Callable[[], Any] | None = None,
                      inactive_interval: tuple[datetime, datetime] | None = None) -> None:
        """Offer the recovery summary without opening an activating dialog automatically."""
        self._recovery = missed, unknown, rechecks, occurrences
        self._acknowledge = acknowledge
        self._inactive_interval = inactive_interval
        self._recovery_button.setVisible(any(self._recovery))

    def open_recovery(self) -> None:
        missed, unknown, rechecks, occurrences = self._recovery
        acknowledge = self._acknowledge
        summary = (f"놓친 알림 {missed}건 · 표시 여부 미상 {unknown}건\n"
                   f"대기 재확인 {rechecks}건 · 새 반복 회차 {occurrences}건")
        title = "알림 복구 요약"
        if self._inactive_interval is not None:
            from .desktop_timing import KST

            before, after = self._inactive_interval
            minutes = int((after - before).total_seconds()) // 60
            days, minute_of_day = divmod(minutes, 24 * 60)
            hours, remaining = divmod(minute_of_day, 60)
            elapsed = " ".join(f"{value}{unit}" for value, unit in ((days, "일"), (hours, "시간"), (remaining, "분")) if value) or "1분 미만"
            title += f" · {elapsed} 중단"
            summary = f"최근 중단 구간 {before.astimezone(KST):%Y-%m-%d %H:%M} ~ {after.astimezone(KST):%Y-%m-%d %H:%M}\n\n" + summary
        box = QMessageBox(self.body if self._editing else None)
        box.setWindowTitle(title)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(summary)
        confirm = box.addButton("요약 확인", QMessageBox.ButtonRole.AcceptRole)
        close = box.addButton("닫기", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(close)
        box.exec()
        if box.clickedButton() == confirm:
            if acknowledge is not None:
                acknowledge()
            else:
                self.show_recovery()

    @staticmethod
    def reminder_channel(mode: str) -> str:
        return "tray" if mode in {"normal", "aggressive"} and QSystemTrayIcon.isSystemTrayAvailable() else "card"

    def can_show_reminder(self, mode: str) -> bool:
        if mode == "quiet":
            return False
        if self.reminder_channel(mode) == "tray":
            return self._tray is None
        return self._alert is None or not self._alert.isVisible()

    def set_quiet_reminders(self, quiet: bool) -> None:
        if quiet:
            self._release_tray(unconfirmed=True)
            if self._alert is not None:
                self._alert.hide()

    def show_reminder(self, title: str, detail: str = "", *, mode: str = "normal", task_id: Any = None,
                      snooze: Callable[[], Any] | None = None, delivered: Callable[[], Any] | None = None,
                      undelivered: Callable[[], Any] | None = None) -> bool:
        """Offer an alert; a tray display is confirmed only when the user opens it."""
        if not self.can_show_reminder(mode):
            return False
        if self.reminder_channel(mode) == "tray":
            icon = self._app.windowIcon()
            if icon.isNull():
                icon = self._app.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxInformation)
            tray = self._tray = QSystemTrayIcon(QIcon(icon), self)
            self._tray_unconfirmed = undelivered
            tray.setToolTip("업무 비서 · 알림")

            def clicked() -> None:
                if self._tray is tray:
                    self._release_tray()
                    if delivered is not None:
                        delivered()
                    self._open_tray_message(title, detail, task_id, snooze)

            def expired() -> None:
                if self._tray is tray:
                    self._release_tray(unconfirmed=True)

            tray.messageClicked.connect(clicked)
            tray.show()
            tray.showMessage(title, detail or "알림 시각에 도달했습니다.", QSystemTrayIcon.MessageIcon.Information)
            QTimer.singleShot(30000, tray, expired)
            return True
        return self._show_reminder_card(title, detail, mode, task_id, snooze, delivered)

    def _release_tray(self, *, unconfirmed: bool = False) -> None:
        tray, self._tray = self._tray, None
        callback, self._tray_unconfirmed = self._tray_unconfirmed, None
        if tray is not None:
            tray.hide()
            tray.deleteLater()
        if unconfirmed and callback is not None:
            callback()

    def _show_reminder_card(self, title, detail, mode, task_id, snooze, delivered=None) -> bool:
        if self._alert is not None:
            self._alert.close()
            self._alert.deleteLater()
        self._alert_hwnd = 0
        alert = self._alert = self._window("업무 알림", "overlayAlert")
        layout = QVBoxLayout(alert)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.addWidget(_text(title, "taskTitle", wrap=True))
        if detail:
            layout.addWidget(_text(detail, "taskMeta", wrap=True))
        actions = QHBoxLayout()
        if task_id is not None:
            def complete() -> None:
                alert.hide()
                self._complete_task(task_id)
            actions.addWidget(_button("완료…", "completeAction", complete))
            if self._open_task is not None:
                def inspect_task() -> None:
                    alert.hide()
                    self._open_task(task_id)
                actions.addWidget(_button("상세", "footerAction", inspect_task))
        if snooze is not None:
            def defer() -> None:
                snooze()
                alert.hide()
            actions.addWidget(_button("60분 연기" if mode == "normal" else "10분 연기", "footerAction", defer))
        actions.addWidget(_button("확인", "footerAction", alert.hide))
        layout.addLayout(actions)
        alert.resize(_PANEL_WIDTH, max(115, alert.sizeHint().height()))
        screen = self._app.screenAt(QCursor.pos()) or self._app.primaryScreen()
        area = screen.availableGeometry()
        alert.move(max(area.left(), area.right() - alert.width() - 15), max(area.top(), area.bottom() - alert.height() - 15))
        prior = self._windows.foreground() if self._windows else 0
        if self._windows:
            self._alert_hwnd = int(alert.winId())
            self._windows.style(self._alert_hwnd, passive=True)
        self._showing_from = prior
        try:
            alert.show()
            if self._windows:
                self._windows.style(self._alert_hwnd, passive=True)
                self._windows.win.ShowWindow(self._alert_hwnd, 4)
            self._restore_if_taken(prior)
        finally:
            self._showing_from = 0
        if alert.isVisible() and delivered is not None:
            delivered()
        if mode != "persistent":
            QTimer.singleShot(8000, alert, alert.hide)
        return True

    def _open_tray_message(self, title, detail, task_id, snooze) -> None:
        box = QMessageBox()
        box.setWindowTitle("업무 알림")
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(title)
        if detail:
            box.setInformativeText(detail)
        detail_available = task_id is not None and self._open_task is not None
        dashboard = box.addButton("상세" if detail_available else "목록 보기", QMessageBox.ButtonRole.ActionRole)
        delay = box.addButton("알림 연기", QMessageBox.ButtonRole.ActionRole) if snooze else None
        complete = box.addButton("완료…", QMessageBox.ButtonRole.ActionRole) if task_id is not None else None
        close = box.addButton("닫기", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(close)
        box.exec()
        chosen = box.clickedButton()
        if chosen is dashboard:
            if detail_available:
                self._open_task(task_id)
            else:
                self._visit_dashboard()
        elif delay is not None and chosen is delay:
            snooze()
        elif complete is not None and chosen is complete:
            self._complete_task(task_id)


def _snapshot(path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    overlay = OverlayController(lambda: None, lambda: None, lambda _: None)
    overlay.update([
        {"id": 1, "title": "기자재 수리 견적 회신", "due": "2026-12-08", "status": "마감 초과"},
        {"id": 2, "title": "참여 교수 7명 확인서 취합", "due": "2026-12-09T16:00:00", "status": "알림 도달"},
        {"id": 3, "title": "교재 개발 결과보고서 제출", "due": "2026-12-15", "status": "할 일"},
        {"id": 4, "title": "강의실 변경 결재", "due": None, "status": "기다리는 중"},
    ])
    overlay.show()
    screen = overlay.header.screen()
    QCursor.setPos(screen.geometry().topLeft() + QPoint(8, 8))

    def capture() -> None:
        bounds = overlay.header.frameGeometry().united(overlay.body.frameGeometry())
        if sys.platform == "win32":
            area = QRect(bounds).translated(-screen.geometry().topLeft())
            image = screen.grabWindow(0, area.x(), area.y(), area.width(), area.height())
        else:
            image = QPixmap(bounds.size())
            image.fill(Qt.GlobalColor.white)
            with QPainter(image) as painter:
                painter.drawPixmap(0, 0, overlay.header.grab())
                painter.drawPixmap(0, overlay.header.height(), overlay.body.grab())
        path.parent.mkdir(parents=True, exist_ok=True)
        ok = not image.isNull() and image.width() >= 300 and image.height() >= 300 and image.save(str(path), "PNG")
        overlay.close()
        app.exit(0 if ok else 1)

    QTimer.singleShot(250, capture)
    if app.exec() != 0:
        raise RuntimeError("The overlay screenshot could not be saved.")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    _snapshot(parser.parse_args().snapshot)
