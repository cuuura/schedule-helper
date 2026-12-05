"""ScheduleHelper's Python/PySide6 Windows desktop entry point."""
from __future__ import annotations

import argparse
import calendar
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from PySide6.QtCore import QLockFile, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox,
    QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QStyle, QSystemTrayIcon,
    QTextBrowser, QVBoxLayout, QWidget,
)

from .desktop_lock import database_lock
from .desktop_store import DesktopStore
from .qt_input import QuickInput, button, heading

KST = timezone(timedelta(hours=9))
STATES = ("할 일", "하는 중", "기다리는 중", "끝남")
STYLE = """
* { font-family: 'Malgun Gothic','Noto Sans CJK KR',sans-serif; font-size: 10pt; color:#253d3b; }
QMainWindow,QDialog,QWidget#page {background:#f4f6f2;}
QFrame#rail {background:#183f3b;} QLabel#brand {color:white;font-size:19pt;font-weight:700;padding:12px 4px 24px;}
QPushButton {background:white;border:1px solid #d2ded6;border-radius:6px;padding:6px 12px;}
QPushButton:hover {background:#e7f1ea;border-color:#6d9a87;} QPushButton:focus {border:2px solid #247259;}
QPushButton:disabled {color:#899993;background:#edf0ec;}
QPushButton[primary="true"] {background:#196c55;color:white;border:1px solid #196c55;font-weight:700;}
QPushButton[primary="true"]:hover {background:#125641;} QPushButton[primary="true"]:disabled {background:#d4e1d9;color:#67776f;}
QPushButton#nav {text-align:left;background:transparent;color:#d5e7dc;border:0;padding:11px 12px;font-weight:600;}
QPushButton#nav:checked {background:#325e50;color:white;} QPushButton#nav:hover {background:#294f45;}
QLabel#heading {font-size:21pt;font-weight:700;color:#163f36;}
QLabel#subhead {font-size:13pt;font-weight:700;} QLabel#muted {color:#526e61;}
QFrame#surface,QListWidget,QTextBrowser,QLineEdit,QComboBox {background:white;border:1px solid #d5dfd6;border-radius:6px;}
QListWidget {padding:5px;} QListWidget::item {padding:7px;border-bottom:1px solid #e7eee8;}
QListWidget::item:selected {background:#d8ecdf;color:#173f31;}
QLineEdit,QComboBox {padding:6px;} QLabel#material {background:#e3efe7;padding:12px;border-radius:6px;}
QPushButton#day {text-align:left;border:0;border-radius:0;background:white;padding:3px 5px;}
QPushButton#day:hover {background:#e3f1e7;} QPushButton#day[today="true"] {background:#cbe6d6;color:#114730;}
QPushButton#day[outside="true"] {background:#f5f6f3;color:#85928b;}
QLabel#weekday {font-size:9pt;font-weight:700;color:#547263;padding:2px;}
QFrame#lane {border:1px solid #d5dfd6;border-radius:7px;background:#fff;}
"""

def today():
    return datetime.now(KST).date()


def label(text, name):
    result = QLabel(text)
    result.setObjectName(name)
    return result


