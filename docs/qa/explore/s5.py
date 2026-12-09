"""AI connection page + wizard with fake backends, odd orders."""
from harness import *
import schedule_helper.qt_agent_connection as m
from schedule_helper import agent_registration as reg
from unittest import mock
import subprocess
mock.patch("subprocess.Popen", side_effect=AssertionError("real subprocess")).start()
store = DesktopStore(TMP / "ai.sqlite")


def page(det, **kw):
    b = m.PreviewBackend(det)
    p = m.AgentConnectionPage(store, backend=b, runner=m.InlineRunner(), auto_refresh=False, **kw)
    p.resize(900, 800); p.show(); p.set_detection(det); pump()
    return p, b


def vis(p):
    out = []
    for b in p.findChildren(QPushButton):
        if b.isVisible():
            out.append((b.objectName(), b.text(), b.isEnabled()))
    return out


# 1 nothing detected, copy report
p, b = page(m.make_detection())
p.report_button.click(); pump()
print("1 report calls", b.calls, "| msg", p.message.text(), "| cards", [(t, c.chip.text()) for t, c in p.cards.items()])
print("1 clipboard", QApplication.clipboard().text()[:80])
# detection None report
p.detection = None
p.copy_report(); pump(); print("1b report w/o detection:", QApplication.clipboard().text()[:60])
# 2 approval change while codex not installed
p.set_approval("prompt"); pump(); print("2 approval when not registered:", p.message.text(), "| setting", store.get_setting("agent.codex_approval"))
p.set_approval("bogus"); p.set_approval("approve"); pump()
print("2b", p.message.text(), store.get_setting("agent.codex_approval"))
# 3 codex registered -> approval change reregisters
p, b = page(m.make_detection(codex=dict(installed=True, logged_in=True, registered=True), claude=dict(installed=True, registered=True)))
print("3 buttons", vis(p))
p.set_approval("prompt"); pump(); print("3 msg", p.message.text(), [c for c in b.calls if c[0] == "register"])
# change approval twice in a row, unregistered result false
b.register_result = reg.RegResult(False, "toml", "쓰지 못했습니다", changed=False)
p.set_approval("approve"); pump(); print("3b msg", p.message.text(), "| store", store.get_setting("agent.codex_approval"), "| buttons checked", p.approve_button.isChecked())
# 4 disconnect then guide
card = p.cards[m.CLAUDE]
card.disconnect_button.click(); pump()
print("4 confirm visible", card.confirm.isVisible())
card.confirm_yes.click(); pump()
print("4 after disconnect msg:", p.message.text(), "| calls", [c for c in b.calls if c[0] == "unregister"])
print("4 chip after (detection unchanged in fake):", card.chip.text(), vis(p)[:6])
# 5 guide button repeatedly -> wizard opened how many times
opened = []
p2, b2 = page(m.make_detection(claude=dict(installed=True, registered=True)))
p2.wizard_opened.connect(opened.append)
p2.guide_button.click(); pump(); first = p2.wizard
p2.guide_button.click(); pump(); second = p2.wizard
print("5 wizards", first is second, opened, [w for w in app.topLevelWidgets() if isinstance(w, m.AgentSetupWizard)].__len__())
for w in app.topLevelWidgets():
    if isinstance(w, m.AgentSetupWizard):
        print("   wizard visible", w.isVisible(), "stack", w.stack.currentIndex() if hasattr(w, "stack") else None)
# 6 wizard with install flow
store2 = store
b3 = m.PreviewBackend(m.make_detection())
w = m.AgentSetupWizard(store, m.CLAUDE, backend=b3, detection=b3.detection, runner=m.InlineRunner(), entry_check_ms=0)
w.resize(760, 640); w.show(); pump()
def wbtns(w):
    return [(x.objectName(), x.text(), x.isEnabled()) for x in w.findChildren(QPushButton) if x.isVisible()]
print("6 wizard first page", wbtns(w))
grab(w, "wiz-first")
store.close()
