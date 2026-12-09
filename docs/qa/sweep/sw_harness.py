"""Exploratory-test harness for the viewing screens (EXPLORE-VIEWS-2026-12-09).

Builds a real Workspace + OverlayController on a temp DB. Usage: ev_harness.<fn>() from scenario scripts.
All message boxes / dialog exec calls are auto-answered and recorded; nothing can block.
"""
import faulthandler
import os
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="sw_")
for _k, _d in (("LOCALAPPDATA", "local"), ("APPDATA", "roam"), ("USERPROFILE", "home"), ("CODEX_HOME", "codex"), ("HOME", "home")):
    os.environ[_k] = os.path.join(_TMP, _d)
    os.makedirs(os.environ[_k], exist_ok=True)
os.environ["QT_QPA_PLATFORM"] = os.environ.get("EV_PLATFORM", "windows")
REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))
faulthandler.enable()
faulthandler.dump_traceback_later(int(os.environ.get("EV_TIMEOUT", "120")), exit=True)

from unittest.mock import patch  # noqa: E402

from PySide6.QtCore import QCoreApplication, QEvent, QMimeData, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QContextMenuEvent, QDragEnterEvent, QDragMoveEvent, QDropEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox  # noqa: E402

from schedule_helper import desktop, qt_board, qt_details, qt_task_menu  # noqa: E402
from schedule_helper.desktop import Workspace, apply_theme  # noqa: E402
from schedule_helper.desktop_store import DesktopStore  # noqa: E402
from schedule_helper.overlay_placement import ScreenInfo  # noqa: E402
from schedule_helper.planning import PlanningStore  # noqa: E402
from schedule_helper.qt_overlay import OverlayController  # noqa: E402

from ui_ids import nav_action  # noqa: E402

CAPTURES = Path(os.environ.get("SW_CAPTURES", str(Path(_TMP) / "captures")))
CAPTURES.mkdir(parents=True, exist_ok=True)
S1 = ScreenInfo("\\\\.\\DISPLAY1", (0, 0, 1920, 1080), (0, 0, 1920, 1040), 1.0, True)
TODAY = date.today()

app = QApplication.instance() or QApplication(["sw", "-platform", os.environ["QT_QPA_PLATFORM"]])
apply_theme(app)

LOG = []  # (kind, text)
POPUPS = []  # message boxes shown: (kind, title, text)
ANSWERS = {"question": QMessageBox.Yes}
DETAILS = []  # non-modal detail dialogs opened
MENUS = []
WAIT_ANSWER = [None]  # None = dismissed; or ("YYYY-MM-DD HH:MM", auto_return)


def note(tag, text):
    LOG.append((tag, text))
    print(f"[{tag}] {text}", flush=True)


def _box(kind):
    def fake(parent, title, text, *a, **k):
        POPUPS.append((kind, title, text))
        note("POPUP", f"{kind}: {title} | {text.replace(chr(10), ' / ')}")
        return ANSWERS["question"] if kind == "question" else QMessageBox.Ok
    return staticmethod(fake)


def _exec(self, *a):
    POPUPS.append(("exec", self.windowTitle(), type(self).__name__))
    note("POPUP", f"exec {type(self).__name__}: {self.windowTitle()}")
    return 0


def install_patches():
    for kind in ("question", "information", "warning", "critical"):
        patch.object(QMessageBox, kind, _box(kind)).start()
    patch.object(QMessageBox, "exec", lambda self: (POPUPS.append(("msgexec", self.windowTitle(), self.text())),
                                                     note("POPUP", f"QMessageBox.exec {self.windowTitle()} | {self.text()}"),
                                                     QMessageBox.Yes)[-1]).start()
    patch.object(qt_task_menu, "_run", lambda menu, point: MENUS.append(menu)).start()

    def show_task(parent, store, task, focus=None):
        dialog = qt_details.build_task_dialog(parent, store, task, focus)
        dialog.show()  # non-modal so the script keeps control
        DETAILS.append(dialog)
        return 0

    patch.object(qt_details, "show_task", show_task).start()
    from schedule_helper import planning_ui
    patch.object(planning_ui, "ask_wait_settings",
                 lambda *a, **k: (note("WAITDLG", "ask_wait_settings called"), WAIT_ANSWER[0])[1]).start()


class FakeDrag:
    instances = []
    deliver = None
    result = Qt.DropAction.IgnoreAction

    def __init__(self, source):
        self.source, self.mime = source, None
        FakeDrag.instances.append(self)

    def setMimeData(self, m): self.mime = m
    def setPixmap(self, p): self.pixmap = p
    def setHotSpot(self, p): pass

    def exec(self, _a):
        if FakeDrag.deliver is not None:
            FakeDrag.deliver(self)
        return FakeDrag.result


def fake_drag_on():
    patch.object(qt_board, "QDrag", FakeDrag).start()


class Env:
    pass


def build(seed=True, panel_editing=False):
    install_patches()
    folder = tempfile.mkdtemp(prefix="evdb_")
    store = DesktopStore(Path(folder) / "ev.sqlite3")
    env = Env()
    env.store = store
    env.ids = {}
    if seed:
        seed_tasks(env)
    win = Workspace(store)
    win.clock.stop()
    win.resize(1240, 820)
    win.show()
    env.win = win
    env.opened, env.waited = [], []
    env.overlay = OverlayController(win.open_dashboard, win.open_input, win.complete, settings=store, screens=lambda: [S1],
                                    open_task=lambda i: (env.opened.append(i), win.detail(i)),
                                    wait_task=lambda i: (env.waited.append(i), win.wait_task(i)),
                                    undo_task=win.undo_task_change)
    win.attach_overlay(env.overlay)
    env.overlay.show()
    win.refresh()
    flush()
    return env


