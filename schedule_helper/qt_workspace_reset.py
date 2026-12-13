"""Native reset confirmation with an app-owned Korean path disclosure."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

from . import theme
from .qt_common import set_shown


class WorkspaceResetDialog(QDialog):
    COUNT_LABELS = (("tasks", "업무"), ("sources", "원본 자료"), ("attachments", "보관 첨부"), ("history_imports", "업무일지"),
                    ("academic_events", "학사 일정"), ("annual_records", "연간 관측"), ("recurrences", "반복 규칙"),
                    ("habits", "업무 습관"), ("conversations", "대화"), ("history", "업무 이력"))

    def __init__(self, parent, summary, workspace, backup_folder, counts=None):
        super().__init__(parent)
        self.setWindowTitle("업무 데이터 초기화 확인")
        available = self.screen().availableGeometry().width()
        self.setFixedWidth(min(560, available - 40))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        self.warning = QLabel("되돌릴 수 없는 작업입니다")
        self.warning.setObjectName("reset.warning")
        theme.styled(self.warning, "color:@danger_ink@;font-size:13pt;font-weight:700;")
        layout.addWidget(self.warning)
        self.count_table = QLabel()
        self.count_table.setObjectName("reset.counts")
        self.count_table.setAccessibleName("지울 항목 건수")
        self.count_table.setTextFormat(Qt.TextFormat.PlainText)
        if counts:
            self.count_table.setText("   ".join(f"{label} {counts.get(key, 0)}건" for key, label in self.COUNT_LABELS if key in counts))
        self.count_table.setWordWrap(True)
        set_shown(self.count_table, bool(counts))
        layout.addWidget(self.count_table)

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

        self.path_details = QPlainTextEdit(f"작업공간 · {workspace}\n복원 사본 폴더 · {backup_folder}")
        self.path_details.setAccessibleName("작업공간과 복원 사본 경로")
        self.path_details.setReadOnly(True)
        self.path_details.setTabChangesFocus(True)
        self.path_details.setFixedHeight(100)
        self.path_details.hide()
        layout.addWidget(self.path_details)

        self.skip_backup = QCheckBox("복원 사본도 만들지 않기")
        self.skip_backup.setObjectName("reset.skipBackup")
        self.skip_backup.setToolTip("고르면 백업 폴더에 복원 사본을 남기지 않습니다. 한 번 더 확인합니다.")
        layout.addWidget(self.skip_backup)

        self.path_toggle = QPushButton("경로 자세히 보기")
        self.path_toggle.setCheckable(True)
        self.path_toggle.setAutoDefault(False)
        self.path_toggle.toggled.connect(self._show_paths)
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

    def _show_paths(self, shown):
        self.path_details.setVisible(shown)
        self.layout().activate()
        self.adjustSize()
