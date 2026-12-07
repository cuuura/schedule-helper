"""Provider status and advanced diagnostics for the user's AI subscription."""
from datetime import datetime, timezone
from sqlite3 import DatabaseError
from threading import Event, Thread

from PySide6.QtCore import QUrl, Signal, Slot, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QComboBox, QLabel, QFormLayout, QGroupBox, QHBoxLayout, QMessageBox, QProgressBar, QProgressDialog,
    QPushButton, QSizePolicy,
    QToolButton, QWidget,
)

from .ai_selection import CLAUDE, CODEX, CODEX_REGISTRATION_ONLY, engine_label, engine_problem, select_engine, selected_engine
from . import codex
from .display_text import check_time_text, record_time, to_kst
from .capture_ocr import installed_languages
from .claude import CUSTOM_CONFIG_GUIDANCE, ISOLATION_CHECKS, MESSAGES, ClaudeError
from .codex import ISOLATION_MESSAGE
from .codex_capabilities import CAPABILITY_CHECKS
from .operations import undo_auto
from .qt_input import button
from .qt_settings_nav import confirm_reset
from .settings_changes import SettingsChangeLog
from .transmission import POLICIES, set_policy

_LINK_STYLE = ("QPushButton {border:0;background:transparent;color:#205889;text-align:left;padding:3px 0;}"
               "QPushButton:hover,QPushButton:focus {text-decoration:underline;}")
_LINK_HIGHLIGHT = "QPushButton {font-weight:bold;border:2px solid #205889;border-radius:3px;padding:2px 8px;}"
_SETUP_GUIDE = "https://code.claude.com/docs/en/setup"
_CODEX_GUIDE = "https://developers.openai.com/codex/cli/"
_OCR_GUIDE = "https://tesseract-ocr.github.io/tessdoc/Installation.html"
_CONNECTION_GUIDANCE = {
    "auth": "설치 확인 · 개인 Claude 구독 로그인이 필요합니다. ‘구독 로그인’을 선택하세요.",
    "unavailable": "Claude Code를 실행하지 못했습니다. ‘설치 안내’를 확인하세요.",
    "native_required": "공식 Windows용 Claude Code가 필요합니다. ‘설치 안내’를 확인하세요.",
    "timeout": "연결 확인 시간이 초과됐습니다. 네트워크와 기관 정책을 확인한 뒤 다시 시도하세요.",
}
_CODEX_RUNTIME_REASONS = {
    "unsupported": "이 버전의 빠른 입력 등록에 필요한 접근 제한을 확인하지 못했습니다.",
    "policy": "관리 설정 또는 임시 작업 환경의 격리를 확인하지 못했습니다.",
    "failed": "앱 서버의 실행 권한 점검을 마치지 못했습니다. 연결을 다시 확인할 수 있습니다.",
    "unverified": "공문 분석 세션의 파일 접근·셸·외부 도구 차단을 확인하지 못했습니다.",
}
_CODEX_BLOCKED = "Codex · 빠른 입력 등록 보류"


def _named(widget, name):
    widget.setObjectName(name)
    widget.setAccessibleName(widget.text())
    return widget


