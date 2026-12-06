"""Native controls for the fixed Claude subscription acceptance corpus."""

from __future__ import annotations

from datetime import datetime
import math
from pathlib import Path
from threading import Event, Thread

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QProgressBar,
    QPushButton, QPlainTextEdit, QToolButton, QVBoxLayout, QWidget,
)

from . import claude
from .ai_selection import CLAUDE, engine_problem, selected_engine
from .subscription_probe import AUTHORIZATION_CHANGED
from .transmission import TransmissionError, authorize

_CASES = 25
_CASE_TIMEOUT = 150.0
_LIVE_MODES = {"live", "registration-only"}
_FIXTURE_POLICY_REQUIRED = "실호출 시험은 원본 대조를 위해 ‘그대로 전송’ 정책에서만 실행합니다. 연결 확인과 오프라인 채점은 사용할 수 있습니다."
_FAILURES = {
    "auth": "공식 Claude Code에서 구독 로그인이 필요합니다.",
    "unavailable": "공식 Claude Code를 실행하지 못했습니다.",
    "native_required": "공식 Windows 네이티브 Claude Code 설치가 필요합니다.",
    "unsupported_cli": "이 Claude Code 버전의 실행 조건을 확인하지 못했습니다.",
    "version_changed": "검사 도중 Claude Code 버전이 바뀌었습니다.",
    "isolation": "도구 차단과 실행 격리를 확인하지 못했습니다.",
    "limit": "구독 사용량 제한에 도달했습니다.",
    "timeout": "응답 제한 시간을 초과했습니다.",
    "cancelled": "검증을 중단했습니다.",
    "session_disabled": "현재 실행에서 Claude 분석을 사용할 수 없습니다.",
    AUTHORIZATION_CHANGED: "사용할 에이전트 또는 전송 설정이 바뀌어 실호출 시험을 중단했습니다.",
    "fixture_error": "고정 합성 자료의 무결성을 확인하지 못했습니다.",
    "invalid_response": "Claude 응답이 검증 형식에 맞지 않았습니다.",
    "cli_error": "Claude Code 호출 중 오류가 발생했습니다.",
    "failed": "검증을 완료하지 못했습니다.",
}
_STATUS = {"complete", "partial", "verified", *_FAILURES}
_REGISTRATION_FAILURES = {
    "mismatch": "응답이 합성 자료의 정답 조건과 일치하지 않았습니다.",
    "no_proposals": "합성 자료에서 등록할 업무를 추출하지 못했습니다.",
    "storage_failed": "임시 DB에서 업무와 원본 연결을 다시 확인하지 못했습니다.",
    "fixture_integrity": _FAILURES["fixture_error"],
}
_REGISTRATION_STATUSES = {"verified", *_REGISTRATION_FAILURES, *_FAILURES}
_NEXT_STEPS = {
    "auth": "설정의 ‘AI 연결·등록’에서 ‘구독 로그인’을 선택한 뒤 다시 시험하세요.",
    "unavailable": "설정의 ‘AI 연결·등록’에서 ‘설치 안내’를 확인하세요.",
    "native_required": "설정의 ‘AI 연결·등록’에서 공식 Windows용 설치 안내를 확인하세요.",
    "unsupported_cli": "공식 Claude Code 업데이트를 확인한 뒤 연결을 다시 확인하세요.",
    "version_changed": "Claude Code 업데이트가 완료된 뒤 앱을 다시 열어 시험하세요.",
    "limit": "구독 사용량이 다시 제공된 뒤 시험하세요.",
    "timeout": "네트워크 연결과 기관의 외부 서비스 정책을 확인한 뒤 다시 시험하세요.",
    "isolation": "공식 Claude Code 버전과 기관 실행 정책을 확인하세요.",
    "session_disabled": "Claude Code 상태를 확인하고 앱을 다시 열어 시험하세요.",
    AUTHORIZATION_CHANGED: "현재 에이전트와 전송 설정을 확인한 뒤 직접 다시 시작하세요.",
    "invalid_response": "Claude Code 상태를 확인하고 앱을 다시 연 뒤 합성 공문 1건으로 다시 시험하세요.",
    "fixture_error": "앱을 다시 설치한 뒤 오프라인 채점 검사부터 실행하세요.",
    "fixture_integrity": "앱을 다시 설치한 뒤 오프라인 채점 검사부터 실행하세요.",
    "storage_failed": "PC의 임시 저장 위치와 남은 공간을 확인한 뒤 다시 시험하세요.",
    "mismatch": "집계를 저장해 시험 결과를 확인할 수 있습니다.",
    "no_proposals": "집계를 저장해 시험 결과를 확인할 수 있습니다.",
}
_REPORT_METADATA = {
    "mode": {"offline", "offline-fixtures", "auth-only", "registration-only", "live"},
    "status": _STATUS,
    "subscription_check": _STATUS,
}
_TEXT_METRICS = {
    "cases", "attempted", "valid_receipts", "exact_explicit_date_cases",
    "unexpected_calendar_dates_when_none_expected", "readable_document_numbers",
    "matched_document_numbers", "unexpected_document_numbers", "reference_only_valid",
}
_SCORE_METRICS = {
    "cases", "attempted", "valid_receipts", "ambiguous_deadline_cases", "total", "correct",
    "readable_total", "readable_correct", "readable_cases", "scored_cases", "false_deadlines",
    "explicit_times", "grounded_condition_phrases", "unsupported_claims", "unexpected_grounded_times",
    "document_number", "deadline", "unreadable", "median", "max", "matched", "eligible",
    "false_values_when_absent",
}


