"""설정 › 서버·휴대폰 연결 (docs/qa/SYNC-PHASE2.md): 본인 서버와의 연결, 휴대폰 연결 QR, AI 연결 안내, 기기 목록.

``SyncController``는 백그라운드 동기화를 맡는다(시작 때, 업무 변경 10초 뒤, 5분마다). 실패는 설정에 기록만 하고 앱 밖으로
내보내지 않는다. 같은 업무 DB를 따로 연 연결로 다른 스레드에서 실행하며, 끝나면 신호로 화면을 새로 고친다.
"""
from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QRadioButton, QVBoxLayout, QWidget,
)

from . import sync_client, theme
from .qt_common import set_shown

DEBOUNCE_MS = 10_000
PERIOD_MS = 5 * 60_000
QR_MODULE = 6
QR_BORDER = 4
INTRO = "내 서버에 업무를 맞춰 두면 휴대폰과 AI 앱에서도 같은 업무를 볼 수 있습니다. 연결하기 전에는 아무것도 보내지 않습니다."
LOGIN_HINT = "다른 PC에서 만든 계정으로 이어 쓰기"
SIGNUP_HINT = "서버 관리자에게 받은 초대 코드가 필요합니다"
LEGACY_LINK = "설치 토큰으로 연결(예전 방식)"
LOGIN_LINK = "아이디로 로그인하기"
RADIO_STYLE = ("QRadioButton::indicator:unchecked{width:12px;height:12px;border:1px solid @ink_muted@;"
               "border-radius:7px;background:@surface@;}"
               "QRadioButton::indicator:checked{width:6px;height:6px;border:4px solid @focus@;border-radius:7px;"
               "background:@surface@;}")  # 어두운 테마에서 기본 원이 거의 안 보인다
LINK_STYLE = ("QPushButton,QPushButton:checked,QPushButton:pressed{border:0;background:transparent;color:@link@;"
              "font-size:9pt;padding:3px 0;}QPushButton:hover{text-decoration:underline;}")
CRED_HINT = "만들어 두면 다른 PC나 이 PC를 다시 설치한 뒤에도 같은 계정으로 이어 쓸 수 있습니다."


class SyncController(QObject):
    """백그라운드 동기화. ``transport``를 넣으면(시험) 기본 urllib 대신 쓴다."""

    done = Signal(object)  # sync_client.sync_once의 결과 dict (스레드에서 보내도 화면 스레드에서 받는다)

    def __init__(self, store, refresh=None, parent=None, transport=None):
        super().__init__(parent)
        self.store, self.refresh, self.transport = store, refresh, transport
        self.last_result: dict | None = None
        self._running = False
        self._again = False
        self._stopped = False
        self._seen = self._changes()
        self.done.connect(self._finished)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(DEBOUNCE_MS)
        self._debounce.timeout.connect(self.sync_now)
        self._periodic = QTimer(self)
        self._periodic.setInterval(PERIOD_MS)
        self._periodic.timeout.connect(self.sync_now)

    def _changes(self) -> int:
        try:
            return self.store._connection.total_changes
        except Exception:  # noqa: BLE001
            return 0

    def start(self) -> None:
        """연결돼 있으면 곧바로 한 번 동기화하고 5분 주기를 시작한다."""
        self._stopped = False
        self._periodic.start()
        if self.connected():
            QTimer.singleShot(0, self.sync_now)

    def stop(self) -> None:
        self._stopped = True
        self._debounce.stop()
        self._periodic.stop()

    def connected(self) -> bool:
        try:
            return not self.store.closed and sync_client.is_connected(self.store)
        except Exception:  # noqa: BLE001
            return False

    def note_refresh(self) -> None:
        """화면을 새로 그릴 때마다 부른다. 이 연결에서 쓰기가 있었으면 10초 묶음 뒤 동기화한다."""
        changes = self._changes()
        if changes == self._seen:
            return
        self._seen = changes
        if self.connected() and not self._stopped and not self._debounce.isActive():
            self._debounce.start()

    def sync_now(self) -> bool:
        """이미 돌고 있으면 끝난 뒤 한 번 더 하도록 표시만 하고 False."""
        if self._stopped or not self.connected():
            return False
        if self._running:
            self._again = True
            return False
        self._running = True
        path, transport = self.store.path, self.transport

        def work():
            try:
                result = sync_client.sync_path(path, transport=transport)
            except Exception as error:  # noqa: BLE001
                result = dict(ok=False, sent=0, received=0, applied=0, error=str(error))
            try:
                self.done.emit(result)
            except RuntimeError:  # 창이 이미 닫혔다
                pass

        threading.Thread(target=work, name="sync-once", daemon=True).start()
        return True

    @property
    def running(self) -> bool:
        return self._running

    def _finished(self, result) -> None:
        self._running = False
        self.last_result = result
        try:
            if result.get("applied") and self.refresh is not None and not self.store.closed:
                self.refresh()
                self._seen = self._changes()
        except Exception:  # noqa: BLE001
            pass
        if self._again and not self._stopped:
            self._again = False
            QTimer.singleShot(0, self.sync_now)


