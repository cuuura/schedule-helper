"""Backup / restore edge cases through the real BackupSettings page."""
from harness import *
import time, shutil, sqlite3
from PySide6.QtWidgets import QFileDialog, QWidget
store, ws = make()
for i in range(3):
    store.add_manual(f"업무{i}", "2026-12-2%d" % i)
nav_action(ws, "settings").trigger(); pump()
show_settings_category(ws, "backup"); pump()
bs = ws.findChild(QWidget, "backupSettings") or [w for w in ws.findChildren(QWidget) if type(w).__name__ == "BackupSettings"][0]
print("page", type(bs).__name__)
D = TMP / "bk"; D.mkdir()
ANS = {}
QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (ANS.get("save", ""), ""))
QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (ANS.get("open", ""), ""))
QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: ANS.get("dir", ""))


def wait(sec=8):
    t = time.time()
    while time.time() - t < sec:
        pump(2); time.sleep(0.05)
        if not bs.guard.busy:
            break
    pump(5)


def fb():
    return bs.feedback.text()


# 1 backup twice quickly
ANS["save"] = str(D / "a.sqlite3")
click(ws, "backup.save"); click(ws, "backup.save")
print("1 after double click (busy):", fb()); wait(); print("1 done:", fb(), (D / "a.sqlite3").exists())
# 2 backup again to same path -> overwrite prompt (auto Yes)
click(ws, "backup.save"); wait(); print("2 overwrite:", fb(), "dialogs", DIALOGS[-1:])
# 3 backup to current db
ANS["save"] = str(store.path)
click(ws, "backup.save"); print("3 to current db:", fb())
# 4 backup into nonexistent folder / reserved name
ANS["save"] = str(D / "nodir" / "x.sqlite3"); click(ws, "backup.save"); wait(); print("4 nonexistent dir:", fb())
ANS["save"] = "C:/Windows/System32/x.sqlite3"; click(ws, "backup.save"); wait(); print("4b system dir:", fb())
ANS["save"] = str(D / "CON.sqlite3"); click(ws, "backup.save"); wait(); print("4c CON:", fb())
ANS["save"] = str(D / ("가" * 300 + ".sqlite3")); click(ws, "backup.save"); wait(); print("4d long name:", fb())
# 5 restore: garbage file, empty, text, same path, current db
(D / "garbage.sqlite3").write_bytes(b"not a db at all" * 100)
(D / "empty.sqlite3").write_bytes(b"")
for name, src in (("garbage", D / "garbage.sqlite3"), ("empty", D / "empty.sqlite3"), ("missing", D / "nope.sqlite3"),
                  ("current", store.path)):
    ANS["open"] = str(src); ANS["save"] = str(D / f"restored_{name}.sqlite3")
    click(ws, "backup.restore"); wait(); print("5", name, "->", fb(), "| out exists", (D / f"restored_{name}.sqlite3").exists())
# 5e source == destination
ANS["open"] = str(D / "a.sqlite3"); ANS["save"] = str(D / "a.sqlite3")
before = (D / "a.sqlite3").stat().st_size
click(ws, "backup.restore"); wait(); print("5e src==dst ->", fb(), "size", before, (D / "a.sqlite3").stat().st_size if (D / "a.sqlite3").exists() else "GONE")
c = sqlite3.connect(D / "a.sqlite3"); print("   a.sqlite3 tasks:", c.execute("select count(*) from tasks").fetchone()); c.close()
# 5f good restore, adopt dialog -> yes
ANS["open"] = str(D / "a.sqlite3"); ANS["save"] = str(D / "restored_ok.sqlite3")
click(ws, "backup.restore"); wait(); print("5f good ->", fb(), "dialogs", [d for d in DIALOGS if "복원" in str(d) or "업무 DB" in str(d)][-1:])
# 6 restore with detail window open + task changed later
t = store.tasks()[0]
ws.detail(t["id"]) if False else None
# 7 extra backup folder: nonexistent / same as db folder / file
for lab, p in (("same dir as db", str(Path(store.path).parent)), ("C: root", "C:/"), ("backup dir itself", str(D))):
    ANS["dir"] = p; click(ws, "backup.extraChoose"); print("7", lab, "->", fb(), "| label", [l.text() for l in bs.findChildren(QLabel) if "추가" in l.text()][:1])
click(ws, "backup.extraClear"); print("7 clear:", fb())
click(ws, "backup.todayBackup"); wait(); print("8 today backup:", fb())
click(ws, "backup.todayBackup"); wait(); print("8b today backup again:", fb())
print("dialogs", DIALOGS[-6:])
store.close()