def _numeric_fields(values, names):
    if not isinstance(values, dict):
        return {}
    return {key: _numeric_fields(value, names) if isinstance(value, dict) else value for key, value in values.items()
            if key in names and (isinstance(value, (int, dict)) or isinstance(value, float) and math.isfinite(value))}


def _aggregate_report(report):
    """Admit only probe dimensions and fixed status codes to GUI display or export."""
    import re

    cleaned = {key: report[key] for key, allowed in _REPORT_METADATA.items()
               if isinstance(report.get(key), str) and report[key] in allowed}
    for key in ("cli_version", "protocol_baseline"):
        value = report.get(key)
        if isinstance(value, str) and re.fullmatch(r"[0-9][A-Za-z0-9.+-]{0,39}", value):
            cleaned[key] = value
    if cleaned.get("subscription_check") == "auth" and isinstance(report.get("custom_config_ignored"), bool):
        cleaned["custom_config_ignored"] = report["custom_config_ignored"]
    for key in ("source_cases_attempted", "elapsed_seconds"):
        cleaned.update(_numeric_fields(report, {key}))
    recorded = report.get("utc")
    if isinstance(recorded, str):
        try:
            cleaned["utc"] = datetime.fromisoformat(recorded).isoformat(timespec="seconds")
        except ValueError:
            pass
    for key, fields in (("text", _TEXT_METRICS), ("image", _SCORE_METRICS), ("deadline_details", _SCORE_METRICS),
                        ("valid_receipt_seconds", _SCORE_METRICS), ("errors", _FAILURES)):
        if key in report:
            cleaned[key] = _numeric_fields(report[key], fields)
    registration = report.get("registration")
    if isinstance(registration, dict):
        details = {}
        if isinstance(registration.get("verified"), bool):
            details["verified"] = registration["verified"]
        status = registration.get("status")
        if isinstance(status, str) and status in _REGISTRATION_STATUSES:
            details["status"] = status
        if details:
            cleaned["registration"] = details
    return cleaned