def qr_pixmap(text: str) -> QPixmap:
    """segno 행렬을 QPixmap으로 그린다. 스캔이 되도록 밝은 테마 색(어두운 점·밝은 바탕)을 고정해 쓴다."""
    import segno

    rows = [list(row) for row in segno.make(text, error="m", micro=False).matrix]
    size = len(rows) + 2 * QR_BORDER
    look = theme.TABLES[theme.current_key()]["light"]
    image = QImage(size * QR_MODULE, size * QR_MODULE, QImage.Format.Format_RGB32)
    image.fill(QColor(look["surface"]))
    painter = QPainter(image)
    dark = QColor(look["ink_strong"])
    for y, row in enumerate(rows):
        for x, bit in enumerate(row):
            if bit:
                painter.fillRect((x + QR_BORDER) * QR_MODULE, (y + QR_BORDER) * QR_MODULE, QR_MODULE, QR_MODULE, dark)
    painter.end()
    return QPixmap.fromImage(image)


def _card(title: str, name: str):
    card = QGroupBox(title)
    card.setObjectName("settingsCard")
    layout = QVBoxLayout(card)
    layout.setSpacing(6)
    return card, layout


def _hint(text: str, name: str = "") -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setAccessibleName(text[:30])
    if name:
        label.setObjectName(name)
    theme.styled(label, "color:@ink_muted@;font-size:9pt;")
    return label


def _row(*widgets) -> QHBoxLayout:
    row = QHBoxLayout()
    for widget in widgets:
        row.addWidget(widget)
    row.addStretch()
    return row


