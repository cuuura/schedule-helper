"""F: real ReminderRuntime with a fake clock, card interactions."""
import sys
from datetime import datetime, timedelta, timezone
import ev_harness as H
from ev_harness import *  # noqa
from unittest.mock import patch
from PySide6.QtWidgets import QDialog, QPushButton

which = sys.argv[1]
H.fake_drag_on()
patch.object(QDialog, "exec", lambda self: (note("POPUP", f"QDialog.exec {self.windowTitle()}"), 0)[1]).start()
env = H.build(seed=False)
w, ov, s = env.win, env.overlay, env.store
from schedule_helper.desktop_timing import ReminderRuntime, _stamp
from schedule_helper.operations import task_plan  # noqa

NOW = [datetime.now(timezone.utc).replace(microsecond=0)]
rt = ReminderRuntime(s, ov, clock=lambda: NOW[0])
w.runtime = rt
s.set_setting("notification_mode", "3")  # persistent -> card channel


def add(title, minutes, **kw):
    ident = s.add_manual(title, None, **kw)
    s._connection.execute("UPDATE tasks SET reminder_at=? WHERE id=?", (_stamp(NOW[0] + timedelta(minutes=minutes)), ident))
    s._connection.commit()
    return ident


def tick(minutes):
    NOW[0] += timedelta(minutes=minutes)
    w.refresh(); flush()


def buttons():
    a = ov._alert
    return [] if a is None else [b.text() for b in a.findChildren(QPushButton)]


def f_single():
    a = add("회신 확인", 1)
    w.refresh(); flush()
    tick(2)
    note("INFO", f"card after due: visible={ov._alert is not None and ov._alert.isVisible()} buttons={buttons()}")
    if ov._alert is None:
        return
    grab(ov._alert, "reminder_card")
    # complete the task elsewhere (main menu), card must close at next refresh
    qt_task_menu.save_changes  # noqa
    w.complete(a); flush()
    note("INFO", f"after completing from main: card visible={ov._alert is not None and ov._alert.isVisible()}")
    tick(1)
    note("INFO", f"after next refresh: card visible={ov._alert is not None and ov._alert.isVisible()}")


def f_orders():
    a = add("회신 확인", 1)
    w.refresh(); flush(); tick(2)
    card = ov._alert
    btn = lambda t: next(b for b in card.findChildren(QPushButton) if b.text() == t)  # noqa
    btn("완료").click(); flush()
    note("INFO", f"완료: state={state(env, a)} buttons={buttons()}")
    btn("확인").click(); flush()
    note("INFO", f"확인: visible={card.isVisible()} state={state(env, a)}")
    # undo after hide
    try:
        u = next(b for b in card.findChildren(QPushButton) if b.property('role') == 'undo')
        u.click(); flush()
        note("INFO", f"되돌리기 on hidden card: state={state(env, a)}")
    except StopIteration:
        note("INFO", "no undo button after 확인")
    # next refresh: does the task alert again after undo?
    tick(1)
    note("INFO", f"after undo+refresh card={ov._alert is not None and ov._alert.isVisible()}")


def f_batch():
    ids = [add(f"묶음 업무 {i}", 1) for i in range(3)]
    w.refresh(); flush(); tick(2)
    note("INFO", f"batch card buttons={buttons()}")
    card = ov._alert
    if card:
        grab(card, "reminder_batch")
        next(b for b in card.findChildren(QPushButton) if b.text() == "관련 업무").click(); flush()
        note("INFO", f"관련 업무 -> card visible={card.isVisible()}")
    # snooze path
    b = add("연기 업무", 1)
    tick(2)
    note("INFO", f"snooze task card buttons={buttons()}")
    if ov._alert:
        for t in buttons():
            if "연기" in t:
                next(x for x in ov._alert.findChildren(QPushButton) if x.text() == t).click(); flush()
        note("INFO", f"after snooze: visible={ov._alert.isVisible() if ov._alert else None}")
    tick(61)
    note("INFO", f"after 61 min: card={buttons()}")
    # archive while the card shows
    c = add("보관될 업무", 1)
    tick(2)
    card = ov._alert
    PlanningStore(s).archive_task(c); w.refresh(); flush()
    note("INFO", f"archived under card: card visible={card.isVisible() if card else None} (sync closes it?)")


def f_mute_undo():
    a = add("끄기 업무", 1)
    w.refresh(); flush(); tick(2)
    card = ov._alert
    mute = next(b for b in card.findChildren(QPushButton) if b.property("role") == "mute")
    mute.click(); flush()
    note("INFO", f"mute: setting={s.get_setting(f'notification_task:{a}')} buttons={buttons()}")
    u = next(b for b in card.findChildren(QPushButton) if b.property("role") == "undo")
    u.click(); flush()
    note("INFO", f"undo mute: setting={s.get_setting(f'notification_task:{a}')!r}")
    # undo restores previous=None -> set_setting(key, None) deletes?
    note("INFO", f"setting row exists={s._connection.execute(chr(83)+'ELECT count(*) FROM settings WHERE key=?', (f'notification_task:{a}',)).fetchone()[0] if False else 'n/a'}")


globals()["f_" + which]()
H.finish()
