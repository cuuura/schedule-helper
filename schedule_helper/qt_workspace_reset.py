"""Native reset confirmation with an app-owned Korean path disclosure."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout


class WorkspaceResetDialog(QDialog):
    def __init__(self, parent, summary, workspace, backup_folder):
        super().__init__(parent)
        self.setWindowTitle("업무 데이터 초기화 확인")
        available = self.screen().availableGeometry().width()
        self.setFixedWidth(min(560, available - 40))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        width = min(440, available // 2)
        for path in (workspace, backup_folder):
            summary = summary.replace(path, self.fontMetrics().elidedText(path, Qt.TextElideMode.ElideMiddle, width))
        self.scope = QLabel(summary)
        self.scope.setTextFormat(Qt.TextFormat.PlainText)
        self.scope.setWordWrap(True)
        layout.addWidget(self.scope)

        self.exit_notice = QLabel("초기화를 마치면 앱이 종료됩니다. 다시 열어 사용하세요.")
        self.exit_notice.setWordWrap(True)
        layout.addWidget(self.exit_notice)

        self.path_details = QPlainTextEdit(f"작업공간 · {workspace}\n복구 사본 폴더 · {backup_folder}")
        self.path_details.setAccessibleName("작업공간과 복구 사본 경로")
        self.path_details.setReadOnly(True)
        self.path_details.setTabChangesFocus(True)
        self.path_details.setFixedHeight(100)
        self.path_details.hide()
        layout.addWidget(self.path_details)

        self.path_toggle = QPushButton("경로 자세히 보기")
        self.path_toggle.setAccessibleDescription("작업공간과 복구 사본 경로를 표시합니다.")
        self.path_toggle.setAutoDefault(False)
        self.path_toggle.clicked.connect(self._toggle_paths)
        layout.addWidget(self.path_toggle, alignment=Qt.AlignmentFlag.AlignLeft)

        actions = QDialogButtonBox()
        self.approve_button = actions.addButton("업무 데이터 초기화", QDialogButtonBox.ButtonRole.AcceptRole)
        self.approve_button.setAutoDefault(False)
        self.cancel_button = actions.addButton("취소", QDialogButtonBox.ButtonRole.RejectRole)
        self.cancel_button.setDefault(True)
        self.cancel_button.setFocus()
        actions.accepted.connect(self.accept)
        actions.rejected.connect(self.reject)
        layout.addWidget(actions)

    def _toggle_paths(self):
        shown = not self.path_details.isVisible()
        self.path_details.setVisible(shown)
        self.path_toggle.setAccessibleDescription(
            "작업공간과 복구 사본 경로를 숨깁니다." if shown else "작업공간과 복구 사본 경로를 표시합니다."
        )
        self.layout().activate()
        self.adjustSize()
