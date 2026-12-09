"""ES general settings: undo / reset-defaults / category-notification interplay."""
from common import *
from ui_ids import *
from PySide6.QtWidgets import QPushButton, QLabel
patch_dialogs()
# confirm_reset uses QMessageBox.exec + clickedButton: auto-accept
from schedule_helper import qt_settings_nav as nav
nav.confirm_reset = lambda *a, **k: True
import schedule_helper.qt_preferences as qp
qp.confirm_reset = lambda *a, **k: True

store, ws = make()
nav_action(ws, "settings").trigger(); pump()
show_settings_category(ws, "general"); pump()
panel = ws.preferences_panel
def line():
    pg = ws.settings_page.currentWidget()
    for l in pg.findChildren(QLabel, "settings.changeLine"):
        if l.isVisible(): return l.text()
def undo_btn():
    pg = ws.settings_page.currentWidget()
    b = pg.findChild(QPushButton, "settings.undo"); return b
print("A0 line", repr(line()), "undo visible", undo_btn().isVisible())
# A1 change notification mode, switch category, come back, undo twice
preset_option(panel, "notificationMode", 2).click(); pump()
print("A1 mode", store.get_setting("notification_mode"), repr(line()))
show_settings_category(ws, "categories"); pump(); show_settings_category(ws, "general"); pump()
print("A2 after switch line", repr(line()), "undo vis", undo_btn().isVisible())
undo_btn().click(); pump()
print("A3 after undo1", store.get_setting("notification_mode"), repr(line()), "undo vis", undo_btn().isVisible())
undo_btn().click(); pump()
print("A4 after undo2", store.get_setting("notification_mode"), repr(line()), "undo vis", undo_btn().isVisible())
print("A4 radio checked", [preset_option(panel, "notificationMode", i).isChecked() for i in range(4) if True])
# A5 reset defaults then undo
preset_option(panel, "notificationMode", 3).click(); pump()
preset_option(panel, "notificationMode", 0).click(); pump()
print("A5 mode", store.get_setting("notification_mode"), repr(line()))
reset = ws.settings_page.currentWidget().findChild(QPushButton, "settings.resetDefaults.general")
reset.click(); pump()
print("A6 after reset", store.get_setting("notification_mode"), repr(line()))
undo_btn().click(); pump()
print("A7 after undo of reset", store.get_setting("notification_mode"), repr(line()))
reset.click(); pump(); reset.click(); pump()
print("A8 double reset", repr(line()))
print("DIALOGS", DIALOGS[-5:])
# B: category notification then tasks keep category
store.save_category("업무A", "#112233")
cats = {c["name"]: c for c in store.categories()}
print("cats", list(cats))
t1 = store.add_manual("보고서 작성", "2026-12-20", category="업무A")
t2 = store.add_manual("메일", None, category="업무A")
def cat_of(t):
    r = store._connection.execute("SELECT category FROM task_board WHERE task_id=?", (t,)).fetchone()
    return r[0] if r else None
print("B0 cats", cat_of(t1), cat_of(t2))
cid = [c for c in store.categories() if c["name"] == "업무A"][0]["id"]
store.save_category("업무A", None, category_id=cid, notification=3)
print("B1", cat_of(t1), cat_of(t2), [ (c["id"], c["name"], c["color"]) for c in store.categories()])
# reset defaults on general page removes category exception
ws.preferences_panel.refresh_saved_settings()
ok = ws.preferences_panel.reset_defaults()
print("B2 reset ok", ok, cat_of(t1), cat_of(t2), store.get_setting("notification_category:업무A"))
undo_btn().click(); pump()
print("B3 undo", cat_of(t1), cat_of(t2), store.get_setting("notification_category:업무A"), [ (c["id"], c["name"], c["color"]) for c in store.categories()])
# rename category with exception
store.save_category("업무B", None, category_id=cid)
print("B4 rename", cat_of(t1), store.get_setting("notification_category:업무B"), store.get_setting("notification_category:업무A"))
store.close()
