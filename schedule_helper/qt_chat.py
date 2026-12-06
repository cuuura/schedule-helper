"""Native assistant sidebar with explicit user review of task changes."""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
import re
import sqlite3
from threading import Event, Thread

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QTextBrowser,
    QVBoxLayout, QWidget,
)

from .display_text import current_day, format_change_summary, schedule_date, schedule_from_iso
from .claude import ClaudeError, disable_ai_for_session, propose_task_commands, session_block_reason
from .ai_selection import CLAUDE, CODEX, SELECTION_CHANGED, codex_diagnostic_notice, engine_label, engine_problem, selection_snapshot
from .command_intent import direct_user_input, workspace_reset_requested
from .command_store import CommandReceiptError, CommandService, can_begin_without_task, change_requested
from .qt_chat_input import ChatDraft, ChatInput
from . import recurrence_commands


_FOLLOW_UP = re.compile(
    r"(?:오늘|내일|모레|(?:이번|다음)\s*주(?:\s*[월화수목금토일]요일)?|"
    r"\d{4}-\d{2}-\d{2}|(?:\d{1,2}\s*월\s*)?\d{1,2}\s*일|\d{1,2}\s*시|"
    r"그대로|그날|그\s*업무|해당\s*업무|맞아요|네|응)"
    r"(?:\s*(?:이야|야|이에요|까지|부터|로|으로|변경해\s*(?:줘|주세요)|부탁해(?:요)?))*[.!]?$"
)


@dataclass(frozen=True)
class _ChatJob:
    request_id: int
    cancel: Event
    scope: tuple | None
    draft: ChatDraft
    selection: tuple[str | None, str | None]
    command: bool = False
    followup: tuple | None = None


@dataclass(frozen=True)
class _ChatFailure:
    message: str
    status: str
    cli_version: str | None = None
    isolation_check: str | None = None

    @classmethod
    def from_claude(cls, error):
        return cls(str(error), error.code, error.cli_version, error.isolation_check)


def _shown(summary):
    return format_change_summary(summary, current_day())


def _shown_day(value):
    return schedule_date(value, current_day()) if value else "없음"


def _summary_requested(question):
    head = question.partition("\n")[0]
    return "요약" in head and bool(re.search(r"공문|문서|본문|자료", head))


def _local_conversation(question):
    compact = re.sub(r"[\s.!?？]+", "", question)
    if compact in {"안녕", "안녕하세요", "안녕하십니까", "반가워요", "반갑습니다"}:
        return "안녕하세요. 업무나 일정에 대해 무엇을 도와드릴까요?"
    if re.fullmatch(r"(?:도움말|사용법|(?:무슨일을|어떤일을|무엇을|뭘)할수있.*)", compact):
        return "업무 조회와 브리핑, 일정 등록, 업무 마감·상태·알림 변경을 도와드릴 수 있습니다. ‘오늘 할 일 알려줘’처럼 요청하세요."
    if _summary_requested(question) and not question.partition("\n")[2].strip():
        return "요약할 공문 본문을 이 질문 아래에 붙여넣어 주세요."
    return None


