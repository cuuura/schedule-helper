"""Review a saved work log side by side with the standard tab-separated form and import the reviewed rows."""

from sqlite3 import DatabaseError

from PySide6.QtCore import QIODevice, QSaveFile, Qt, Slot
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from .planning import parse_annual_tsv

HEADER = ("업무명", "관측일", "구분", "기준 학사일정")



class HistoricalDraftDialog(QDialog):
    def __init__(self, planning, item, parent=None):
        super().__init__(parent)
        self.planning = planning
        self.item = item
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

        self.notice = QLabel("원문과 표준 양식을 대조해 검토한 행만 가져오세요. 이 화면은 자료를 외부로 보내지 않습니다.")
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        self.notice.setWordWrap(True)
        self.notice.setObjectName("muted")
        layout.addWidget(self.notice)
        actions = QHBoxLayout()
        self.save = self._button("초안 저장", self.save_draft)
        self.apply = self._button("검토한 행 가져오기", self.apply_draft, primary=True)
        self.close_button = self._button("닫기", self.reject)
        for control in (self.save, self.apply):
            actions.addWidget(control)
        actions.addStretch()
        actions.addWidget(self.close_button)
        layout.addLayout(actions)

    @staticmethod
    def _button(text, action, *, primary=False):
        widget = QPushButton(text)
        widget.setProperty("primary", primary)
        widget.clicked.connect(action)
        return widget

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
        if self._unsaved_rows():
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
        super().reject()
