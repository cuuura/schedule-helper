"""Per-user subscription, approval and source-retention controls."""
from PySide6.QtWidgets import QComboBox, QFormLayout, QGroupBox, QMessageBox
from .operations import undo_auto
from .qt_input import button


class AiSettings(QGroupBox):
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
        option("구독 엔진", "ai_engine", [("Claude Code","claude-code"),("Codex · 분석 검증 대기","codex")])
        option("등록 방식", "ai_review_mode", [("모두 확인 후 등록","0"),("원문에 명시된 마감만 자동","1"),("기한 없는 명시 업무도 자동","2")])
        option("처리 후 원본", "source_retention", [("원본 보관","all"),("추출한 내용만 보관","extracted")])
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
