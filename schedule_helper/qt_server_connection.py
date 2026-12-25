"""설정 › AI 연결 › 서버 경유 연결 카드: 내 서버의 ``<서버 주소>/mcp``에 AI 앱을 붙이는 길(주 연결 방법).

토큰 만들기·목록·해제는 서버 요청이므로 별도 스레드에서 실행한다(같은 업무 DB를 따로 열어 쓴다). 결과는 신호로 화면 스레드에 돌아온다.
"""
from __future__ import annotations

import threading
from typing import Any, Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from . import sync_client, theme
from .qt_common import set_shown

NOT_CONNECTED = "서버·휴대폰 연결에서 서버를 먼저 연결하세요."
GUIDE = ("claude.ai·ChatGPT: 커넥터 추가 → 위 주소만 붙여 넣기 → 열리는 화면에서 업무 비서 아이디·비밀번호로 승인하세요.\n"
         "요청 헤더를 직접 넣는 도구(Claude Code 등)는 토큰을 만들어 Authorization에 'Bearer <토큰>'을 넣으세요.")
TWO_PATHS = "한 AI 앱에 두 연결을 함께 넣으면 도구가 두 벌 보입니다."
TOKEN_ONCE = "이 토큰은 지금 한 번만 보입니다. 복사해 AI 앱에 넣으세요."


STYLES = {"acMuted": "color:@ink_muted@;font-size:9pt;", "acNote": "color:@nav_active@;font-size:9pt;"}


class _Result(QObject):
    done = Signal(object)  # (callback, ok, value or error text)


