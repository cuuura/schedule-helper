"""Per-user subscription, approval and source-retention controls."""
from sqlite3 import DatabaseError
from threading import Thread
from PySide6.QtCore import Signal, Qt
from PySide6.QtWidgets import QLabel, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QMessageBox
from .codex import ISOLATION_MESSAGE
from .operations import undo_auto
from .qt_input import button


class AiSettings(QGroupBox):
    connection_checked = Signal(str)
    engine_changed = Signal()

    def __init__(self, store, changed):
        super().__init__("AI 등록과 원본 보관")
        self.store = store
        form = QFormLayout(self)
        def option(label, key, values):
            field = QComboBox()
            for title, value in values:
                field.addItem(title, value)
            field.setCurrentIndex(max(0, field.findData(store.get_setting(key))))
            field.currentIndexChanged.connect(lambda _: store.set_setting(key, field.currentData()))
            form.addRow(label, field)
            return field
        self.analysis_engine = QLabel()
        self.analysis_engine.setWordWrap(True)
        self.use_claude_button = button("Claude Code로 전환", self.use_claude)
        analysis = QHBoxLayout()
        analysis.addWidget(self.analysis_engine, 1)
        analysis.addWidget(self.use_claude_button)
        form.addRow("자료 분석", analysis)
        self.refresh_engine()
        option("처리 후 원본", "source_retention", [("원본 보관","all"),("추출한 내용만 보관","extracted")])
        status = QLabel("Codex는 설치와 ChatGPT 로그인 상태를 확인할 수 있습니다.")
        status.setWordWrap(True)
        status.setTextFormat(Qt.PlainText)
        def diagnose(provider):
            claude_check.setEnabled(False)
            codex_check.setEnabled(False)
            status.setText(f"공식 {provider} CLI 설치와 구독 로그인 상태를 확인하고 있습니다.")
            def run():
                try:
                    if provider == "Codex":
                        from .codex import check_subscription
                        report = check_subscription()
                        version = f"Codex {report.version} · " if report.version else ""
                        message = version + report.message
                    else:
                        from .claude import check_subscription
                        check_subscription()
                        message = "공식 Claude Code · 구독 로그인 확인"
                except (OSError, RuntimeError, ValueError) as error:
                    message = str(error)
                self.connection_checked.emit(message)
            Thread(target=run, daemon=True).start()
        def display(message):
            from datetime import datetime
            status.setText(datetime.now().strftime("%H:%M")+" · "+message)
            claude_check.setEnabled(True)
            codex_check.setEnabled(True)
        self.connection_checked.connect(display)
        claude_check = button("Claude 연결 확인", lambda: diagnose("Claude Code"))
        codex_check = button("Codex 연결 확인", lambda: diagnose("Codex"))
        connection = QHBoxLayout()
        connection.addWidget(claude_check)
        connection.addWidget(codex_check)
        connection.addStretch()
        form.addRow("구독 진단", connection)
        form.addRow(status)
        form.addRow(button("Claude 구독 검증…", self.open_subscription_probe))
        def undo():
            from PySide6.QtWidgets import QInputDialog
            rows = store._connection.execute("""SELECT a.request_id,group_concat(t.title, ' · ') FROM ai_registration_auto_tasks a
                JOIN tasks t ON t.id=a.task_id JOIN ai_registration_policy p ON p.request_id=a.request_id
                WHERE p.undone_utc IS NULL GROUP BY a.request_id ORDER BY a.request_id DESC""").fetchall()
            if not rows:
                QMessageBox.information(self,"자동 등록 취소","취소할 자동 등록이 없습니다.")
                return
            names = [f"#{r[0]} · {r[1]}" for r in rows]
            choice, ok = QInputDialog.getItem(self,"자동 등록 취소","취소할 등록 묶음",names,0,False)
            if ok and QMessageBox.question(self,"자동 등록 취소",choice+" 등록을 취소할까요?") == QMessageBox.Yes:
                try:
                    undo_auto(store, rows[names.index(choice)][0])
                    changed()
                except ValueError as error:
                    QMessageBox.information(self,"자동 등록 취소",str(error))
        form.addRow(button("자동 등록 취소", undo))

    def refresh_engine(self):
        codex = self.store.get_setting("ai_engine", "claude-code").lower() == "codex"
        self.analysis_engine.setText(ISOLATION_MESSAGE if codex else "Claude Code 구독")
        self.use_claude_button.setVisible(codex)

    def use_claude(self):
        try:
            self.store.set_setting("ai_engine", "claude-code")
        except DatabaseError:
            self.analysis_engine.setText("AI 분석 설정을 저장하지 못했습니다. 다시 전환해 주세요.")
            return
        self.refresh_engine()
        self.engine_changed.emit()

    def open_subscription_probe(self):
        from .qt_subscription_probe import SubscriptionProbeDialog

        dialog = getattr(self, "_subscription_probe", None)
        if dialog is None:
            dialog = self._subscription_probe = SubscriptionProbeDialog(self.window())
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return dialog
