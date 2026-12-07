"""Native inbox for saved materials and read-only access to excluded sources."""
from datetime import datetime, timedelta, timezone

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox,
    QTabBar, QVBoxLayout, QWidget,
)

from .display_text import record_time
from .qt_details import source_view
from .qt_input import button, heading
from .qt_work_list import WorkListDelegate

_KST = timezone(timedelta(hours=9))
_FILTERS = ("처리 대기", "분석 중", "재시도 대기", "제외함")  # no overlap: the tab numbers add up to the badge (plus 제외함)
_EMPTY = ("처리를 기다리는 자료가 없습니다.", "분석 중인 자료가 없습니다.", "재시도 대기 중인 자료가 없습니다.", "제외한 자료가 없습니다.")
_RETRY_HINT = "분석에 실패했습니다. 설정의 AI 연결을 확인한 뒤 ‘처리 화면 열기’에서 다시 분석하세요"


class MaterialsInbox(QWidget):
    def __init__(self, store, process_source, changed=None):
        super().__init__()
        self.store = store
        self.process_source = process_source
        self.changed = changed or (lambda: None)
        self.working_id = None
        self.groups = [[], [], [], []]
        self.displayed = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.filters = QTabBar()
        self.filters.setAccessibleName("자료 상태")
        self.filters.setExpanding(False)
        for caption in _FILTERS:
            self.filters.addTab(caption)
        layout.addWidget(self.filters)

        self.rows = QListWidget()
        self.rows.setAccessibleName("저장한 자료 목록")
        self.rows.setItemDelegate(WorkListDelegate(self.rows))
        self.rows.setUniformItemSizes(True)
        self.rows.itemActivated.connect(self.activate_source)
        layout.addWidget(self.rows, 1)
        self.empty = QLabel()
        self.empty.setObjectName("muted")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        layout.addWidget(self.empty, 1)

        actions = QHBoxLayout()
        actions.addStretch()
        self.read = button("원본 보기", self.view_selected)
        self.process = button("처리 화면 열기", self.process_selected, True)
        self.restore = button("제외 취소", self.restore_selected)
        self.purge = button("영구 삭제…", self.purge_selected)
        self.restore.setObjectName("inbox.restore")
        self.purge.setObjectName("inbox.purge")
        actions.addWidget(self.purge)
        actions.addWidget(self.restore)
        actions.addWidget(self.read)
        actions.addWidget(self.process)
        layout.addLayout(actions)
        self._tab_chosen = False
        self._programmatic = False
        self.filters.currentChanged.connect(self._tab_changed)
        self.filters.currentChanged.connect(self.draw)
        self.rows.currentItemChanged.connect(self.sync_actions)

    def refresh(self, records, working_id):
        self.working_id = working_id
        self.groups = [[], [], [], []]
        for record in records:
            ident = record["id"]
            state = record["state"]
            if state == "dismissed":
                group, status = 3, "제외함"
            elif state != "pending":
                continue
            elif ident == working_id:
                group, status = 1, "분석 중"
            elif record["failed"]:
                group, status = 2, "재시도 대기"
            else:
                group, status = 0, "응답 복구 대기" if record["has_receipt"] else "처리 대기"
            first_line = next((line.strip() for line in record["input"].splitlines() if line.strip()), "")
            title = first_line[:100] or record["first_document"] or f"첨부 자료 #{ident}"
            details = [status]
            if group == 2:
                details.append(_RETRY_HINT)
            if record["image_count"]:
                details.append(f"캡처 {record['image_count']}장")
            if record["document_count"]:
                details.append(f"문서 {record['document_count']}개")
            if record["created_utc"]:
                details.append(record_time(record["created_utc"]) + " (한국 시각)")
            row = (ident, title, "  ·  ".join(details))
            self.groups[group].append(row)
        for index, (caption, group) in enumerate(zip(_FILTERS, self.groups)):
            self.filters.setTabText(index, f"{caption} {len(group)}")
        if not self._tab_chosen and not self.groups[self.filters.currentIndex()]:
            # Until the user picks a tab, show the first one that has materials (e.g. only a failed draft is waiting).
            first = next((i for i in range(3) if self.groups[i]), None)
            if first is not None:
                self._programmatic = True
                self.filters.setCurrentIndex(first)
                self._programmatic = False
        self.draw()

    def _tab_changed(self, *_):
        if not self._programmatic:
            self._tab_chosen = True

    def draw(self, *_):
        current = self.filters.currentIndex()
        records = self.groups[current]
        if records != self.displayed:
            self.displayed = records
            selected_id = self.selected_id()
            scroll = self.rows.verticalScrollBar()
            offset = scroll.value()
            self.rows.clear()
            for ident, title, details in records:
                item = QListWidgetItem(f"{title}\n{details}")
                item.setData(Qt.ItemDataRole.UserRole, ident)
                item.setData(Qt.ItemDataRole.AccessibleTextRole, title)
                item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, details)
                self.rows.addItem(item)
                if ident == selected_id:
                    self.rows.setCurrentItem(item)
            scroll.setValue(offset)
            if self.rows.currentItem() is None and self.rows.count():
                self.rows.setCurrentRow(0)
        self.empty.setText(_EMPTY[current])
        self.empty.setVisible(not records)
        self.rows.setVisible(bool(records))
        self.sync_actions()

    def selected_id(self):
        selected = self.rows.currentItem()
        return selected.data(Qt.ItemDataRole.UserRole) if selected is not None else None

    def sync_actions(self, *_):
        selected = self.selected_id()
        busy = self.working_id is not None and self.working_id != selected
        excluded = self.filters.currentIndex() == 3
        self.read.setEnabled(selected is not None)
        self.process.setVisible(not excluded)
        self.restore.setVisible(excluded)
        self.purge.setVisible(excluded)
        self.restore.setEnabled(selected is not None)
        self.purge.setEnabled(selected is not None)
        self.process.setEnabled(selected is not None and not busy and not excluded)
        self.process.setToolTip("분석이 끝나면 이 자료를 처리할 수 있습니다." if busy else "")

    def activate_source(self, item):
        self.rows.setCurrentItem(item)
        if self.process.isEnabled():
            self.process_selected()
        else:
            self.view_source(item.data(Qt.ItemDataRole.UserRole))

    def process_selected(self):
        if self.process.isEnabled():
            self.process_source(self.selected_id())

    def restore_selected(self):
        ident = self.selected_id()
        if ident is not None and self.restore.isEnabled() and self.store.restore_source(ident):
            self.changed()

    def purge_selected(self):
        ident = self.selected_id()
        if ident is None or not self.purge.isEnabled():
            return
        box = QMessageBox(QMessageBox.Icon.Warning, "자료 영구 삭제",
                          "제외한 자료의 원문과 첨부(캡처·문서 사본)를 영구히 지웁니다.\n"
                          "이 앱에서는 되돌릴 수 없습니다. 이미 만든 백업 파일에는 남아 있을 수 있습니다(자동 백업은 최대 30일).",
                          QMessageBox.StandardButton.NoButton, self)
        confirm = box.addButton("영구 삭제", QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton("취소", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is confirm and self.store.delete_dismissed_source(ident):
            self.changed()

    def view_selected(self):
        if self.read.isEnabled():
            self.view_source(self.selected_id())

    def view_source(self, ident):
        record = self.store.source(ident)
        if not record:
            return
        title = "제외한 자료 원본" if record["state"] == "dismissed" else "저장한 자료 원본"
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(660, 600)
        layout = QVBoxLayout(dialog)
        layout.addWidget(heading(title))
        layout.addWidget(source_view(record, self.store), 1)
        actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        actions.button(QDialogButtonBox.StandardButton.Close).setText("닫기")
        actions.rejected.connect(dialog.reject)
        layout.addWidget(actions)
        dialog.exec()
        dialog.deleteLater()