class _ConnectionStatus(QLabel):
    """Reserve enough vertical space for the status inside its horizontal form row."""

    def __init__(self):
        super().__init__("연결 확인 전")
        self.setWordWrap(True)
        self.setTextFormat(Qt.PlainText)

    def setText(self, text):
        super().setText(text)
        self.setMinimumHeight(self.heightForWidth(self.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.setMinimumHeight(self.heightForWidth(event.size().width()))


def _line(value=""):
    result = QLabel(value)
    result.setWordWrap(True)
    result.setTextFormat(Qt.PlainText)
    return result


def troubleshoot_hint(text):
    """The grey one-line explanation under a 문제 해결 row: what it does, and whether it uses quota or sends data."""
    result = _line(text)
    result.setStyleSheet("color:#54667b;font-size:9pt;")
    return result


_INSTALL_BLOCKED = {"unavailable", "native_required", "unsigned_cli", "unsupported_cli", "unsupported_platform"}
_LOGIN_BLOCKED = {"auth", "login_closed", "login_unverified"}
_MARKS = {"ok": "완료", "fail": "필요", "todo": "확인 전"}


def connection_steps(outcome, signed_in, tested):
    """The three connection steps (설치 · 로그인 · 시험) as states ok/fail/todo, and the one action that unblocks them."""
    if outcome in _INSTALL_BLOCKED:
        return ("fail", "todo", "todo"), "install"
    if not signed_in:
        if outcome in _LOGIN_BLOCKED:
            return ("ok", "fail", "todo"), "login"
        if outcome in (None, "", "cancelled"):
            return ("todo", "todo", "todo"), "check"
        return ("todo", "todo", "todo"), "check"
    if not tested:
        return ("ok", "ok", "todo"), "test"
    return ("ok", "ok", "ok"), "done"


def steps_text(states):
    return " · ".join(f"{number} {name} {_MARKS[state]}" for number, name, state in zip("①②③", ("설치", "로그인", "시험"), states))


class _ConnectionProgress(QProgressDialog):
    def __init__(self, parent, *, cancellable):
        super().__init__(parent)
        self._cancellable = cancellable

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            if self._cancellable:
                self.canceled.emit()
                self.cancel()
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event):
        if self._cancellable:
            super().closeEvent(event)
        else:
            event.ignore()


class _Troubleshooting(QWidget):
    """The diagnostic half of the AI settings. Its visibility rules stay in ``AiSettings.refresh_engine``."""

    def __init__(self, shown):
        super().__init__()
        self._shown = shown

    def showEvent(self, event):
        self._shown()
        super().showEvent(event)


class AiSettings(QGroupBox):
    """The AI 연결 settings page plus ``troubleshooting``, the diagnostic widget of the 문제 해결 page.

    With ``inline_troubleshooting`` (the first-run wizard) the diagnostics stay under a "문제 해결 및 고급 설정"
    toggle inside this group. The workspace passes False and places ``troubleshooting`` on its own settings page;
    ``refresh_engine`` still decides which engine-specific controls are visible in both places.
    """

    connection_checked = Signal(str, str, str)
    _connection_completed = Signal(object, str, str, str, object)
    engine_changed = Signal()
    status_changed = Signal()
    troubleshoot_requested = Signal()
    connection_requested = Signal()

    def __init__(self, store, changed, *, inline_troubleshooting=True, log: SettingsChangeLog | None = None):
        super().__init__("AI 연결")
        self.store = store
        self.changed = changed
        self.log = log
        self._policy_syncing = 0
        self._outcomes = {}
        self._claude_subscription_verified = False
        self._codex_preflight_confirmed = False
        self._codex_profile_signed_in = False
        self._connection_mask = None
        self._connection_cancel = None
        self._stop_login_on_quit = None
        form = QFormLayout(self)
        self.analysis_engine = _line()
        self.clear_selection = _named(button("선택 해제", lambda: self.choose_engine(None)), "ai.clearSelection")
        current = QHBoxLayout()
        current.addWidget(self.analysis_engine, 1)
        current.addWidget(self.clear_selection)
        form.addRow("사용할 AI", current)

        self.claude_status = _ConnectionStatus()
        self.codex_status = _ConnectionStatus()
        self.claude_registration = _line("합성 자료 등록 검증 전")
        self.previous_checks = _line()
        self.claude_check = _named(button("연결 확인", lambda: self.diagnose("claude")), "ai.claudeCheck")
        self.codex_check = _named(button("연결 확인", lambda: self.diagnose("codex")), "ai.codexCheck")
        self.claude_check.setAccessibleName("Claude Code 연결 확인")
        self.codex_check.setAccessibleName("Codex 연결 확인")
        self.use_claude_button = _named(button("Claude Code 사용", lambda: self.choose_engine(CLAUDE)), "ai.useClaude")
        self.use_codex_button = _named(button("Codex 사용", lambda: self.choose_engine(CODEX)), "ai.useCodex")
        self.claude_steps, self.codex_steps = _line(), _line()
        self.claude_next = _named(button("연결 확인", lambda: self._run_next(CLAUDE)), "ai.claudeNext")
        self.codex_next = _named(button("연결 확인", lambda: self._run_next(CODEX)), "ai.codexNext")
        self.claude_steps.setObjectName("ai.claudeSteps")
        self.codex_steps.setObjectName("ai.codexSteps")
        self._next_actions = {}
        self._engine_titles = {}
        for title, status, check, use, steps, following in (
            ("Claude Code", self.claude_status, self.claude_check, self.use_claude_button, self.claude_steps, self.claude_next),
            ("Codex", self.codex_status, self.codex_check, self.use_codex_button, self.codex_steps, self.codex_next),
        ):
            row = QHBoxLayout()
            row.addWidget(status, 1)
            row.addWidget(check)
            row.addWidget(use)
            form.addRow(title, row)
            self._engine_titles[CLAUDE if title == "Claude Code" else CODEX] = form.labelForField(row)
            steps_row = QHBoxLayout()
            steps_row.addWidget(steps, 1)
            steps_row.addWidget(following)
            form.addRow("", steps_row)
        form.addRow(_line("연결 확인은 자료를 보내지 않습니다."))
        self.codex_setup = _named(button("Codex 설치·로그인 안내…", lambda: QDesktopServices.openUrl(QUrl(_CODEX_GUIDE))), "ai.codexSetup")
        self.codex_login = _named(button("Codex 전용 구독 로그인…", lambda: self.diagnose("codex-login")), "ai.codexLogin")
        form.addRow("", self.codex_setup)
        form.setAlignment(self.codex_setup, Qt.AlignmentFlag.AlignLeft)
        self.codex_setup.hide()
        self.codex_details = QGroupBox("Codex 빠른 입력 등록")
        codex_form = QFormLayout(self.codex_details)
        self.codex_runtime = _line(engine_problem(CODEX, source_registration=True)
                                   or "등록 전에 전용 프로필 로그인과 실행 환경을 확인합니다.")
        codex_form.addRow(self.codex_runtime)
        codex_form.addRow(_line(CODEX_REGISTRATION_ONLY))
        codex_form.addRow(self.codex_login)
        codex_form.setAlignment(self.codex_login, Qt.AlignmentFlag.AlignLeft)
        form.addRow(self.codex_details)
        self.diagnostic_tools = _named(button("Claude 진단 도구…", self.open_subscription_probe), "ai.diagnosticTools")
        self.claude_details = QGroupBox("Claude Code 상태")
        detail_form = QFormLayout(self.claude_details)
        self.claude_login = _named(button("구독 로그인…", lambda: self.diagnose("login")), "ai.claudeLogin")
        self.claude_setup = _named(button("설치 안내…", lambda: QDesktopServices.openUrl(QUrl(_SETUP_GUIDE))), "ai.claudeSetup")
        actions = QHBoxLayout()
        actions.addWidget(self.claude_login)
        actions.addWidget(self.claude_setup)
        actions.addStretch()
        detail_form.addRow(actions)
        detail_form.addRow("공문 등록", self.claude_registration)
        self.registration_check = _named(button("합성 공문 등록 시험…", self.open_subscription_probe), "ai.registrationCheck")
        form.addRow(self.claude_details)
        form.addRow(self.previous_checks)
        self.copy_diagnostics = _named(button("진단 정보 복사", self._copy_diagnostics), "ai.copyDiagnostics")
        self.diagnostic_feedback = _line()
        self.diagnostic_feedback.setAccessibleDescription("진단 정보 복사 결과")
        self.diagnostic_feedback.hide()
        copy_row = QHBoxLayout()
        copy_row.addWidget(self.copy_diagnostics)
        self.copy_diagnostics.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        copy_row.addWidget(self.diagnostic_feedback, 1)
        form.addRow(copy_row)
        self.transmission_policy = QComboBox()
        for label, value in POLICIES:
            self.transmission_policy.addItem(label, value)
        self.transmission_policy.setCurrentIndex(self.transmission_policy.findData(store.get_setting("transmission_policy", "plain")))
        self.transmission_policy.setObjectName("ai.transmissionPolicy")
        self._policy_shown = self.transmission_policy.currentData()
        self.transmission_policy.currentIndexChanged.connect(self._save_transmission_policy)
        form.addRow("AI 전송 정책", self.transmission_policy)
        self.policy_error = QLabel()
        self.policy_error.setObjectName("prefs.error.transmissionPolicy")
        self.policy_error.setAccessibleName("입력 오류")
        self.policy_error.setStyleSheet("color:#a1261f;font-size:9pt;")
        self.policy_error.setWordWrap(True)
        self.policy_error.setTextFormat(Qt.PlainText)
        self.policy_error.hide()
        form.addRow(self.policy_error)
        form.addRow(_line("분석을 선택하면 지정한 자료가 외부 AI 서비스로 전송됩니다. "
                          "가림을 선택하면 로컬에서 감지한 민감정보를 가리고 캡처를 새 이미지로 만듭니다. "
                          "가림이나 확인에서 캡처 글자를 판독할 수 없으면 전송을 중단합니다. "
                          "기관이 전송을 금지하면 ‘외부 AI 전송 금지’를 선택하세요."))
        self.ocr_warning = _named(_line("가림 정책을 선택했지만 캡처 OCR이 설치되어 있지 않아 캡처는 전송하지 않습니다. "
                                        "OCR 설치 상태는 설정의 문제 해결에서 확인하세요."), "ai.ocrWarning")
        self.ocr_warning.setAccessibleName("캡처 OCR 경고")
        self.ocr_warning.hide()
        form.addRow(self.ocr_warning)
        self.troubleshoot_link = _named(button("연결이 계속 안 되나요? 문제 해결에서 진단 도구 열기 ›",
                                               self.troubleshoot_requested.emit), "ai.openTroubleshoot")
        self.troubleshoot_link.setFlat(True)
        self.troubleshoot_link.setStyleSheet(_LINK_STYLE)
        form.addRow(self.troubleshoot_link)
        form.setAlignment(self.troubleshoot_link, Qt.AlignmentFlag.AlignLeft)
        self.troubleshooting = self.advanced = _Troubleshooting(self._load_ocr)
        self.troubleshooting.setObjectName("ai.troubleshooting")
        detail = QFormLayout(self.troubleshooting)
        detail.setContentsMargins(0, 0, 0, 0)
        self.connection_link = _named(button("AI 연결로 이동 ›", self.connection_requested.emit), "ai.openConnection")
        self.connection_link.setFlat(True)
        self.connection_link.setStyleSheet(_LINK_STYLE)
        detail.addRow(self.connection_link)
        detail.setAlignment(self.connection_link, Qt.AlignmentFlag.AlignLeft)
        detail.addRow(troubleshoot_hint("설치·로그인 확인은 AI 연결 화면에서 합니다. 확인은 자료를 보내지 않습니다."))
        self.ocr_languages = _line()
        detail.addRow("캡처 OCR", self.ocr_languages)
        self.ocr_guide = _named(button("OCR 설치 안내…", lambda: QDesktopServices.openUrl(QUrl(_OCR_GUIDE))), "ai.ocrGuide")
        detail.addRow(self.ocr_guide)
        detail.setAlignment(self.ocr_guide, Qt.AlignmentFlag.AlignLeft)
        detail.addRow(troubleshoot_hint("캡처의 글자를 이 PC에서 읽는 도구입니다. 민감정보 가림에 필요하며 자료를 보내지 않습니다."))
        self.undo_button = _named(button("자동 등록 취소…", self.undo), "ai.autoUndo")
        detail.addRow("자동 등록", self.undo_button)
        detail.setAlignment(self.undo_button, Qt.AlignmentFlag.AlignLeft)
        detail.addRow(troubleshoot_hint("AI가 자동으로 등록한 업무 묶음을 골라 취소합니다. 이 PC의 저장소만 바꾸며 자료를 보내지 않습니다."))
        self.claude_test_details = QGroupBox("Claude 등록 시험")
        trial = QFormLayout(self.claude_test_details)
        trial.addRow(self.registration_check)
        trial.setAlignment(self.registration_check, Qt.AlignmentFlag.AlignLeft)
        trial.addRow(troubleshoot_hint("시험 창에서 합성 공문 1건으로 등록까지 확인합니다. 실행하면 합성 공문만 Claude로 보내며 구독 사용량을 쓸 수 있습니다."))
        detail.addRow(self.claude_test_details)
        detail.addRow(self.diagnostic_tools)
        detail.setAlignment(self.diagnostic_tools, Qt.AlignmentFlag.AlignLeft)
        self.diagnostic_tools_hint = troubleshoot_hint(
            "Claude 시험 창을 엽니다. 오프라인 채점은 자료를 보내지 않으며, 실호출 시험은 합성 자료만 보내고 구독 사용량을 쓸 수 있습니다.")
        detail.addRow(self.diagnostic_tools_hint)
        self.advanced_toggle = None
        if inline_troubleshooting:
            self.troubleshoot_link.hide()
            self.connection_link.hide()
            self.advanced_toggle = QToolButton()
            self.advanced_toggle.setText("문제 해결 및 고급 설정")
            self.advanced_toggle.setObjectName("ai.advancedToggle")
            self.advanced_toggle.setAccessibleName("문제 해결 및 고급 설정")
            self.advanced_toggle.setCheckable(True)
            self.advanced_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            form.addRow(self.advanced_toggle)
            form.addRow(self.troubleshooting)
            self.advanced_toggle.toggled.connect(self._show_advanced)
            self._show_advanced(False)
        self.refresh_engine()

        self._connection_completed.connect(self._finish_connection, Qt.ConnectionType.QueuedConnection)

    def _save_transmission_policy(self):
        if self._policy_syncing:
            return
        value = self.transmission_policy.currentData()
        if value is None or value == self._policy_shown:
            return
        old = self._policy_shown
        try:
            set_policy(self.store, value)
        except (ValueError, OSError, DatabaseError) as error:
            self._show_policy(old)
            self.policy_error.setText(f"적용하지 못했습니다. {error}")
            self.policy_error.show()
            return
        self._policy_applied(old, value, "AI 전송 정책")

    def _show_policy(self, value):
        self._policy_syncing += 1
        try:
            self.transmission_policy.setCurrentIndex(max(0, self.transmission_policy.findData(value)))
        finally:
            self._policy_syncing -= 1
        self._policy_shown = value

    def _policy_applied(self, old, value, label):
        self._policy_shown = value
        self.policy_error.clear()
        self.policy_error.hide()
        self._refresh_ocr_warning()
        if getattr(self, "_subscription_probe", None) is not None:
            self._subscription_probe.refresh_live_policy()
        if self.log is not None:
            self.log.record("ai", "transmission_policy", label, old, value,
                            read=lambda: self.store.get_setting("transmission_policy", "plain"),
                            write=self._undo_policy)

    def _undo_policy(self, value):
        set_policy(self.store, value)
        self._show_policy(value)
        self._refresh_ocr_warning()
        if getattr(self, "_subscription_probe", None) is not None:
            self._subscription_probe.refresh_live_policy()

    def reset_transmission_default(self) -> bool:
        """Restore only the outbound transmission policy to its default; the selected AI engine stays."""
        default = POLICIES[0][1]
        current = self.store.get_setting("transmission_policy", default)
        labels = {value: label for label, value in POLICIES}
        if current == default:
            return False
        if not confirm_reset(
            self, "이 화면 기본값으로",
            "AI 연결 화면에서 기본값이 있는 설정은 AI 전송 정책 하나입니다.\n\n"
            + f"• AI 전송 정책: {labels.get(current, current)} → {labels[default]}\n\n"
            + "사용할 AI 선택과 연결 상태는 바뀌지 않습니다. 되돌리기로 취소할 수 있습니다."):
            return False
        try:
            set_policy(self.store, default)
        except (ValueError, OSError, DatabaseError) as error:
            self.policy_error.setText(f"기본값으로 되돌리지 못했습니다. {error}")
            self.policy_error.show()
            return False
        self._show_policy(default)
        self._policy_applied(current, default, "AI 전송 정책 기본값 복원")
        return True

    def _show_advanced(self, shown):
        self.advanced_toggle.setArrowType(Qt.DownArrow if shown else Qt.RightArrow)
        self.troubleshooting.setVisible(shown)
        if shown:
            self._load_ocr()

    def _load_ocr(self):
        languages = installed_languages()
        self.ocr_languages.setText("설치 언어 · " + ", ".join(languages) if languages else "Tesseract OCR 설치 필요")

    def _engine_steps(self, engine):
        outcome = self._outcomes.get(engine)
        if engine == CODEX:
            signed_in, tested = self._codex_profile_signed_in, self._codex_preflight_confirmed
        else:
            signed_in = self._claude_subscription_verified or outcome in ("verified", "login_verified")
            tested = bool(self.store.get_setting("claude_test_verified_utc"))
        return connection_steps(outcome, signed_in, tested)

    def _refresh_steps(self):
        selected = selected_engine(self.store)
        for engine, steps, following in ((CLAUDE, self.claude_steps, self.claude_next), (CODEX, self.codex_steps, self.codex_next)):
            states, step = self._engine_steps(engine)
            steps.setText(steps_text(states))
            if step == "install":
                text, action = "설치 안내…", "guide"
            elif step == "login":
                text, action = (("구독 로그인…", "login") if engine == selected or (engine == CLAUDE and selected is None)
                                else (f"{engine_label(engine)} 사용", "use"))
            elif step == "test" and engine == CLAUDE:
                text, action = ("합성 공문 등록 시험…", "probe") if selected != CODEX else ("Claude Code 사용", "use")
            elif step == "done":
                text, action = "다시 확인", "check"
            else:
                text, action = "연결 확인", "check"
            if engine == CLAUDE and selected == CODEX and action in ("check", "login", "probe"):
                text, action = "Claude Code 사용", "use"
            self._next_actions[engine] = action
            following.setText(text)
            following.setAccessibleName(f"{engine_label(engine)} 다음 단계 · {text}")
            check, use = ((self.claude_check, self.use_claude_button) if engine == CLAUDE
                          else (self.codex_check, self.use_codex_button))
            # Each action appears once: when the next step is one of the row's own buttons, that button is
            # highlighted and the separate next-step button is hidden.
            duplicate = {"check": True, "use": True,
                         "guide": (self.claude_setup if engine == CLAUDE else self.codex_setup).isVisibleTo(self),
                         "login": (self.claude_login if engine == CLAUDE else self.codex_login).isVisibleTo(self)}.get(action, False)
            following.setVisible(not duplicate)
            setup, login = ((self.claude_setup, self.claude_login) if engine == CLAUDE else (self.codex_setup, self.codex_login))
            for target, primary in ((following, step != "done"), (check, action == "check" and step != "done"),
                                    (use, action == "use"), (setup, action == "guide"), (login, action == "login")):
                target.setProperty("primary", primary)
                target.style().unpolish(target)
                target.style().polish(target)
            label = self._engine_titles.get(engine)
            if label is not None:
                label.setText(f"{'Claude Code' if engine == CLAUDE else 'Codex'}" + (" · 사용 중" if engine == selected else ""))
                font = label.font()
                font.setBold(engine == selected)
                label.setFont(font)
            use.setText("사용 중" if engine == selected else f"{engine_label(engine)} 사용")
            use.setAccessibleName(f"{engine_label(engine)} 사용 중" if engine == selected else f"{engine_label(engine)} 사용")

    def _run_next(self, engine):
        action = self._next_actions.get(engine, "check")
        if action == "guide":
            QDesktopServices.openUrl(QUrl(_CODEX_GUIDE if engine == CODEX else _SETUP_GUIDE))
        elif action == "login":
            self.diagnose("codex-login" if engine == CODEX else "login")
        elif action == "use":
            self.choose_engine(engine)
        elif action == "probe":
            self.open_subscription_probe()
        else:
            self.diagnose("codex" if engine == CODEX else "claude")

    def _refresh_ocr_warning(self):
        masking = self.transmission_policy.currentData() in ("mask", "mask_confirm")
        self.ocr_warning.setVisible(masking and not installed_languages())

    def status_summary(self):
        """A one-line connection state for the settings category list; never claims more than was verified."""
        engine = selected_engine(self.store)
        if engine is None:
            return "선택 안 함"
        name = "Codex" if engine == CODEX else "Claude Code"
        outcome = self._outcomes.get(engine)
        if outcome == "unsupported_cli":
            state = "버전 불일치"
        elif outcome == "verified":
            state = ("로그인 확인" if engine == CODEX and not self._codex_preflight_confirmed
                     else "사전 점검 확인 · 자료 전송 없음")
        elif outcome == "login_verified":
            state = "로그인 확인"
        elif (engine == CLAUDE and self._claude_subscription_verified) or (engine == CODEX and self._codex_profile_signed_in):
            state = "로그인 확인 · 분석 점검 실패"
        elif outcome == "auth":
            state = "로그인 필요"
        elif outcome == "unsupported_platform":
            state = "지원 환경 아님"
        elif outcome in ("unavailable", "native_required"):
            state = "설치 필요"
        elif outcome == "unsupported_cli":
            state = "버전 불일치"
        elif outcome in ("timeout",):
            state = "확인 시간 초과"
        elif outcome:
            state = "연결 확인 실패"
        elif to_kst(self.store.get_setting("codex_login_verified_utc" if engine == CODEX else "claude_login_verified_utc")) is not None:
            state = "이전에 확인함"
        else:
            state = "연결 확인 전"
        if engine == CODEX and outcome == "verified" and self._codex_title() == _CODEX_BLOCKED:
            state += " · 분석 보류"
        return f"{name} · {state}"

    def _codex_title(self):
        if self._codex_preflight_confirmed:
            return "Codex · 빠른 입력 등록 사전 점검 확인"
        if ((self._codex_profile_signed_in and self._outcomes.get(CODEX) == "verified") or
                (CODEX not in self._outcomes and codex.registration_transport_available())):
            return "Codex · 빠른 입력 등록 확인 전"
        return _CODEX_BLOCKED

    def _copy_diagnostics(self):
        from .ai_diagnostics import format_report

        try:
            QApplication.clipboard().setText(format_report(self.store))
        except (DatabaseError, RuntimeError):
            message = "진단 정보를 복사하지 못했습니다. 다시 시도해 주세요."
        else:
            message = "진단 정보를 복사했습니다."
        self.diagnostic_feedback.setText(message)
        self.diagnostic_feedback.show()

    def diagnose(self, provider):
        dialog = getattr(self, "_subscription_probe", None)
        if self._connection_mask is not None or (dialog is not None and dialog.isVisible()):
            return
        codex = provider in {"codex", "codex-login"}
        login = provider in {"login", "codex-login"}
        engine = selected_engine(self.store)
        if (not codex and engine == CODEX) or (provider == "codex-login" and engine != CODEX):
            return
        status = self.codex_status if codex else self.claude_status
        if not codex:
            self.claude_details.show()
        status.setText("공식 로그인 창을 준비합니다. 창이 열리면 로그인 절차를 진행하세요." if login
                       else "공식 CLI 설치와 구독 로그인 상태를 확인하고 있습니다.")
        self._enable_diagnostic(provider, False)
        name = "Codex" if codex else "Claude Code"
        self._connection_cancel = cancel = Event()
        self._connection_mask = mask = _ConnectionProgress(self.window(), cancellable=provider != "login")
        mask.setObjectName("agentConnectionBusy")
        mask.setWindowTitle(f"{name} 연결 확인")
        mask.setAccessibleName(f"{name} 연결 확인 중")
        if login:
            mask.setLabelText(f"열린 {name} 로그인 창에서 구독에 로그인하거나, 창을 닫아 종료하세요.")
        else:
            mask.setLabelText(f"{name}의 연결 상태를 확인하고 있습니다. 자료는 전송하지 않습니다.")
        if provider == "login":
            mask.setCancelButton(None)
        else:
            stop = QPushButton("로그인 중단" if login else "진단 중단")
            stop.setObjectName("agentConnectionCancel")
            mask.setCancelButton(stop)
            mask.canceled.connect(lambda: self._cancel_connection(cancel, status))
        mask.setWindowFlag(Qt.WindowCloseButtonHint, False)
        mask.setWindowModality(Qt.WindowModality.WindowModal)
        mask.setMinimumDuration(0)
        mask.setAutoClose(False)
        mask.setAutoReset(False)
        mask.setRange(0, 0)
        mask.findChild(QProgressBar).setAccessibleName(f"{name} 연결 확인 진행률")
        mask.show()

        def run():
            outcome = ""
            details = {}
            try:
                if codex:
                    from .codex import check_subscription
                    from .codex_login import login_subscription

                    report = login_subscription(cancel=cancel) if login else check_subscription(cancel=cancel)
                    details = {"version": report.version, "metadata_status": report.metadata_status,
                               "integration_subscription": report.integration_subscription,
                               "analysis_available": report.analysis_available,
                               "isolation_check": getattr(report, "isolation_check", None)}
                    cli = f"Codex {report.version}" if report.version else "공식 Codex CLI"
                    profile = "전용 프로필" if report.integration_subscription else "기본 CLI"
                    message = f"{cli} · {profile} ChatGPT 구독 로그인 확인" if report.subscription else f"{cli} · {report.message}"
                    from .codex import version_problem

                    mismatch = (report.installed and report.version is not None and version_problem(report.version)
                                if report.status_code == "unsupported_cli" or getattr(report, "isolation_check", None) == "version"
                                else None)
                    if mismatch:
                        message, outcome = f"Codex {mismatch}", "unsupported_cli"
                        details["version_problem"] = mismatch
                    elif report.subscription and (not report.integration_subscription or not report.status_code):
                        outcome = "verified"
                    else:
                        outcome = report.status_code or ("unknown" if report.installed else "unavailable")
                else:
                    from .claude import check_connection, login_subscription

                    version = login_subscription() if provider == "login" else check_connection(cancel=cancel)
                    details = {"version": version}
                    cli = f"Claude Code {version}" if version else "공식 Claude Code"
                    message = (f"{cli} · 개인 구독 로그인 확인" if provider == "login" else
                               f"{cli} · 개인 구독 로그인 확인 · 세션 사전 설정 확인")
                    outcome = "verified"
            except ClaudeError as error:
                outcome = error.code
                details = {"version": error.cli_version, "isolation_check": error.isolation_check,
                           "custom_config_ignored": error.custom_config_ignored,
                           "subscription_verified": error.subscription_verified}
                message = _CONNECTION_GUIDANCE.get(outcome) or MESSAGES.get(outcome, "연결을 확인하지 못했습니다.")
                if not codex:
                    if check := ISOLATION_CHECKS.get(error.isolation_check):
                        message += " " + check
                    if error.subscription_verified:
                        message = "개인 구독 로그인 확인 · " + message
                    if error.cli_version:
                        message = f"Claude Code {error.cli_version} · {message}"
                    if outcome == "auth" and error.custom_config_ignored:
                        message += " " + CUSTOM_CONFIG_GUIDANCE
            except Exception:
                message = "연결을 확인하지 못했습니다. 설치 안내를 확인한 뒤 다시 시도하세요."
            try:
                self._connection_completed.emit(cancel, provider, message, outcome, details)
            except RuntimeError:
                pass  # The workspace may close before the diagnostic returns.

        try:
            worker = Thread(target=run, daemon=True)
            if provider == "codex-login":
                def stop_login_on_quit():
                    cancel.set()
                    worker.join(timeout=3.0)

                self._stop_login_on_quit = stop_login_on_quit
                QApplication.instance().aboutToQuit.connect(stop_login_on_quit)
            worker.start()
        except RuntimeError:
            self._finish_connection(cancel, provider, "연결 확인을 시작하지 못했습니다. 다시 시도하세요.", "", {})

    def _cancel_connection(self, cancel, status):
        if self._connection_cancel is cancel:
            cancel.set()
            status.setText("연결 확인을 중단하고 있습니다.")

    @Slot(object, str, str, str, object)
    def _finish_connection(self, cancel, provider, message, outcome, details):
        if self._connection_cancel is not cancel:
            return
        self._connection_cancel = None
        if self._stop_login_on_quit is not None:
            QApplication.instance().aboutToQuit.disconnect(self._stop_login_on_quit)
            self._stop_login_on_quit = None
        if cancel.is_set():
            message, outcome = "연결 확인을 취소했습니다.", "cancelled"
            details = {}
        self._display_connection(provider, message, outcome, details)
        self.connection_checked.emit(provider, message, outcome)

    def _display_connection(self, provider, message, outcome, details):
        if (mask := self._connection_mask) is not None:
            self._connection_mask = None
            mask.hide()
            mask.deleteLater()
        codex = provider in {"codex", "codex-login"}
        engine = CODEX if codex else CLAUDE
        status = self.codex_status if codex else self.claude_status
        no_data = " · 자료 전송 없음" if outcome == "verified" else ""
        status.setText(f"{check_time_text()} · {message}{no_data}")
        self._enable_diagnostic(provider, True)
        if outcome != "cancelled":
            self._outcomes[engine] = "login_verified" if provider == "login" and outcome == "verified" else outcome or "failed"
            if codex:
                self._codex_profile_signed_in = details.get("integration_subscription") is True
                self._codex_preflight_confirmed = self._codex_profile_signed_in and details.get("analysis_available") is True
            else:
                self._claude_subscription_verified = outcome == "verified" or details.get("subscription_verified") is True
            self.status_changed.emit()
        from .ai_diagnostics import record

        if codex:
            preflight = self._codex_preflight_confirmed or (self._codex_profile_signed_in and outcome != "verified")
        else:
            preflight = provider == "claude" and (outcome == "verified" or details.get("subscription_verified") is True)
        phase = "preflight" if preflight and outcome != "cancelled" else "connection"
        stored_outcome = "login_verified" if outcome == "verified" and not preflight else outcome or "failed"
        metadata = details.get("metadata_status")
        if metadata == "restricted" and not preflight:
            metadata = "dry_restricted"
        record(self.store, engine, "connection", phase=phase,
               status=stored_outcome, cli_version=details.get("version"),
               metadata_status=metadata, isolation_check=details.get("isolation_check"),
               custom_config_ignored=details.get("custom_config_ignored"), source_attempted=False, receipt_received=False)
        if codex:
            if outcome != "cancelled":
                self.codex_setup.setVisible(outcome not in {"verified", "unsupported_platform"})
                self.codex_setup.setStyleSheet(_LINK_HIGHLIGHT if outcome == "unsupported_cli" else "")
                from .codex import check_message

                specific = check_message(details.get("version"), details.get("isolation_check")) or None
                if outcome == "unsupported_cli":
                    reason = details.get("version_problem") or message
                elif self._codex_preflight_confirmed:
                    reason = "자료 전송 전 실행 환경 확인 · 실제 등록 미시험. 빠른 입력에서 원문으로 등록할 수 있습니다."
                elif self._codex_profile_signed_in and outcome == "verified":
                    reason = "전용 프로필 로그인 확인 · 공문 분석에 필요한 권한은 요청마다 확인합니다."
                elif self._codex_profile_signed_in:
                    reason = specific or "자료 전송 전 실행 환경을 확인하지 못했습니다."
                elif outcome == "unsupported_platform":
                    reason = "공식 Windows용 Codex CLI로 연결 확인이 가능한 환경에서 다시 확인하세요."
                elif outcome == "verified":
                    reason = specific or _CODEX_RUNTIME_REASONS.get(details.get("metadata_status"), _CODEX_RUNTIME_REASONS["unverified"])
                    reason += " ‘Codex 전용 구독 로그인…’에서 전용 프로필에 로그인할 수 있습니다."
                else:
                    reason = "공문 분석 세션을 점검하려면 먼저 연결 상태를 확인하세요."
                self.codex_runtime.setText("빠른 입력 등록 보류 · " + reason if self._codex_title() == _CODEX_BLOCKED else reason)
                if selected_engine(self.store) == CODEX:
                    self._show_codex_analysis_status()
            self._refresh_steps()
            if outcome == "verified":
                self._record_success("codex_login_verified_utc")
            return
        self._refresh_steps()
        self._highlight_next_action(outcome)
        if outcome != "cancelled" and self._claude_subscription_verified:
            self._record_success("claude_login_verified_utc")

    def _enable_diagnostic(self, provider, enabled):
        if provider in {"codex", "codex-login"}:
            self.codex_check.setEnabled(enabled)
            self.codex_login.setEnabled(enabled)
        else:
            self.claude_check.setEnabled(enabled)
            self.claude_login.setEnabled(enabled)

    def _highlight_next_action(self, outcome):
        next_action = {
            "auth": self.claude_login,
            "unavailable": self.claude_setup,
            "native_required": self.claude_setup,
            "verified": self.claude_check,
        }.get(outcome, self.claude_check)
        for action in (self.claude_check, self.claude_login, self.claude_setup, self.registration_check):
            action.setProperty("primary", action is next_action)
            action.style().unpolish(action)
            action.style().polish(action)

    def _refresh_previous_checks(self):
        previous = []
        engine = selected_engine(self.store)
        for provider, label, setting in ((CLAUDE, "Claude 구독 확인", "claude_login_verified_utc"),
                                         (CLAUDE, "Claude 합성 등록", "claude_test_verified_utc"),
                                         (CODEX, "Codex 구독 확인", "codex_login_verified_utc")):
            if engine and provider != engine:
                continue
            saved = self.store.get_setting(setting)
            if saved:
                if (stamp := record_time(saved)) == saved and to_kst(saved) is None:
                    continue
                previous.append(f"{label} {stamp}")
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
            self._show_codex_analysis_status()
        else:
            self.analysis_engine.setText(engine_label(engine) if engine else "선택 안 함")
            self.analysis_engine.setToolTip("")
        self.clear_selection.setEnabled(bool(self.store.get_setting("ai_engine")))
        self.claude_check.setVisible(engine != CODEX)
        self.claude_details.setVisible(engine == CLAUDE)
        self.claude_test_details.setVisible(engine == CLAUDE)
        self.codex_details.setVisible(engine == CODEX)
        self.diagnostic_tools.setVisible(engine is None)
        self.diagnostic_tools_hint.setVisible(engine is None)
        self.use_claude_button.setEnabled(engine != CLAUDE)
        self.use_codex_button.setEnabled(engine != CODEX)
        self._refresh_previous_checks()
        self._refresh_steps()
        self._refresh_ocr_warning()
        self.status_changed.emit()
        if (dialog := getattr(self, "_subscription_probe", None)) is not None:
            dialog.refresh_live_policy()
            if engine == CODEX and dialog.isVisible():
                dialog.close()
                dialog.hide()

    def _show_codex_analysis_status(self):
        state = self._codex_title()
        self.analysis_engine.setText(state)
        problem = engine_problem(CODEX, source_registration=True)
        self.analysis_engine.setToolTip((problem or ISOLATION_MESSAGE) if state == _CODEX_BLOCKED else "")

    def choose_engine(self, engine):
        old = selected_engine(self.store)
        try:
            select_engine(self.store, engine)
        except DatabaseError:
            self.analysis_engine.setText("AI 선택을 저장하지 못했습니다. 다시 시도해 주세요.")
            return
        self.refresh_engine()
        self.engine_changed.emit()
        if self.log is not None and old != engine:
            self.log.record("ai", "ai_engine", "사용할 AI", old, engine,
                            read=lambda: selected_engine(self.store), write=self._undo_engine)

    def _undo_engine(self, engine):
        select_engine(self.store, engine)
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
        if self._connection_mask is not None or selected_engine(self.store) == CODEX:
            return None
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
        mode = report.get("mode")
        if mode not in ("auth-only", "registration-only") or report.get("status") == "cancelled":
            return
        auth = report.get("subscription_check")
        version = report.get("cli_version")
        cli = f"Claude Code {version}" if version else "공식 Claude Code"
        if auth == "verified":
            self.claude_status.setText(f"{check_time_text()} · {cli} · 설치·개인 구독 로그인 확인")
            self._outcomes[CLAUDE] = "login_verified"
            self._claude_subscription_verified = True
            self.status_changed.emit()
            self._highlight_next_action("verified")
            self._record_success("claude_login_verified_utc")
        elif auth:
            reason = _CONNECTION_GUIDANCE.get(auth) or MESSAGES.get(auth, "구독 로그인을 확인하지 못했습니다.")
            if auth == "auth" and report.get("custom_config_ignored"):
                reason += " " + CUSTOM_CONFIG_GUIDANCE
            self.claude_status.setText(f"{check_time_text()} · {cli} · {reason}")
            self._outcomes[CLAUDE] = auth
            self._claude_subscription_verified = False
            self.status_changed.emit()
            self._highlight_next_action(auth)
        self._refresh_steps()
        if mode == "auth-only":
            return
        registration = report.get("registration", {})
        verified = auth == "verified" and registration.get("verified") is True
        status = "합성 자료 등록 검증 성공" if verified else "합성 자료 등록 검증 미완료"
        if not verified:
            reason = MESSAGES.get(registration.get("status"))
            if reason:
                status += " · " + reason
        self.claude_registration.setText(f"{check_time_text()} · {status}")
        if verified:
            self._record_success("claude_test_verified_utc")
