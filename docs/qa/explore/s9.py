"""AI wizard with a deferred runner: close mid-install, reopen, late callbacks."""
from harness import *
import schedule_helper.qt_agent_connection as m
from unittest import mock
mock.patch("subprocess.Popen", side_effect=AssertionError("real subprocess")).start()
store = DesktopStore(TMP / "w9.sqlite")


class Deferred:
    def __init__(self): self.jobs = []
    def run(self, fn, cb): self.jobs.append((fn, cb))
    def flush(self):
        jobs, self.jobs = self.jobs, []
        for fn, cb in jobs:
            try: r = fn(); cb(r, None)
            except BaseException as e: cb(None, e)


def vis(w):
    return [(b.objectName(), b.text(), b.isEnabled()) for b in w.findChildren(QPushButton) if b.isVisible()]


b = m.PreviewBackend(m.make_detection(winget=True))
r = Deferred()
w = m.AgentSetupWizard(store, m.CLAUDE, backend=b, detection=b.detection, runner=r, entry_check_ms=0, auto_start=True)
w.resize(760, 640); w.show(); pump()
print("1 step", w.step, "jobs", len(r.jobs), "busy", w._install_busy)
print("1 buttons", vis(w))
grab(w, "wiz-installing")
# press 나중에 mid install
w.later_button.click(); pump()
print("2 after 나중에 visible", w.isVisible(), "cancel set", w._cancel.is_set(), "alive", w._alive)
try:
    r.flush(); pump(); print("3 late callback ok; calls", [c[0] for c in b.calls])
except Exception as e:
    import traceback; traceback.print_exc()
# reopen a new wizard: previous state not carried
w2 = m.AgentSetupWizard(store, m.CLAUDE, backend=b, detection=b.detection, runner=m.InlineRunner(), entry_check_ms=0)
w2.show(); pump()
print("4 reopen step", w2.step, "install rows", [x.state for x in w2.install_rows], "calls", [c for c in b.calls if c[0] == "install"])
w2.cancel_install(); pump(); print("5 cancel_install without a job:", w2.status_line.text() if w2.status_line.isVisible() else "(hidden)", w2._cancel.is_set())
# register path: not registered + installed
b2 = m.PreviewBackend(m.make_detection(claude=dict(installed=True, logged_in=True)))
w3 = m.AgentSetupWizard(store, m.CLAUDE, backend=b2, detection=b2.detection, runner=m.InlineRunner(), entry_check_ms=0)
w3.show(); pump()
print("6 register step", w3.step, vis(w3)[:10])
# change approval while not registered through wizard
try:
    w3._wizard_set_approval("prompt"); pump(); print("7 approval in wizard ok", store.get_setting("agent.codex_approval"))
except Exception as e:
    print("7 approval err", repr(e))
# claude running + register: asks quit; simulate quit false
b2.detection = m.make_detection(claude=dict(installed=True, running=True, logged_in=True))
w4 = m.AgentSetupWizard(store, m.CLAUDE, backend=b2, detection=b2.detection, runner=m.InlineRunner(), entry_check_ms=0)
w4.show(); pump(); print("8 running register step", w4.step, [x for x in vis(w4) if x[1]][:12])
grab(w4, "wiz-register-running")
store.close()
