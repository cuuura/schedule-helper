"""Native capture, local source recovery, and reviewed task registration."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt, Signal
from PySide6.QtGui import QImage, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)


def button(label, action, primary=False):
    widget = QPushButton(label)
    widget.setProperty("primary", primary)
    widget.clicked.connect(action)
    return widget


def heading(text):
    label = QLabel(text)
    label.setObjectName("heading")
    return label


class QuickInput(QDialog):
    finished_analysis = Signal(object, object)
    updated = Signal()

    def __init__(self, store, parent=None, source_id=None, analyze=None):
        super().__init__(parent)
        self.store = store
        self.source_id = source_id
        self.engine = analyze
        self.cancel = None
        self.attempt = None
        self.setWindowTitle("빠른 입력 · 업무 비서")
        self.resize(760, 565)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        layout.addWidget(heading("빠른 입력"))
        row = QHBoxLayout()
        row.addWidget(button("붙여넣기", self.paste))
        row.addWidget(button("파일 추가", self.attach))
        row.addStretch()
        layout.addLayout(row)
        self.sources = QLabel()
        self.sources.setWordWrap(True)
        self.sources.setObjectName("material")
        layout.addWidget(self.sources)
        self.memo = QLineEdit()
        self.memo.setPlaceholderText("이 자료에 덧붙일 메모")
        layout.addWidget(self.memo)
        self.results = QListWidget()
        self.results.itemDoubleClicked.connect(self.edit_date)
        layout.addWidget(self.results, 1)
        self.message = QLabel()
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        actions = QHBoxLayout()
        self.manual = button("직접 등록", self.manual_task)
        self.check_date = button("날짜 확인", self.edit_date)
        self.analyze_button = button("Claude로 분석", self.start, True)
        self.approve_button = button("선택 업무 등록", self.approve, True)
        for control in (self.manual, self.check_date, self.analyze_button, self.approve_button):
            actions.addWidget(control)
        layout.addLayout(actions)
        self.confirmed = {}
        self.finished_analysis.connect(self.receive)
        self.paste_key = QShortcut(QKeySequence.StandardKey.Paste, self)
        self.paste_key.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.paste_key.activated.connect(self.paste)
        self.memo.editingFinished.connect(self.save_memo)
        self.reload()

    def reload(self):
        record = self.store.source(self.source_id) if self.source_id else None
        ready = bool(record and record["state"] == "ready")
        self.results.clear()
        self.memo.setText(record.get("memo", "") if record else "")
        self.memo.setReadOnly(ready)
        self.sources.setText((record["input"][:500] or "이미지 자료") +
                             f"   ·   캡처 {len(record['images'])}장" if record else
                             "공문 텍스트나 캡처를 붙여넣으세요. 원본은 이 PC에 먼저 저장됩니다.")
        for i, proposal in enumerate(record["proposals"] if record else []):
            if proposal.get("approved"):
                continue
            pos = proposal.get("position", i)
            status = {"explicit":"원문 명시", "inferred":"추정", "unreadable":"판독 불가", "none":"기한 없음"}[proposal["date_status"]]
            due = proposal["due_date"]
            if pos in self.confirmed:
                due, status = self.confirmed[pos], "사용자 확인"
            item = QListWidgetItem(f"{proposal['title']}\n{due or '—'}  ·  {status}    {proposal['date_evidence'] or ''}")
            item.setData(Qt.ItemDataRole.UserRole, (pos, proposal["date_status"], due))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.results.addItem(item)
        self.analyze_button.setVisible(not ready)
        self.analyze_button.setEnabled(record is not None and self.cancel is None)
        self.approve_button.setVisible(ready and self.results.count() > 0)
        self.check_date.setVisible(ready and self.results.count() > 0)
        self.message.setText("날짜 근거를 확인하고 등록할 업무를 선택하세요." if ready else
                             "분석하면 선택한 원본과 메모가 공식 Claude Code 구독 CLI로 전송됩니다.")

    def save_memo(self):
        if self.source_id and not self.memo.isReadOnly() and not self.cancel:
            record = self.store.source(self.source_id)
            if record and record["memo"] != self.memo.text():
                self.store.set_source_memo(self.source_id, self.memo.text())

    def add(self, text="", images=()):
        if self.cancel:
            return
        try:
            record = self.store.source(self.source_id) if self.source_id else None
            if record and record["state"] != "pending":
                raise ValueError("현재 자료 검토를 마친 뒤 새 빠른 입력에서 추가하세요.")
            if self.source_id:
                if not self.store.append_source(self.source_id, text, images):
                    raise ValueError("자료가 변경되었습니다. 다시 여세요.")
            else:
                self.source_id = self.store.create_source(text, images, self.memo.text())
            self.reload()
            self.updated.emit()
        except (OSError, ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))

    def paste(self):
        mime = QApplication.clipboard().mimeData()
        if self.memo.hasFocus() and mime.hasText() and not mime.hasImage():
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
        paths, _ = QFileDialog.getOpenFileNames(self, "원본 선택", "", "이미지와 텍스트 (*.png *.jpg *.jpeg *.txt *.tsv)")
        for path in map(Path, paths):
            try:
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

    def start(self):
        if not self.source_id or self.cancel:
            return
        self.save_memo()
        record = self.store.source(self.source_id)
        self.attempt = (self.source_id, record["revision"])
        self.cancel = cancel = threading.Event()
        self.analyze_button.setEnabled(False)
        self.memo.setReadOnly(True)
        self.message.setText("원본을 저장했습니다. 구독과 도구 차단 상태를 확인한 뒤 분석합니다.")
        def run():
            try:
                from .claude import analyze_receipt
                raw = (self.engine or analyze_receipt)(record["input"] + "\n" + record["memo"],
                                                        record["images"], cancel=cancel)
                self.finished_analysis.emit(raw, None)
            except Exception as error:
                self.finished_analysis.emit(None, str(error))
        threading.Thread(target=run, daemon=True).start()

    def receive(self, raw, error):
        self.cancel = None
        try:
            if error:
                self.reload()
                self.message.setText(error)
                return
            source, revision = self.attempt
            if not self.store.save_receipt(source, raw, expected_revision=revision):
                raise ValueError("원본이 변경되어 응답을 적용할 수 없습니다.")
            if self.store.replay_receipt(source) != "applied":
                raise ValueError("AI 응답 형식을 확인하지 못했습니다. 원본은 자료함에 있습니다.")
            self.reload()
            self.updated.emit()
        except (ValueError, RuntimeError) as exc:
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
        if QMessageBox.question(self, "선택 업무 등록", "\n\n".join(i.text() for i in checked),
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        count = self.store.approve(self.source_id, indices, self.confirmed)
        self.updated.emit()
        self.reload()
        self.message.setText(f"{count}건을 등록했습니다.")
        if self.store.source(self.source_id)["state"] != "ready":
            self.accept()

    def manual_task(self):
        if self.cancel:
            return
        from PySide6.QtWidgets import QInputDialog
        title, ok = QInputDialog.getText(self, "직접 등록", "업무명")
        if ok and title.strip():
            if self.source_id:
                item = self.results.currentItem()
                pos = item.data(Qt.ItemDataRole.UserRole)[0] if item else None
                if not self.store.register_source_manually(self.source_id, title.strip(), position=pos):
                    self.message.setText("등록할 제안을 선택하세요.")
                    return
            else:
                self.store.add_manual(title.strip())
            self.updated.emit()
            self.accept()

    def reject(self):
        if self.cancel:
            self.cancel.set()
            self.message.setText("분석을 취소하고 있습니다.")
            return
        self.save_memo()
        super().reject()
