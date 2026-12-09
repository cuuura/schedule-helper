"""문제 해결: setup reopen, workspace reset cancel steps; 확인함 interplay."""
from harness import *
from PySide6.QtWidgets import QWizard, QMessageBox
import schedule_helper.onboarding as ob
from schedule_helper.qt_workspace_reset import WorkspaceResetDialog

store, ws = make()
store.set_setting("setup_completed_version", "1")
store.add_manual("업무 하나", "2026-12-20")
store.add_manual("업무 둘", None)
nav_action(ws, "settings").trigger(); pump()
show_settings_category(ws, "troubleshoot"); pump()
STATE = {}


def state():
    db = store._connection
    if not db.execute("select 1 from sqlite_master where name='onboarding_state'").fetchone(): return (store.get_setting("setup_step"), store.get_setting("setup_completed_version"), "no table")
    return (store.get_setting("setup_step"), store.get_setting("setup_completed_version"),
            [tuple(r) for r in db.execute("select step,disposition,completed_utc is not null from onboarding_state")])


# 1 reopen setup, go to step 3, cancel, reopen
def fake_wiz_exec(self):
    STATE["title"] = self.windowTitle(); STATE["start"] = self.currentId()
    for _ in range(STATE.get("go", 0)):
        self.next(); pump()
    STATE["at"] = self.currentId()
    if STATE.get("finish"):
        self.accept()
    else:
        self.reject()
    return 0


ob.SetupWizard.exec = fake_wiz_exec
print("0 before", state())
STATE.update(go=3); click(ws, "prefs.setup"); pump(); print("1 reopen->step3->cancel", STATE, state())
STATE.update(go=0); click(ws, "prefs.setup"); pump(); print("2 reopen again starts at", STATE["start"], state())
# 3 finish with blank work end after earlier setup: does it clear work_end?
store.set_setting("work_end", "18:00")
STATE.update(go=4, finish=True); click(ws, "prefs.setup"); pump()
print("3 finish reopened wizard: work_end now", store.get_setting("work_end"), "(was 18:00 but wizard field prefilled)", state())
STATE.clear()

# reset flow
PROMPT = {"mode": "cancel"}


def fake_reset_exec(self):
    PROMPT["seen"] = (self.windowTitle(), self.count_table.text())
    if PROMPT["mode"] == "skip":
        self.skip_backup.setChecked(True)
        return QDialog.Accepted
    return QDialog.Accepted if PROMPT["mode"] == "accept" else QDialog.Rejected


WorkspaceResetDialog.exec = fake_reset_exec
ANSWER = {"btn": "stop"}


def fake_box_exec(self):
    DIALOGS.append(("box", [self.windowTitle(), self.text()]))
    for b in self.buttons():
        if (ANSWER["btn"] == "go") == (b.text() == "복구 사본 없이 초기화"):
            self._clicked = b
            break
    return 0


QMessageBox.exec = fake_box_exec
QMessageBox.clickedButton = lambda self: getattr(self, "_clicked", None)


def review_rows():
    return [(r["kind"], r["title"][:30]) for r in ws.review_items]


# a) request twice via button
click(ws, "prefs.workspaceReset"); print("4a request 1:", review_rows(), "section", ws.section)
nav_action(ws, "settings").trigger(); pump(); show_settings_category(ws, "troubleshoot"); pump()
click(ws, "prefs.workspaceReset"); print("4b request 2:", review_rows())
# open row -> cancel
ws.entries.setCurrentRow(0)
ws.open_row(ws.entries.item(0)); pump()
print("5 after cancel at dialog:", review_rows(), "active", ws._workspace_reset_active, "tasks", len(store.tasks()))
# request again -> skip backup -> cancel at second confirm
click(ws, "prefs.workspaceReset") if False else None
ws.request_workspace_reset(); pump()
PROMPT["mode"] = "skip"; ANSWER["btn"] = "stop"
ws.open_row(ws.entries.item(0)); pump()
print("6 skip->cancel second:", review_rows(), "active", ws._workspace_reset_active, "tasks", len(store.tasks()), DIALOGS[-1:])
# open again right away, accept normally but blocked by open quick popup
PROMPT["mode"] = "accept"
pop = ws.open_quick_entry(); pump()
ws.open_row(ws.entries.item(0)); pump()
print("7 blocked by quick popup:", DIALOGS[-1:], "tasks", len(store.tasks()))
pop.reject(); pump()
# open the row twice via context menu equivalent? check for menu on entries
print("entries policy", ws.entries.contextMenuPolicy(), "row0", ws.entries.item(0).text()[:40] if ws.entries.count() else None)
store.close()
