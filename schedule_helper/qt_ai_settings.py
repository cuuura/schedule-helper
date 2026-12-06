"""Provider status and advanced diagnostics for the user's AI subscription."""
from datetime import datetime, timezone
from sqlite3 import DatabaseError
from threading import Thread

from PySide6.QtCore import QUrl, Signal, Slot, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QComboBox, QLabel, QFormLayout, QGroupBox, QHBoxLayout, QMessageBox, QToolButton, QWidget

from .ai_selection import CLAUDE, CODEX, engine_label, select_engine, selected_engine
from .capture_ocr import installed_languages
from .claude import CUSTOM_CONFIG_GUIDANCE, ClaudeError
from .codex import ISOLATION_MESSAGE
from .operations import undo_auto
from .qt_input import button
from .transmission import POLICIES, set_policy

_SETUP_GUIDE = "https://code.claude.com/docs/en/setup"
_CODEX_GUIDE = "https://developers.openai.com/codex/cli/"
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
        self.clear_selection = button("선택 해제", lambda: self.choose_engine(None))
        current = QHBoxLayout()
        current.addWidget(self.analysis_engine, 1)
        current.addWidget(self.clear_selection)
        form.addRow("사용할 에이전트", current)

        self.claude_status = _line("연결 확인 전")
        self.codex_status = _line("연결 확인 전")
        self.claude_registration = _line("합성 자료 등록 검증 전")
        self.previous_checks = _line()
        self.claude_check = button("연결 확인", lambda: self.diagnose("claude"))
        self.codex_check = button("연결 확인", lambda: self.diagnose("codex"))
        self.claude_check.setAccessibleName("Claude Code 연결 확인")
        self.codex_check.setAccessibleName("Codex 연결 확인")
        self.use_claude_button = button("Claude Code 사용", lambda: self.choose_engine(CLAUDE))
        self.use_codex_button = button("Codex 사용", lambda: self.choose_engine(CODEX))
        for title, status, check, use in (
            ("Claude Code", self.claude_status, self.claude_check, self.use_claude_button),
            ("Codex", self.codex_status, self.codex_check, self.use_codex_button),
        ):
            row = QHBoxLayout()
            row.addWidget(status, 1)
            row.addWidget(check)
            row.addWidget(use)
            form.addRow(title, row)
        form.addRow(_line("연결 확인은 자료를 보내지 않습니다. Codex는 구독 확인이 가능하며 공문 분석은 보류 중입니다."))
        self.codex_setup = button("Codex 설치·로그인 안내…", lambda: QDesktopServices.openUrl(QUrl(_CODEX_GUIDE)))
        form.addRow("", self.codex_setup)
        self.codex_setup.hide()
        self.diagnostic_tools = button("Claude 진단 도구…", self.open_subscription_probe)
        form.addRow("", self.diagnostic_tools)
        self.claude_details = QGroupBox("Claude Code 로그인·등록 시험")
        detail_form = QFormLayout(self.claude_details)
        self.claude_login = button("구독 로그인…", lambda: self.diagnose("login"))
        self.claude_setup = button("설치 안내…", lambda: QDesktopServices.openUrl(QUrl(_SETUP_GUIDE)))
        actions = QHBoxLayout()
        actions.addWidget(self.claude_login)
        actions.addWidget(self.claude_setup)
        actions.addStretch()
        detail_form.addRow(actions)
        detail_form.addRow("등록 시험", self.claude_registration)
        self.registration_check = button("합성 공문 등록 시험…", self.open_subscription_probe)
        registration_action = QHBoxLayout()
        registration_action.addWidget(self.registration_check)
        registration_action.addStretch()
        detail_form.addRow(registration_action)
        detail_form.addRow(_line("시험은 Claude에 합성 공문 1건을 보내고 임시 DB에서 등록 결과를 확인합니다."))
        form.addRow(self.claude_details)
        self.refresh_engine()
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
        detail.addRow("자동 등록", button("자동 등록 취소…", self.undo))
        form.addRow(self.advanced)
        self.advanced_toggle.toggled.connect(self._show_advanced)
        self._show_advanced(False)

        self.connection_checked.connect(self._display_connection)

    def _save_transmission_policy(self):
        value = self.transmission_policy.currentData()
        if value is not None:
            set_policy(self.store, value)
            if getattr(self, "_subscription_probe", None) is not None:
                self._subscription_probe.refresh_live_policy()

    def _show_advanced(self, shown):
        self.advanced_toggle.setArrowType(Qt.DownArrow if shown else Qt.RightArrow)
        self.advanced.setVisible(shown)
        if shown:
            languages = installed_languages()
            self.ocr_languages.setText("설치 언어 · " + ", ".join(languages) if languages else "Tesseract OCR 설치 필요")

    def diagnose(self, provider):
        status = self.codex_status if provider == "codex" else self.claude_status
        if provider != "codex":
            self.claude_details.show()
        status.setText("공식 로그인 창을 준비합니다. 창이 열리면 로그인 절차를 진행하세요." if provider == "login"
                       else "공식 CLI 설치와 구독 로그인 상태를 확인하고 있습니다.")
        self._enable_diagnostic(provider, False)

        def run():
            outcome = ""
            try:
                if provider == "codex":
                    from .codex import check_subscription

                    report = check_subscription()
                    version = f"Codex {report.version} · " if report.version else ""
                    message = version + report.message
                    outcome = "verified" if report.subscription else "unverified"
                else:
                    from .claude import check_subscription, login_subscription

                    version = login_subscription() if provider == "login" else check_subscription()
                    cli = f"Claude Code {version}" if version else "공식 Claude Code"
                    message = f"{cli} · 설치·개인 구독 로그인 확인"
                    outcome = "verified"
            except ClaudeError as error:
                outcome = error.code
                message = _CONNECTION_GUIDANCE.get(outcome, str(error))
                if provider != "codex":
                    if error.cli_version:
                        message = f"Claude Code {error.cli_version} · {message}"
                    if outcome == "auth" and error.custom_config_ignored:
                        message += " " + CUSTOM_CONFIG_GUIDANCE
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
        self._enable_diagnostic(provider, True)
        if provider == "codex":
            self.codex_setup.setVisible(outcome != "verified")
            if outcome == "verified":
                self._record_success("codex_login_verified_utc")
            return
        self._highlight_next_action(outcome)
        if outcome == "verified":
            self._record_success("claude_login_verified_utc")

    def _enable_diagnostic(self, provider, enabled):
        if provider == "codex":
            self.codex_check.setEnabled(enabled)
        else:
            self.claude_check.setEnabled(enabled)
            self.claude_login.setEnabled(enabled)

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
        for label, setting in (("Claude 구독 확인", "claude_login_verified_utc"), ("Claude 합성 등록", "claude_test_verified_utc"),
                               ("Codex 구독 확인", "codex_login_verified_utc")):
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
        engine = selected_engine(self.store)
        if engine == CODEX:
            self.analysis_engine.setText("Codex · 자료 분석 보류")
            self.analysis_engine.setToolTip(ISOLATION_MESSAGE)
        else:
            self.analysis_engine.setText(engine_label(engine) if engine else "선택 안 함")
            self.analysis_engine.setToolTip("")
        self.clear_selection.setEnabled(bool(self.store.get_setting("ai_engine")))
        self.claude_details.setVisible(engine == CLAUDE)
        self.diagnostic_tools.setVisible(engine != CLAUDE)
        self.use_claude_button.setEnabled(engine != CLAUDE)
        self.use_codex_button.setEnabled(engine != CODEX)
        if getattr(self, "_subscription_probe", None) is not None:
            self._subscription_probe.refresh_live_policy()

    def choose_engine(self, engine):
        try:
            select_engine(self.store, engine)
        except DatabaseError:
            self.analysis_engine.setText("에이전트 선택을 저장하지 못했습니다. 다시 시도해 주세요.")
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
            dialog = self._subscription_probe = SubscriptionProbeDialog(self.window(), store=self.store)
            dialog.report_completed.connect(self.show_registration_status)
        dialog.refresh_live_policy()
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
