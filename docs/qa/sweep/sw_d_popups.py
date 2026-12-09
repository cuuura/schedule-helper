"""D: capture the changed popups/dialogs: quick entry, day popup, detail, wizard, panel, menus; normal and small area."""
import sys
from datetime import timedelta
import sw_harness as H
from sw_harness import *
from PySide6.QtCore import QRect, QSize
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QLineEdit, QPushButton, QLabel
from schedule_helper import window_fit, qt_common

which = sys.argv[1] if len(sys.argv) > 1 else "quick"
env = H.build()
w, s = env.win, env.store
w.activateWindow(); flush()
d = lambda n: (TODAY + timedelta(days=n)).isoformat()  # noqa


class FakeScreen:
    def __init__(self, r): self.r = r
    def availableGeometry(self): return self.r
    def geometry(self): return self.r


def small_area(width, height):
    window_fit.AVAILABLE_OVERRIDE = QSize(width, height)
    QGuiApplication.screenAt = staticmethod(lambda p: FakeScreen(QRect(0, 0, width, height)))


def fld(e, n): return e.findChild(QLineEdit, n)


def quick():
    e = w.open_quick_entry(); flush()
    grab(e, "q-empty")
    fld(e, "manual.name").setText("공문 학사 확인")
    fld(e, "manual.due").setText("다음 주 금요일"); flush()
    grab(e, "q-relative")
    fld(e, "manual.due").setText("모레"); flush()
    grab(e, "q-relative2")
    fld(e, "manual.due").setText("12/1"); flush()
    grab(e, "q-pastyearless")
    fld(e, "manual.due").setText("2020-01-01"); flush()
    grab(e, "q-pastfull")
    fld(e, "manual.due").setText("블라"); flush()
    QTest.keyClick(fld(e, "manual.due"), Qt.Key_Return); flush()
    grab(e, "q-badtext")
    fld(e, "manual.name").setText("가" * 195); flush()
    grab(e, "q-longname")
    e.reject(); flush()
    # habit
    s.save_category("학사")
    # small area
    small_area(910, 512)
    e = w.open_quick_entry(); flush()
    fld(e, "manual.name").setText("작은 화면"); fld(e, "manual.due").setText("내일")
    tb = e.findChild(__import__('PySide6.QtWidgets').QtWidgets.QToolButton, "manual.memoToggle"); tb.click(); flush()
    note("INFO", f"quick@910x512 size={e.size()} frame={e.frameGeometry()} minsize={e.minimumSizeHint()}")
    grab(e, "q-small-memo")
    e.reject()


def day():
    # day with many tasks, filters on
    pass
    w.show_day_tasks(TODAY + timedelta(days=4)); flush()
    grab(w.day_popup, "day-plain")
    w.category.setCurrentIndex(w.category.findData("행정")); flush()
    w.search.setText("업무 0"); flush()
    w.show_day_tasks(TODAY + timedelta(days=4)); flush()
    grab(w.day_popup, "day-filtered")
    note("INFO", f"filter row visible={w.day_popup.filter_row.isVisible()} note={w.day_popup.filter_note.text()!r}")
    w.show_day_tasks(TODAY + timedelta(days=60)); flush()
    grab(w.day_popup, "day-empty-filtered")
    note("INFO", f"empty+filter: filter row visible={w.day_popup.filter_row.isVisible()} note={w.day_popup.filter_note.text()!r}")
    w.search.clear(); w.category.setCurrentIndex(0); flush()
    w.show_day_tasks(TODAY + timedelta(days=60)); flush()
    grab(w.day_popup, "day-empty")
    small_area(910, 512)
    w.day_popup.resize(420, 360)


