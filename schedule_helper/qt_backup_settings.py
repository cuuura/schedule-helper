"""설정 › 백업·복원 (docs/ux/settings-nav/README.md sections 4, 5, 9): automatic backup, manual backup and restore.

Manual backup and restore run through ``BackupJob`` like the automatic daily backup and share the workspace's
``BackupGuard``: while one job runs a second request only shows ``BUSY_MESSAGE`` and changes nothing.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from sqlite3 import Error as DatabaseError

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from .backup_guard import BUSY_MESSAGE, BackupGuard
from .display_text import korean_error
from .planning import EXTRA_BACKUP_PREFIX, KST, PlanningStore
from .qt_settings_nav import confirm_reset
from .settings_changes import SettingsChangeLog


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
    status_changed = Signal()  # the category status (latest backup time) needs redrawing

    def __init__(self, store, guard: BackupGuard, changed, parent=None, *, adopt_restored=None,
                 log: SettingsChangeLog | None = None):
        super().__init__(parent)
        self.store = store
        self.planning = PlanningStore(store)
        self.guard = guard
        self.changed = changed
        self.adopt_restored = adopt_restored
        self.log = log if log is not None else SettingsChangeLog()
        self._syncing = 0
        self._snapshot_job = None
        layout = QVBoxLayout(self)

        card, box = _card("자동 백업")
        self.automatic = QComboBox()
        self.automatic.setObjectName("backup.automatic")
        self.automatic.setAccessibleName("자동 백업")
        self.automatic.addItem("자동 백업 사용", "on")
        self.automatic.addItem("자동 백업 중단", "off")
        self.automatic.setCurrentIndex(1 if store.get_setting("automatic_backup") == "off" else 0)
        self.automatic.currentIndexChanged.connect(lambda *_: self._apply_choice(
            "자동 백업", {"automatic_backup": self.automatic.currentData()}, self._show_choices))
        box.addLayout(_row(self.automatic,
                           _button("오늘 자동 백업", lambda: self._backup_job(
                               lambda planning: planning.daily_backup(), "", success=self._today_backup_done),
                               "backup.todayBackup")))
        self.extra_backup_label = QLabel()
        self.extra_backup_label.setObjectName("backup.extraLabel")
        self.extra_backup_label.setTextFormat(Qt.PlainText)
        self.extra_backup_label.setWordWrap(True)
        box.addWidget(self.extra_backup_label)
        box.addLayout(_row(_button("추가 자동 백업 폴더…", self._choose_extra_backup, "backup.extraChoose"),
                           _button("추가 대상 해제", lambda: self._save_extra_backup(None), "backup.extraClear")))
        box.addWidget(_note("자동 백업은 하루에 한 파일이며 기본 30일 보관합니다. 같은 날 다시 백업하면 최신 상태로 바뀝니다. "
                            "장치가 분리되거나 백업이 실패하면 정리가 지연될 수 있습니다."))
        layout.addWidget(card)

        card, box = _card("백업 보관 위치")
        self.folder_label = QLabel()
        self.folder_label.setObjectName("backup.folder")
        self.folder_label.setTextFormat(Qt.PlainText)
        self.folder_label.setWordWrap(True)
        self.folder_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.addWidget(self.folder_label)
        self.recent_label = QLabel()
        self.recent_label.setObjectName("backup.recent")
        self.recent_label.setAccessibleName("최근 백업 목록")
        self.recent_label.setTextFormat(Qt.PlainText)
        self.recent_label.setWordWrap(True)
        box.addWidget(self.recent_label)
        box.addLayout(_row(_button("백업 폴더 열기", self._open_folder, "backup.openFolder")))
        layout.addWidget(card)

        card, box = _card("백업 저장과 복원")
        box.addLayout(_row(_button("백업 저장…", self._backup, "backup.save"),
                           _button("새 파일로 복원…", self._restore_db, "backup.restore")))
        box.addWidget(_note("복원은 선택한 백업을 새 파일로 저장하며, 현재 업무는 바뀌지 않습니다. "
                            "저장 뒤 ‘다음 실행부터 사용’을 고르면 그 사본을 기본 업무 폴더에 복사해 사용하고, 지금 업무 파일은 복원 사본으로 남깁니다. "
                            "업무 초기화 직전의 복원 사본도 위 폴더에 있습니다."))
        layout.addWidget(card)

        card, box = _card("새 자료 보관 방식")
        self.retention = QComboBox()
        self.retention.setObjectName("backup.retention")
        self.retention.setAccessibleName("새 자료 보관 방식")
        self.retention.addItem("원본 복사 보관", "all")
        self.retention.addItem("원본 파일 경로 연결", "path")
        self.retention.addItem("추출 결과만", "extracted")
        self.retention.setCurrentIndex(max(0, self.retention.findData(store.get_setting("source_retention"))))
        self.retention.currentIndexChanged.connect(lambda *_: self._apply_choice(
            "새 자료 보관 방식", {"source_retention": self.retention.currentData()}, self._show_choices,
            "선택한 방식은 다음에 접수하는 원본부터 적용합니다."))
        box.addWidget(self.retention)
        layout.addWidget(card)

        self.feedback = QLabel()
        self.feedback.setObjectName("backup.feedback")
        self.feedback.setAccessibleName("백업·복원 결과")
        self.feedback.setWordWrap(True)
        self.feedback.setTextFormat(Qt.PlainText)
        layout.addWidget(self.feedback)
        layout.addStretch()
        self._show_extra_label()
        self.refresh_backups()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_backups()
        self._show_extra_label()

    def status_summary(self, now: datetime | None = None) -> str:
        return backup_status_text(self.planning.latest_backup_at(), now or datetime.now(KST))

    def _show_choices(self):
        """Show the stored automatic-backup and retention choices without applying anything."""
        self._syncing += 1
        try:
            self.automatic.setCurrentIndex(1 if self.store.get_setting("automatic_backup") == "off" else 0)
            self.retention.setCurrentIndex(max(0, self.retention.findData(self.store.get_setting("source_retention"))))
        finally:
            self._syncing -= 1
        self._show_extra_label()

    def _write(self, values):
        with self.store._write():
            for key, value in values.items():
                self.store.set_setting(key, value)

    def _undo_write(self, values):
        self._write(values)
        self._show_choices()
        self.changed()

    def _record(self, key, label, old, new):
        keys = tuple(new)
        if len(keys) == 1:
            only = keys[0]
            self.log.record("backup", key, label, old[only], new[only], read=lambda: self.store.get_setting(only),
                            write=lambda value: self._undo_write({only: value}))
        else:
            self.log.record("backup", key, label, old, new, combined=True,
                            read=lambda: {name: self.store.get_setting(name) for name in keys},
                            write=lambda values: self._undo_write(dict(values)))

    def _apply_choice(self, label, values, revert, message="저장했습니다."):
        """Apply a choice when it is picked; on failure show the stored choice again and log nothing."""
        if self._syncing:
            return
        old = {key: self.store.get_setting(key) for key in values}
        if all(old[key] == value for key, value in values.items()):
            return
        try:
            self._write(values)
        except (ValueError, OSError, DatabaseError) as exc:
            revert()
            self.feedback.setText(f"적용하지 못했습니다. {exc}")
            return
        self.feedback.setText(message)
        self._record(next(iter(values)), label, old, dict(values))
        self.changed()

    def reset_defaults(self) -> bool:
        """Restore this page's settings (automatic backup, extra folder, retention) to their defaults, as one change."""
        store = self.store
        rows = []
        if store.get_setting("automatic_backup") == "off":
            rows.append(("automatic_backup", "자동 백업", "중단", "사용"))
        if store.get_setting("source_retention") in ("path", "extracted"):
            current = "원본 파일 경로 연결" if store.get_setting("source_retention") == "path" else "추출 결과만"
            rows.append(("source_retention", "새 자료 보관 방식", current, "원본 복사 보관"))
        if store.get_setting("additional_backup_root"):
            rows.append(("additional_backup_root", "추가 자동 백업 폴더", store.get_setting("additional_backup_root"),
                         "없음"))
        if not rows:
            self.feedback.setText("이 화면은 이미 기본값입니다.")
            if getattr(self, "log", None) is not None:
                self.log.tell("backup", "이미 기본값입니다. 바꿀 것이 없습니다.")
            return False
        listing = "\n".join(f"• {label}: {current} → {default}" for _, label, current, default in rows)
        if not confirm_reset(self, "이 화면 기본값으로",
                             f"백업·복원 화면의 설정을 기본값으로 되돌립니다.\n\n{listing}\n\n"
                             "백업 파일과 업무 데이터는 바뀌지 않습니다. 되돌리기로 한 번에 취소할 수 있습니다."):
            return False
        values = {key: None for key, *_ in rows}
        if "additional_backup_root" in values:
            values["additional_backup_device"] = None
        old = {key: store.get_setting(key) for key in values}
        try:
            self._write(values)
        except (ValueError, OSError, DatabaseError) as exc:
            self._show_choices()
            self.feedback.setText(f"기본값으로 되돌리지 못했습니다. {exc}")
            return False
        self._show_choices()
        self.feedback.setText("기본값으로 되돌렸습니다.")
        self._record("defaults", "백업·복원 기본값 복원", old, values)
        self.changed()
        return True

    def _show_extra_label(self):
        root = self.store.get_setting("additional_backup_root")
        text = root or "추가 자동 백업 폴더 없음"
        if root:
            try:
                connected = Path(root).is_dir()
            except OSError:
                connected = False
            if not connected:
                text += " · 연결 필요(장치나 폴더를 다시 연결하면 자동으로 이어서 백업합니다)"
        self.extra_backup_label.setText(text)

    def refresh_backups(self):
        """Show where the automatic backups are and the newest files (date, size)."""
        self.folder_label.setText(f"자동 백업 폴더 · {self.planning.backup_directory}")
        rows = self.planning.backup_files()
        lines = []
        for row in rows:
            size = row["size"] / 1_000_000
            kind = " · 초기화 직전 복원 사본" if row["reset"] else ""
            lines.append(f"{row['moment']:%Y-%m-%d %H:%M}  ·  {size:.1f} MB{kind}")
        self.recent_label.setText("\n".join(lines) if lines else "아직 자동 백업 파일이 없습니다.")
        self.status_changed.emit()

    def _open_folder(self):
        folder = self.planning.backup_directory
        try:
            folder.mkdir(exist_ok=True)
        except OSError as exc:
            self.feedback.setText(korean_error(exc))
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            self.feedback.setText(f"폴더를 열지 못했습니다. {folder}")

    def _today_backup_done(self, value):
        if value is None:
            self.feedback.setText("자동 백업이 중단되어 있어 백업을 만들지 않았습니다. "
                                  "‘자동 백업 사용’으로 바꾼 뒤 다시 누르세요. 지금 저장하려면 ‘백업 저장…’을 쓰세요.")
        else:
            moment = datetime.fromtimestamp(Path(value).stat().st_mtime, KST)
            self.feedback.setText(f"오늘 자동 백업을 최신 상태로 저장했습니다. ({moment:%H:%M})")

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
        path, _ = QFileDialog.getSaveFileName(self, "새 백업 파일 저장", "schedule-backup.sqlite3", "SQLite (*.sqlite3)",
                                              options=QFileDialog.Option.DontConfirmOverwrite)
        if not path:
            return
        if len(path) > 240 or len(Path(path).name) > 120:
            self.feedback.setText(f"파일 이름이나 폴더 경로가 너무 깁니다(지금 {len(path)}자). 더 짧은 이름이나 위치를 선택하세요.")
            return
        replace = self._confirm_overwrite(path)
        if replace is None:
            return
        self._backup_job(lambda planning: planning.backup(path, replace=replace), f"백업 파일을 저장했습니다. {path}")

    def _confirm_overwrite(self, path):
        """None: stop (refused or cancelled, feedback shown). Otherwise whether an existing file is replaced."""
        target = Path(path)
        try:
            if target.resolve() == Path(self.store.path).resolve():
                self.feedback.setText("지금 사용 중인 업무 파일에는 저장할 수 없습니다. 다른 이름을 선택하세요.")
                return None
            exists = target.exists()
        except OSError as exc:
            self.feedback.setText(korean_error(exc))
            return None
        if not exists:
            return False
        if target.is_dir():
            self.feedback.setText("폴더가 아니라 파일 이름을 선택하세요.")
            return None
        if not self._confirm("파일 덮어쓰기", f"{target.name} 파일이 이미 있습니다. 덮어쓸까요?\n\n{target}"):
            self.feedback.setText("저장을 취소했습니다.")
            return None
        return True

    def _choose_extra_backup(self):
        root = self.store.get_setting("additional_backup_root") or ""
        path = QFileDialog.getExistingDirectory(self, "추가 자동 백업 폴더 선택", root)
        if path:
            self._save_extra_backup(path)

    def _save_extra_backup(self, path):
        keys = ("additional_backup_root", "additional_backup_device")
        old = {key: self.store.get_setting(key) for key in keys}
        try:
            warning = self.planning.set_additional_backup(path)
        except (ValueError, OSError, DatabaseError) as exc:
            self.feedback.setText(f"적용하지 못했습니다. {korean_error(exc) if isinstance(exc, OSError) else exc}")
            self._show_extra_label()
            return
        new = {key: self.store.get_setting(key) for key in keys}
        self.feedback.setText("저장했습니다." + (f" 주의: {warning}" if warning else ""))
        if new != old:
            self._record("additional_backup", "추가 자동 백업 폴더", old, new)
        self._show_extra_label()
        self.changed()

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
            if error.startswith(EXTRA_BACKUP_PREFIX):
                self.feedback.setText("이 PC의 자동 백업은 저장했습니다. " + error)
            elif error:
                self.feedback.setText(error)
            elif success is not None:
                success(value)
            else:
                self.feedback.setText(message)
            self.refresh_backups()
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
        destination, _ = QFileDialog.getSaveFileName(self, "새 복원 파일 선택", "schedule-restored.sqlite3", "SQLite (*.sqlite3)",
                                                     options=QFileDialog.Option.DontConfirmOverwrite)
        if not destination:
            return
        if not Path(destination).suffix:
            destination += ".sqlite3"
        replace = self._confirm_overwrite(destination)
        if replace is None:
            return
        self._backup_job(lambda planning: planning.copy_database(path, destination, replace=replace), "",
                         success=self._adopt_restore_result)

    def _adopt_restore_result(self, restored):
        if self.adopt_restored is None:
            self.feedback.setText(f"복원 파일을 저장했습니다. {restored}")
            return
        adopt = self._confirm(
            "다음에 사용할 업무 DB 선택",
            "검증을 마친 복원 파일로 다음 일반 실행부터 업무를 열까요?\n"
            "복원 파일은 기본 업무 폴더로 복사해 사용하므로 저장한 위치에 두지 않아도 됩니다. "
            "지금 업무는 바꾸기 전에 복원 사본으로 백업 폴더에 남깁니다.\n"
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