class SyncSettings(QWidget):
    """설정 쪽 본체. 연결 전/후 두 카드를 번갈아 보인다."""

    status_changed = Signal()
    open_ai = Signal()  # 'AI 연결에서 관리' (설정 › AI 연결로 이동)
    _devices_ready = Signal(object)  # 스레드에서 받은 기기 목록(실패면 None) → 화면 스레드

    def __init__(self, store, controller: SyncController, log=None, parent=None, now=None):
        super().__init__(parent)
        self.store, self.controller, self.log = store, controller, log
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._expires: datetime | None = None
        self._device_buttons: dict[str, QPushButton] = {}
        self._devices_loaded = False  # the list fills itself the first time the page is shown while connected
        self._devices_pending = 0
        self._account_checked = False  # 서버에 아이디를 물어 답을 받았는가
        self._legacy_account = False  # 답이 '로그인 정보 없음'이었다
        self._awaiting_pull = ""  # 'login'·'signup': 첫 동기화 결과를 결과 문구로 알려야 한다
        self._skip_results = 0  # 연결 전에 시작한 동기화의 결과는 건너뛴다
        self._error_status: int | None = None
        self._devices_ready.connect(self._devices_arrived)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.message = QLabel()
        self.message.setObjectName("sync.message")
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setAccessibleName("연결 결과")
        self.message.hide()
        self._build_disconnected(root)
        self._build_connected(root)
        root.addStretch()
        self._place_message(self.before)
        self._tick = QTimer(self)
        self._tick.setInterval(1000)
        self._tick.timeout.connect(self._update_remaining)
        controller.done.connect(lambda *_: self.refresh_status())
        controller.done.connect(self._pull_done)
        self.refresh_status()

    # -- layout ------------------------------------------------------------------------------------------------
    def _field(self, layout, name: str, label: str, example: str, secret: bool = False) -> QLineEdit:
        """이름표와 입력칸 한 벌을 ``layout``에 넣는다. 숨길 때는 ``edit.parentWidget()``을 숨긴다."""
        box = QWidget()
        lines = QVBoxLayout(box)
        lines.setContentsMargins(0, 0, 0, 0)
        lines.setSpacing(2)
        caption = QLabel(label)
        caption.setObjectName(f"{name}.label")
        theme.styled(caption, "color:@ink_soft@;font-size:9pt;")
        edit = QLineEdit()
        edit.setObjectName(name)
        edit.setAccessibleName(label)
        edit.setPlaceholderText(example)
        edit.setMinimumWidth(320)
        if secret:
            edit.setEchoMode(QLineEdit.EchoMode.Password)
        caption.setBuddy(edit)
        lines.addWidget(caption)
        lines.addWidget(edit)
        layout.addWidget(box)
        return edit

    @staticmethod
    def _box(name: str):
        box = QWidget()
        box.setObjectName(name)
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        return box, layout

    def _build_disconnected(self, root) -> None:
        self.before, layout = _card("서버 연결", "sync.before")
        self.before.setObjectName("settingsCard")
        self.before_card = self.before
        layout.addWidget(_hint(INTRO, "sync.intro"))
        self.url_edit = self._field(layout, "sync.serverUrl", "서버 주소", "예: https://내서버.example")
        self.url_warning = _hint("", "sync.urlWarning")
        theme.styled(self.url_warning, "color:@warning_ink@;font-size:9pt;")
        self.url_warning.hide()
        layout.addWidget(self.url_warning)
        self.url_edit.textChanged.connect(self._update_warning)

        self.login_box, form = self._box("sync.loginBox")
        self.login_mode = QRadioButton("로그인")
        self.login_mode.setObjectName("sync.mode.login")
        self.signup_mode = QRadioButton("새 계정 만들기")
        self.signup_mode.setObjectName("sync.mode.signup")
        self.login_mode.setChecked(True)
        for radio in (self.login_mode, self.signup_mode):
            theme.styled(radio, RADIO_STYLE)
        form.addLayout(_row(self.login_mode, self.signup_mode))
        self.mode_hint = _hint(LOGIN_HINT, "sync.modeHint")
        form.addWidget(self.mode_hint)
        self.invite_edit = self._field(form, "sync.invite", "초대 코드", "예: 관리자에게 받은 10자리 코드")
        self.username_edit = self._field(form, "sync.username", "아이디", "예: hong (영문·숫자 3자 이상)")
        self.password_edit = self._field(form, "sync.password", "비밀번호", "8자 이상", secret=True)
        self.password2_edit = self._field(form, "sync.password2", "비밀번호 확인", "같은 비밀번호를 한 번 더", secret=True)
        self.login_button = QPushButton("로그인")
        self.login_button.setObjectName("sync.loginButton")
        self.login_button.clicked.connect(lambda *_: self.log_in())
        self.signup_button = QPushButton("계정 만들기")
        self.signup_button.setObjectName("sync.signupButton")
        self.signup_button.clicked.connect(lambda *_: self.sign_up())
        form.addLayout(_row(self.login_button, self.signup_button))
        self.signup_mode.toggled.connect(self._show_mode)
        self.signup_mode.toggled.connect(lambda *_: self._say(""))  # 다른 모드의 오류 문구는 지운다
        self.password_edit.returnPressed.connect(lambda: None if self.signup_mode.isChecked() else self.log_in())
        self.password2_edit.returnPressed.connect(self.sign_up)
        self._show_mode(False)
        layout.addWidget(self.login_box)

        self.legacy_box, legacy = self._box("sync.legacyBox")
        self.token_edit = self._field(legacy, "sync.setupToken", "설치 토큰", "서버를 설치할 때 정한 토큰", secret=True)
        self.token_edit.returnPressed.connect(self.connect_server)
        self.connect_button = QPushButton("연결")
        self.connect_button.setObjectName("sync.connect")
        self.connect_button.clicked.connect(lambda *_: self.connect_server())
        legacy.addLayout(_row(self.connect_button))
        self.legacy_box.setVisible(False)
        layout.addWidget(self.legacy_box)

        self.legacy_toggle = QPushButton(LEGACY_LINK)
        self.legacy_toggle.setObjectName("sync.legacyToggle")
        self.legacy_toggle.setCheckable(True)
        self.legacy_toggle.setFlat(True)
        self.legacy_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        theme.styled(self.legacy_toggle, LINK_STYLE)
        self.legacy_toggle.toggled.connect(self._show_legacy)
        self._link_row = QWidget()  # 결과 문구는 이 줄 바로 위(누른 단추 아래)에 놓는다
        link = _row(self.legacy_toggle)
        link.setContentsMargins(0, 0, 0, 0)
        self._link_row.setLayout(link)
        layout.addWidget(self._link_row)
        root.addWidget(self.before)

    def _build_connected(self, root) -> None:
        self.after = QWidget()
        outer = QVBoxLayout(self.after)
        outer.setContentsMargins(0, 0, 0, 0)
        state, layout = _card("연결 상태", "sync.state")
        self.state_card = state
        self.server_label = QLabel()
        self.server_label.setObjectName("sync.server")
        self.server_label.setTextFormat(Qt.TextFormat.PlainText)
        self.server_label.setWordWrap(True)
        self.last_label = QLabel()
        self.last_label.setObjectName("sync.lastSync")
        self.last_label.setTextFormat(Qt.TextFormat.PlainText)
        self.state_label = QLabel()
        self.state_label.setObjectName("sync.state")
        self.state_label.setTextFormat(Qt.TextFormat.PlainText)
        self.state_label.setWordWrap(True)
        self.account_label = QLabel()
        self.account_label.setObjectName("sync.account")
        self.account_label.setTextFormat(Qt.TextFormat.PlainText)
        for label in (self.server_label, self.account_label, self.last_label, self.state_label):
            label.setAccessibleName(label.objectName())
            layout.addWidget(label)
        self.upload_label = QLabel()
        self.upload_label.setObjectName("sync.upload")
        self.upload_label.setAccessibleName("서버로 올리기 진행")
        self.upload_label.setTextFormat(Qt.TextFormat.PlainText)
        self.upload_label.setWordWrap(True)
        self.upload_label.setVisible(False)
        layout.addWidget(self.upload_label)
        self._progress = QTimer(self)  # 올리는 동안에만 남은 건수를 다시 읽는다
        self._progress.setInterval(1000)
        self._progress.timeout.connect(lambda: self._update_upload(sync_client.status(self.store)))
        self.sync_button = QPushButton("지금 동기화")
        self.sync_button.setObjectName("sync.syncNow")
        self.sync_button.clicked.connect(lambda *_: self.sync_now())
        layout.addLayout(_row(self.sync_button))
        outer.addWidget(state)

        self.cred_form, layout = _card("로그인 정보 만들기", "sync.credForm")
        self.cred_form.setAccessibleName("로그인 정보 만들기")
        layout.addWidget(_hint(CRED_HINT, "sync.credHint"))
        self.new_username_edit = self._field(layout, "sync.newUsername", "아이디", "예: hong (영문·숫자 3자 이상)")
        self.new_password_edit = self._field(layout, "sync.newPassword", "비밀번호", "8자 이상", secret=True)
        self.new_password2_edit = self._field(layout, "sync.newPassword2", "비밀번호 확인", "같은 비밀번호를 한 번 더", secret=True)
        self.cred_button = QPushButton("로그인 정보 만들기")
        self.cred_button.setObjectName("sync.credButton")
        self.cred_button.clicked.connect(lambda *_: self.create_credentials())
        self.new_password2_edit.returnPressed.connect(self.create_credentials)
        layout.addLayout(_row(self.cred_button))
        self.cred_form.setVisible(False)
        outer.addWidget(self.cred_form)

        phone, layout = _card("휴대폰 연결", "sync.phone")
        self.phone_card = phone
        self.pair_button = QPushButton("휴대폰 연결")
        self.pair_button.setObjectName("sync.pair")
        self.pair_button.clicked.connect(lambda *_: self.make_pairing())
        layout.addLayout(_row(self.pair_button))
        self.qr_label = QLabel()
        self.qr_label.setObjectName("sync.qr")
        self.qr_label.setAccessibleName("휴대폰 연결 QR 코드")
        self.code_label = QLabel()
        self.code_label.setObjectName("sync.code")
        self.code_label.setAccessibleName("연결 코드")
        self.code_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        theme.styled(self.code_label, "font-size:16pt;font-weight:700;letter-spacing:2px;")
        self.remaining_label = QLabel()
        self.remaining_label.setObjectName("sync.remaining")
        self.remaining_label.setAccessibleName("연결 코드 남은 시간")
        self.qr_label.setVisible(False)  # no empty square or blank lines before a code exists
        self.code_label.setVisible(False)
        self.remaining_label.setVisible(False)
        layout.addWidget(self.qr_label)
        layout.addWidget(self.code_label)
        layout.addWidget(self.remaining_label)
        layout.addWidget(_hint("휴대폰 앱에서 QR을 읽거나 코드를 입력하세요. 코드는 10분 동안 한 번만 쓸 수 있습니다."))
        outer.addWidget(phone)

        ai, layout = _card("AI 연결", "sync.ai")
        layout.addWidget(_hint("AI 앱 연결(토큰 만들기·해제)은 AI 연결에서 관리합니다.", "sync.aiNote"))
        self.ai_button = QPushButton("AI 연결에서 관리")
        self.ai_button.setObjectName("sync.openAi")
        self.ai_button.clicked.connect(lambda *_: self.open_ai.emit())
        layout.addLayout(_row(self.ai_button))
        outer.addWidget(ai)

        devices, layout = _card("연결된 기기", "sync.devices")
        self.devices_card = devices
        self.devices_box = QVBoxLayout()
        self.devices_box.setObjectName("sync.deviceList")
        self.devices_widget = QWidget()
        self.devices_widget.setObjectName("sync.deviceList")
        self.devices_widget.setLayout(self.devices_box)
        layout.addWidget(self.devices_widget)
        self.devices_refresh = QPushButton("목록 새로 고침")
        self.devices_refresh.setObjectName("sync.devicesRefresh")
        self.devices_refresh.clicked.connect(lambda *_: (self._say("", at=self.devices_card), self.load_devices()))
        layout.addLayout(_row(self.devices_refresh))
        outer.addWidget(devices)

        self.disconnect_button = QPushButton("이 PC 연결 끊기")
        self.disconnect_button.setObjectName("sync.disconnect")
        self.disconnect_button.clicked.connect(lambda *_: self.disconnect_server())
        outer.addLayout(_row(self.disconnect_button))
        outer.addWidget(_hint("연결을 끊어도 이 PC의 업무는 그대로 남고, 서버의 사본도 지워지지 않습니다."))
        root.addWidget(self.after)

    # -- state -------------------------------------------------------------------------------------------------
    def _place_message(self, card) -> None:
        """결과 문구를 ``card`` 안, 누른 단추 아래에 놓는다."""
        old = self.message.parentWidget()
        if old is not None and old.layout() is not None:
            old.layout().removeWidget(self.message)
        layout = card.layout()
        if card is self.before:
            layout.insertWidget(layout.indexOf(self._link_row), self.message)
        elif card is getattr(self, "phone_card", None):
            layout.insertWidget(1, self.message)  # 단추 줄 바로 아래(QR 위)
        else:
            layout.addWidget(self.message)

    def _say(self, text: str, error: bool = False, at=None) -> None:
        self._awaiting_pull = ""
        if at is not None:
            self._place_message(at)
        self.message.setText(text)
        theme.styled(self.message, "color:@danger_ink@;" if error else "color:@success_ink@;")
        set_shown(self.message, bool(text))

    def _pull_done(self, result) -> None:
        kind = self._awaiting_pull
        if not kind:
            return
        if self._skip_results:
            self._skip_results -= 1
            return
        count = result.get("tasks", 0)
        if result.get("error"):
            self._say(f"서버의 업무를 받지 못했습니다. {result['error']}", True)
        elif kind == "login" or count:
            self._say(f"서버에서 업무 {count}건을 받았습니다.")
        self._awaiting_pull = ""

    def _update_warning(self, *_) -> None:
        warning = sync_client.insecure_warning(self.url_edit.text())
        self.url_warning.setText(warning or "")
        set_shown(self.url_warning, bool(warning))

    def _show_legacy(self, legacy: bool) -> None:
        self._say("")
        self.login_box.setVisible(not legacy)
        self.legacy_box.setVisible(legacy)
        self.legacy_toggle.setText(LOGIN_LINK if legacy else LEGACY_LINK)

    def _show_mode(self, signup: bool) -> None:
        self.mode_hint.setText(SIGNUP_HINT if signup else LOGIN_HINT)
        self.invite_edit.parentWidget().setVisible(signup)
        self.password2_edit.parentWidget().setVisible(signup)
        self.signup_button.setVisible(signup)
        self.login_button.setVisible(not signup)

    def _show_account(self, username: str | None) -> None:
        no_login = not username and self._legacy_account
        self.account_label.setText(f"계정: {username}" if username else
                                   "계정: 로그인 정보 없음" if no_login else "계정: 확인 전")
        set_shown(self.cred_form, no_login)

    def status_summary(self) -> str:
        info = sync_client.status(self.store)
        if not info["connected"]:
            return "연결 안 됨"
        return "오류" if info["error"] else "연결됨"

    def refresh_status(self) -> None:
        info = sync_client.status(self.store)
        connected = info["connected"]
        set_shown(self.before, not connected)
        set_shown(self.after, connected)
        if connected:
            self.server_label.setText(f"서버: {info['url']}")
            self._show_account(info["username"])
            moment = info["last_ok"]
            self.last_label.setText("마지막 동기화: " + (
                moment.astimezone().strftime("%Y-%m-%d %H:%M:%S") if moment else "아직 없음"))
            if self.controller.running:
                self.state_label.setText("상태: 동기화 중")
            elif info["error"]:
                self.state_label.setText(f"상태: 오류 · {info['error']}")
            else:
                self.state_label.setText("상태: 정상" if moment else "상태: 대기 중")
            self.sync_button.setEnabled(not self.controller.running)
            self._update_upload(info)
            if self.controller.running:
                self._progress.start()
            else:
                self._progress.stop()
        else:
            self._account_checked = self._legacy_account = False
            for edit in (self.new_username_edit, self.new_password_edit, self.new_password2_edit):
                edit.clear()
            self._progress.stop()
            self._clear_pairing()
            self._fill_devices([])
        self._update_warning()
        self.status_changed.emit()

    def _update_upload(self, info: dict) -> None:
        pending, total = info["pending"], info["upload_total"]
        if pending:
            text = f"서버로 올릴 변경 {pending}건 남음" if info["error"] else f"서버로 올리는 중 · {pending}건 남음"
        elif info["upload_done"] and total:
            text = f"기존 데이터를 모두 서버에 올렸습니다 ({total}건)"
        else:
            text = ""
        self.upload_label.setText(text)
        set_shown(self.upload_label, bool(text))

    def _busy(self, on: bool) -> None:
        if on:
            QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        else:
            QGuiApplication.restoreOverrideCursor()

    def _call(self, action, *args, **kwargs):
        """서버 요청 하나. 실패 문구를 화면에 보이고 None(실패)을 돌려준다."""
        self._busy(True)
        self._error_status = None
        try:
            return True, action(self.store, *args, transport=self.controller.transport, **kwargs)
        except sync_client.SyncError as error:
            self._error_status = error.status
            self._say(str(error), True)
        except Exception as error:  # noqa: BLE001
            self._say(f"요청 중 오류가 났습니다: {error}", True)
        finally:
            self._busy(False)
        return False, None

    # -- actions -----------------------------------------------------------------------------------------------
    def connect_server(self) -> None:
        self._say("", at=self.before)
        ok, _ = self._call(lambda store, **kw: sync_client.connect(store, self.url_edit.text(), self.token_edit.text(), **kw))
        if not ok:
            return
        self.token_edit.clear()
        self.legacy_toggle.setChecked(False)
        self._connected("서버에 연결했습니다.")

    def _connected(self, text: str, pull: str = "") -> None:
        self._account_checked = self._legacy_account = False
        self._say(text, at=self.state_card)
        self._awaiting_pull, self._skip_results = pull, int(bool(pull) and self.controller.running)
        self.refresh_status()
        self.controller.start()
        self.load_devices()
        self.load_account()

    def _forget_passwords(self) -> None:
        """비밀번호가 틀렸다는 답(401)이면 비밀번호 칸만 비우고 다시 입력하게 한다."""
        if self._error_status != 401:
            return
        self.password_edit.clear()
        self.password2_edit.clear()
        self.password_edit.setFocus()

    def log_in(self) -> None:
        self._say("", at=self.before)
        ok, _ = self._call(lambda store, **kw: sync_client.login(
            store, self.url_edit.text(), self.username_edit.text(), self.password_edit.text(), **kw))
        if ok:
            self._clear_login_fields()
            self._connected("로그인했습니다. 서버의 업무를 받아 옵니다.", "login")
        else:
            self._forget_passwords()

    def sign_up(self) -> None:
        self._say("", at=self.before)
        if self.password_edit.text() != self.password2_edit.text():
            self._say("비밀번호 확인이 다릅니다.", True)
            return
        ok, _ = self._call(lambda store, **kw: sync_client.signup(
            store, self.url_edit.text(), self.invite_edit.text(), self.username_edit.text(),
            self.password_edit.text(), **kw))
        if ok:
            self._clear_login_fields()
            self.login_mode.setChecked(True)
            self._connected("계정을 만들고 서버에 연결했습니다.", "signup")
        else:
            self._forget_passwords()

    def _clear_login_fields(self) -> None:
        for edit in (self.invite_edit, self.password_edit, self.password2_edit):
            edit.clear()

    def create_credentials(self) -> None:
        self._say("", at=self.cred_form)
        if self.new_password_edit.text() != self.new_password2_edit.text():
            self._say("비밀번호 확인이 다릅니다.", True)
            return
        ok, _ = self._call(lambda store, **kw: sync_client.set_credentials(
            store, self.new_username_edit.text(), self.new_password_edit.text(), **kw))
        if not ok:
            self.load_account()  # 다른 곳에서 먼저 만든 경우 아이디가 보이게
            if self.cred_form.isHidden():
                self._place_message(self.state_card)
                set_shown(self.message, True)
            return
        self._account_checked, self._legacy_account = True, False
        for edit in (self.new_username_edit, self.new_password_edit, self.new_password2_edit):
            edit.clear()
        self._say("로그인 정보를 만들었습니다.", at=self.state_card)
        self.refresh_status()

    def load_account(self) -> None:
        """아이디를 조용히 확인한다(옛 서버나 끊긴 상태면 '확인 전'으로 둔다)."""
        try:
            info = sync_client.account_info(self.store, transport=self.controller.transport)
        except Exception:  # noqa: BLE001
            return
        self._apply_account(info)

    def _apply_account(self, info: dict) -> None:
        self._account_checked, self._legacy_account = True, not info["username"]
        sync_client.remember_username(self.store, info["username"])
        self._show_account(info["username"])

    def sync_now(self) -> None:
        self._say("", at=self.state_card)
        if not self.controller.sync_now() and not self.controller.running:
            self._say("동기화를 시작할 수 없습니다.", True)
        self.refresh_status()

    def make_pairing(self) -> None:
        self._say("", at=self.phone_card)
        ok, value = self._call(lambda store, **kw: sync_client.create_pairing(store, now=self._now(), **kw))
        if not ok:
            return
        uri, code, expires = value
        self._expires = expires
        self.qr_label.setPixmap(qr_pixmap(uri))
        self.qr_label.setVisible(True)
        self.code_label.setVisible(True)
        self.remaining_label.setVisible(True)
        self.qr_label.setToolTip(uri)
        self.code_label.setText(code)
        self._update_remaining()
        self._tick.start()

    def _update_remaining(self) -> None:
        if self._expires is None:
            return
        seconds = int((self._expires - self._now()).total_seconds())
        if seconds <= 0:
            self._clear_pairing()
            self.remaining_label.setText("코드가 만료되었습니다. 다시 만드세요.")
            self.remaining_label.setVisible(True)
            return
        self.remaining_label.setText(f"남은 시간 {seconds // 60}분 {seconds % 60:02d}초")

    def _clear_pairing(self) -> None:
        self._expires = None
        self._tick.stop()
        self.qr_label.clear()
        self.qr_label.setVisible(False)
        self.code_label.setVisible(False)
        self.qr_label.setToolTip("")
        self.code_label.clear()
        self.remaining_label.clear()
        self.remaining_label.setVisible(False)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if ((not self._devices_loaded or not self._account_checked) and not self._devices_pending
                and sync_client.status(self.store)["connected"]):
            self._load_devices_in_background()

    def _load_devices_in_background(self) -> None:
        """처음 열 때의 목록은 스레드에서 받는다(서버가 느리거나 꺼져 있어도 화면이 멈추지 않게). 실패하면 다음에 열 때 다시."""
        path, transport = getattr(self.store, "path", None), self.controller.transport
        token = self.store.get_setting(sync_client.K_TOKEN)
        self._devices_pending += 1

        def load(source):
            account = None
            try:
                account = sync_client.account_info(source, transport=transport)
            except sqlite3.OperationalError:
                raise  # 잠긴 DB는 run_reading이 다시 시도한다
            except Exception:  # noqa: BLE001  — 옛 서버는 아이디를 모른다. 기기 목록은 계속 받는다
                pass
            return sync_client.list_devices(source, transport=transport), account

        def work():
            devices = account = None
            try:
                devices, account = load(self.store) if path is None else sync_client.run_reading(path, load)
            except Exception:  # noqa: BLE001  — 자동 불러오기는 조용히 실패한다('목록 새로 고침'은 오류를 보인다)
                pass
            try:
                self._devices_ready.emit((token, devices, account))
            except RuntimeError:  # 창이 이미 닫혔다
                pass

        threading.Thread(target=work, name="sync-devices", daemon=True).start()

    def _devices_arrived(self, result) -> None:
        token, devices, account = result
        self._devices_pending = max(0, self._devices_pending - 1)
        if not sync_client.status(self.store)["connected"] or self.store.get_setting(sync_client.K_TOKEN) != token:
            return  # 그사이 연결을 끊었거나 다시 연결했다
        if account is not None:
            self._apply_account(account)
        if devices is not None:
            self._devices_loaded = True
            self._fill_devices(devices)

    @property
    def devices_busy(self) -> bool:
        return self._devices_pending > 0

    def load_devices(self) -> None:
        ok, devices = self._call(sync_client.list_devices)
        if ok:
            self._devices_loaded = True
            self._fill_devices(devices)

    def _fill_devices(self, devices: list[dict]) -> None:
        self._device_buttons.clear()
        while self.devices_box.count():
            item = self.devices_box.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)  # gone from the page at once, not after the next event loop pass
                widget.deleteLater()
        ai = sync_client.ai_labels(devices)
        for device in devices:
            row = QWidget()
            row.setObjectName(f"sync.device.{device['id']}")
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            kind = {"pc": "PC", "phone": "휴대폰", "mobile": "휴대폰"}.get(str(device.get("kind")), str(device.get("kind") or "기기"))
            name = str(device.get("name") or "").strip()
            parts = [name] if name and name != kind else []
            parts.append(kind)
            if device["current"]:
                parts.append("이 기기")
            label = QLabel(ai.get(str(device["id"])) or " · ".join(parts))
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setObjectName(f"sync.deviceName.{device['id']}")
            line.addWidget(label, 1)
            if not device["current"]:
                button = QPushButton("연결 해제")
                button.setObjectName(f"sync.remove.{device['id']}")
                button.setAccessibleName(f"{ai.get(str(device['id'])) or name} 연결 해제")
                button.clicked.connect(lambda *_, identifier=device["id"]: self.remove(identifier))
                line.addWidget(button)
                self._device_buttons[device["id"]] = button
            self.devices_box.addWidget(row)

    def remove(self, device_id: str) -> None:
        self._say("", at=self.devices_card)
        ok, _ = self._call(sync_client.remove_device, device_id)
        if ok:
            self._say("기기 연결을 해제했습니다. 그 기기의 토큰은 바로 무효가 됩니다.")
            self.load_devices()

    def disconnect_server(self) -> None:
        self.controller.stop()
        sync_client.disconnect(self.store)
        self._say("이 PC의 서버 연결을 끊었습니다.", at=self.before)
        self.refresh_status()