def detail():
    from schedule_helper import qt_details
    for key in ("long", "wait", "done", "special"):
        t = task(env, env.ids[key])
        dlg = qt_details.build_task_dialog(w, s, t, None)
        qt_common.fit_window_to_screen(dlg)
        dlg.show(); flush()
        note("INFO", f"detail {key} size={dlg.size()} min={dlg.minimumSizeHint()}")
        grab(dlg, f"detail-{key}")
        dlg.close(); flush()
    small_area(910, 512)
    for key in ("long", "wait"):
        t = task(env, env.ids[key])
        dlg = qt_details.build_task_dialog(w, s, t, None)
        qt_common.fit_window_to_screen(dlg, FakeScreen(QRect(0, 0, 910, 512)))
        dlg.show(); flush()
        note("INFO", f"detail small {key} size={dlg.size()} frame={dlg.frameGeometry()}")
        grab(dlg, f"detail-small-{key}")
        dlg.close(); flush()


def wiz():
    from schedule_helper.qt_agent_connection import (AgentSetupWizard, PreviewBackend, InlineRunner, make_detection, CLAUDE, CODEX)
    for tag, sz in (("normal", None), ("small", (910, 512))):
        if sz:
            small_area(*sz)
        for name, target, det in (("claude-none", CLAUDE, make_detection()),
                                  ("claude-installed", CLAUDE, make_detection(claude=dict(installed=True))),
                                  ("claude-registered", CLAUDE, make_detection(claude=dict(installed=True, registered=True, running=True))),
                                  ("codex", CODEX, make_detection(codex=dict(installed=True, logged_in=True)))):
            wz = AgentSetupWizard(s, target, backend=PreviewBackend(det), runner=InlineRunner(), detection=det)
            wz.show(); flush()
            note("INFO", f"wizard {name} {tag} size={wz.size()} frame={wz.frameGeometry()}")
            grab(wz, f"wiz-{name}-{tag}")
            wz.close()
    from schedule_helper.onboarding import SetupWizard
    for tag, sz in (("small", (910, 512)),):
        sw = SetupWizard(w); sw.show(); flush()
        note("INFO", f"firstrun size={sw.size()}")
        for i in range(6):
            grab(sw, f"firstrun-{tag}-{i}")
            if sw.currentId() == max(sw.pageIds()):
                break
            sw.next(); flush()
        sw.close()


def panel():
    ov = env.overlay
    ov.show(); flush()
    for part in ("header", "body"):
        wd = getattr(ov, part, None)
        note("INFO", f"overlay {part}: {wd and wd.size()} vis={wd and wd.isVisible()}")
        if wd is not None:
            grab(wd, f"panel-{part}")
    from schedule_helper.command_store import CommandService
    tid = env.ids["tomorrow"]
    tx = w.complete(tid); flush()
    note("INFO", f"complete -> tx={tx}")
    for part in ("header", "body"):
        wd = getattr(ov, part, None)
        if wd is not None:
            grab(wd, f"panel-{part}-afterdone")
    tid2 = w.store.add_manual("패널 등록 확인", d(2), actor="manual")
    ch = CommandService(s).recent_task_change(tid2)
    ov.offer_registration_undo(tid2, "패널 등록 확인", ch["transaction"]); w.refresh(); flush()
    for part in ("header", "body"):
        wd = getattr(ov, part, None)
        if wd is not None:
            grab(wd, f"panel-{part}-regundo")
    grab(w, "main-with-undo")


def menu():
    from schedule_helper import qt_task_menu
    m = qt_task_menu.build_menu(w, env.ids["today"])
    m.show(); flush()
    note("INFO", f"menu actions: {[a.text() for a in m.actions()]}")
    grab(m, "taskmenu")
    m.close()


def lists():
    # 확인함 / 미처리 자료함 with data
    nav(env, "materials")
    for i in range(3):
        s.create_source(f"공문 {i} 내용입니다 " * 5)
    flush()
    w.refresh(); flush()
    grab(w, "materials-data")
    note("INFO", f"sources={len(s.sources(include_dismissed=True))}")


{"quick": quick, "day": day, "detail": detail, "wiz": wiz, "panel": panel, "menu": menu, "lists": lists}[which]()
H.finish()
