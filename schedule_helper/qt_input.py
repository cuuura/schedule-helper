"""Native capture, local source recovery, and reviewed task registration."""
from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from sqlite3 import DatabaseError

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt, Signal
from PySide6.QtGui import QImage, QKeySequence, QShortcut, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QScrollArea, QTextBrowser, QVBoxLayout, QWidget,
)

from .claude import ClaudeError, build_source_prompt, disable_ai_for_session, session_block_reason


def button(label, action, primary=False):
    widget = QPushButton(label)
    widget.setProperty("primary", primary)
    widget.clicked.connect(action)
    return widget


def manual_fields(parent, title="", due=""):
    from datetime import date
    from PySide6.QtWidgets import QDialogButtonBox
    dialog = QDialog(parent)
    dialog.setWindowTitle("직접 등록")
    form = QFormLayout(dialog)
    name = QLineEdit(title)
    name.setMinimumWidth(320)
    name.setMaxLength(200)
    deadline = QLineEdit(due or "")
    deadline.setPlaceholderText("YYYY-MM-DD · 기한이 없으면 비워 두세요")
    form.addRow("업무명", name)
    form.addRow("실제 마감", deadline)
    actions = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
    actions.button(QDialogButtonBox.Save).setText("등록")
    actions.button(QDialogButtonBox.Cancel).setText("취소")
    error = QLabel()
    form.addRow(error)
    def submit():
        if not name.text().strip():
            error.setText("업무명을 입력하세요.")
            return
        value = deadline.text().strip()
        try:
            if value and date.fromisoformat(value).isoformat() != value:
                raise ValueError
        except ValueError:
            error.setText("마감일을 YYYY-MM-DD 형식으로 입력하세요.")
            return
        dialog.accept()
    actions.accepted.connect(submit)
    actions.rejected.connect(dialog.reject)
    form.addRow(actions)
    if dialog.exec() == QDialog.Accepted:
        return name.text().strip(), deadline.text().strip() or None
    return None


def heading(text):
    label = QLabel(text)
    label.setObjectName("heading")
    return label


@dataclass(frozen=True)
class _AnalysisAttempt:
    source_id: int
    revision: int
    review_mode: int
    cancel: threading.Event


