"""Native assistant sidebar with explicit user review of task changes."""

from __future__ import annotations

from html import escape
import sqlite3
from threading import Event, Thread

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QMessageBox, QPushButton, QTextBrowser,
    QVBoxLayout, QWidget,
)

from .claude import ClaudeError, disable_ai_for_session, propose_task_commands, session_block_reason
from .command_store import CommandReceiptError, CommandService, can_begin_without_task, command_requested
from . import recurrence_commands


class ChatInput(QPlainTextEdit):
    paste_capture = Signal()
    returnPressed = Signal()

    def text(self):
        return self.toPlainText()

    def setText(self, value):
        self.setPlainText(value)


    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            self.returnPressed.emit()
            event.accept()
            return
        mime = QApplication.clipboard().mimeData() if event.matches(QKeySequence.StandardKey.Paste) else None
        if mime is not None and mime.hasImage():
            self.paste_capture.emit()
            event.accept()
        else:
            super().keyPressEvent(event)


class TaskChat(QWidget):
    updated = Signal()
    finished = Signal(int, object, object)

    def __init__(self, store, parent=None, *, engine=None, register=None):
        super().__init__(parent)
        self.store = store
        self.register = register
        self.engine = engine
        self.commands = CommandService(store)
        self.command_review_id = None
        self.command_pending = None
        self.task_id = None
        self.job = None
        self.pending = None
        self.review_id = None
        self.limit = 20
        self.setObjectName("task-chat")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setMinimumWidth(290)
        self.setMaximumWidth(420)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 17, 15, 17)
        layout.setSpacing(10)
        header = QHBoxLayout()
        header.addWidget(self._label("AI 대화", "subhead"))
        header.addStretch()
        header.addWidget(self._button("접기", self.hide))
        layout.addLayout(header)
        self.selected = self._label("", "material")
        self.selected.setAccessibleName("선택한 업무")
        layout.addWidget(self.selected)
        self.history = QTextBrowser()
        self.history.setObjectName("chatHistory")
        self.history.setAccessibleName("공유 업무 대화 기록")
        self.history.setOpenLinks(False)
        self.history.setOpenExternalLinks(False)
        layout.addWidget(self.history, 1)

        self.review = QFrame()
        self.review.setObjectName("chatReview")
        review_layout = QVBoxLayout(self.review)
        review_layout.setContentsMargins(11, 10, 11, 10)
        self.change = self._label("", "")
        review_layout.addWidget(self.change)
        review_actions = QHBoxLayout()
        self.apply = self._button("변경 확인…", self.confirm, primary=True)
        self.dismiss = self._button("제안 제외", self.discard)
        review_actions.addWidget(self.apply)
        review_actions.addWidget(self.dismiss)
        review_layout.addLayout(review_actions)
        layout.addWidget(self.review)
        self.undo_button = self._button("최근 변경 취소…", self.undo)
        layout.addWidget(self.undo_button, alignment=Qt.AlignmentFlag.AlignLeft)

        self.question = ChatInput()
        self.question.paste_capture.connect(lambda: self.open_registration("paste"))
        self.question.setFixedHeight(62)
        self.question.setTabChangesFocus(True)
        self.question.setAccessibleName("업무 대화 입력")
        self.question.setPlaceholderText("마감 변경 또는 완료 요청")
        self.question.returnPressed.connect(self.send)
        self.question.textChanged.connect(self._enable)
        layout.addWidget(self.question)
        actions = QHBoxLayout()
        self.send_button = self._button("보내기", self.send, primary=True)
        self.cancel_button = self._button("대화 취소", self.cancel)
        self.register_button = self._button("일정 등록…", lambda: self.open_registration())
        self.attach_button = self._button("첨부…", lambda: self.open_registration("attach"))
        actions.addWidget(self.attach_button)
        actions.addWidget(self.register_button)
        actions.addWidget(self.send_button)
        actions.addWidget(self.cancel_button)
        layout.addLayout(actions)
        layout.addWidget(self._label("선택 업무명, 마감일, 현재 메시지와 같은 대화의 최근 문맥이 Claude Code로 전송됩니다.", "muted"))
        self.notice = self._label("", "muted")
        self.notice.setAccessibleName("업무 대화 상태")
        layout.addWidget(self.notice)

        self.finished.connect(self.receive, Qt.ConnectionType.QueuedConnection)
        self._refresh()

    @staticmethod
    def _label(text, style):
        widget = QLabel(text)
        widget.setObjectName(style)
        widget.setTextFormat(Qt.TextFormat.PlainText)
        widget.setWordWrap(True)
        return widget

    @staticmethod
    def _button(text, action, *, primary=False):
        widget = QPushButton(text)
        widget.setProperty("primary", primary)
        widget.clicked.connect(action)
        return widget

    def set_task(self, task_id):
        if task_id != self.task_id:
            self.task_id = task_id
            self.review_id = None
            self.notice.setText("다른 업무의 대화가 진행 중입니다." if self.job and self.job[2] != task_id else "")
        self._refresh()

    def show_review(self, request_id):
        self.command_review_id = None
        self.review_id = request_id
        self._refresh()

    def show_command_review(self, request_id):
        self.command_review_id = request_id
        self._refresh()

    def _target(self):
        if self.task_id is None:
            return None
        return next((task for task in self.store.tasks() if task["id"] == self.task_id), None)

    def _enable(self, *_):
        if not hasattr(self, "send_button"):
            return
        active = self.task_id is not None and getattr(self, "available", False) and session_block_reason() is None
        conversational = self.engine is None and command_requested(self.question.text())
        self.question.setEnabled((active or self.register is not None) and self.job is None)
        self.send_button.setEnabled((active or conversational) and self.job is None and bool(self.question.text().strip()))
        self.attach_button.setVisible(self.register is not None)
        self.attach_button.setEnabled(self.job is None)
        self.register_button.setVisible(self.register is not None)
        self.register_button.setEnabled(self.job is None)
        self.send_button.setVisible(active or conversational)
        self.send_button.setText("대화 실행" if conversational else "Claude에 보내기")
        self.cancel_button.setVisible(self.job is not None)
        self.cancel_button.setEnabled(self.job is not None and not self.job[1].is_set())

    def _refresh(self):
        target = self._target()
        self.available = bool(target and not target["completed_utc"])
        if target:
            badge = target["title"] + "\n" + (f"마감 {target['due']}" if target["due"] else "마감일 없음")
        else:
            badge = "업무명과 요청을 입력하세요."
        self.selected.setText(badge)
        commands = self.commands.conversation(self.limit)
        rows = commands + self.store.shared_chat_rows(limit=self.limit)[:self.limit-len(commands)]
        self.question.setPlaceholderText("예: 시설 점검 마감을 12월 18일로 변경" if self.register else "선택 업무 변경 요청")
        history = []
        for row in reversed(rows):
            answer = row["answer"] or ("응답 대기" if self.job and self.job[0] == row["id"] else "응답이 저장되지 않았습니다.")
            if row["state"] == "failed" and not row["answer"]:
                answer = "처리에 실패했습니다."
            elif row["state"] == "dismissed" and not row["answer"]:
                answer = "요청을 취소했습니다."
            elif row["state"] == "applied" and row["title"] != "로컬 조회":
                answer += " · 적용됨"
            elif row["state"] == "review":
                answer += " · 변경 확인 대기"
            elif row["state"] == "undone":
                answer += " · 사용자 변경 취소"
            for author, content, background in (("나", row["question"][:4000], "#e9f1fc"),
                                                ("업무 비서" if row["title"] in ("로컬 조회", "업무 명령") else "Claude", answer[:1080], "#f2f5f8")):
                message = escape(content).replace("\n", "<br>")
                history.append(f'<table width="100%" cellspacing="0" cellpadding="8"><tr>'
                               f'<td bgcolor="{background}"><b>{author} · {escape(row["title"])}</b><br>{message}</td>'
                               '</tr></table><br>')
        self.history.setHtml("".join(history))
        bar = self.history.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.pending = self.store.pending_chat_review(self.task_id, self.review_id) if target else None
        self.command_pending = self.commands.review(self.command_review_id) if self.command_review_id else None
        self.review.setVisible(self.command_pending is not None or self.pending is not None)
        if self.command_pending is not None:
            self.change.setText(self.command_pending["summary"])
        elif self.pending is not None:
            self.change.setText(self._change_text(self.pending))
        self.applied = self.store.last_task_chat_update(self.task_id) if target else None
        self.command_applied = self.commands.last_applied()
        self.undo_button.setVisible(self.applied is not None or self.command_applied is not None)
        self._enable()
        if not self.notice.text() and session_block_reason():
            self.notice.setText(session_block_reason())

    @staticmethod
    def _change_text(row):
        action = "완료 처리" if row["action"] == "COMPLETE" else (
            f"마감일 변경: {row['original_due'] or '없음'} → {row['new_due']}"
        )
        return row["title"] + "\n" + action

    @Slot()
    def send(self):
        from .transmission import TransmissionError, authorize

        question = self.question.text().strip()
        if self.engine is None and question and self.job is None and (self.task_id is not None or command_requested(question)):
            self._send_operations(question)
            return
        if not self.available and self.register is not None:
            self.open_registration()
            return
        if not self.available or self.job is not None or not question:
            return
        if session_block_reason():
            self.notice.setText(session_block_reason())
            self._enable()
            return
        try:
            if self.store.get_setting("ai_engine", "claude-code").lower() == "codex":
                self.notice.setText("Codex 자료 분석은 보류 중입니다. 업무를 직접 수정하거나 설정의 AI 연결·등록에서 Claude Code로 전환하세요.")
                return
            request = self.store.start_task_chat(self.task_id, question)
            try:
                safe, _, guard = authorize(self.store, self, {key: request[key] for key in ("title", "question", "context", "due_date")},
                                           scope=f"업무 #{request['task_id']}의 질문과 최근 대화",
                                           still_current=lambda: self.task_id == request["task_id"], include_guard=True)
            except TransmissionError as error:
                self.store.finish_task_chat_without_response(request["id"], str(error))
                self.notice.setText(str(error))
                return
        except (ValueError, OSError, sqlite3.Error) as error:
            self.notice.setText(str(error))
            return

        event = Event()
        self.job = (request["id"], event, request["task_id"])
        self.question.clear()
        self.notice.setText("Claude Code의 구독과 도구 격리를 확인하고 있습니다.")
        self._refresh()

        def run():
            try:
                guard()
                proposal = self.engine(safe["title"], safe["question"], safe["due_date"],
                                       context=safe["context"], cancel=event)
                error = None if not event.is_set() else "대화를 취소했습니다."
            except (ClaudeError, TransmissionError) as failure:
                proposal, error = None, str(failure)
            except Exception:
                proposal, error = None, "대화에 실패했습니다. 업무는 직접 수정할 수 있습니다."
            try:
                self.finished.emit(request["id"], proposal, error)
            except RuntimeError:
                pass  # The application has closed its widget tree.

        Thread(target=run, name="ScheduleHelper task chat", daemon=True).start()

    def _send_operations(self, question):
        from PySide6.QtWidgets import QInputDialog
        from .transmission import TransmissionError, authorize

        local = self.commands.local_read(question)
        if local is not None:
            self.commands.record_local_read(question, local)
            self.question.clear()
            self._refresh()
            self.notice.setText(local)
            return
        if session_block_reason():
            self.notice.setText(session_block_reason())
            return
        if self.store.get_setting("ai_engine", "claude-code").lower() == "codex":
            self.notice.setText("업무 대화에는 Claude Code 연결이 필요합니다. 직접 수정도 가능합니다.")
            return
        selected = self._target()
        repeat = recurrence_commands.is_question(question)
        task_matches = self.commands.candidates(question) if not repeat else []
        if selected and not repeat:
            task_matches = [selected, *(row for row in task_matches if row["title"] != selected["title"])]
        repeat_matches = recurrence_commands.candidates(self.store, question) if repeat else []
        if not (task_matches or repeat_matches or can_begin_without_task(question)):
            self.notice.setText("대상을 확인할 수 없습니다. 업무를 선택하거나 정확한 업무명을 입력하세요.")
            return
        identifiers = []
        groups = {}
        for row in repeat_matches if repeat else task_matches:
            groups.setdefault(row["title"], []).append(row)
        for title, rows in groups.items():
            if len(rows) == 1:
                identifiers.append(rows[0]["id"])
                continue
            labels = ([f"{title} · {row['first_date']} · #{row['id']}" for row in rows] if repeat else
                      [f"{title} · {row['due'] or '기한 없음'} · {row['category'] or '미분류'} · {row['status']} · #{row['id']}" for row in rows])
            chosen, ok = QInputDialog.getItem(self, "대상 업무 확인", "어느 항목에 요청을 적용할까요?", labels, 0, False)
            if not ok:
                return
            identifiers.append(rows[labels.index(chosen)]["id"])
        request = None
        selection = self.task_id
        try:
            request = self.commands.begin(question, identifiers if not repeat else (), repeat_ids=identifiers if repeat else ())
            safe, _, guard = authorize(self.store, self, {key: value for key, value in request.items() if key != "id"},
                                       scope=f"업무 명령 요청 #{request['id']}의 질문·선택 업무·업무 규칙",
                                       still_current=lambda: self.task_id == selection, include_guard=True)
        except (ValueError, OSError, sqlite3.Error) as error:
            if request:
                self.commands.dismiss(request["id"], failed=True)
            self.notice.setText(str(error))
            return
        cancel = Event()
        self.job = (request["id"], cancel, self.task_id, "operations")
        self.question.clear()
        self.notice.setText("구독과 도구 격리를 확인한 뒤 업무 명령을 제안합니다.")
        self._refresh()

        def run():
            try:
                proposal = propose_task_commands(safe, cancel=cancel, transmission_guard=guard)
                error = None
            except (ClaudeError, TransmissionError) as failure:
                proposal, error = None, str(failure)
            except Exception:
                proposal, error = None, "업무 명령 응답을 읽지 못했습니다."
            try:
                self.finished.emit(request["id"], proposal, error)
            except RuntimeError:
                pass

        Thread(target=run, name="ScheduleHelper command", daemon=True).start()

    @Slot()
    def cancel(self):
        if self.job:
            self.job[1].set()
            self.notice.setText("대화를 취소하고 있습니다.")
            self._enable()

    @Slot(int, object, object)
    def receive(self, request_id, proposal, error):
        if not self.job or self.job[0] != request_id:
            return
        same_target = self.job[2] == self.task_id
        command = len(self.job) == 4
        if self.job[1].is_set():
            error = "대화를 취소했습니다."
        self.job = None
        if command:
            self._receive_operations(request_id, proposal, error or (None if same_target else "대화 대상이 변경되었습니다."))
            return
        message = ""
        try:
            if error:
                self.store.finish_task_chat_without_response(request_id, error)
                message = error
            else:
                try:
                    saved = self.store.save_task_chat(request_id, proposal)
                    message = "" if saved else "대화 대상이 변경되었습니다."
                except ValueError:
                    disable_ai_for_session("invalid_response")
                    message = session_block_reason()
                    self.store.finish_task_chat_without_response(request_id, message)
        except (OSError, sqlite3.Error):
            message = "대화 응답을 저장하지 못했습니다."
        self.notice.setText(message if same_target else "")
        self._refresh()

    def _receive_operations(self, request_id, proposal, error):
        try:
            if error:
                self.commands.dismiss(request_id, failed=True)
                self.notice.setText(error)
            else:
                result = self.commands.save(request_id, proposal)
                self.command_review_id = request_id if self.commands.review(request_id) else None
                self.notice.setText(f"{result['applied']}건 적용 · {result['pending']}건 확인 대기"
                                    if result["applied"] else result["summary"])
        except CommandReceiptError:
            self.commands.dismiss(request_id, failed=True)
            disable_ai_for_session("invalid_response")
            self.notice.setText(session_block_reason())
        except (ValueError, OSError, sqlite3.Error) as problem:
            self.commands.dismiss(request_id, failed=True)
            self.notice.setText(str(problem))
        self._refresh()
        self.updated.emit()

    @Slot()
    def open_registration(self, action=None):
        if self.register is not None and self.job is None:
            if self.register(self.question.text().strip(), action):
                self.question.clear()

    @Slot()
    def undo(self):
        if self.applied is None and self.command_applied is None:
            return
        command = self.command_applied is not None
        row = self.command_applied if command else self.applied
        dialog = QMessageBox(self)
        dialog.setWindowTitle("업무 변경 취소")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText((row["summary"] if command else self._change_text(row)) + "\n이 변경을 되돌릴까요?")
        dialog.setIcon(QMessageBox.Icon.Question)
        dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        dialog.button(QMessageBox.StandardButton.Yes).setText("되돌리기")
        dialog.button(QMessageBox.StandardButton.No).setText("취소")
        if dialog.exec() != QMessageBox.StandardButton.Yes:
            return
        try:
            changed = (self.commands.undo(row["id"]) if command else
                       self.store.undo_task_chat(row["id"], expected_action=row["action"], expected_date=row["new_due"]))
            self.notice.setText("업무 변경을 되돌렸습니다." if changed else "이미 처리한 변경입니다.")
            self._refresh()
            if changed:
                self.updated.emit()
        except (ValueError, OSError, sqlite3.Error) as error:
            self.notice.setText(str(error))

    @Slot()
    def confirm(self):
        if self.pending is None and self.command_pending is None:
            return
        command = self.command_pending is not None
        row = self.command_pending if command else self.pending
        dialog = QMessageBox(self)
        dialog.setWindowTitle("업무 변경 확인")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(row["summary"] if command else self._change_text(row))
        dialog.setIcon(QMessageBox.Icon.Question)
        dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        dialog.button(QMessageBox.StandardButton.Yes).setText("이 변경 적용")
        dialog.button(QMessageBox.StandardButton.No).setText("취소")
        if dialog.exec() != QMessageBox.StandardButton.Yes:
            return
        if command:
            self._resolve_commands(row, approve=True)
        else:
            self._resolve(row, approve=True)

    @Slot()
    def discard(self):
        if self.command_pending is not None:
            self._resolve_commands(self.command_pending, approve=False)
        elif self.pending is not None:
            self._resolve(self.pending, approve=False)

    def _resolve_commands(self, row, *, approve):
        try:
            if approve:
                applied = self.commands.apply(row["id"], row["fingerprint"])
                self.notice.setText(f"{applied}건을 반영했습니다." if applied else "이미 처리한 명령입니다.")
            else:
                self.commands.dismiss(row["id"])
                self.notice.setText("명령 제안을 제외했습니다.")
        except (ValueError, OSError, sqlite3.Error) as error:
            self.notice.setText(str(error))
            return
        self.command_review_id = None
        self._refresh()
        self.updated.emit()

    def _resolve(self, row, *, approve):
        try:
            changed = self.store.review_task_chat(row["id"], approve=approve,
                                                expected_action=row["action"], expected_date=row["new_due"])
        except (ValueError, OSError, sqlite3.Error) as error:
            self.notice.setText(str(error))
            return
        if changed:
            self.notice.setText("업무에 반영했습니다." if approve else "선택한 제안을 제외했습니다.")
        else:
            self.notice.setText("이미 처리한 제안입니다.")
        if changed:
            self.review_id = None
        self._refresh()
        if changed and approve:
            self.updated.emit()

    def closeEvent(self, event):
        self.cancel()
        super().closeEvent(event)
