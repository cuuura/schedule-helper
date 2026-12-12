"""The compact "M/D(요일) 업무" popup a click on the empty part of a calendar day opens.

It lists what the day cell shows (tasks and other entries) in the board's card style. Double click / Enter opens the
task detail, the right-click menu is the shared task menu (qt_task_menu), and the buttons register a task for the day
or open the 일자별 업무 list. The Workspace refills it after every refresh, so a change made from its menu shows at once.
Academic events (학사 일정) of the day come first under their own heading; their rows carry ``academic`` (the event number).
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from . import theme
from .qt_board import _CARD_DATA_ROLE, BoardCards, BoardRows
from .qt_common import EmptyState
from .qt_work_list import HEADING_ROLE

_WEEKDAYS = "월화수목금토일"


def day_title(day, academic=False):
    return f"{day.month}/{day.day}({_WEEKDAYS[day.weekday()]}) " + ("업무·학사 일정" if academic else "업무")


class DayTasksDialog(QDialog):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.day = None
        self.setObjectName("dayPopup")
        self.setModal(False)
        self.setMinimumWidth(520)
        self.resize(540, 380)
        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        self.heading = QLabel()
        self.heading.setObjectName("dayPopup.title")
        theme.styled(self.heading, "font-size:15px;font-weight:700;color:@ink_strong@;")
        layout.addWidget(self.heading)
        self.filter_row = QWidget()
        self.filter_row.setObjectName("dayPopup.filter")
        filter_layout = QHBoxLayout(self.filter_row)
        filter_layout.setContentsMargins(0, 0, 0, 0)
        self.filter_note = QLabel()
        self.filter_note.setObjectName("dayPopup.filterNote")
        self.filter_note.setWordWrap(True)
        theme.styled(self.filter_note, "color:@warning_ink@;")
        filter_layout.addWidget(self.filter_note, 1)
        self.filter_toggle = QPushButton("모두 보기")
        self.filter_toggle.setObjectName("dayPopup.showAll")
        self.filter_toggle.clicked.connect(self._toggle_all)
        filter_layout.addWidget(self.filter_toggle)
        self.filter_row.hide()
        layout.addWidget(self.filter_row)
        self.showing_all = False
        self.rows = BoardRows()
        self.rows.setObjectName("dayPopup.list")
        self.rows.setDragEnabled(False)
        self.rows.setItemDelegate(BoardCards(self.rows))
        self.rows.setMouseTracking(True)
        self.rows.setUniformItemSizes(False)  # the 학사 일정 / 업무 headings are shorter than the cards
        self.rows.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.rows.itemDoubleClicked.connect(self._open)
        self.rows.openItem.connect(self._open)
        self.empty = EmptyState(self.rows, "이 날 등록된 업무가 없습니다", "dayPopup.empty")
        layout.addWidget(self.rows, 1)
        buttons = QHBoxLayout()
        self.register = QPushButton("이 날짜로 등록…")
        self.register.setObjectName("dayPopup.register")
        self.register.clicked.connect(lambda: self.host.register_on_day(self.day))
        self.add_academic = QPushButton("학사 일정 추가…")
        self.add_academic.setObjectName("dayPopup.addAcademic")
        self.add_academic.clicked.connect(lambda: self.host.add_academic_event(self.day))
        self.daily = QPushButton("일자별 업무에서 보기")
        self.daily.setObjectName("dayPopup.daily")
        self.daily.clicked.connect(self._daily)
        close = QPushButton("닫기")
        close.setObjectName("dayPopup.close")
        close.clicked.connect(self.close)
        buttons.addWidget(self.register)
        buttons.addWidget(self.add_academic)
        buttons.addWidget(self.daily)
        buttons.addStretch()
        buttons.addWidget(close)
        layout.addLayout(buttons)
        from .qt_academic import build_row_menu, resolve_row
        from .qt_task_menu import install

        install(self.rows, host, resolve_row, build_row_menu)

    def _toggle_all(self):
        self.host.set_day_popup_all(not self.showing_all)

    def show_day(self, day, entries, hidden=0, showing_all=False):
        """``entries``: dicts with title, subtitle, id (or None), status, category, color. ``hidden``: how many of the
        day's entries the main window's 검색·구분 filter keeps out of ``entries``."""
        self.day = day
        self.showing_all = showing_all
        if showing_all:
            self.filter_note.setText("검색·구분 필터를 무시하고 모두 표시 중")
            self.filter_toggle.setText("필터 적용")
        else:
            self.filter_note.setText(f"검색·구분 필터 적용 중 · {hidden}건 숨김" if hidden else "")
            self.filter_toggle.setText("모두 보기")
        self.filter_row.setVisible(bool(showing_all or hidden))
        academic = [entry for entry in entries if entry.get("academic") is not None]
        title = day_title(day, bool(academic))
        self.setWindowTitle(title)
        self.heading.setText(title)
        self.rows.setAccessibleName(title)
        selected = self.current_id()
        self.rows.clear()
        from PySide6.QtWidgets import QListWidgetItem

        def add_heading(text):
            item = QListWidgetItem(text)
            item.setData(HEADING_ROLE, True)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, text)
            self.rows.addItem(item)

        if academic:
            add_heading("학사 일정")
        for position, entry in enumerate(sorted(entries, key=lambda row: row.get("academic") is None)):
            if academic and position == len(academic):
                add_heading("업무")
            item = QListWidgetItem(f"{entry['title']}\n{entry['subtitle']}")
            if entry.get("academic") is not None:
                entry = {**entry, "id": f"academic:{entry['academic']}"}
            item.setData(Qt.ItemDataRole.UserRole, entry["id"])
            item.setData(_CARD_DATA_ROLE, (entry["title"], entry["subtitle"], entry["color"] or theme.mix("ink_muted", "line_strong", 0.5), entry["status"],
                                           None, entry["category"], entry["color"]))
            item.setData(Qt.ItemDataRole.AccessibleTextRole, entry["title"])
            item.setData(Qt.ItemDataRole.UserRole + 2, bool(entry.get("links")))  # qt_board.LINK_ROLE: 🔗 after the title
            item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, f"{entry['subtitle']}. " + (
                "업무 상세 열기." if isinstance(entry["id"], int) else "학사 일정 보기." if entry["id"] is not None else ""))
            item.setToolTip(f"{entry['title']}\n{entry['subtitle']}")
            self.rows.addItem(item)
            if entry["id"] is not None and entry["id"] == selected:
                self.rows.setCurrentItem(item)
        if self.rows.currentRow() < 0 and self.rows.count():
            self.rows.setCurrentRow(next((i for i in range(self.rows.count())
                                          if not self.rows.item(i).data(HEADING_ROLE)), 0))
        self.empty.sync(not entries)

    def current_id(self):
        item = self.rows.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _open(self, item):
        ident = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(ident, int):
            self.host.detail(ident)
        elif isinstance(ident, str) and ident.startswith("academic:"):
            self.host.open_academic_event(int(ident.split(":")[1]))

    def _daily(self):
        day = self.day
        self.close()
        self.host.day(day)
