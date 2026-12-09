"""ES habits via the real panel."""
from harness import *

store, ws = make()
nav_action(ws, "settings").trigger(); pump()
show_settings_category(ws, "habits"); pump()
m = ws.metadata_settings


def hrows():
    return [m.habit_rows.item(i).text() for i in range(m.habit_rows.count())]


def habit_fill(match, kind_idx=0, value=None, prio=None, enabled=None):
    def f(d):
        edits = d.findChildren(QLineEdit)
        edits[0].setText(match)
        d.findChildren(QComboBox)[0].setCurrentIndex(kind_idx)
        if value is not None:
            k = d.findChildren(QComboBox)[0].currentData()
            if k == "reminder_start":
                d.findChildren(QSpinBox)[0].setValue(value)
            elif k == "default_clock":
                edits[1].setText(value)
            elif k == "category":
                d.findChildren(QComboBox)[1].setCurrentIndex(value)
        if prio is not None:
            d.findChildren(QSpinBox)[-1].setValue(prio)
        if enabled is not None:
            d.findChildren(QCheckBox)[-1].setChecked(enabled)
    return f


def add_habit(*a, **k):
    FILL["업무 습관 편집"] = habit_fill(*a, **k); LAST.clear(); click(ws, "meta.habitAdd")
    st = [x for x in (LAST.get("status") or []) if x not in ("입력에 포함된 문구", "동작", "적용 값", "우선순위")]
    return st, m.notice.text()


print("EMPTY", add_habit(""))
print("SPACES", add_habit("   "))
print("A", add_habit("공문", 0, 1)); print(hrows())
print("DUP", add_habit("공문", 0, 1))
print("CONFLICT same prio diff cat", add_habit("공문서", 0, 2))
print("diff prio", add_habit("공문서", 0, 2, prio=5)); print(hrows())
print("SUBSTR other kind", add_habit("공문", 1, 3)); print(hrows())
print("CLOCK bad", add_habit("회의", 2, "25:99"))
print("CLOCK 9:5", add_habit("회의", 2, "9:5"))
print("CLOCK ok", add_habit("회의", 2, "09:30"))
print("REMIND 366", add_habit("제출", 1, 366))
print("MATCH 300", add_habit("가" * 300, 1, 2))
print("MATCH emoji", add_habit("🎉", 1, 2))
print(hrows())
sel(m.habit_rows, "‘공문’")
click(ws, "meta.habitStop"); print("STOP", m.notice.text(), hrows()[:2])
click(ws, "meta.habitStop"); print("STOP2 (nothing selected)", repr(m.notice.text()))
sel(m.habit_rows, "‘공문’"); click(ws, "meta.habitStop"); print("STOP3 already stopped", repr(m.notice.text()))
for i in range(3):
    sel(m.habit_rows, "‘공문’"); click(ws, "meta.habitUndo"); print("UNDO", i, m.notice.text(), hrows()[:2])
print([(h['id'], h['match_text'], h['effect'], h['priority'], h['enabled']) for h in store.work_habits()])
# restart conflicting stopped habit
sel(m.habit_rows, "‘공문’")
FILL["업무 습관 편집"] = habit_fill("공문", 0, 2, enabled=True)
LAST.clear(); click(ws, "meta.habitEdit"); print("EDIT re-enable w/ conflict", LAST.get("status"), m.notice.text())
store.close()
