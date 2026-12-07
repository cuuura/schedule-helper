"""Review a saved work log side by side with its optional Claude draft."""

from sqlite3 import DatabaseError
from threading import Event, Thread

from PySide6.QtCore import QIODevice, QSaveFile, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from .claude import ClaudeError, session_block_reason
from .historical_log import HEADER, draft_history
from .planning import parse_annual_tsv


class HistoricalDraftDialog(QDialog):
    finished_draft = Signal(object, object)

    def __init__(self, planning, item, parent=None, *, engine=None):
        super().__init__(parent)
        self.planning = planning
        self.item = item
        self.engine = engine or draft_history
        self.attempt = None
        self.result_message = ""
        self.imported = False
        self.setWindowTitle("업무일지 원문과 표준 양식 검토")
        self.resize(880, 555)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 17, 20, 17)
        layout.setSpacing(10)
        columns = QHBoxLayout()
        layout.addLayout(columns, 1)
        original = QPlainTextEdit(item["original"])
        original.setReadOnly(True)
        original.setAccessibleName("업무일지에서 추출한 원문")
        known = item["draft"]
        if known is None:
            try:
                known = item["original"] if parse_annual_tsv(item["original"]) else None
            except ValueError:
                known = None
        self.editor = QPlainTextEdit(known if known is not None else "\t".join(HEADER) + "\n")
        self.editor.setAccessibleName("검토할 탭 구분 업무일지 초안")
        self._saved_text = self.editor.toPlainText()
        source_column = QVBoxLayout()
        source_column.addWidget(QLabel("추출한 원문"))
        source_column.addWidget(original, 1)
        if item.get("file_name"):
            metadata = QLabel(f"{item['file_name']}\n{item['extraction_detail']}")
            metadata.setTextFormat(Qt.TextFormat.PlainText)
            metadata.setWordWrap(True)
            metadata.setObjectName("muted")
            source_column.addWidget(metadata)
            self.save_original_button = self._button("원본 사본 저장…", self.save_original)
            self.save_original_button.setToolTip("가져오기를 마치기 전 원본 파일 사본을 저장합니다.")
            source_column.addWidget(self.save_original_button, 0, Qt.AlignmentFlag.AlignLeft)
            if item.get("linked_original"):
                source_column.addWidget(self._button("원본 다시 연결…", self.relink_original), 0,
                                        Qt.AlignmentFlag.AlignLeft)
        columns.addLayout(source_column)
        template_column = QVBoxLayout()
        template_column.addWidget(QLabel("표준 양식 · 날짜는 YYYY-MM-DD"))
        template_column.addWidget(self.editor, 1)
        columns.addLayout(template_column)

        self.notice = QLabel("초안 제안을 요청하면 표시된 원문이 Claude Code 구독 CLI로 전송됩니다.")
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        self.notice.setWordWrap(True)
        self.notice.setObjectName("muted")
        layout.addWidget(self.notice)
        actions = QHBoxLayout()
        self.analyze = self._button("Claude로 초안 제안…", self.start_draft)
        self.cancel = self._button("분석 취소", self.cancel_draft)
        self.save = self._button("초안 저장", self.save_draft)
        self.apply = self._button("검토한 행 가져오기", self.apply_draft, primary=True)
        self.close_button = self._button("닫기", self.reject)
        for control in (self.analyze, self.cancel, self.save, self.apply):
            actions.addWidget(control)
        actions.addStretch()
        actions.addWidget(self.close_button)
        layout.addLayout(actions)
        self.finished_draft.connect(self.receive, Qt.ConnectionType.QueuedConnection)
        self._update_controls()

    @staticmethod
    def _button(text, action, *, primary=False):
        widget = QPushButton(text)
        widget.setProperty("primary", primary)
        widget.clicked.connect(action)
        return widget

    def _update_controls(self):
        from .ai_selection import CLAUDE, engine_label, engine_problem, selection_snapshot

        busy = self.attempt is not None
        engine, _ = selection_snapshot(self.planning.store)
        problem = engine_problem(engine) or session_block_reason()
        self.analyze.setText(f"{engine_label(engine)}로 초안 제안…" if engine == CLAUDE else "AI 초안 제안…")
        self.analyze.setEnabled(not busy and problem is None)
        if not busy:
            self.notice.setText(problem or f"초안 제안을 요청하면 표시된 원문이 {engine_label(engine)} 구독 CLI로 전송됩니다.")
        self.editor.setReadOnly(busy)
        self.apply.setEnabled(not busy)
        self.save.setEnabled(not busy)
        self.cancel.setVisible(busy)
        self.cancel.setEnabled(busy and not self.attempt.is_set())

    @Slot()
    def start_draft(self):
        from .ai_selection import CLAUDE, engine_problem, selection_snapshot
        from .transmission import TransmissionError, authorize

        if self.attempt is not None:
            return
        if session_block_reason():
            self._update_controls()
            return
        selection = selection_snapshot(self.planning.store)
        if problem := engine_problem(selection[0]):
            self.notice.setText(problem)
            return
        try:
            outbound, _, guard = authorize(self.planning.store, self, self.item["original"], confirm_plain=True,
                                           scope=f"업무일지 초안 #{self.item['id']}의 추출문", include_guard=True,
                                           expected_engine=CLAUDE,
                                           still_current=lambda: selection_snapshot(self.planning.store) == selection)
        except TransmissionError as error:
            self.notice.setText(str(error))
            return
        event = self.attempt = Event()
        self.attempt_selection = selection
        self.notice.setText("원문을 보관했습니다. 구독과 도구 격리를 확인한 뒤 초안을 요청합니다.")
        self._update_controls()

        def generate():
            try:
                if self.engine is draft_history:
                    text = self.engine(outbound, cancel=event, transmission_guard=guard)
                else:
                    guard()
                    text = self.engine(outbound, cancel=event)
                problem = None
            except ClaudeError as error:
                text, problem = None, str(error)
            except Exception:
                text, problem = None, "초안을 만들지 못했습니다. 원문으로 표준 행을 직접 작성할 수 있습니다."
            try:
                self.finished_draft.emit(text, problem)
            except RuntimeError:
                pass

        Thread(target=generate, name="ScheduleHelper log draft", daemon=True).start()

    @Slot()
    def cancel_draft(self):
        if self.attempt is not None:
            self.attempt.set()
            self.notice.setText("초안 요청을 취소하고 있습니다.")
            self._update_controls()

    @Slot(object, object)
    def receive(self, text, error):
        from .ai_selection import SELECTION_CHANGED, selection_snapshot

        if self.attempt is None:
            return
        if self.attempt.is_set():
            error = "초안 요청을 취소했습니다."
        elif selection_snapshot(self.planning.store) != self.attempt_selection:
            error = SELECTION_CHANGED
        self.attempt = None
        self._update_controls()
        if error:
            self.notice.setText(error)
            return
        try:
            count = len(parse_annual_tsv(text))
            if not self.planning.save_history_draft(self.item["id"], text):
                raise ValueError("초안 상태가 바뀌었습니다. 저장한 초안을 다시 여세요.")
        except (ValueError, TypeError, OSError, DatabaseError) as problem:
            self.notice.setText(str(problem))
            return
        self.editor.setPlainText(text)
        self._saved_text = self.editor.toPlainText()
        message = (f"제안 {count}행을 저장했습니다. 원문과 대조하고 검토한 행만 가져오세요." if count else
                   "날짜가 명시된 관측 업무를 찾지 못했습니다. 필요한 행을 직접 작성할 수 있습니다.")
        skipped = tuple(getattr(text, "skipped", ()))
        if skipped:
            shown = " / ".join(skipped[:3]) + (f" 외 {len(skipped) - 3}행" if len(skipped) > 3 else "")
            message += f" {len(skipped)}행을 확인할 수 없어 제외했습니다 · {shown}"
            self.notice.setToolTip("\n".join(skipped))
        self.notice.setText(message)

    @Slot()
    def save_draft(self):
        try:
            if not self.planning.save_history_draft(self.item["id"], self.editor.toPlainText()):
                raise ValueError("초안 상태가 바뀌었습니다. 저장한 초안을 다시 여세요.")
        except (ValueError, OSError, DatabaseError) as problem:
            self.notice.setText(str(problem))
            return
        self._saved_text = self.editor.toPlainText()
        self.result_message = "업무일지 초안을 저장했습니다."
        self.accept()

    @Slot()
    def save_original(self):
        filename, _ = QFileDialog.getSaveFileName(self, "업무일지 원본 사본 저장", self.item["file_name"])
        if not filename:
            return
        try:
            data = self.planning.history_draft_file(self.item["id"])
            if data is None:
                raise ValueError("저장된 업무일지 원본을 찾을 수 없습니다.")
            output = QSaveFile(filename)
            if not output.open(QIODevice.OpenModeFlag.WriteOnly):
                raise OSError(output.errorString())
            if output.write(data) != len(data):
                output.cancelWriting()
                raise OSError(output.errorString())
            if not output.commit():
                raise OSError(output.errorString())
        except (ValueError, OSError, DatabaseError) as problem:
            self.notice.setText(str(problem))
            return
        self.notice.setText("선택한 위치에 업무일지 원본 사본을 저장했습니다.")

    @Slot()
    def relink_original(self):
        filename, _ = QFileDialog.getOpenFileName(self, "같은 업무일지 원본 다시 연결")
        if not filename:
            return
        try:
            if not self.planning.relink_history_file(self.item["id"], filename):
                raise ValueError("다시 연결할 업무일지 원본을 찾을 수 없습니다.")
        except (ValueError, OSError, DatabaseError) as problem:
            self.notice.setText(str(problem))
            return
        self.notice.setText("같은 업무일지 원본을 다시 연결했습니다.")

    @Slot()
    def apply_draft(self):
        text = self.editor.toPlainText()
        try:
            if not parse_annual_tsv(text):
                raise ValueError("가져올 업무일지 행을 입력하세요.")
            if not self.planning.save_history_draft(self.item["id"], text):
                raise ValueError("초안 상태가 바뀌었습니다. 저장한 초안을 다시 여세요.")
            count = self.planning.apply_history_draft(self.item["id"], text)
        except (ValueError, OSError, DatabaseError) as problem:
            self.notice.setText(str(problem))
            return
        self.imported = True
        self.result_message = f"검토한 업무일지 {count}건을 가져왔습니다."
        self.accept()

    def _unsaved_rows(self):
        text = self.editor.toPlainText()
        return text != self._saved_text and text.strip() != "\t".join(HEADER)

    def reject(self):
        if self.attempt is None and self._unsaved_rows():
            box = QMessageBox(QMessageBox.Icon.Question, "저장하지 않은 행", "저장하지 않은 행이 있습니다. 초안으로 저장할까요?",
                              parent=self)
            save = box.addButton("초안으로 저장", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("저장 안 함", QMessageBox.ButtonRole.DestructiveRole)
            cancel = box.addButton("취소", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(save)
            box.setEscapeButton(cancel)
            box.exec()
            chosen = box.clickedButton()
            if chosen is cancel or chosen is None:
                return
            if chosen is save:
                self.save_draft()
                return  # saved and closed, or the notice explains why it stayed open
        self.cancel_draft()
        super().reject()
