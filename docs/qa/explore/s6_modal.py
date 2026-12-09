import sys, os
sys.path.insert(0, os.path.dirname(__file__))
from harness import *
from schedule_helper.qt_overlay import OverlayController
store, w = make()
overlay = OverlayController(w.open_dashboard, w.open_quick_entry, w.complete, settings=store)
w.attach_overlay(overlay)

# Ctrl+Space twice (hotkey handler = _visit_quick)
overlay._visit_quick(); app.processEvents(); e1 = w.entry
child(e1, "manual.name").setText("핫키 입력중")
overlay._visit_quick(); app.processEvents()
log("a1 hotkey twice: same popup", w.entry is e1, "visible", e1.isVisible(), "text kept", child(e1, "manual.name").text())
e1.reject()

# modal 직접 등록 (from paste window) then hotkey
w.open_input(); app.processEvents(); d = w.dialog
d.typed.setText("모달 테스트 원문"); app.processEvents()
result = {}
def during():
    overlay._visit_quick(); app.processEvents()
    e = w.entry
    result["entry"] = e is not None and e.isVisible()
    result["modal"] = QApplication.activeModalWidget().windowTitle() if QApplication.activeModalWidget() else None
    result["active"] = QApplication.activeWindow().windowTitle() if QApplication.activeWindow() else None
    if e is not None:
        result["entry_enabled"] = e.isEnabled()
        result["blocked"] = QApplication.activeModalWidget() is not None and QApplication.activeModalWidget() is not e
        try: child(e, "manual.name").setText("모달 중 입력"); save_btn(e).click(); app.processEvents(); result["registered_during_modal"] = [t["title"] for t in store.tasks()]
        except Exception as x: result["err"] = repr(x)
    for m in app.topLevelWidgets():
        if m.isVisible() and m.windowTitle() == "직접 등록" and m is not (w.entry): result.setdefault("closed", []).append(m);
    mod = QApplication.activeModalWidget()
    if mod is not None: mod.reject()
QTimer.singleShot(300, during)
d.manual.click(); app.processEvents()
log("b1 modal result", result)
log("b2 after: popup visible", w.entry.isVisible() if w.entry else None, "paste dlg visible", d.isVisible())
log("DIALOGS", DIALOGS)
