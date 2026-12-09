"""Quick entry popup open while habits / categories change underneath."""
from harness import *
from PySide6.QtWidgets import QLineEdit

store, ws = make()
store.save_habit("category", "공문", "1")
store.save_habit("default_clock", "공문", "09:30")
pop = ws.open_quick_entry(); pump()
name = pop.findChild(QLineEdit, "manual.name")
cat = pop.findChild(QComboBox, "manual.category")
name.setText("공문 회신"); pump()
print("1 category after habit:", cat.currentText(), "| summary:", pop.findChild(QLabel, "manual.habitSummary").text())
# stop habit while popup open (store level = what settings panel does)
h = [x for x in store.work_habits() if x["kind"] == "category"][0]
store.save_habit(h["kind"], h["match_text"], h["effect"], enabled=False, habit_id=h["id"], expected_revision=h["revision"])
pump()
print("2 after stop (no retype):", cat.currentText())
name.setText("공문 회신2"); pump()
print("3 after retype:", cat.currentText(), "| summary:", pop.findChild(QLabel, "manual.habitSummary").text())
# restore category habit then archive category under open popup
store.undo_habit(h["id"], h["revision"] + 1); pump()
name.setText("공문 회신3"); pump()
print("4 re-enabled:", cat.currentText())
store.delete_category(1, archive=True); pump()
err = pop.findChild(QLabel, "manual.error") or [l for l in pop.findChildren(QLabel) if l.objectName().endswith("rror")]
box = pop.findChild(QDialogButtonBox)
box.button(QDialogButtonBox.Save).click(); pump()
print("5 submit with archived category -> visible:", pop.isVisible(), [l.text() for l in pop.findChildren(QLabel) if l.text()][-3:])
print("tasks:", [(t["id"], t["title"]) for t in store.tasks()])
# the settings list refresh while the popup is open: still open?
print("popup obj names", [l.objectName() for l in pop.findChildren(QLabel)][:8])
store.close()