def seed_tasks(env):
    s = env.store
    d = lambda n: (TODAY + timedelta(days=n)).isoformat()  # noqa: E731
    s.save_category("행정")
    s.save_category("연구", "#C2410C")
    ids = env.ids
    ids["overdue"] = s.add_manual("지난 보고서 제출", d(-3), category="행정")
    ids["today"] = s.add_manual("오늘 마감 업무", d(0), category="연구")
    ids["tomorrow"] = s.add_manual("내일 회의 자료", d(1))
    ids["far"] = s.add_manual("먼 미래 업무", d(120), category="행정")
    ids["long"] = s.add_manual("아주 긴 제목 " + "가나다라마바사아자차카타파하 " * 8, d(2), category="연구")
    ids["nocat"] = s.add_manual("분류 없는 업무", d(5))
    ids["nodue"] = s.add_manual("기한 없는 업무")
    ids["wait"] = s.add_manual("대기 업무", d(7))
    PlanningStore(s).set_waiting(ids["wait"], TODAY + timedelta(days=2), recheck_time="09:00")
    ids["doing"] = s.add_manual("하는 중 업무", d(1), category="행정")
    s.set_status(ids["doing"], "하는 중")
    ids["done"] = s.add_manual("끝난 업무", d(0))
    s.set_status(ids["done"], "끝남")
    ids["arch"] = s.add_manual("보관할 업무", d(3))
    PlanningStore(s).archive_task(ids["arch"])
    ids["many"] = [s.add_manual(f"같은 날 업무 {i:02d}", d(4), category="행정" if i % 2 else None) for i in range(14)]
    ids["special"] = s.add_manual("특수문자 <b>굵게</b> & 100% 'a' \"q\" [x] (y) * ? \\ .*", d(6))


def flush():
    for _ in range(3):
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        app.processEvents()


def nav(env, key):
    nav_action(env.win, key).trigger()
    flush()


def task(env, ident):
    return next((t for t in env.store.tasks() if t["id"] == ident), None)


def state(env, ident):
    t = task(env, ident)
    if t is None:
        return "(보관/없음)"
    return "끝남" if t["completed_utc"] else t["status"]


def cell(env, day):
    from schedule_helper.qt_board import CalendarDay
    g = env.win.grid
    for i in range(g.count()):
        w = g.itemAt(i).widget()
        if isinstance(w, CalendarDay) and w.day == day:
            return w
    return None


def rows(env, lane):
    return env.win._dashboard_board_rows[lane]


def card_center(env, lane, ident):
    r = rows(env, lane)
    for i in range(r.count()):
        if r.item(i).data(Qt.ItemDataRole.UserRole) == ident:
            return r.visualItemRect(r.item(i)).center()
    return None


def lane_ids(env):
    out = {}
    for lane, r in env.win._dashboard_board_rows.items():
        out[lane] = [r.item(i).data(Qt.ItemDataRole.UserRole) for i in range(r.count())]
    return out


def mime_for(ident, src):
    import json
    m = QMimeData()
    m.setData(qt_board.TASK_MIME, json.dumps({"id": ident, "state": src}).encode())
    return m


def drop_on(env, lane_name, mime, pos=QPoint(20, 60)):
    lane = rows(env, lane_name).parentWidget()
    for kind in (QDragEnterEvent, QDragMoveEvent):
        e = kind(pos, Qt.DropAction.MoveAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(lane, e)
    e = QDropEvent(QPointF(pos), Qt.DropAction.MoveAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(lane, e)
    flush()
    return e.isAccepted()


def drag_card(env, lane, ident, target=None, esc=False):
    r = rows(env, lane)
    start = card_center(env, lane, ident)
    FakeDrag.instances.clear()
    if target is None:
        FakeDrag.deliver = None
    else:
        def deliver(drag):
            w = rows(env, target).parentWidget()
            for kind in (QDragEnterEvent, QDragMoveEvent):
                QApplication.sendEvent(w, kind(QPoint(20, 60), Qt.DropAction.MoveAction, drag.mime,
                                               Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
            QApplication.sendEvent(w, QDropEvent(QPointF(20, 60), Qt.DropAction.MoveAction, drag.mime,
                                                 Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        FakeDrag.deliver = deliver
    QTest.mousePress(r.viewport(), Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(r.viewport(), start + QPoint(0, 30))
    QTest.mouseMove(r.viewport(), start + QPoint(0, 60))
    QTest.mouseRelease(r.viewport(), Qt.MouseButton.LeftButton, pos=start + QPoint(0, 60))
    flush()


def click_cell(cellw, pos=QPoint(8, 8)):
    QTest.mouseClick(cellw, Qt.MouseButton.LeftButton, pos=pos)
    flush()


def grab(widget, name):
    path = CAPTURES / f"{name}.png"
    widget.grab().save(str(path))
    note("CAPTURE", str(path))
    return path


def finish():
    flush()
    print("DONE", flush=True)
    os._exit(0)
