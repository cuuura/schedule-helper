"""Per-user subscription, approval and source-retention controls."""
from threading import Thread
from PySide6.QtCore import Signal, Qt
from PySide6.QtWidgets import QLabel, QComboBox, QFormLayout, QGroupBox, QMessageBox
from .operations import undo_auto
from .qt_input import button


class AiSettings(QGroupBox):
    connection_checked = Signal(str)

    def __init__(self, store, changed):
        super().__init__("AI 등록과 원본 보관")
        form = QFormLayout(self)
        def option(label, key, values):
            field = QComboBox()
            for title, value in values:
                field.addItem(title, value)
            field.setCurrentIndex(max(0, field.findData(store.get_setting(key))))
            field.currentIndexChanged.connect(lambda _: store.set_setting(key, field.currentData()))
            form.addRow(label, field)
            return field
        engine = option("구독 엔진", "ai_engine", [("Claude Code","claude-code"),("Codex · 분석 검증 대기","codex")])
        option("처리 후 원본", "source_retention", [("원본 보관","all"),("추출한 내용만 보관","extracted")])
        status = QLabel("연결 확인 전")
        status.setWordWrap(True)
        status.setTextFormat(Qt.PlainText)
        engine.currentIndexChanged.connect(lambda _: status.setText("연결 확인 전"))
        def diagnose():
            choice = engine.currentData()
            check.setEnabled(False)
            engine.setEnabled(False)
            status.setText("공식 CLI 설치와 구독 로그인 상태를 확인하고 있습니다.")
            def run():
                try:
                    if choice == "codex":
                        from .codex import check_subscription
                        report = check_subscription()
                        message = f"{report.message} {report.version or ''}"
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
            engine.setEnabled(True)
            check.setEnabled(True)
        self.connection_checked.connect(display)
        check = button("연결 확인", diagnose)
        form.addRow(check, status)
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

    def open_subscription_probe(self):
        from .qt_subscription_probe import SubscriptionProbeDialog

        dialog = getattr(self, "_subscription_probe", None)
        if dialog is None:
            dialog = self._subscription_probe = SubscriptionProbeDialog(self.window())
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return dialog
