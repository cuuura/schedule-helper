"""Native inbox for saved materials and read-only access to excluded sources."""
from datetime import datetime, timedelta, timezone

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMenu, QMessageBox,
    QTabBar, QVBoxLayout, QWidget,
)

from .display_text import record_time
from .qt_details import source_view
from .qt_ai_request import all_prompt, find_agent_guide_opener, item_prompt, request_ai
from .qt_common import EmptyState, button, heading
from .qt_list_menu import INBOX_MENU_NAME, ListMenuController
from .qt_work_list import WorkListDelegate

_KST = timezone(timedelta(hours=9))
_FILTERS = ("처리 대기", "제외함")  # the 처리 대기 number is the badge; every unfinished source (any legacy state) is in it
_EMPTY = ("처리를 기다리는 자료가 없습니다.", "제외한 자료가 없습니다.")
INBOX_HINT = '직접 등록하려면 자료를 고르고 ‘처리 화면 열기’를 누르세요. AI 앱을 연결했다면 "업무 비서 입력함 정리해줘"라고 말해도 됩니다.'


class MaterialsInbox(QWidget):
    def __init__(self, store, process_source, changed=None):
        super().__init__()
        self.store = store
        self.process_source = process_source
        self.changed = changed or (lambda: None)
        self.working_id = None
        self.groups = [[], []]
        self.displayed = []
        self.open_agent_guide = None  # set by the host; default: the main window's open_agent_settings
        self.ai_notice_text = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.filters = QTabBar()
        self.filters.setAccessibleName("자료 상태")
        self.filters.setExpanding(False)
        for caption in _FILTERS:
            self.filters.addTab(caption)
        layout.addWidget(self.filters)
        self.hint = QLabel(INBOX_HINT)
        self.hint.setObjectName("muted")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.ai_notice = QLabel()
        self.ai_notice.setObjectName("muted")
        self.ai_notice.setWordWrap(True)
        self.ai_notice.setAccessibleName("AI 처리 요청 안내")
        self.ai_notice.hide()
        layout.addWidget(self.ai_notice)

        self.rows = QListWidget()
        self.rows.setAccessibleName("저장한 자료 목록")
        self.rows.setToolTip("행을 오른쪽 클릭하면 처리 화면 열기, 원본 보기, 처리 제외를 고를 수 있습니다.")
        self.rows.setItemDelegate(WorkListDelegate(self.rows))
        self.rows.setUniformItemSizes(True)
        self.rows.itemActivated.connect(self.activate_source)
        self.menu_controller = ListMenuController(
            self.rows, lambda ident, view: self.build_menu(ident),
            lambda index: index.data(Qt.ItemDataRole.UserRole))
        layout.addWidget(self.rows, 1)
        self.empty = EmptyState(self.rows)

        actions = QHBoxLayout()
        self.ask_all = button("모두 AI에 처리 요청", self.ask_all_ai)
        self.ask_all.setObjectName("inbox.askAll")
        self.ask_all.setToolTip("정리 안 된 입력함 항목 전체를 AI 앱이 읽고 업무로 등록하도록 요청문을 써 줍니다. 전송은 직접 누릅니다.")
        self.ask_one = button("AI에 처리 요청", self.ask_selected_ai)
        self.ask_one.setObjectName("inbox.askAi")
        self.ask_one.setToolTip("고른 자료 하나를 AI 앱이 읽고 업무로 등록하도록 요청문을 써 줍니다. 전송은 직접 누릅니다.")
        actions.addWidget(self.ask_all)
        actions.addWidget(self.ask_one)
        actions.addStretch()
        self.read = button("원본 보기", self.view_selected)
        self.process = button("처리 화면 열기", self.process_selected, True)
        self.dismiss = button("처리 제외", self.dismiss_selected)  # ES-20: was only in the right-click menu
        self.dismiss.setObjectName("inbox.dismiss")
        self.restore = button("제외 취소", self.restore_selected)
        self.purge = button("영구 삭제…", self.purge_selected)
        self.restore.setObjectName("inbox.restore")
        self.purge.setObjectName("inbox.purge")
        actions.addWidget(self.purge)
        actions.addWidget(self.restore)
        actions.addWidget(self.dismiss)
        actions.addWidget(self.read)
        actions.addWidget(self.process)
        layout.addLayout(actions)
        self._tab_chosen = False
        self._programmatic = False
        self.filters.currentChanged.connect(self._tab_changed)
        self.filters.currentChanged.connect(self.draw)
        self.rows.currentItemChanged.connect(self.sync_actions)

    def refresh(self, records, working_id=None):
        self.working_id = None  # nothing is analysed inside the app any more; kept for existing callers
        self.groups = [[], []]
        for record in records:
            ident = record["id"]
            state = record["state"]
            if state == "dismissed":
                group, status = 1, "제외함"
            elif state in ("pending", "ready", "analysing", "failed"):
                group, status = 0, "처리 대기"
            else:
                continue
            first_line = next((line.strip() for line in record["input"].splitlines() if line.strip()), "")
            title = first_line[:100] or record["first_document"] or f"첨부 자료 #{ident}"
            details = [] if group == 0 else [status]  # the tab already says 처리 대기; only 제외함 rows keep a status
            if record["image_count"]:
                details.append(f"캡처 {record['image_count']}장")
            if record["document_count"]:
                details.append(f"문서 {record['document_count']}개")
            if record["created_utc"]:
                details.append(record_time(record["created_utc"]) + " (한국 시각)")
            row = (ident, title, " · ".join(details))
            self.groups[group].append(row)
        for index, (caption, group) in enumerate(zip(_FILTERS, self.groups)):
            self.filters.setTabText(index, f"{caption} {len(group)}")
        if not self._tab_chosen and not self.groups[self.filters.currentIndex()]:
            # Until the user picks a tab, show the first one that has materials (e.g. only a failed draft is waiting).
            first = next((i for i in range(1) if self.groups[i]), None)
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
        self.empty.sync(not records, _EMPTY[current])
        self.sync_actions()

    def selected_id(self):
        selected = self.rows.currentItem()
        return selected.data(Qt.ItemDataRole.UserRole) if selected is not None else None

    def sync_actions(self, *_):
        selected = self.selected_id()
        excluded = self.filters.currentIndex() == 1
        self.read.setEnabled(selected is not None)
        self.process.setVisible(not excluded)
        self.dismiss.setVisible(not excluded)
        self.dismiss.setEnabled(selected is not None and not excluded)
        self.restore.setVisible(excluded)
        self.purge.setVisible(excluded)
        self.restore.setEnabled(selected is not None)
        self.purge.setEnabled(selected is not None)
        self.process.setEnabled(selected is not None and not excluded)
        self.ask_one.setVisible(not excluded)
        self.ask_one.setEnabled(selected is not None and not excluded)
        self.ask_all.setVisible(not excluded)
        self.ask_all.setEnabled(bool(self.groups[0]))

    def _ask(self, prompt):
        opener = self.open_agent_guide or find_agent_guide_opener(self)
        result = request_ai(self.store, prompt, open_guide=opener)
        self.ai_notice_text = result.message
        self.ai_notice.setText(result.message)
        self.ai_notice.show()
        return result

    def ask_selected_ai(self):
        ident = self.selected_id()
        if ident is not None and self.ask_one.isEnabled():
            return self._ask(item_prompt(ident))

    def ask_all_ai(self):
        if self.ask_all.isEnabled():
            return self._ask(all_prompt())

    def activate_source(self, item):
        self.rows.setCurrentItem(item)
        if self.process.isEnabled():
            self.process_selected()
        else:
            self.view_source(item.data(Qt.ItemDataRole.UserRole))

    def process_selected(self):
        if self.process.isEnabled():
            self.process_source(self.selected_id())

    def dismiss_selected(self):
        ident = self.selected_id()
        if ident is None or self.filters.currentIndex() != 0:
            return
        if QMessageBox.question(self, "처리 제외", "이 자료를 처리 대기열에서 제외할까요?") == QMessageBox.StandardButton.Yes:
            self.store.dismiss_source(ident)
            self.changed()

    def build_menu(self, ident):
        """Right-click menu of the row: the same actions as the buttons below the list (the row is selected first)."""
        self.sync_actions()
        menu = QMenu(self.rows)
        menu.setObjectName(INBOX_MENU_NAME)
        menu.setAccessibleName("자료 메뉴")
        view = menu.addAction("원본 보기", self.view_selected)
        view.setObjectName("inbox.menu.view")
        if self.filters.currentIndex() == 1:
            menu.addSeparator()
            menu.addAction("제외 취소", self.restore_selected).setObjectName("inbox.menu.restore")
            menu.addAction("영구 삭제…", self.purge_selected).setObjectName("inbox.menu.purge")
            menu.setDefaultAction(view)
        else:
            opener = menu.addAction("처리 화면 열기 (직접 등록)", self.process_selected)
            opener.setObjectName("inbox.menu.process")
            menu.addAction("AI에 처리 요청", self.ask_selected_ai).setObjectName("inbox.menu.askAi")
            menu.addSeparator()
            menu.addAction("처리 제외", self.dismiss_selected).setObjectName("inbox.menu.dismiss")
            menu.setDefaultAction(opener)
        return menu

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
