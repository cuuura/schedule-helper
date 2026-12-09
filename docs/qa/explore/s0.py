from common import *
from ui_ids import *
from PySide6.QtWidgets import QPushButton, QComboBox, QLineEdit, QCheckBox
store, ws = make()
nav_action(ws, "settings").trigger()
pump()
for k in SETTINGS_CATEGORIES:
    show_settings_category(ws, k)
    pump()
    pg = ws.settings_page.currentWidget()
    print("==", k)
    for b in pg.findChildren(QPushButton):
        if b.isVisible():
            print("  btn", repr(b.objectName()), repr(b.text()))
    for b in [x for t in (QLineEdit, QComboBox, QCheckBox) for x in pg.findChildren(t)]:
        if b.isVisible():
            print("  fld", type(b).__name__, repr(b.objectName()), repr(b.accessibleName()))