def reset(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().deleteLater()


class Workspace(QMainWindow):
    def __init__(self, store):
        super().__init__()
        self.store = store
        self.view_month = today().replace(day=1)
        self.section = "통합 현황"
        self.selected_day = None
        self.dialog = self.overlay = self.tray = None
        self.setWindowTitle("업무 비서 · ScheduleHelper")
        self.resize(1240, 820)
        base = QWidget()
        self.setCentralWidget(base)
        root = QHBoxLayout(base)
        root.setContentsMargins(0,0,0,0)
        root.setSpacing(0)
        rail = QFrame()
        rail.setObjectName("rail")
        rail.setFixedWidth(156)
        nav = QVBoxLayout(rail)
        nav.setContentsMargins(12,22,12,18)
        nav.addWidget(label("업무 비서", "brand"))
        self.links = {}
        for section in ("통합 현황","달력","업무 진행판","일자별 업무","확인함","미처리 자료함"):
            link = button(section, lambda _, name=section: self.navigate(name))
            link.setObjectName("nav")
            link.setCheckable(True)
            nav.addWidget(link)
            self.links[section] = link
        nav.addStretch()
        root.addWidget(rail)
        self.page = QWidget()
        self.page.setObjectName("page")
        root.addWidget(self.page,1)
        layout = QVBoxLayout(self.page)
        layout.setContentsMargins(24,18,24,20)
        layout.setSpacing(12)
        bar = QHBoxLayout()
        self.title = heading(self.section)
        bar.addWidget(self.title)
        bar.addStretch()
        bar.addWidget(button("직접 등록", self.manual))
        bar.addWidget(button("＋  빠른 입력", lambda: self.open_input(), True))
        layout.addLayout(bar)
        self.summary = label("", "muted")
        layout.addWidget(self.summary)
        tools = QHBoxLayout()
        self.prev = button("‹", lambda: self.move(-1))
        self.month_title = label("", "subhead")
        self.nxt = button("›", lambda: self.move(1))
        self.current = button("오늘", self.go_today)
        for control in (self.month_title,self.prev,self.nxt,self.current):
            tools.addWidget(control)
        tools.addStretch()
        self.search = QLineEdit()
        self.search.setPlaceholderText("업무 검색")
        self.search.setMaximumWidth(240)
        self.search.textChanged.connect(self.refresh)
        tools.addWidget(self.search)
        layout.addLayout(tools)
        self.cal = QFrame()
        self.cal.setObjectName("surface")
        self.grid = QGridLayout(self.cal)
        self.grid.setSpacing(1)
        self.grid.setContentsMargins(2,2,2,2)
        layout.addWidget(self.cal,3)
        self.board = QWidget()
        self.board_grid = QHBoxLayout(self.board)
        self.board_grid.setContentsMargins(0,0,0,0)
        layout.addWidget(self.board,2)
        self.entries = QListWidget()
        self.entries.itemDoubleClicked.connect(self.open_row)
        layout.addWidget(self.entries,1)
        self.refresh()
        self.clock = QTimer(self, interval=30000)
        self.clock.timeout.connect(self.refresh)
        self.clock.start()

    def navigate(self, section):
        self.section = section
        self.refresh()

    def move(self, amount):
        month = self.view_month.year*12 + self.view_month.month-1 + amount
        self.view_month = date(month//12,month%12+1,1)
        self.refresh()

    def go_today(self):
        self.view_month = today().replace(day=1)
        self.selected_day = today()
        self.refresh()

    def refresh(self, *_):
        tasks = self.store.tasks()
        sources = self.store.sources()
        active = [t for t in tasks if t["status"] not in ("완료","끝남")]
        term = self.search.text().strip().casefold()
        visible = [t for t in tasks if term in t["title"].casefold()]
        for key, link in self.links.items():
            link.setChecked(key == self.section)
        self.title.setText(self.section)
        self.summary.setText(f"{today():%Y.%m.%d}     ·     미완료 {len(active)}건     ·     확인할 자료 {sum(r['state']=='ready' for r in sources)}건")
        self.month_title.setText(f"{self.view_month.year}년 {self.view_month.month}월")
        show_cal = self.section in ("달력","통합 현황")
        show_board = self.section in ("업무 진행판","통합 현황")
        self.cal.setVisible(show_cal)
        self.board.setVisible(show_board)
        self.entries.setVisible(not show_cal and not show_board)
        for w in (self.prev,self.month_title,self.nxt,self.current):
            w.setVisible(show_cal)
        if show_cal:
            self.draw_calendar(visible)
        if show_board:
            self.draw_board(visible)
        if self.entries.isVisible() or not (show_cal or show_board):
            self.entries.clear()
            if self.section == "일자별 업무":
                if self.selected_day:
                    self.title.setText(f"{self.selected_day:%m월 %d일} 업무")
                for task in visible:
                    if not self.selected_day or task["due"] == self.selected_day.isoformat():
                        self.add_row(self.entries,task["title"]+"    "+(task["due"] or "기한 없음"),task["id"])
            else:
                for r in sources:
                    if r["state"] == ("ready" if self.section == "확인함" else "pending"):
                        self.add_row(self.entries, r["input"][:120] or f"캡처 자료 #{r['id']}", r["id"])
        if self.overlay:
            self.overlay.update(tasks)

    @staticmethod
    def add_row(widget, title, identifier):
        item = QListWidgetItem(title)
        item.setData(Qt.ItemDataRole.UserRole,identifier)
        widget.addItem(item)

    def draw_calendar(self,tasks):
        reset(self.grid)
        for i, text in enumerate("월화수목금토일"):
            self.grid.addWidget(label(text,"weekday"),0,i)
        weeks = calendar.Calendar().monthdatescalendar(self.view_month.year,self.view_month.month)
        for week, days in enumerate(weeks,1):
            for col, day in enumerate(days):
                events = [t["title"] for t in tasks if t["due"] == day.isoformat()]
                day_text = str(day.day) + ("  오늘" if day == today() else "")
                cell = button(day_text+"\n"+(events[0][:10] if events else "")+
                              (f" +{len(events)-1}" if len(events)>1 else ""),
                              lambda _, d=day: self.day(d))
                cell.setObjectName("day")
                cell.setProperty("today",day == today())
                cell.setProperty("outside",day.month != self.view_month.month)
                cell.setToolTip("\n".join(events))
                cell.setMinimumWidth(0)
                cell.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Expanding)
                self.grid.addWidget(cell,week,col)
                self.grid.setColumnStretch(col,1)

    def day(self,day):
        self.selected_day = day
        self.navigate("일자별 업무")

    def draw_board(self,tasks):
        reset(self.board_grid)
        for state in STATES:
            group = [t for t in tasks if ("끝남" if t["status"]=="완료" else t["status"]) == state]
            pane = QFrame()
            pane.setObjectName("lane")
            box = QVBoxLayout(pane)
            box.addWidget(label(f"{state}   {len(group)}","subhead"))
            rows = QListWidget()
            rows.setStyleSheet("QListWidget{border:0;padding:0;}")
            for t in group:
                self.add_row(rows,t["title"]+"\n"+(t["due"] or "기한 미정"),t["id"])
            rows.itemDoubleClicked.connect(lambda item: self.detail(item.data(Qt.UserRole)))
            box.addWidget(rows)
            self.board_grid.addWidget(pane,1)

    def open_row(self,item):
        ident = item.data(Qt.UserRole)
        if self.section == "일자별 업무":
            self.detail(ident)
        else:
            self.open_input(ident)

    def manual(self):
        from PySide6.QtWidgets import QInputDialog
        title, ok = QInputDialog.getText(self,"직접 등록","업무명")
        if ok and title.strip():
            self.store.add_manual(title.strip())
            self.refresh()

    def detail(self,ident):
        task = next((t for t in self.store.tasks() if t["id"]==ident), None)
        if not task:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("업무 상세")
        dialog.resize(620,450)
        layout = QVBoxLayout(dialog)
        layout.addWidget(heading(task["title"]))
        layout.addWidget(QLabel("실제 마감    " + (task["due"] or "기한 없음")))
        choice = QComboBox()
        choice.addItems(STATES)
        choice.setCurrentText("끝남" if task["status"]=="완료" else task["status"])
        layout.addWidget(choice)
        layout.addWidget(label("연결 원본과 근거","subhead"))
        sources = QTextBrowser()
        paragraphs = []
        for ref in self.store.linked_sources(ident):
            src = self.store.source(ref["id"])
            if src:
                paragraphs.extend([src["input"],src["memo"]]+[p["date_evidence"] or "" for p in src["proposals"]])
        sources.setPlainText("\n\n".join(s for s in paragraphs if s) or "연결된 원문 텍스트가 없습니다.")
        layout.addWidget(sources)
        layout.addWidget(button("상태 변경 확인",dialog.accept,True))
        if dialog.exec() and choice.currentText()!=task["status"]:
            self.store.set_status(ident,choice.currentText())
            self.refresh()

    def open_input(self, ident=None):
        if self.dialog and self.dialog.isVisible():
            self.dialog.raise_()
            self.dialog.activateWindow()
            return
        self.dialog = QuickInput(self.store,self,ident)
        self.dialog.updated.connect(self.refresh)
        self.dialog.show()
        self.dialog.activateWindow()

    def complete(self, ident):
        if QMessageBox.question(self,"업무 완료","선택한 업무를 완료할까요?") == QMessageBox.Yes:
            self.store.set_status(ident,"끝남")
            self.refresh()

    def open_dashboard(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()


def default_path():
    return Path(os.environ.get("LOCALAPPDATA",Path.home()))/"ScheduleHelperSample"/"tasks.sqlite3"


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--db",type=Path,default=default_path())
    parser.add_argument("--dashboard",action="store_true")
    parser.add_argument("--snapshot",choices=("dashboard","overlay","review","capture"))
    parser.add_argument("--output",type=Path)
    args = parser.parse_args(argv)
    if args.snapshot and (not args.output or args.db == default_path()):
        parser.error("--snapshot requires an explicit fixture --db and --output")
    app = QApplication(sys.argv[:1])
    app.setApplicationName("ScheduleHelper")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    args.db.parent.mkdir(parents=True,exist_ok=True)
    from .qt_overlay import OverlayController
    with database_lock(args.db), DesktopStore(args.db) as store:
        store.replay_pending_receipts()
        window = Workspace(store)
        window.overlay = OverlayController(window.open_dashboard,window.open_input,window.complete)
        window.overlay.update(store.tasks())
        window.overlay.show()
        tray = QSystemTrayIcon(app.style().standardIcon(QStyle.SP_FileDialogListView),window)
        menu = QMenu()
        menu.addAction("대시보드",window.open_dashboard)
        menu.addAction("빠른 입력",window.open_input)
        def quit_app():
            if QMessageBox.question(window,"업무 비서 종료","종료하면 업무 알림이 멈춥니다. 종료할까요?")==QMessageBox.Yes:
                app.quit()
        menu.addAction("종료",quit_app)
        tray.setContextMenu(menu)
        tray.activated.connect(lambda reason: window.open_dashboard() if reason==QSystemTrayIcon.DoubleClick else None)
        tray.show()
        app.setQuitOnLastWindowClosed(False)
        if args.dashboard or not tray.isSystemTrayAvailable():
            window.show()
        if args.snapshot:
            window.show()
            target = window
            if args.snapshot in ("review","capture"):
                state = "ready" if args.snapshot == "review" else "pending"
                source = next(s for s in store.sources() if s["state"] == state)
                window.open_input(source["id"])
                target = window.dialog
            def capture():
                try:
                    if args.snapshot == "overlay":
                        image = window.overlay.header.grab()
                        body = window.overlay.body.grab()
                        from PySide6.QtGui import QPainter
                        composed = QPixmap(max(image.width(),body.width()),image.height()+body.height())
                        composed.fill(QColor("#f4f6f2"))
                        painter = QPainter(composed)
                        painter.drawPixmap(0,0,image)
                        painter.drawPixmap(0,image.height(),body)
                        painter.end()
                        image = composed
                    else:
                        image = target.grab()
                    app.exit(0 if image.save(str(args.output)) else 2)
                except Exception:
                    app.exit(2)
            QTimer.singleShot(700,capture)
        result = app.exec()
        window.overlay.close()
        tray.hide()
        return result


if __name__=="__main__":
    raise SystemExit(main())
