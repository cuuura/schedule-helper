"""Shared helpers: scripted QDialog.exec for the save dialogs of the settings panels."""
from common import *
from ui_ids import *
from PySide6.QtWidgets import (QPushButton, QLabel, QLineEdit, QDialogButtonBox, QDialog, QSpinBox, QComboBox,
                               QCheckBox, QListWidget)
patch_dialogs()
FILL = {}
LAST = {}


def fake_exec(self):
    title = self.windowTitle()
    LAST["title"] = title
    if title in FILL:
        FILL[title](self)
    box = self.findChild(QDialogButtonBox)
    if box is None:
        return QDialog.Rejected
    box.button(QDialogButtonBox.Save).click()
    pump()
    LAST["status"] = [l.text() for l in self.findChildren(QLabel) if l.text()]
    if self.result() != QDialog.Accepted:
        self.reject()
        return QDialog.Rejected
    return QDialog.Accepted


QDialog.exec = fake_exec


def click(ws, name):
    b = ws.findChild(QPushButton, name)
    assert b is not None, name
    b.click(); pump()


def sel(listing, text):
    for i in range(listing.count()):
        if listing.item(i).text().startswith(text):
            listing.setCurrentRow(i); return True
    return False