def _label(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def _run_probe(*, mode, timeout, cancel, progress, transmission_guard=None):
    from .subscription_probe import run_probe

    return run_probe(mode=mode, timeout=timeout, cancel=cancel, progress=progress, transmission_guard=transmission_guard)


class SubscriptionProbeDialog(QDialog):
    """Only explicit live confirmation starts quota-bearing synthetic analysis."""

    _finished = Signal(object)
    _progressed = Signal(str, int, int)
    report_completed = Signal(dict)

    def __init__(self, parent=None, *, store=None, runner=None, writer=None):
        super().__init__(parent)
        self.setWindowTitle("Claude 등록 시험")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.resize(590, 420)
        self._runner = runner or _run_probe
        self._store = store
        self._writer = writer
        self._event: Event | None = None
        self._mode: str | None = None
        self._active_guard = None
        self._closing = False
        self._report: dict | None = None
        self._field_dialog = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        heading = _label("Claude 등록 시험")
        heading.setObjectName("heading")
        layout.addWidget(heading)
        layout.addWidget(_label("합성 공문 1건을 Claude로 보내 분석하고 임시 DB를 다시 열어 등록을 확인합니다. "
                                "구독 사용량이 차감될 수 있습니다."))
        self.live_notice = _label("")
        layout.addWidget(self.live_notice)
        controls = QHBoxLayout()
        self.offline = QPushButton("오프라인 채점 검사")
        self.auth = QPushButton("연결만 확인")
        self.registration = QPushButton("합성 공문 1건 시험…")
        self.registration.setProperty("primary", True)
        self.live = QPushButton("합성 자료 25건 시험…")
        self.auth.setAccessibleName("Claude 로그인만 확인")
        self.live.setAccessibleName("Claude 합성 자료 실호출")
        self.offline.clicked.connect(lambda: self._start("offline"))
        self.auth.clicked.connect(lambda: self._start("auth-only"))
        self.registration.clicked.connect(self._confirm_registration)
        self.live.clicked.connect(self._confirm_live)
        controls.addWidget(self.registration)
        controls.addWidget(self.auth)
        controls.addStretch()
        layout.addLayout(controls)
        self.advanced_toggle = QToolButton()
        self.advanced_toggle.setText("고급 시험")
        self.advanced_toggle.setCheckable(True)
        self.advanced_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        layout.addWidget(self.advanced_toggle, alignment=Qt.AlignmentFlag.AlignLeft)
        self.advanced = QWidget()
        advanced = QVBoxLayout(self.advanced)
        advanced.setContentsMargins(0, 0, 0, 0)
        advanced.addWidget(_label("오프라인 검사는 저장된 합성 답안으로 채점 절차를 확인합니다. "
                                  "25건 시험은 합성 공문 20건과 이미지 5건을 Claude로 전송합니다."))
        modes = QHBoxLayout()
        modes.addWidget(self.offline)
        modes.addWidget(self.live)
        modes.addStretch()
        advanced.addLayout(modes)
        self.field_quality = QPushButton("현장 공문 오프라인 비교…")
        self.field_quality.setAccessibleDescription("비식별 공문의 정답과 기록된 응답을 이 PC에서 비교")
        self.field_quality.clicked.connect(self.open_field_quality)
        advanced.addWidget(self.field_quality, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.advanced)
        self.advanced_toggle.toggled.connect(self._show_advanced)
        self._show_advanced(False)

        self.status = _label("설치와 구독 로그인부터 확인하려면 ‘연결만 확인’을 선택하세요. 이 검사는 자료를 전송하지 않습니다.")
        self.status.setObjectName("material")
        layout.addWidget(self.status)
        self.guidance = _label("")
        self.guidance.hide()
        layout.addWidget(self.guidance)
        self.progress = QProgressBar()
        self.progress.setAccessibleName("합성 자료 검증 진행률")
        self.progress.setTextVisible(False)
        self.progress.setStyleSheet("QProgressBar { background-color:#e1eaf4; border:1px solid #8da4bd; border-radius:4px; }"
                                    "QProgressBar::chunk { background-color:#245c97; }")
        self.progress.hide()
        layout.addWidget(self.progress)
        self.summary = QPlainTextEdit()
        self.summary.setAccessibleName("구독 검증 집계")
        self.summary.setReadOnly(True)
        self.summary.hide()
        layout.addWidget(self.summary, 1)
        layout.addStretch()
        actions = QHBoxLayout()
        actions.addStretch()
        self.save = QPushButton("집계 저장…")
        self.save.setAccessibleDescription("선택한 위치에 새 JSON 파일 저장")
        self.save.setEnabled(False)
        self.save.clicked.connect(self._save_report)
        self.stop = QPushButton("실행 중단")
        self.stop.hide()
        self.stop.clicked.connect(self.cancel)
        self.close_button = QPushButton("닫기")
        self.close_button.setDefault(True)
        self.close_button.clicked.connect(self.reject)
        actions.addWidget(self.save)
        actions.addWidget(self.stop)
        actions.addWidget(self.close_button)
        layout.addLayout(actions)
        self._finished.connect(self._show_report, Qt.ConnectionType.QueuedConnection)
        self._progressed.connect(self._update_progress, Qt.ConnectionType.QueuedConnection)
        self.refresh_live_policy()

    @Slot(bool)
    def _show_advanced(self, shown: bool) -> None:
        self.advanced_toggle.setArrowType(Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow)
        self.advanced.setVisible(shown)

    def _confirm_live(self) -> None:
        self._confirm_send(
            "live", "합성 자료로 실호출", "고정 합성 자료 25건을 Claude Code에 전송합니다. 구독 사용량이 차감될 수 있습니다. "
            "사전 검사와 분석을 포함해 최대 50회 호출하며 자료 한 건의 제한 시간은 150초입니다. 실행할까요?",
        )

    def open_field_quality(self):
        from .qt_field_quality import FieldQualityDialog

        if self._field_dialog is None:
            dialog = self._field_dialog = FieldQualityDialog(self)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
            dialog.finished.connect(self._release_field_quality)
            dialog.open()
        return self._field_dialog

    def _release_field_quality(self):
        self._field_dialog = None

    def _confirm_registration(self) -> None:
        self._confirm_send(
            "registration-only", "합성 자료 1건 등록 실측",
            "고정 합성 자료 한 건을 Claude Code에 전송합니다. 사전 검사와 분석으로 최대 2회 호출하며 "
            "구독 사용량이 차감될 수 있습니다. 검증 결과는 별도 임시 DB에 등록합니다. 실행할까요?",
        )

    def _live_problem(self):
        problem = engine_problem(selected_engine(self._store) if self._store is not None else None)
        if problem:
            return problem
        if reason := claude.session_block_reason():
            return reason
        mode = self._store.get_setting("transmission_policy", "plain")
        if mode == "blocked":
            return "외부 AI 전송 금지 정책으로 실호출 시험을 시작할 수 없습니다."
        if mode != "plain":
            return _FIXTURE_POLICY_REQUIRED
        return None

    def refresh_live_policy(self):
        problem = self._live_problem()
        self.live_notice.setText(problem or "")
        self.live_notice.setVisible(bool(problem))
        for control in (self.registration, self.live):
            control.setEnabled(self._event is None and not problem)
            control.setToolTip(problem or "")

    def _confirm_send(self, mode, title, prompt):
        if self._event is not None:
            return
        if problem := self._live_problem():
            self.status.setText(problem)
            self.refresh_live_policy()
            return
        try:
            _, _, validate = authorize(self._store, self, "사전 검증된 고정 합성 자료", include_guard=True,
                                       expected_engine=CLAUDE, expected_policy="plain")
        except TransmissionError as failure:
            self.status.setText(str(failure))
            self.refresh_live_policy()
            return

        def guard():
            if reason := claude.session_block_reason():
                raise claude.ClaudeError("session_disabled", reason)
            try:
                validate()
            except TransmissionError:
                raise claude.ClaudeError(AUTHORIZATION_CHANGED, _FAILURES[AUTHORIZATION_CHANGED]) from None

        if QMessageBox.question(
            self, title, prompt, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) == QMessageBox.StandardButton.Yes:
            self._start(mode, transmission_guard=guard)

    def _start(self, mode: str, *, transmission_guard=None) -> None:
        if self._event is not None:
            return
        sends_fixture = mode in _LIVE_MODES
        if sends_fixture:
            if transmission_guard is None:
                self.status.setText(self._live_problem() or "실호출 시험의 전송 확인을 먼저 완료하세요.")
                self.refresh_live_policy()
                return
            try:
                transmission_guard()
            except claude.ClaudeError as failure:
                self.status.setText(str(failure))
                self.refresh_live_policy()
                return
        event = self._event = Event()
        self._mode = mode
        self._active_guard = transmission_guard if sends_fixture else None
        self._report = None
        self._set_modes_enabled(False)
        self.save.setEnabled(False)
        self.stop.setEnabled(True)
        self.stop.show()
        self.stop.setFocus()
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        self.summary.clear()
        self.summary.hide()
        self.guidance.hide()
        self.status.setText("고정 합성 자료와 채점 절차를 검사하고 있습니다." if mode == "offline" else
                            "공식 Claude Code와 구독 로그인 상태를 확인하고 있습니다.")

        def complete():
            try:
                options = {"transmission_guard": transmission_guard} if sends_fixture else {}
                code, report = self._runner(mode=mode, timeout=_CASE_TIMEOUT if sends_fixture else claude.CONNECTION_TIMEOUT,
                                            cancel=event, progress=self._progressed.emit, **options)
                result = _aggregate_report(report)
                result.setdefault("mode", mode)
                if "status" not in result:
                    if report.get("error") == "fixture_integrity":
                        result["status"] = "fixture_error"
                    else:
                        result["status"] = "cancelled" if code == 130 else "complete" if code == 0 else "partial"
            except (OSError, RuntimeError, ValueError, TypeError, ImportError):
                result = {"mode": mode, "status": "cancelled" if event.is_set() else "failed"}
            try:
                self._finished.emit(result)
            except RuntimeError:
                return

        Thread(target=complete, daemon=True).start()

    @Slot(str, int, int)
    def _update_progress(self, phase: str, attempted: int, total: int) -> None:
        if self._event is None or self._event.is_set() or total <= 0:
            return
        if phase == "auth" and attempted == total:
            if self._mode in {"live", "registration-only"}:
                self.status.setText("구독 로그인 확인 완료 · 합성 자료 시험을 준비하고 있습니다.")
        elif phase in {"text", "image"}:
            self.progress.setRange(0, _CASES)
            self.progress.setValue(attempted + (20 if phase == "image" else 0))
            section = "합성 공문" if phase == "text" else "합성 이미지"
            self.status.setText(f"{section} 검증 중 · {attempted}/{total}건 시도")
        elif phase == "registration":
            self.progress.setRange(0, 0)
            self.status.setText("합성 자료 분석 및 임시 DB 등록을 확인하고 있습니다.")

    def _set_modes_enabled(self, enabled: bool) -> None:
        for control in (self.offline, self.auth, self.field_quality):
            control.setEnabled(enabled)
        self.refresh_live_policy()

    def cancel(self) -> None:
        if self._event is not None:
            self._event.set()
            self.stop.setEnabled(False)
            self.status.setText("현재 검증 호출을 종료하고 있습니다.")

    def reject(self) -> None:
        if self._event:
            self._closing = True
            self.cancel()
            return
        super().reject()

    def closeEvent(self, event) -> None:
        if self._event:
            self._closing = True
            self.cancel()
            event.ignore()
            return
        super().closeEvent(event)

    @Slot(object)
    def _show_report(self, result: dict) -> None:
        guard, self._active_guard = self._active_guard, None
        if guard is not None and (result.get("status") == "complete" or result.get("registration", {}).get("verified")):
            try:
                guard()
            except claude.ClaudeError as failure:
                result["status"] = failure.code
                if "registration" in result:
                    result["registration"] = {"verified": False, "status": failure.code}
        self._event = None
        self._mode = None
        self._report = result
        self.report_completed.emit(result)
        self._set_modes_enabled(True)
        self.stop.hide()
        self.progress.hide()
        self.save.setEnabled(True)
        auth_status = result.get("subscription_check")
        outcome = result.get("status")
        failure = None
        if outcome in _FAILURES:
            failure = outcome
            self.status.setText(_FAILURES[outcome])
        elif auth_status in _FAILURES:
            failure = auth_status
            self.status.setText(_FAILURES[auth_status])
        elif result.get("mode") == "auth-only" and auth_status == "verified":
            self.status.setText("공식 Claude Code · 구독 로그인 확인")
        elif result.get("mode") in {"offline", "offline-fixtures"}:
            self.status.setText("오프라인 검사 · 합성 정답으로 채점 절차 확인" if outcome == "complete" else "오프라인 검사 · 채점 절차 확인 필요")
        elif result.get("mode") == "registration-only":
            registration = result.get("registration", {})
            code = registration.get("status")
            if not registration.get("verified"):
                failure = code or "failed"
            self.status.setText("임시 DB를 다시 열어 합성 업무 등록을 확인했습니다." if registration.get("verified") else
                                _REGISTRATION_FAILURES.get(code, _FAILURES.get(code, "합성 업무의 임시 DB 등록을 확인하지 못했습니다.")))
        else:
            self.status.setText("합성 자료 검증 집계" if outcome == "complete" else "합성 자료 검증 중간 집계")
        if failure and failure != "cancelled":
            next_step = _NEXT_STEPS.get(failure, "연결을 다시 확인한 뒤 합성 공문 1건으로 시험하세요.")
            if auth_status == "auth" and result.get("custom_config_ignored") is True:
                next_step += " " + claude.CUSTOM_CONFIG_GUIDANCE
            self.guidance.setText(next_step + " 업무는 수동으로 계속 등록할 수 있습니다.")
            self.guidance.show()
        summary = self._summary_text(result)
        self.summary.setPlainText(summary)
        self.summary.setVisible(bool(summary))
        self.close_button.setFocus()
        if self._closing:
            self._closing = False
            super().reject()

    @staticmethod
    def _summary_text(result: dict) -> str:
        lines = []
        if result.get("cli_version"):
            lines.append(f"설치 확인 버전 · Claude Code {result['cli_version']}")
        if result.get("protocol_baseline"):
            lines.append(f"프로토콜 기준 버전 · Claude Code {result['protocol_baseline']}")
        if "source_cases_attempted" in result:
            lines.append(f"전송을 시도한 합성 자료 {result['source_cases_attempted']}건")
        text, images = result.get("text", {}), result.get("image", {})
        for name, values in (("공문", text), ("이미지", images)):
            if values:
                lines.append(f"{name} 유효 응답 {values.get('valid_receipts', 0)}/{values.get('cases', 0)}건")
        if text:
            lines.append(f"업무·명시 마감 일치 {text.get('exact_explicit_date_cases', 0)}/{text.get('cases', 0)}건")
            lines.append(f"문서번호 일치 {text.get('matched_document_numbers', 0)}/{text.get('readable_document_numbers', 0)}건")
        for key, title in (("document_number", "이미지 문서번호"), ("deadline", "이미지 기한")):
            values = images.get(key, {})
            if "total" in values:
                lines.append(f"{title} 일치 {values.get('correct', 0)}/{values['total']}건")
        if result.get("mode") == "registration-only":
            lines.append("등록 검증 " + ("확인" if result.get("registration", {}).get("verified") else "미확인"))
        for code, count in result.get("errors", {}).items():
            if code in _FAILURES and count:
                lines.append(f"{count}건 · {_FAILURES[code]}")
        timing = result.get("valid_receipt_seconds", {})
        if "median" in timing and "max" in timing:
            lines.append(f"유효 응답 시간 · 중앙값 {timing['median']}초 · 최대 {timing['max']}초")
        return "\n".join(lines)

    def _save_report(self) -> None:
        if self._report is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "합성 검증 집계 저장", "claude-subscription-report.json", "JSON (*.json)",
                                             options=QFileDialog.Option.DontConfirmOverwrite)
        if path:
            try:
                writer = self._writer
                if writer is None:
                    from .subscription_probe import write_report

                    writer = write_report
                writer(Path(path), self._report)
                self.status.setText(f"검증 집계 저장 완료 · {Path(path).name}")
            except FileExistsError:
                self.status.setText("이미 있는 파일입니다. 새 파일 이름을 선택하세요.")
            except (OSError, ValueError, ImportError):
                self.status.setText("검증 집계를 저장하지 못했습니다.")
