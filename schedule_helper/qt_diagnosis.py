"""버전·저장소 진단 창: 한 번에 복사할 수 있는 점검 결과. 무결성 검사는 별도 스레드에서 돌려 화면이 멈추지 않는다."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from threading import Thread

from . import app_paths

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

CHECKING = "확인 중…"
UPDATE_NOTE = ("업데이트는 Windows 설치 EXE를 다시 실행하면 적용되며 업무 데이터(data·backups·logs 폴더)는 앱 폴더에 그대로 유지됩니다. "
               "포터블은 폴더째 옮기면 업무 데이터도 함께 옮겨지고, 새 ZIP을 다른 폴더에 풀면 그 폴더에서 새로 시작합니다"
               "(이전 폴더의 data 폴더를 새 폴더로 복사하면 이어 쓸 수 있습니다). 새 폴더에서는 ‘PC 켤 때 자동 실행’을 다시 켜세요.")


def ocr_line(languages) -> str:
    """The capture-OCR state with the language data the app needs (Korean)."""
    if not languages:
        return "Tesseract OCR이 설치되어 있지 않습니다. 한국어(kor) 언어 데이터를 포함해 설치하세요."
    text = "설치 언어 · " + ", ".join(languages)
    if "한국어" not in languages:
        text += " · 한국어(kor) 언어 데이터가 없어 한국어 캡처를 읽지 못합니다."
    return text


def integrity_report(path) -> str:
    """Quick structure check on its own read-only connection (safe to run off the GUI thread)."""
    try:
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=5)) as connection:
            return str(connection.execute("PRAGMA quick_check").fetchone()[0])
    except sqlite3.Error as error:
        return f"실패 · {error}"


class DiagnosisDialog(QDialog):
    checked = Signal(str)

    def __init__(self, parent, lines, store_path):
        super().__init__(parent)
        self.setWindowTitle("버전·저장소 진단")
        self.resize(640, 480)
        self._lines = list(lines)
        self._integrity = CHECKING
        layout = QVBoxLayout(self)
        hint = QLabel("이 PC에서만 확인하며 자료를 보내지 않습니다. 문의할 때는 [진단 정보 복사]를 쓰세요.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.report = QPlainTextEdit()
        self.report.setObjectName("diagnosis.report")
        self.report.setAccessibleName("진단 결과")
        self.report.setReadOnly(True)
        layout.addWidget(self.report, 1)
        self.feedback = QLabel()
        layout.addWidget(self.feedback)
        buttons = QDialogButtonBox()
        self.copy_button = QPushButton("진단 정보 복사")
        self.copy_button.setObjectName("diagnosis.copy")
        self.copy_button.clicked.connect(self.copy)
        buttons.addButton(self.copy_button, QDialogButtonBox.ButtonRole.ActionRole)
        self.open_data_button = QPushButton("데이터 폴더 열기")
        self.open_data_button.setObjectName("diagnosis.openData")
        self.open_data_button.clicked.connect(lambda: self.open_folder(app_paths.layout().data))
        buttons.addButton(self.open_data_button, QDialogButtonBox.ButtonRole.ActionRole)
        self.open_logs_button = QPushButton("기록 폴더 열기")
        self.open_logs_button.setObjectName("diagnosis.openLogs")
        self.open_logs_button.clicked.connect(lambda: self.open_folder(app_paths.layout().logs))
        buttons.addButton(self.open_logs_button, QDialogButtonBox.ButtonRole.ActionRole)
        close = buttons.addButton("닫기", QDialogButtonBox.ButtonRole.RejectRole)
        close.clicked.connect(self.reject)
        layout.addWidget(buttons)
        self.checked.connect(self._show_integrity, Qt.ConnectionType.QueuedConnection)
        self._render()
        Thread(target=lambda: self._finish(store_path), name="ScheduleHelper integrity check", daemon=True).start()

    def _finish(self, path):
        result = integrity_report(path)
        try:
            self.checked.emit(result)
        except RuntimeError:  # the dialog was closed and deleted meanwhile
            pass

    def _show_integrity(self, result):
        self._integrity = result
        self._render()

    def text(self) -> str:
        return "\n\n".join([*self._lines, f"SQLite 검사  {self._integrity}"])

    def _render(self):
        self.report.setPlainText(self.text())

    def open_folder(self, folder):
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            self.feedback.setText(f"폴더를 열지 못했습니다. {folder}")

    def copy(self):
        QApplication.clipboard().setText(self.text())
        self.feedback.setText("진단 정보를 복사했습니다.")
