"""Provider status and advanced diagnostics for the user's AI subscription."""
from datetime import datetime, timezone
from sqlite3 import DatabaseError
from threading import Thread

from PySide6.QtCore import QUrl, Signal, Slot, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QComboBox, QLabel, QFormLayout, QGroupBox, QHBoxLayout, QMessageBox, QToolButton, QWidget

from .capture_ocr import installed_languages
from .claude import ClaudeError
from .codex import ISOLATION_MESSAGE
from .operations import undo_auto
from .qt_input import button
from .transmission import POLICIES, set_policy

_SETUP_GUIDE = "https://code.claude.com/docs/en/setup"
_OCR_GUIDE = "https://tesseract-ocr.github.io/tessdoc/Installation.html"
_CONNECTION_GUIDANCE = {
    "auth": "설치 확인 · 개인 Claude 구독 로그인이 필요합니다. ‘구독 로그인’을 선택하세요.",
    "unavailable": "Claude Code를 실행하지 못했습니다. ‘설치 안내’를 확인하세요.",
    "native_required": "공식 Windows용 Claude Code가 필요합니다. ‘설치 안내’를 확인하세요.",
    "timeout": "연결 확인 시간이 초과됐습니다. 네트워크와 기관 정책을 확인한 뒤 다시 시도하세요.",
}


def _line(value=""):
    result = QLabel(value)
    result.setWordWrap(True)
    result.setTextFormat(Qt.PlainText)
    return result