class ServerConnectionCard(QFrame):
    """서버 경유 연결. ``store``는 화면 스레드 전용, 서버 요청은 ``store.path``를 따로 열어 스레드에서 한다."""

    open_sync = Signal()  # '서버 연결 열기' (설정 › 서버·휴대폰 연결로 이동)

    def __init__(self, store: Any, transport: Callable | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.store, self.transport = store, transport
        self.setObjectName("acPanel")
        self._alive = True
        self._pending = 0
        self._key: tuple = (None, None)
        self._result = _Result(self)
        self._result.done.connect(self._finish)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(9)
        title = QLabel("서버 경유 연결")
        title.setObjectName("acTitle")
        outer.addWidget(title)

        self.off_box = QWidget()
        off = QVBoxLayout(self.off_box)
        off.setContentsMargins(0, 0, 0, 0)
        off.addWidget(self._text(NOT_CONNECTED, "serverConn.notConnected", "acMuted"))
        self.open_button = QPushButton("서버 연결 열기")
        self.open_button.setObjectName("serverConn.openSync")
        self.open_button.clicked.connect(lambda *_: self.open_sync.emit())
        off.addLayout(self._row(self.open_button))
        outer.addWidget(self.off_box)

        self.on_box = QWidget()
        on = QVBoxLayout(self.on_box)
        on.setContentsMargins(0, 0, 0, 0)
        on.setSpacing(8)
        self.url_edit = self._readonly("serverConn.url", "AI 연결용 주소")
        self.url_copy = QPushButton("주소 복사")
        self.url_copy.setObjectName("serverConn.urlCopy")
        self.url_copy.clicked.connect(lambda *_: QApplication.clipboard().setText(self.url_edit.text()))
        line = QHBoxLayout()
        line.addWidget(self.url_edit, 1)
        line.addWidget(self.url_copy)
        on.addLayout(line)
        self.token_button = QPushButton("토큰 만들기")
        self.token_button.setObjectName("serverConn.makeToken")
        self.token_button.clicked.connect(lambda *_: self.make_token())
        on.addLayout(self._row(self.token_button))
        self.token_box = QWidget()
        box = QVBoxLayout(self.token_box)
        box.setContentsMargins(0, 0, 0, 0)
        self.token_edit = self._readonly("serverConn.token", "AI 연결용 토큰")
        self.token_copy = QPushButton("복사")
        self.token_copy.setObjectName("serverConn.tokenCopy")
        self.token_copy.clicked.connect(lambda *_: QApplication.clipboard().setText(self.token_edit.text()))
        line = QHBoxLayout()
        line.addWidget(self.token_edit, 1)
        line.addWidget(self.token_copy)
        box.addLayout(line)
        box.addWidget(self._text(TOKEN_ONCE, "serverConn.tokenNote", "acNote"))
        self.token_box.hide()
        on.addWidget(self.token_box)
        on.addWidget(self._text(GUIDE, "serverConn.guide", "acMuted"))
        on.addWidget(self._text(TWO_PATHS, "serverConn.twoPaths", "acNote"))
        self.tokens_title = self._text("연결된 AI", "serverConn.tokensTitle", "acMuted")
        on.addWidget(self.tokens_title)
        self.tokens_widget = QWidget()
        self.tokens_widget.setObjectName("serverConn.tokenList")
        self.tokens_box = QVBoxLayout(self.tokens_widget)
        self.tokens_box.setContentsMargins(0, 0, 0, 0)
        on.addWidget(self.tokens_widget)
        self.empty = self._text("연결된 AI가 없습니다.", "serverConn.tokensEmpty", "acMuted")
        on.addWidget(self.empty)
        self.message = self._text("", "serverConn.message", "acNote")
        self.message.hide()
        on.addWidget(self.message)
        outer.addWidget(self.on_box)
        self.remove_buttons: dict[str, QPushButton] = {}
        self.refresh()

    # -- widgets -----------------------------------------------------------------------------------------------
    @staticmethod
    def _text(text: str, name: str, style: str) -> QLabel:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setObjectName(name)
        theme.styled(label, STYLES[style])
        return label

    @staticmethod
    def _readonly(name: str, accessible: str) -> QLineEdit:
        edit = QLineEdit()
        edit.setObjectName(name)
        edit.setReadOnly(True)
        edit.setAccessibleName(accessible)
        return edit

    @staticmethod
    def _row(*widgets) -> QHBoxLayout:
        row = QHBoxLayout()
        for widget in widgets:
            row.addWidget(widget)
        row.addStretch()
        return row

    # -- state -------------------------------------------------------------------------------------------------
    def connected(self) -> bool:
        try:
            return bool(sync_client.status(self.store)["connected"])
        except Exception:  # noqa: BLE001
            return False

    def refresh(self) -> None:
        """연결 상태에 맞춰 보이는 쪽을 바꾼다. 연결돼 있으면 AI 토큰 목록을 새로 받는다."""
        on = self.connected()
        self._key = (on, sync_client.server_url(self.store) if on else None)
        set_shown(self.off_box, not on)
        set_shown(self.on_box, on)
        if on:
            self.url_edit.setText(f"{sync_client.server_url(self.store)}/mcp")
            self.load_tokens()
        else:
            self.url_edit.clear()
            self._clear_token()
            self._fill_tokens([])

    def status_changed(self) -> None:
        """서버·휴대폰 연결 화면의 상태가 바뀔 때마다 불린다. 연결 여부나 서버가 달라졌을 때만 다시 그린다."""
        on = self.connected()
        if (on, sync_client.server_url(self.store) if on else None) != self._key:
            self.refresh()

    def _say(self, text: str) -> None:
        self.message.setText(text)
        set_shown(self.message, bool(text))

    def _clear_token(self) -> None:
        self.token_edit.clear()
        self.token_box.hide()

    # -- background requests -----------------------------------------------------------------------------------
    def _run(self, action: Callable, on_ok: Callable[[Any], None]) -> None:
        """``action(store, transport=...)``을 스레드에서 돌리고 끝나면 화면 스레드에서 ``on_ok(결과)``를 부른다."""
        path, transport = getattr(self.store, "path", None), self.transport
        self._pending += 1
        self._say("")

        def work():
            store = None
            try:
                if path is None:  # 저장소 경로를 모르는 대용 저장소(시험)만 같은 연결을 쓴다
                    value = action(self.store, transport=transport)
                else:
                    from .desktop_store import DesktopStore
                    store = DesktopStore(path, product_profile=True)
                    value = action(store, transport=transport)
                outcome = (on_ok, True, value)
            except sync_client.SyncError as error:
                outcome = (on_ok, False, str(error))
            except Exception as error:  # noqa: BLE001
                outcome = (on_ok, False, f"요청 중 오류가 났습니다: {error}")
            finally:
                if store is not None:
                    try:
                        store.close()
                    except Exception:  # noqa: BLE001
                        pass
            try:
                self._result.done.emit(outcome)
            except RuntimeError:  # 창이 이미 닫혔다
                pass

        threading.Thread(target=work, name="server-connection", daemon=True).start()

    @property
    def busy(self) -> bool:
        return self._pending > 0

    def _finish(self, outcome) -> None:
        self._pending = max(0, self._pending - 1)
        on_ok, ok, value = outcome
        if not self._alive:
            return
        if ok:
            on_ok(value)
        else:
            self._say(str(value))

    # -- actions -----------------------------------------------------------------------------------------------
    def make_token(self) -> None:
        self._run(sync_client.create_mcp_token, self._token_made)

    def _token_made(self, value) -> None:
        token, url = value
        self.token_edit.setText(token)
        self.url_edit.setText(url)
        self.token_box.show()
        self.load_tokens()

    def load_tokens(self) -> None:
        self._run(sync_client.list_devices, lambda devices: self._fill_tokens(
            [item for item in devices if str(item.get("kind")) == "mcp"]))

    def _fill_tokens(self, devices: list[dict]) -> None:
        self.remove_buttons.clear()
        while self.tokens_box.count():
            item = self.tokens_box.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        for device in devices:
            row = QWidget()
            row.setObjectName(f"serverConn.token.{device['id']}")
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            name = str(device.get("name") or "AI 연결").strip() or "AI 연결"
            label = QLabel(f"{name} · {str(device['id'])[:8]}")
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setObjectName(f"serverConn.tokenName.{device['id']}")
            line.addWidget(label, 1)
            button = QPushButton("해제")
            button.setObjectName(f"serverConn.remove.{device['id']}")
            button.setAccessibleName(f"{name} 해제")
            button.clicked.connect(lambda *_, identifier=device["id"]: self.remove(identifier))
            line.addWidget(button)
            self.remove_buttons[device["id"]] = button
            self.tokens_box.addWidget(row)
        set_shown(self.empty, not devices)

    def remove(self, device_id: str) -> None:
        def done(_):
            self.load_tokens()
            self._say("AI 연결을 해제했습니다. 그 앱은 바로 접근할 수 없게 됩니다.")

        self._run(lambda store, **kw: sync_client.remove_device(store, device_id, **kw), done)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._alive = False
        super().closeEvent(event)