class TaskChat(QWidget):
    updated = Signal()
    finished = Signal(int, object, object)

    def __init__(self, store, parent=None, *, engine=None, register=None, open_connection=None, reset_workspace=None):
        super().__init__(parent)
        self.store = store
        self.register = register
        self.reset_workspace = reset_workspace
        self.engine = engine
        self.commands = CommandService(store)
        self.command_review_id = None
        self.command_pending = None
        self.task_id = None
        self.job = None
        self._dispatching = False
        self._scope = None
        self._drafts = {}
        self._retry_followup = None
        self._diagnostic_selection = None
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
        if open_connection is not None:
            self.connection_button = self._button("AI 연결 설정…", open_connection)
            header.addWidget(self.connection_button)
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
        self.question.pasted_document_changed.connect(self._enable)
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
        self.engine_notice = self._label("", "muted")
        layout.addWidget(self.engine_notice)
        self.notice = self._label("", "muted")
        self.notice.setAccessibleDescription("업무 대화 상태")
        layout.addWidget(self.notice)
        self.diagnostic_copy = self._button("진단 정보 복사", self._copy_diagnostics)
        layout.addWidget(self.diagnostic_copy, alignment=Qt.AlignmentFlag.AlignLeft)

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
            self.notice.setText("다른 업무의 대화가 진행 중입니다." if self.job else "")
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
        conversational = self.engine is None
        document = self._should_register_document()
        idle = self.job is None and not self._dispatching
        self.question.setEnabled((active or conversational or self.register is not None) and idle)
        self.send_button.setEnabled((active or conversational) and idle and bool(self.question.text().strip()))
        self.attach_button.setVisible(self.register is not None)
        self.attach_button.setEnabled(idle)
        self.register_button.setVisible(self.register is not None and not document)
        self.register_button.setEnabled(idle)
        self.send_button.setVisible(active or conversational)
        engine, _ = selection_snapshot(self.store)
        label = f"{engine_label(engine)}에 보내기" if not conversational and engine == CLAUDE else "보내기"
        self.send_button.setText("일정 등록…" if document else label)
        self.cancel_button.setVisible(self.job is not None)
        self.cancel_button.setEnabled(self.job is not None and not self.job.cancel.is_set())

    def _refresh(self):
        target = self._target()
        scope = (target["id"], target["created_utc"]) if target else None
        if self._scope != scope:
            draft = self.question.draft()
            if draft.text:
                self._drafts[self._scope] = draft
            self._scope = scope
            self.question.restore(self._drafts.pop(scope, ChatDraft()))
        self.available = bool(target and not target["completed_utc"])
        if target:
            badge = target["title"] + "\n" + (f"마감 {schedule_from_iso(target['due'], current_day())}" if target["due"] else "마감일 없음")
        else:
            draft = self.question.draft()
            direct, _ = draft.split()
            followup = self._followup_target(direct, draft) if self.engine is None and (direct or not draft.text.strip()) else None
            badge = f"앞선 확인 요청 · {followup['title']}" if followup else "업무명과 요청을 입력하세요."
        self.selected.setText(badge)
        commands = self.commands.conversation(self.limit)
        legacy_rows = self.store.shared_chat_rows(limit=self.limit)[:self.limit-len(commands)]
        rows = [(row, True) for row in commands] + [(row, False) for row in legacy_rows]
        self.question.setPlaceholderText("예: 시설 점검 마감을 12월 18일로 변경" if self.register else "선택 업무 변경 요청")
        history = []
        for row, command in reversed(rows):
            answer = row["answer"] or (
                "응답 대기" if self.job and self.job.request_id == row["id"] and
                self.job.command == command else "응답이 저장되지 않았습니다."
            )
            if row["state"] == "failed" and not row["answer"]:
                answer = "처리에 실패했습니다."
            elif row["state"] == "dismissed" and not row["answer"]:
                answer = "요청을 취소했습니다."
            elif row["state"] == "applied" and (not command or row["title"] not in ("로컬 조회", "대화")):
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
        if self.command_pending and self.command_pending.get("reset"):
            self.command_pending = None
        self.review.setVisible(self.command_pending is not None or self.pending is not None)
        if self.command_pending is not None:
            self.change.setText(_shown(self.command_pending["summary"]))
        elif self.pending is not None:
            self.change.setText(self._change_text(self.pending))
        self.applied = self.store.last_task_chat_update(self.task_id) if target else None
        self.command_applied = self.commands.last_applied()
        self.undo_button.setVisible(self.applied is not None or self.command_applied is not None)
        self._enable()
        if not self.notice.text() and session_block_reason():
            self.notice.setText(session_block_reason())
        self.refresh_analysis_engine()

    def refresh_analysis_engine(self):
        selection = selection_snapshot(self.store)
        engine = selection[0]
        problem = engine_problem(engine) or session_block_reason()
        if engine == CODEX and problem:
            notice = f"{problem}\n{codex_diagnostic_notice(self.store)}"
        else:
            notice = problem or f"{engine_label(engine)} · 현재 메시지와 관련 업무·최근 대화를 전송합니다."
        self.engine_notice.setText(notice)
        if hasattr(self, "connection_button"):
            self.connection_button.setText("Codex 연결 확인…" if engine == CODEX else "AI 연결 설정…")
        self.diagnostic_copy.setVisible(engine is not None and (
            self._diagnostic_selection == selection or bool(problem)))
        self._enable()

    def _record_analysis_failure(self, selection, status, **fields):
        from .ai_diagnostics import record

        engine = selection[0]
        if engine in (CLAUDE, CODEX) and selection == selection_snapshot(self.store):
            try:
                saved = record(self.store, engine, "analysis", status=status, **fields)
            except (OSError, sqlite3.Error):
                return
            if not saved:
                return
            self._diagnostic_selection = selection

    def _record_codex_hold(self, selection):
        if self._diagnostic_selection != selection:
            self._record_analysis_failure(selection, "isolation_unverified", phase="preflight", source_attempted=False)

    @Slot()
    def _copy_diagnostics(self):
        from .ai_diagnostics import format_report

        selection = selection_snapshot(self.store)
        if selection[0] == CODEX and engine_problem(CODEX):
            self._record_codex_hold(selection)
        try:
            QApplication.clipboard().setText(format_report(self.store))
        except (OSError, RuntimeError, sqlite3.Error):
            self.notice.setText("진단 정보를 복사하지 못했습니다.")
            return
        self.notice.setText("진단 정보를 복사했습니다.")

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_analysis_engine()

    @staticmethod
    def _change_text(row):
        action = "완료 처리" if row["action"] == "COMPLETE" else (
            f"마감일 변경: {_shown_day(row['original_due'])} → {_shown_day(row['new_due'])}"
        )
        return row["title"] + "\n" + action

    @Slot()
    def send(self):
        if self.job is not None or self._dispatching or not self.question.text().strip():
            return
        if self._should_register_document():
            self.open_registration()
            return
        self._dispatching = True
        try:
            draft = self.question.draft()
            if self.engine is None:
                self._send_operations(draft)
            elif self.available:
                self._send_task_chat(draft)
        except (ValueError, OSError, sqlite3.Error) as error:
            self.notice.setText(str(error))
        finally:
            self._dispatching = False
            self._enable()

    def _should_register_document(self):
        return self.engine is None and self.register is not None and self.task_id is None and self.question.is_pasted_document()

    def _send_task_chat(self, draft):
        from .transmission import TransmissionError, authorize

        if draft.has_material:
            self.notice.setText("붙여넣은 자료는 일정 등록에서 검토하세요. 업무 변경 요청은 직접 입력해 주세요.")
            return
        question = draft.text.strip()
        if session_block_reason():
            self.notice.setText(session_block_reason())
            self._enable()
            return
        selection = selection_snapshot(self.store)
        if problem := engine_problem(selection[0]):
            if selection[0] == CODEX:
                self._record_codex_hold(selection)
                problem = "작성 중인 메시지를 유지했습니다."
            self.notice.setText(problem)
            return
        selected = self._scope
        request = self.store.start_task_chat(self.task_id, question)
        try:
            safe, _, guard = authorize(self.store, self, {key: request[key] for key in ("title", "question", "context", "due_date")},
                                       scope=f"업무 #{request['task_id']}의 질문과 최근 대화",
                                       still_current=lambda: (selection_snapshot(self.store) == selection and
                                                              self._scope == selected and self.question.draft() == draft),
                                       include_guard=True, expected_engine=CLAUDE)
        except TransmissionError as error:
            self.store.finish_task_chat_without_response(request["id"], str(error))
            self.notice.setText(str(error))
            self._refresh()
            return

        event = Event()
        self.job = _ChatJob(request["id"], event, selected, draft, selection)
        self._diagnostic_selection = None
        self.question.clear()
        self.notice.setText("Claude Code의 구독과 도구 격리를 확인하고 있습니다.")
        self._refresh()

        def run():
            try:
                guard()
                proposal = self.engine(safe["title"], safe["question"], safe["due_date"],
                                       context=safe["context"], cancel=event)
                error = None if not event.is_set() else "대화를 취소했습니다."
            except ClaudeError as failure:
                proposal, error = None, _ChatFailure.from_claude(failure)
            except TransmissionError as failure:
                proposal, error = None, str(failure)
            except Exception:
                proposal, error = None, _ChatFailure("대화에 실패했습니다. 업무는 직접 수정할 수 있습니다.", "failed")
            try:
                self.finished.emit(request["id"], proposal, error)
            except RuntimeError:
                pass  # The application has closed its widget tree.

        Thread(target=run, name="ScheduleHelper task chat", daemon=True).start()

    def _send_operations(self, draft):
        from PySide6.QtWidgets import QInputDialog
        from .transmission import TransmissionError, authorize

        question = draft.text.strip()
        direct, material = draft.split()
        if _summary_requested(direct):
            # A summary prompt can be followed by a document entered in the same field.
            direct, _, body = direct.partition("\n")
            material = "\n".join(part for part in (body.strip(), material) if part)
        direct = direct_user_input(question, direct_text=direct)
        if not direct:
            material = question
        if workspace_reset_requested(direct) or workspace_reset_requested(question):
            if not direct or self.reset_workspace is None:
                self.notice.setText("설정 → 문제 해결의 업무 데이터 초기화에서 직접 요청하세요.")
            elif self.reset_workspace(direct):
                self.question.clear()
                self._refresh()
                self.notice.setText("확인함에서 초기화 범위를 확인하세요.")
            return

        summarize = _summary_requested(direct)
        local = _local_conversation(direct) if direct and not (summarize and material) else None
        if local is None and direct and not summarize:
            local = self.commands.local_read(direct)
        if local is not None:
            self.commands.record_local_read(direct, local)
            self.question.clear()
            self._refresh()
            self.notice.clear()
            return
        if session_block_reason():
            self.notice.setText(session_block_reason())
            return
        selection = selection_snapshot(self.store)
        if problem := engine_problem(selection[0]):
            if selection[0] == CODEX:
                self._record_codex_hold(selection)
                problem = "작성 중인 메시지를 유지했습니다. 로컬 업무 조회는 사용할 수 있습니다."
            self.notice.setText(problem)
            return
        selected = self._target() if direct and not summarize else None
        scope = self._scope
        writing = bool(direct and not summarize and change_requested(direct))
        repeat = writing and recurrence_commands.is_question(direct)
        standalone = writing and can_begin_without_task(direct)
        task_matches = self.commands.candidates(direct) if writing and not repeat else []
        context_task = self._followup_target(direct, draft) if direct and not (summarize or standalone or task_matches) else None
        followup = context_task if not selected else None
        if followup:
            task_matches = [followup]
        elif selected and not repeat and not task_matches:
            task_matches = [selected]
        repeat_matches = recurrence_commands.candidates(self.store, direct) if repeat else []
        if writing and not (task_matches or repeat_matches or standalone):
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
        def current():
            return (selection_snapshot(self.store) == selection and self._scope == scope
                    and self.question.draft() == draft)

        if not current():
            return
        try:
            keep_context = bool(not writing and context_task and identifiers == [context_task["id"]])
            request = self.commands.begin(question, identifiers if not repeat else (), repeat_ids=identifiers if repeat else (),
                                          conversation_only=not writing, include_clarification=keep_context,
                                          direct_text=direct, material_text=material)
            transmission_scope = f"업무 명령 요청 #{request['id']}의 질문·선택 업무·업무 규칙"
            payload = {key: value for key, value in request.items() if key != "id"}
            if summarize:
                payload["prior_turns"] = []
                transmission_scope = f"대화 요청 #{request['id']}의 요약 질문과 붙여넣은 본문"
            if followup:
                transmission_scope += f" · 후속 대상: {followup['title']}"
            safe, _, guard = authorize(self.store, self, payload,
                                       scope=transmission_scope,
                                       still_current=current, include_guard=True, expected_engine=CLAUDE)
        except (ValueError, OSError, sqlite3.Error) as error:
            if request:
                self.commands.dismiss(request["id"], failed=True)
            self.notice.setText(str(error))
            self._refresh()
            return
        cancel = Event()
        followup_key = (context_task["id"], context_task["created_utc"]) if followup or keep_context else None
        self.job = _ChatJob(request["id"], cancel, scope, draft, selection, command=True, followup=followup_key)
        self._diagnostic_selection = None
        self._retry_followup = None
        self.question.clear()
        notice = ("구독과 도구 격리를 확인한 뒤 업무 명령을 제안합니다." if writing else
                  "구독과 도구 격리를 확인한 뒤 답변합니다.")
        if followup:
            notice = f"후속 대상 · {followup['title']}\n{notice}"
        elif selected and len(identifiers) == 1 and identifiers[0] != selected["id"] and not repeat:
            notice = f"요청 대상 · {request['targets'][0]['title']}\n{notice}"
        self.notice.setText(notice)
        self._refresh()

        def run():
            try:
                proposal = propose_task_commands(safe, cancel=cancel, transmission_guard=guard)
                error = None
            except ClaudeError as failure:
                proposal, error = None, _ChatFailure.from_claude(failure)
            except TransmissionError as failure:
                proposal, error = None, str(failure)
            except Exception:
                proposal, error = None, _ChatFailure("업무 명령 응답을 읽지 못했습니다.", "failed")
            try:
                self.finished.emit(request["id"], proposal, error)
            except RuntimeError:
                pass

        Thread(target=run, name="ScheduleHelper command", daemon=True).start()

    def _followup_target(self, question, draft):
        if question and not _FOLLOW_UP.fullmatch(question):
            return None
        if self._retry_followup and self._retry_followup[0] == draft:
            key = self._retry_followup[1]
            return next((row for row in self.store.tasks() if (row["id"], row["created_utc"]) == key
                         and not row["completed_utc"]), None)
        return self.commands.clarification_target()

    @Slot()
    def cancel(self):
        if self.job:
            self.job.cancel.set()
            self.notice.setText("대화를 취소하고 있습니다.")
            self._enable()

    @Slot(int, object, object)
    def receive(self, request_id, proposal, error):
        job = self.job
        if not job or job.request_id != request_id:
            return
        same_target = job.scope == self._scope
        cancelled = job.cancel.is_set()
        if cancelled:
            error = "대화를 취소했습니다."
        elif selection_snapshot(self.store) != job.selection:
            error = SELECTION_CHANGED
        if isinstance(error, _ChatFailure):
            self._record_analysis_failure(job.selection, error.status, cli_version=error.cli_version,
                                          isolation_check=error.isolation_check)
            error = error.message
        self.job = None
        if job.command:
            if not same_target:
                error = error or "대화 대상이 변경되었습니다."
            self._receive_operations(job, proposal, error, cancelled=cancelled)
            return
        message = ""
        try:
            if error:
                self.store.finish_task_chat_without_response(request_id, error)
                message = error
                self._restore_draft(job)
            else:
                try:
                    saved = self.store.save_task_chat(request_id, proposal)
                    message = "" if saved else "대화 대상이 변경되었습니다."
                except ValueError:
                    disable_ai_for_session("invalid_response")
                    self._record_analysis_failure(job.selection, "invalid_response", phase="validation", receipt_received=True)
                    message = session_block_reason()
                    self.store.finish_task_chat_without_response(request_id, message)
                    self._restore_draft(job)
        except (OSError, sqlite3.Error):
            message = "대화 응답을 저장하지 못했습니다."
        self.notice.setText(message if same_target else "")
        self._refresh()

    def _restore_draft(self, job):
        if job.followup:
            self._retry_followup = (job.draft, job.followup)
        if job.scope == self._scope:
            if not self.question.text():
                self.question.restore(job.draft)
        else:
            self._drafts.setdefault(job.scope, job.draft)

    def _receive_operations(self, job, proposal, error, *, cancelled):
        request_id = job.request_id
        try:
            if error:
                self.commands.dismiss(request_id, failed=not cancelled)
                self._restore_draft(job)
                self.notice.setText(error)
            else:
                result = self.commands.save(request_id, proposal)
                self.command_review_id = request_id if self.commands.review(request_id) else None
                # What changed (before -> after) stays visible next to the undo button (§4.4).
                self.notice.setText(f"{result['applied']}건 적용 · {result['pending']}건 확인 대기\n{_shown(result['summary'])}"
                                    if result["applied"] else _shown(result["summary"]))
        except CommandReceiptError:
            self.commands.dismiss(request_id, failed=True)
            disable_ai_for_session("invalid_response")
            self._record_analysis_failure(job.selection, "invalid_response", phase="validation", receipt_received=True)
            self._restore_draft(job)
            self.notice.setText(session_block_reason())
        except (ValueError, OSError, sqlite3.Error) as problem:
            self.commands.dismiss(request_id, failed=True)
            self.notice.setText(str(problem))
        self._refresh()
        self.updated.emit()

    @Slot()
    def open_registration(self, action=None):
        if self.register is not None and self.job is None and not self._dispatching:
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
        dialog.setText((_shown(row["summary"]) if command else self._change_text(row)) + "\n이 변경을 되돌릴까요?")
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
        permanent = bool(command and row.get("permanent"))
        dialog = QMessageBox(self)
        dialog.setWindowTitle("업무 영구 삭제 확인" if permanent else "업무 변경 확인")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(_shown(row["summary"]) if command else self._change_text(row))
        dialog.setIcon(QMessageBox.Icon.Warning if permanent else QMessageBox.Icon.Question)
        dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        dialog.button(QMessageBox.StandardButton.Yes).setText("영구 삭제" if permanent else "이 변경 적용")
        dialog.button(QMessageBox.StandardButton.No).setText("취소")
        if dialog.exec() != QMessageBox.StandardButton.Yes:
            if permanent:
                self._resolve_commands(row, approve=False)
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
                permanent = bool(row.get("permanent"))
                applied = self.commands.apply(row["id"], row["fingerprint"], permanent=permanent)
                message = "업무 1건을 영구 삭제했습니다." if permanent else f"{applied}건을 반영했습니다."
                self.notice.setText(message if applied else "이미 처리한 명령입니다.")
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
