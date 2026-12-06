"""설정 › 백업·복구 (docs/ux/settings-nav/README.md sections 4, 5, 9): automatic backup, manual backup and restore.

Manual backup and restore run through ``BackupJob`` like the automatic daily backup and share the workspace's
``BackupGuard``: while one job runs a second request only shows ``BUSY_MESSAGE`` and changes nothing.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from sqlite3 import Error as DatabaseError

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from .backup_guard import BUSY_MESSAGE, BackupGuard
from .planning import KST, PlanningStore


def backup_status_text(moment: datetime | None, now: datetime) -> str:
    """The one-line status of the category: the real time of the latest backup file, or 백업 없음."""
    if moment is None:
        return "백업 없음"
    moment, now = moment.astimezone(KST), now.astimezone(KST)
    if moment.date() == now.date():
        return f"오늘 {moment:%H:%M}"
    return f"{moment.month}월 {moment.day}일"


def _button(title, action, name):
    button = QPushButton(title)
    button.setObjectName(name)
    button.clicked.connect(lambda *_: action())
    return button


def _row(*controls):
    layout = QHBoxLayout()
    for control in controls:
        layout.addWidget(control)
    layout.addStretch()
    return layout


def _card(title):
    card = QGroupBox(title)
    card.setObjectName("settingsCard")
    return card, QVBoxLayout(card)


def _note(text, name=None):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setObjectName(name or "muted")
    return label


class BackupSettings(QWidget):
    def __init__(self, store, guard: BackupGuard, changed, parent=None, *, adopt_restored=None):
        super().__init__(parent)
        self.store = store
        self.planning = PlanningStore(store)
        self.guard = guard
        self.changed = changed
        self.adopt_restored = adopt_restored
        self._snapshot_job = None
        layout = QVBoxLayout(self)

        card, box = _card("자동 백업")
        self.automatic = QComboBox()
        self.automatic.setObjectName("backup.automatic")
        self.automatic.setAccessibleName("자동 백업")
        self.automatic.addItem("자동 백업 사용", "on")
        self.automatic.addItem("자동 백업 중단", "off")
        self.automatic.setCurrentIndex(1 if store.get_setting("automatic_backup") == "off" else 0)
        self.automatic.currentIndexChanged.connect(
            lambda *_: self._run(lambda: store.set_setting("automatic_backup", self.automatic.currentData())))
        box.addLayout(_row(self.automatic,
                           _button("오늘 자동 백업", lambda: self._backup_job(
                               lambda planning: planning.daily_backup(), "오늘 자동 백업을 확인했습니다."),
                               "backup.todayBackup")))
        self.extra_backup_label = QLabel()
        self.extra_backup_label.setObjectName("backup.extraLabel")
        self.extra_backup_label.setTextFormat(Qt.PlainText)
        self.extra_backup_label.setWordWrap(True)
        box.addWidget(self.extra_backup_label)
        box.addLayout(_row(_button("추가 자동 백업 폴더…", self._choose_extra_backup, "backup.extraChoose"),
                           _button("추가 대상 해제", lambda: self._save_extra_backup(None), "backup.extraClear")))
        box.addWidget(_note("자동 백업은 기본 30일입니다. 장치가 분리되거나 백업이 실패하면 정리가 지연될 수 있습니다."))
        layout.addWidget(card)

        card, box = _card("백업 저장과 복원")
        box.addLayout(_row(_button("백업 저장…", self._backup, "backup.save"),
                           _button("새 파일로 복원…", self._restore_db, "backup.restore")))
        box.addWidget(_note("복원은 새 파일로 저장하며, 현재 업무는 바뀌지 않습니다."))
        layout.addWidget(card)

        card, box = _card("새 자료 보관 방식")
        self.retention = QComboBox()
        self.retention.setObjectName("backup.retention")
        self.retention.setAccessibleName("새 자료 보관 방식")
        self.retention.addItem("원본 복사 보관", "all")
        self.retention.addItem("원본 파일 경로 연결", "path")
        self.retention.addItem("추출 결과만", "extracted")
        self.retention.setCurrentIndex(max(0, self.retention.findData(store.get_setting("source_retention"))))
        self.retention.currentIndexChanged.connect(
            lambda *_: self._run(lambda: store.set_setting("source_retention", self.retention.currentData()),
                                 "선택한 방식은 다음에 접수하는 원본부터 적용합니다."))
        box.addWidget(self.retention)
        layout.addWidget(card)

        self.feedback = QLabel()
        self.feedback.setObjectName("backup.feedback")
        self.feedback.setAccessibleName("백업·복구 결과")
        self.feedback.setWordWrap(True)
        self.feedback.setTextFormat(Qt.PlainText)
        layout.addWidget(self.feedback)
        layout.addStretch()
        self._show_extra_label()

    def status_summary(self, now: datetime | None = None) -> str:
        return backup_status_text(self.planning.latest_backup_at(), now or datetime.now(KST))

    def _show_extra_label(self):
        self.extra_backup_label.setText(self.store.get_setting("additional_backup_root") or "추가 자동 백업 폴더 없음")

    def _run(self, action, message="저장했습니다."):
        try:
            action()
        except (ValueError, OSError, DatabaseError) as exc:
            self.feedback.setText(str(exc))
            return
        self.feedback.setText(message)
        self.changed()

    def _busy(self) -> bool:
        if self.guard.busy:
            self.feedback.setText(BUSY_MESSAGE)
        return self.guard.busy

    def _confirm(self, title, message):
        return QMessageBox.question(self, title, message, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def _backup(self):
        if self._busy():
            return
        path, _ = QFileDialog.getSaveFileName(self, "새 백업 파일 저장", "schedule-backup.sqlite3", "SQLite (*.sqlite3)")
        if path:
            self._backup_job(lambda planning: planning.backup(path), f"백업 파일을 저장했습니다. {path}")

    def _choose_extra_backup(self):
        root = self.store.get_setting("additional_backup_root") or ""
        path = QFileDialog.getExistingDirectory(self, "추가 자동 백업 폴더 선택", root)
        if path:
            self._save_extra_backup(path)

    def _save_extra_backup(self, path):
        self._run(lambda: self.planning.set_additional_backup(path))
        self._show_extra_label()

    def _backup_job(self, action, message, *, success=None):
        from .qt_backups import BackupJob

        if not self.guard.acquire("manual"):
            self.feedback.setText(BUSY_MESSAGE)
            return
        self.feedback.setText("백업 파일을 검사하고 있습니다.")
        try:
            job = self._snapshot_job = BackupJob(self)
        except Exception:
            self._snapshot_job = None
            self.guard.release("manual")
            self.feedback.setText("백업 또는 복원을 시작하지 못했습니다. 다시 시도하세요.")
            return

        def finished(value, error):
            self._snapshot_job = None
            self.guard.release("manual")
            job.deleteLater()
            if self.store.closed:
                return
            if error:
                self.feedback.setText(error)
            elif success is not None:
                success(value)
            else:
                self.feedback.setText(message)
            self.changed()

        job.completed.connect(finished, Qt.QueuedConnection)
        try:
            job.start(self.store.path, action)
        except Exception:
            self._snapshot_job = None
            self.guard.release("manual")
            job.deleteLater()
            self.feedback.setText("백업 또는 복원을 시작하지 못했습니다. 다시 시도하세요.")

    def _restore_db(self):
        if self._busy():
            return
        path, _ = QFileDialog.getOpenFileName(self, "SQLite 백업 선택", "", "SQLite (*.sqlite3 *.db)")
        if not path:
            return
        destination, _ = QFileDialog.getSaveFileName(self, "새 복원 파일 선택", "schedule-restored.sqlite3", "SQLite (*.sqlite3)")
        if not destination:
            return
        if not Path(destination).suffix:
            destination += ".sqlite3"
        self._backup_job(lambda planning: planning.copy_database(path, destination), "",
                         success=self._adopt_restore_result)

    def _adopt_restore_result(self, restored):
        if self.adopt_restored is None:
            self.feedback.setText(f"복원 파일을 저장했습니다. {restored}")
            return
        adopt = self._confirm(
            "다음에 사용할 업무 DB 선택",
            "검증을 마친 복원 파일로 다음 일반 실행부터 업무를 열까요?\n"
            "지금 화면에서는 현재 업무를 계속 사용할 수 있습니다.\n\n"
            f"{restored}",
        )
        if not adopt:
            self.feedback.setText(f"복원 사본을 저장했습니다. {restored}")
            return
        try:
            self.adopt_restored(restored)
            self.feedback.setText(f"다음 일반 실행부터 복원 파일을 사용합니다. {restored}")
        except (ValueError, OSError, DatabaseError) as error:
            self.feedback.setText(f"복원 사본을 저장했습니다. 업무 DB 선택을 저장하지 못했습니다. {error}")