class AiSettings(QGroupBox):
    connection_checked = Signal(str, str, str)
    engine_changed = Signal()

    def __init__(self, store, changed):
        super().__init__("AI 연결")
        self.store = store
        self.changed = changed
        form = QFormLayout(self)
        self.analysis_engine = _line()
        self.use_claude_button = button("Claude Code로 전환", self.use_claude)
        analysis = QHBoxLayout()
        analysis.addWidget(self.analysis_engine, 1)
        analysis.addWidget(self.use_claude_button)
        form.addRow("사용할 AI", analysis)
        self.refresh_engine()

        self.claude_status = _line("연결 확인 전")
        self.claude_registration = _line("합성 자료 등록 검증 전")
        for status in (self.claude_status, self.claude_registration):
            status.setObjectName("material")
        self.previous_checks = _line()
        form.addRow("설치·로그인", self.claude_status)
        self.claude_check = button("연결 확인", lambda: self.diagnose("claude"), True)
        self.claude_login = button("구독 로그인…", lambda: self.diagnose("login"))
        self.claude_setup = button("설치 안내…", lambda: QDesktopServices.openUrl(QUrl(_SETUP_GUIDE)))
        actions = QHBoxLayout()
        actions.addWidget(self.claude_check)
        actions.addWidget(self.claude_login)
        actions.addWidget(self.claude_setup)
        actions.addStretch()
        form.addRow(actions)
        form.addRow(_line("연결 확인은 자료 전송 없이 Claude Code 설치와 구독 로그인을 검사합니다."))
        form.addRow("등록 시험", self.claude_registration)
        self.registration_check = button("합성 공문 등록 시험…", self.open_subscription_probe)
        registration_action = QHBoxLayout()
        registration_action.addWidget(self.registration_check)
        registration_action.addStretch()
        form.addRow(registration_action)
        form.addRow(_line("시험은 합성 공문 1건으로 분석부터 임시 저장까지 확인합니다."))
        form.addRow(self.previous_checks)
        self._refresh_previous_checks()
        self.transmission_policy = QComboBox()
        for label, value in POLICIES:
            self.transmission_policy.addItem(label, value)
        self.transmission_policy.setCurrentIndex(self.transmission_policy.findData(store.get_setting("transmission_policy", "plain")))
        self.transmission_policy.currentIndexChanged.connect(self._save_transmission_policy)
        form.addRow("AI 전송 정책", self.transmission_policy)
        form.addRow(_line("분석을 선택하면 지정한 자료가 외부 AI 서비스로 전송됩니다. "
                          "가림을 선택하면 로컬에서 감지한 민감정보를 가리고 캡처를 새 이미지로 만듭니다. "
                          "가림이나 확인에서 캡처 글자를 판독할 수 없으면 전송을 중단합니다. "
                          "기관이 전송을 금지하면 ‘외부 AI 전송 금지’를 선택하세요."))
        self.advanced_toggle = QToolButton()
        self.advanced_toggle.setText("문제 해결 및 고급 설정")
        self.advanced_toggle.setCheckable(True)
        self.advanced_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        form.addRow(self.advanced_toggle)
        self.advanced = QWidget()
        detail = QFormLayout(self.advanced)
        detail.setContentsMargins(0, 0, 0, 0)
        self.ocr_languages = _line()
        detail.addRow("캡처 OCR", self.ocr_languages)
        detail.addRow(button("OCR 설치 안내…", lambda: QDesktopServices.openUrl(QUrl(_OCR_GUIDE))))
        detail.addRow("Codex", _line("설치·ChatGPT 로그인 확인 전용 · 자료 분석 보류"))
        self.codex_status = _line("연결 확인 전")
        self.codex_check = button("Codex 연결 확인", lambda: self.diagnose("codex"))
        detail.addRow(self.codex_check, self.codex_status)
        detail.addRow("자동 등록", button("자동 등록 취소…", self.undo))
        form.addRow(self.advanced)
        self.advanced_toggle.toggled.connect(self._show_advanced)
        self._show_advanced(False)

        self.connection_checked.connect(self._display_connection)

    def _save_transmission_policy(self):
        value = self.transmission_policy.currentData()
        if value is not None:
            set_policy(self.store, value)

    def _show_advanced(self, shown):
        self.advanced_toggle.setArrowType(Qt.DownArrow if shown else Qt.RightArrow)
        self.advanced.setVisible(shown)
        if shown:
            languages = installed_languages()
            self.ocr_languages.setText("설치 언어 · " + ", ".join(languages) if languages else "Tesseract OCR 설치 필요")

    def diagnose(self, provider):
        status = self.codex_status if provider == "codex" else self.claude_status
        status.setText("공식 로그인 창을 준비합니다. 창이 열리면 로그인 절차를 진행하세요." if provider == "login"
                       else "공식 CLI 설치와 구독 로그인 상태를 확인하고 있습니다.")
        self.claude_check.setEnabled(False)
        self.claude_login.setEnabled(False)
        self.codex_check.setEnabled(False)

        def run():
            outcome = ""
            try:
                if provider == "codex":
                    from .codex import check_subscription

                    report = check_subscription()
                    version = f"Codex {report.version} · " if report.version else ""
                    message = version + report.message
                else:
                    from .claude import check_subscription, login_subscription

                    version = login_subscription() if provider == "login" else check_subscription()
                    cli = f"Claude Code {version}" if version else "공식 Claude Code"
                    message = f"{cli} · 설치·개인 구독 로그인 확인"
                    outcome = "verified"
            except ClaudeError as error:
                outcome = error.code
                message = _CONNECTION_GUIDANCE.get(outcome, str(error))
            except (OSError, RuntimeError, ValueError):
                message = "연결을 확인하지 못했습니다. 설치 안내를 확인한 뒤 다시 시도하세요."
            try:
                self.connection_checked.emit(provider, message, outcome)
            except RuntimeError:
                pass  # The workspace may close before the diagnostic returns.

        Thread(target=run, daemon=True).start()

    @Slot(str, str, str)
    def _display_connection(self, provider, message, outcome):
        status = self.codex_status if provider == "codex" else self.claude_status
        status.setText(f"{datetime.now():%H:%M} · {message}")
        self.claude_check.setEnabled(True)
        self.claude_login.setEnabled(True)
        self.codex_check.setEnabled(True)
        if provider == "codex":
            return
        self._highlight_next_action(outcome)
        if outcome == "verified":
            self._record_success("claude_login_verified_utc")

    def _highlight_next_action(self, outcome):
        next_action = {
            "auth": self.claude_login,
            "unavailable": self.claude_setup,
            "native_required": self.claude_setup,
            "verified": self.registration_check,
        }.get(outcome, self.claude_check)
        for action in (self.claude_check, self.claude_login, self.claude_setup, self.registration_check):
            action.setProperty("primary", action is next_action)
            action.style().unpolish(action)
            action.style().polish(action)

    def _refresh_previous_checks(self):
        previous = []
        for label, setting in (("구독 확인", "claude_login_verified_utc"), ("합성 등록", "claude_test_verified_utc")):
            saved = self.store.get_setting(setting)
            if saved:
                try:
                    local = datetime.fromisoformat(saved).astimezone()
                except (ValueError, OverflowError):
                    continue
                previous.append(f"{label} {local:%Y.%m.%d %H:%M}")
        self.previous_checks.setText("이전 성공 기록 · " + " / ".join(previous) if previous else "")
        self.previous_checks.setVisible(bool(previous))

    def _record_success(self, setting):
        try:
            self.store.set_setting(setting, datetime.now(timezone.utc).isoformat(timespec="seconds"))
        except DatabaseError:
            return
        self._refresh_previous_checks()

    def refresh_engine(self):
        codex = self.store.get_setting("ai_engine", "claude-code").lower() == "codex"
        self.analysis_engine.setText(ISOLATION_MESSAGE if codex else "Claude Code · 선택됨")
        self.use_claude_button.setVisible(codex)

    def use_claude(self):
        try:
            self.store.set_setting("ai_engine", "claude-code")
        except DatabaseError:
            self.analysis_engine.setText("AI 분석 설정을 저장하지 못했습니다. 다시 전환해 주세요.")
            return
        self.refresh_engine()
        self.engine_changed.emit()

    def undo(self):
        from PySide6.QtWidgets import QInputDialog

        rows = self.store._connection.execute("""SELECT a.request_id,group_concat(t.title, ' · ') FROM ai_registration_auto_tasks a
            JOIN tasks t ON t.id=a.task_id JOIN ai_registration_policy p ON p.request_id=a.request_id
            WHERE p.undone_utc IS NULL GROUP BY a.request_id ORDER BY a.request_id DESC""").fetchall()
        if not rows:
            QMessageBox.information(self, "자동 등록 취소", "취소할 자동 등록이 없습니다.")
            return
        names = [f"#{row[0]} · {row[1]}" for row in rows]
        choice, ok = QInputDialog.getItem(self, "자동 등록 취소", "취소할 등록 묶음", names, 0, False)
        if ok and QMessageBox.question(self, "자동 등록 취소", choice + " 등록을 취소할까요?") == QMessageBox.Yes:
            try:
                undo_auto(self.store, rows[names.index(choice)][0])
                self.changed()
            except ValueError as error:
                QMessageBox.information(self, "자동 등록 취소", str(error))

    def open_subscription_probe(self):
        from .qt_subscription_probe import SubscriptionProbeDialog

        dialog = getattr(self, "_subscription_probe", None)
        if dialog is None:
            dialog = self._subscription_probe = SubscriptionProbeDialog(self.window())
            dialog.report_completed.connect(self.show_registration_status)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    @Slot(dict)
    def show_registration_status(self, report):
        auth_verified = report.get("subscription_check") == "verified"
        if report.get("mode") == "auth-only" and auth_verified:
            self.claude_status.setText(f"{datetime.now():%H:%M} · 공식 Claude Code · 설치·개인 구독 로그인 확인")
            self._highlight_next_action("verified")
            self._record_success("claude_login_verified_utc")
        if report.get("mode") != "registration-only" or report.get("status") == "cancelled":
            return
        registration = report.get("registration", {})
        verified = auth_verified and registration.get("verified") is True
        status = "합성 자료 등록 검증 성공" if verified else "합성 자료 등록 검증 미완료"
        self.claude_registration.setText(f"{datetime.now():%H:%M} · {status}")
        if verified:
            self._record_success("claude_test_verified_utc")