class QuickInput(QDialog):
    finished_analysis = Signal(object, object, object)
    updated = Signal()

    def __init__(self, store, parent=None, source_id=None, analyze=None, voice=None, open_chat=None):
        super().__init__(parent)
        self.store = store
        self.source_id = source_id
        self.engine = analyze
        self.cancel = None
        self.last_preview = None
        self.attempt = None
        self.setWindowTitle("빠른 입력 · 업무 비서")
        self.resize(760, 565)
        self.workspace = QHBoxLayout(self)
        self.workspace.setContentsMargins(0, 0, 0, 0)
        content = QWidget()
        self.workspace.addWidget(content, 1)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        layout.addWidget(heading("빠른 입력"))
        row = QHBoxLayout()
        row.addWidget(button("붙여넣기", self.paste))
        row.addWidget(button("파일 추가", self.attach))
        self.inspect_button = button("원본·공문 정보", self.inspect)
        row.addWidget(self.inspect_button)
        self.dismiss_button = button("처리 제외", self.dismiss)
        row.addWidget(self.dismiss_button)
        row.addStretch()
        if open_chat is not None:
            row.addWidget(button("업무 대화", open_chat))
        layout.addLayout(row)
        self.sources = QLabel()
        self.sources.setTextFormat(Qt.PlainText)
        self.sources.setWordWrap(True)
        self.sources.setObjectName("material")
        layout.addWidget(self.sources)
        duplicate_row = QHBoxLayout()
        self.duplicate_notice = QLabel()
        self.duplicate_notice.setTextFormat(Qt.PlainText)
        self.duplicate_notice.setWordWrap(True)
        self.duplicate_link = button("기존 업무에 연결…", self.inspect)
        duplicate_row.addWidget(self.duplicate_notice, 1)
        duplicate_row.addWidget(self.duplicate_link)
        layout.addLayout(duplicate_row)
        self.preview = QHBoxLayout()
        self.preview.setAlignment(Qt.AlignLeft)
        layout.addLayout(self.preview)
        self.typed = QLineEdit()
        self.typed.setMaxLength(12000)
        self.typed.setPlaceholderText("업무 내용을 직접 입력한 뒤 Enter")
        self.typed.returnPressed.connect(self.commit_typed)
        self.typed.textChanged.connect(self.typed_changed)
        layout.addWidget(self.typed)
        self.memo = QLineEdit()
        self.memo.setPlaceholderText("이 자료에 덧붙일 메모")
        layout.addWidget(self.memo)
        if voice is not None:
            layout.addWidget(voice.controls(self.receive_voice, self.can_capture_voice, self))
        self.undo_button = button("방금 자동 등록 취소", self.undo_registration)
        layout.addWidget(self.undo_button)
        self.original = QTextBrowser()
        self.original.setAccessibleName("분석할 원문")
        self.original.setOpenExternalLinks(False)
        layout.addWidget(self.original,1)
        self.results = QListWidget()
        self.results.itemDoubleClicked.connect(self.edit_date)
        layout.addWidget(self.results, 1)
        self.message = QLabel()
        self.message.setTextFormat(Qt.PlainText)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        actions = QHBoxLayout()
        self.manual = button("직접 등록", self.manual_task)
        self.check_date = button("날짜 확인", self.edit_date)
        self.analyze_button = button("Claude로 분석", self.start, True)
        self.cancel_button = button("분석 취소", self.cancel_analysis)
        self.cancel_button.setAccessibleName("진행 중인 분석 취소")
        self.approve_button = button("선택 업무 등록", self.approve, True)
        for control in (self.manual, self.check_date, self.analyze_button, self.cancel_button, self.approve_button):
            actions.addWidget(control)
        layout.addLayout(actions)
        self.confirmed = {}
        self.finished_analysis.connect(self.receive)
        self.paste_key = QShortcut(QKeySequence.StandardKey.Paste, content)
        self.paste_key.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.paste_key.activated.connect(self.paste)
        self.memo.editingFinished.connect(self.save_memo)
        self.reload()

    def typed_changed(self):
        self.analyze_button.setEnabled(not self.cancel and session_block_reason() is None
                                       and bool(self.source_id or self.typed.text().strip()))

    def commit_typed(self):
        text = self.typed.text().strip()
        if text and self.add(text=text):
            self.typed.clear()
            return True
        return not text

    def dock_chat(self, view):
        if self.workspace.indexOf(view) == -1:
            self.workspace.addWidget(view)
            screen = self.screen()
            available = screen.availableGeometry().width() if screen is not None else 1100
            self.resize(min(1100, available), self.height())
        view.show()
        view.question.setFocus()

    def reload(self):
        record = self.store.source(self.source_id) if self.source_id else None
        ready = bool(record and record["state"] == "ready")
        pending = not record or record["state"] == "pending"
        can_undo = bool(record and self.store._connection.execute("""SELECT 1 FROM ai_registration_auto_tasks a JOIN ai_registration_policy p
            ON a.request_id=p.request_id WHERE a.request_id=? AND a.task_id IS NOT NULL AND p.undone_utc IS NULL""",(self.source_id,)).fetchone())
        self.typed.setVisible(pending)
        self.typed.setReadOnly(bool(self.cancel))
        self.undo_button.setVisible(can_undo)
        preview_key = (self.source_id,record["revision"],len(record["images"])) if record else None
        if preview_key != self.last_preview:
            self.last_preview = preview_key
            while self.preview.count():
                self.preview.takeAt(0).widget().deleteLater()
            for idx, (_,data) in enumerate(record["images"] if record else (),1):
                thumb = QLabel()
                pixmap = QPixmap()
                if pixmap.loadFromData(data):
                    thumb.setPixmap(pixmap.scaled(120,76,Qt.KeepAspectRatio,Qt.SmoothTransformation))
                thumb.setToolTip(f"캡처 {idx} · 원본·공문 정보에서 확대")
                self.preview.addWidget(thumb)
        self.inspect_button.setEnabled(bool(record))
        self.dismiss_button.setEnabled(bool(record) and record["state"] in ("pending","ready") and self.cancel is None)
        self.original.setVisible(pending)
        if pending:
            contents = [record["input"], *(d["file_name"]+"\n"+(d["extracted_text"] or d["detail"]) for d in record["documents"])] if record else []
            self.original.setPlainText("\n\n".join(value for value in contents if value))
            self.original.setPlaceholderText("Win + Shift + S로 캡처한 뒤 Ctrl + V로 붙여넣거나 공문 파일을 추가하세요.")
        self.results.setVisible(not pending)
        self.results.clear()
        self.memo.setText(record.get("memo", "") if record else "")
        self.memo.setReadOnly(ready or self.cancel is not None)
        self.sources.setText((record["input"].splitlines()[0][:70] if record["input"] else '첨부 자료') +
                             f"   ·   캡처 {len(record['images'])}장   ·   문서 {len(record['documents'])}개" if record else
                             "공문 텍스트나 캡처를 붙여넣으세요. 원본은 이 PC에 먼저 저장됩니다.")
        duplicates = self._duplicates() if ready else []
        self.duplicate_notice.setText(f"공문번호·발신처·시행일이 일치하는 기존 업무 {len(duplicates)}건")
        self.duplicate_notice.setVisible(bool(duplicates))
        self.duplicate_link.setVisible(bool(duplicates))
        for i, proposal in enumerate(record["proposals"] if record else []):
            if proposal.get("approved"):
                continue
            pos = proposal.get("position", i)
            status = {"explicit":"원문 명시", "inferred":"추정", "unreadable":"판독 불가", "none":"기한 없음"}[proposal["date_status"]]
            due = proposal["due_date"]
            if pos in self.confirmed:
                due, status = self.confirmed[pos], "사용자 확인"
            detail_lines = [proposal["title"], f"{due or '—'}  ·  {status}    {proposal['date_evidence'] or ''}"]
            if proposal.get("due_time"):
                detail_lines.append("마감 시각 "+proposal["due_time"]+" · "+(proposal.get("due_time_evidence") or "원본 확인 필요"))
            if proposal.get("condition"):
                detail_lines.append("조건 · "+proposal["condition"])
            if proposal.get("category"):
                state = "본문 일치" if proposal.get("category_grounded") else "캡처 원본 확인 필요"
                detail_lines.append(f"분류 제안 · {proposal['category']} · {state}\n{proposal['category_evidence']}")
            if proposal.get("details_need_review") and not (proposal.get("due_time") or proposal.get("condition")):
                detail_lines.append("본문에서 시각·조건을 확인할 수 없어 제외했습니다.")
            item = QListWidgetItem("\n".join(detail_lines))
            item.setData(Qt.ItemDataRole.UserRole, (pos, proposal["date_status"], due))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.results.addItem(item)
        self.analyze_button.setVisible(pending)
        self.analyze_button.setEnabled((record is not None or bool(self.typed.text().strip()))
                                       and self.cancel is None and session_block_reason() is None)
        self.cancel_button.setVisible(self.cancel is not None)
        self.cancel_button.setEnabled(self.cancel is not None and not self.cancel.is_set())
        self.manual.setEnabled(self.cancel is None)
        self.approve_button.setVisible(ready and self.results.count() > 0)
        self.check_date.setVisible(ready and self.results.count() > 0)
        if ready:
            self.message.setText(record["no_action_required"] or "날짜와 분류 근거를 확인하고 등록할 업무를 선택하세요.")
        else:
            categories = ", 기존 분류 이름" if self.store.ai_categories() else ""
            self.message.setText(session_block_reason() or
                                 f"공식 Claude Code 구독 CLI로 선택한 원본, 메모{categories}를 전송합니다.")

    def save_memo(self):
        if self.source_id and not self.memo.isReadOnly() and not self.cancel:
            record = self.store.source(self.source_id)
            if record and record["memo"] != self.memo.text():
                self.store.set_source_memo(self.source_id, self.memo.text())

    def can_capture_voice(self):
        return self.isVisible() and self.cancel is None and not self.memo.isReadOnly()

    def receive_voice(self, text):
        self.add(text=text)

    def add(self, text="", images=(), documents=()):
        if self.cancel:
            return
        try:
            record = self.store.source(self.source_id) if self.source_id else None
            if record and record["state"] != "pending":
                raise ValueError("현재 자료 검토를 마친 뒤 새 빠른 입력에서 추가하세요.")
            if self.source_id:
                if not self.store.append_source(self.source_id, text, images, documents=documents):
                    raise ValueError("자료가 변경되었습니다. 다시 여세요.")
            else:
                self.source_id = self.store.create_source(text, images, self.memo.text(), documents=documents)
            self.reload()
            self.updated.emit()
            return True
        except (OSError, ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))

    def paste(self):
        mime = QApplication.clipboard().mimeData()
        if self.typed.hasFocus() and mime.hasText() and not mime.hasImage():
            self.typed.insert(mime.text())
        elif self.memo.hasFocus() and mime.hasText() and not mime.hasImage():
            self.memo.insert(mime.text())
        elif mime.hasImage():
            data = QByteArray()
            buffer = QBuffer(data)
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            if QApplication.clipboard().image().save(buffer, "PNG"):
                self.add(images=[("image/png", bytes(data))])
        elif mime.hasText():
            self.add(text=mime.text())

    def attach(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "원본 선택", "", "공문과 캡처 (*.pdf *.hwpx *.hwp *.docx *.xlsx *.txt *.tsv *.png *.jpg *.jpeg)")
        for path in map(Path, paths):
            try:
                if path.suffix.lower() not in (".png", ".jpg", ".jpeg"):
                    from .documents import read_document
                    document = read_document(path)
                    self.add(documents=[document])
                    self.message.setText(document["detail"])
                    continue
                if path.stat().st_size > 5 * 1024 * 1024:
                    raise ValueError("파일당 5 MiB까지 추가할 수 있습니다.")
                data = path.read_bytes()
                if path.suffix.lower() in (".txt", ".tsv"):
                    self.add(text=data.decode("utf-8-sig"))
                elif not QImage.fromData(data).isNull():
                    self.add(images=[("image/png" if path.suffix.lower() == ".png" else "image/jpeg", data)])
                else:
                    raise ValueError("이미지를 읽을 수 없습니다.")
            except (ValueError, OSError) as exc:
                self.message.setText(str(exc))
                break

    def undo_registration(self):
        from .operations import undo_auto
        if QMessageBox.question(self,"자동 등록 취소","방금 자동으로 등록된 업무를 취소하고 확인함으로 돌려보낼까요?") == QMessageBox.Yes:
            try:
                undo_auto(self.store, self.source_id)
                self.reload()
                self.updated.emit()
            except ValueError as exc:
                self.message.setText(str(exc))

    def dismiss(self):
        if self.source_id and not self.cancel and QMessageBox.question(self, "처리 제외", "이 자료를 처리 대기열에서 제외할까요?") == QMessageBox.Yes:
            self.store.dismiss_source(self.source_id)
            self.updated.emit()
            self.accept()

    def inspect(self, *, selected_positions=None):
        from .qt_details import source_view
        from .operations import confirm_key, matches, link_source
        from PySide6.QtWidgets import QComboBox
        record = self.store.source(self.source_id)
        if not record:
            return
        dialog = QDialog(self)
        dialog.resize(630, 600)
        dialog.setWindowTitle("원본·공문 정보")
        layout = QVBoxLayout(dialog)
        layout.addWidget(source_view(record), 1)
        key = self.store._connection.execute("SELECT number,sender,issued FROM source_document_keys WHERE request_id=?", (self.source_id,)).fetchone()
        fields = QFormLayout()
        inputs = []
        for idx, (title, name) in enumerate((("공문번호","number"),("발신처","sender"),("시행일","issued"))):
            field = QLineEdit(key[idx] if key else record.get("suggested_" + name) or "")
            fields.addRow(title, field)
            inputs.append(field)
        layout.addLayout(fields)
        choices = QComboBox()
        def refresh_matches():
            choices.clear()
            linked = {r["id"]: r for r in matches(self.store, self.source_id)}
            for task in sorted(self.store.tasks(), key=lambda t: t["id"] not in linked):
                choices.addItem(("공문 일치 · " if task["id"] in linked else "") + task["title"], task["id"])
                if match := linked.get(task["id"]):
                    choices.setItemData(choices.count() - 1, f"{match['reason']} · 연결된 원본 #{match['source_id']}", Qt.ToolTipRole)
        def save_key():
            try:
                confirm_key(self.store, self.source_id, *(field.text() for field in inputs))
                refresh_matches()
            except ValueError as exc:
                QMessageBox.information(dialog, "공문 정보", str(exc))
        layout.addWidget(button("공문 정보 확인", save_key))
        refresh_matches()
        choices.setAccessibleName("연결할 기존 업무")
        layout.addWidget(choices)
        proposal_choice = QComboBox()
        proposal_choice.setAccessibleName("연결할 제안")
        proposals = [proposal for proposal in record["proposals"] if not proposal["approved"] and
                     (selected_positions is None or proposal["position"] in selected_positions)]
        if len(proposals) > 1:
            proposal_choice.addItem("연결할 제안을 선택하세요", None)
        for proposal in proposals:
            proposal_choice.addItem(proposal["title"], proposal["position"])
        if record["proposals"]:
            layout.addWidget(proposal_choice)

        def link():
            task = choices.currentData()
            position = proposal_choice.currentData()
            if task is None or (record["proposals"] and position is None):
                return
            prompt = (f"‘{proposal_choice.currentText()}’ 제안의 원본을 ‘{choices.currentText()}’ 업무에 연결할까요?"
                      if position is not None else f"‘{choices.currentText()}’ 업무에 이 원본을 연결할까요?")
            if QMessageBox.question(dialog, "원본 연결", prompt, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            try:
                link_source(self.store, self.source_id, task, position)
            except ValueError as exc:
                QMessageBox.information(dialog,"원본 연결",str(exc))
                return
            self.updated.emit()
            dialog.accept()
            self.reload()
            if self.store.source(self.source_id)["state"] == "approved":
                self.accept()
        connect_source = button("선택 업무에 원본 연결", link)

        def sync_link():
            connect_source.setEnabled(record["state"] in ("ready", "pending") and choices.currentData() is not None and
                                      (not record["proposals"] or proposal_choice.currentData() is not None))

        choices.currentIndexChanged.connect(sync_link)
        proposal_choice.currentIndexChanged.connect(sync_link)
        sync_link()
        layout.addWidget(connect_source)
        dialog.exec()

    def start(self):
        if self.cancel or not self.commit_typed() or not self.source_id:
            return
        self.save_memo()
        record = self.store.source(self.source_id)
        if record and record["has_receipt"]:
            replay = self.store.replay_receipt(self.source_id)
            if replay == "applied":
                if session_block_reason() is None:
                    from .operations import apply_auto
                    apply_auto(self.store, self.source_id)
                self.reload()
                self.updated.emit()
                return
            if replay == "rejected":
                disable_ai_for_session("invalid_response")
                self.reload()
                return
        if not record or record["state"] != "pending":
            return
        if session_block_reason():
            self.reload()
            return
        if self.store.get_setting("ai_engine", "claude").lower() == "codex":
            self.message.setText("Codex 도구 차단 검증이 필요합니다. 직접 등록하거나 설정에서 Claude를 선택하세요.")
            return
        materials = [value for value in (record["input"], *(d["extracted_text"] for d in record["documents"])) if value.strip()]
        if not materials and not record["images"] and not record["memo"].strip():
            self.message.setText("읽을 수 있는 본문이 없습니다. 필요한 부분을 캡처해 추가하세요.")
            return
        body = build_source_prompt(record["memo"], materials, self.store.ai_categories())
        self.cancel = threading.Event()
        attempt = self.attempt = _AnalysisAttempt(self.source_id, record["revision"],
                                                  int(self.store.get_setting("ai_review_mode", "0")), self.cancel)
        self.analyze_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.cancel_button.show()
        self.manual.setEnabled(False)
        self.dismiss_button.setEnabled(False)
        self.typed.setReadOnly(True)
        self.memo.setReadOnly(True)
        self.message.setText("원본을 저장했습니다. 구독과 도구 차단 상태를 확인한 뒤 분석합니다.")

        def run():
            try:
                from .claude import analyze_receipt
                raw = (self.engine or analyze_receipt)(body, record["images"], cancel=attempt.cancel)
                message = None
            except (ClaudeError, ValueError) as error:
                raw, message = None, str(error)
            except Exception:
                raw, message = None, "분석을 완료하지 못했습니다. 원본은 자료함에 보관했습니다."
            try:
                self.finished_analysis.emit(attempt, raw, message)
            except RuntimeError:
                pass  # Closing the application can destroy the dialog before the worker returns.

        threading.Thread(target=run, daemon=True).start()

    def cancel_analysis(self):
        if self.cancel is not None:
            self.cancel.set()
            self.cancel_button.setEnabled(False)
            self.message.setText("분석을 취소하고 있습니다.")

    def receive(self, attempt, raw, error):
        if self.attempt is not attempt:
            return
        self.attempt = None
        self.cancel = None
        if attempt.cancel.is_set():
            self.reload()
            self.message.setText("분석을 취소했습니다. 원본은 미처리 자료함에 남아 있습니다.")
            return
        try:
            if error:
                self.store.mark_analysis_failed(attempt.source_id, attempt.revision)
                self.reload()
                self.message.setText(error)
                return
            source = attempt.source_id
            review_mode = attempt.review_mode if session_block_reason() is None else 0
            if not self.store.save_receipt(source, raw, expected_revision=attempt.revision, review_mode=review_mode):
                raise ValueError("원본이 변경되어 응답을 적용할 수 없습니다.")
            replay = self.store.replay_receipt(source)
            if replay != "applied":
                if replay == "rejected":
                    disable_ai_for_session("invalid_response")
                raise ValueError(session_block_reason() or "원본이 변경되어 응답을 적용할 수 없습니다.")
            from .operations import apply_auto
            added = apply_auto(self.store, source)
            self.reload()
            if added:
                self.message.setText(f"자동 등록 {added}건 · 설정에서 취소할 수 있습니다.")
            self.updated.emit()
        except (ValueError, RuntimeError, DatabaseError) as exc:
            self.reload()
            self.message.setText(str(exc))

    def edit_date(self, *args):
        item = self.results.currentItem()
        if not item:
            return
        from datetime import date
        from PySide6.QtWidgets import QInputDialog
        pos, _, due = item.data(Qt.ItemDataRole.UserRole)
        value, ok = QInputDialog.getText(self, "날짜 확인", "마감일 (YYYY-MM-DD, 기한이 없으면 비워 두세요)", text=due or "")
        if ok:
            try:
                self.confirmed[pos] = date.fromisoformat(value.strip()).isoformat() if value.strip() else None
                selected = {self.results.item(i).data(Qt.ItemDataRole.UserRole)[0]
                            for i in range(self.results.count()) if self.results.item(i).checkState() == Qt.CheckState.Checked}
                self.reload()
                for i in range(self.results.count()):
                    row = self.results.item(i)
                    if row.data(Qt.ItemDataRole.UserRole)[0] in selected:
                        row.setCheckState(Qt.CheckState.Checked)
            except ValueError:
                self.message.setText("날짜 형식을 확인하세요.")

    def approve(self):
        checked = [self.results.item(i) for i in range(self.results.count())
                   if self.results.item(i).checkState() == Qt.CheckState.Checked]
        indices = []
        for item in checked:
            pos, status, _ = item.data(Qt.ItemDataRole.UserRole)
            if status in ("inferred", "unreadable") and pos not in self.confirmed:
                self.results.setCurrentItem(item)
                self.message.setText("추정되거나 읽을 수 없는 날짜를 먼저 확인하세요.")
                return
            indices.append(pos)
        if not indices:
            return
        if not self._confirm_registration("\n\n".join(i.text() for i in checked), selected_positions=tuple(indices)):
            return
        details = {}
        categories = {}
        proposals = self.store.source(self.source_id)["proposals"]
        for pos in indices:
            proposal = proposals[pos]
            if proposal.get("due_time") or proposal.get("condition") or proposal.get("category"):
                accepted = self.review_details(proposal, self.confirmed.get(pos,proposal["due_date"]))
                if accepted is None:
                    return
                due_time, condition, category = accepted
                if proposal.get("due_time") or proposal.get("condition"):
                    details[pos] = (due_time, condition)
                if proposal.get("category"):
                    categories[pos] = category
        try:
            count = self.store.approve(self.source_id, indices, self.confirmed,
                                       confirmed_details=details, confirmed_categories=categories)
        except ValueError as error:
            self.message.setText(str(error))
            return
        self.updated.emit()
        self.reload()
        self.message.setText(f"{count}건을 등록했습니다.")
        if self.store.source(self.source_id)["state"] != "ready":
            self.accept()

    def _duplicates(self):
        from .operations import matches

        return matches(self.store, self.source_id) if self.source_id else []

    def _confirm_registration(self, text, *, selected_positions, ordinary_confirmation=True):
        duplicates = self._duplicates()
        if not duplicates:
            return not ordinary_confirmation or QMessageBox.question(
                self, "선택 업무 등록", text, QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            ) == QMessageBox.Yes
        dialog = QMessageBox(self)
        dialog.setWindowTitle("공문 중복 후보 확인")
        dialog.setTextFormat(Qt.PlainText)
        shown = "\n".join(f"• {candidate['title']}" for candidate in duplicates[:5])
        dialog.setText(f"공문번호·발신처·시행일이 일치하는 기존 업무 {len(duplicates)}건\n{shown}")
        dialog.setInformativeText(text)
        link = dialog.addButton("기존 업무에 연결…", QMessageBox.ActionRole)
        create = dialog.addButton("새 업무로 등록", QMessageBox.AcceptRole)
        back = dialog.addButton("돌아가기", QMessageBox.RejectRole)
        dialog.setDefaultButton(back)
        dialog.exec()
        if dialog.clickedButton() is link:
            self.inspect(selected_positions=selected_positions)
        return dialog.clickedButton() is create

    def review_details(self, proposal, reviewed_day):
        from PySide6.QtWidgets import QDialogButtonBox
        dialog = QDialog(self)
        if proposal.get("category"):
            dialog.setWindowTitle("마감 시각·조건·분류 확인" if proposal.get("due_time") or proposal.get("condition")
                                  else "업무 분류 확인")
        else:
            dialog.setWindowTitle("마감 시각·조건 확인")
        layout = QVBoxLayout(dialog)
        layout.addWidget(heading("등록할 근거 선택"))
        title = QLabel()
        title.setTextFormat(Qt.PlainText)
        title.setText(proposal["title"])
        layout.addWidget(title)
        clock = QCheckBox()
        condition = QCheckBox()
        category = QCheckBox()
        if proposal.get("due_time"):
            clock.setText("시각 "+proposal["due_time"]+" 사용")
            clock.setEnabled(reviewed_day is not None and reviewed_day == proposal["due_date"])
            layout.addWidget(clock)
            explanation = QLabel()
            explanation.setWordWrap(True)
            explanation.setTextFormat(Qt.PlainText)
            explanation.setText((proposal.get("due_time_evidence") or "")+"  ·  "+
                ("본문 일치" if proposal["time_grounded"] else "캡처 원본 확인 필요") if clock.isEnabled()
                else "날짜를 변경했으므로 시각은 업무 상세에서 새로 지정하세요.")
            layout.addWidget(explanation)
        if proposal.get("condition"):
            condition.setText("마감 조건 사용")
            layout.addWidget(condition)
            quote = QLabel()
            quote.setTextFormat(Qt.PlainText)
            quote.setWordWrap(True)
            quote.setText(proposal["condition"]+"  ·  "+("본문 일치" if proposal["condition_grounded"] else "캡처 원본 확인 필요"))
            layout.addWidget(quote)
        if proposal.get("category"):
            category.setText(f"분류 {proposal['category']} 사용")
            category.setEnabled(proposal["category"] in self.store.ai_categories())
            layout.addWidget(category)
            quote = QLabel()
            quote.setTextFormat(Qt.PlainText)
            quote.setWordWrap(True)
            state = "본문 일치" if proposal.get("category_grounded") else "캡처 원본 확인 필요"
            quote.setText(f"{proposal['category_evidence']}  ·  {state}" if category.isEnabled()
                          else "기존 분류 목록이 바뀌어 이 분류는 제외됩니다.")
            layout.addWidget(quote)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("선택한 정보로 등록")
        buttons.button(QDialogButtonBox.Cancel).setText("돌아가기")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec()==QDialog.Accepted:
            return (proposal.get("due_time") if clock.isChecked() else None,
                    proposal.get("condition") if condition.isChecked() else None,
                    proposal.get("category") if category.isChecked() else None)
        return None

    def manual_task(self):
        if self.cancel or not self.commit_typed():
            return
        item = self.results.currentItem()
        pos = item.data(Qt.ItemDataRole.UserRole)[0] if item else None
        proposal = self.store.source(self.source_id)["proposals"][pos] if pos is not None else {}
        fields = manual_fields(self, proposal.get("title",""), self.confirmed.get(pos,
            proposal.get("due_date") if proposal.get("date_status") == "explicit" else None))
        if fields:
            title, due = fields
            if self.source_id:
                if not self._confirm_registration("\n".join(filter(None, (title, due))),
                                                  selected_positions=(pos,) if pos is not None else (),
                                                  ordinary_confirmation=False):
                    return
                try:
                    added = self.store.register_source_manually(self.source_id, title, due, position=pos)
                except ValueError as exc:
                    self.message.setText(str(exc))
                    return
                if not added:
                    self.message.setText("등록할 제안을 선택하세요.")
                    return
            else:
                self.store.add_manual(title, due)
            self.updated.emit()
            self.accept()

    def reject(self):
        if self.cancel:
            self.cancel_analysis()
            return
        if self.commit_typed():
            self.save_memo()
            super().reject()
