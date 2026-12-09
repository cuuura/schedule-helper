"""E: MCP undo_last vs app-side undo, task id floor after reset (no GUI)."""
import faulthandler, os, sys, tempfile
from datetime import date
from pathlib import Path
faulthandler.dump_traceback_later(100, exit=True)
TMP = tempfile.mkdtemp(prefix="swm_")
for k in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "CODEX_HOME", "HOME"):
    os.environ[k] = os.path.join(TMP, k); os.makedirs(os.environ[k], exist_ok=True)
REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.mcp_server import McpServer
from schedule_helper.command_store import CommandService
TODAY = date(2026, 12, 9)
path = Path(TMP) / "w.db"
store = DesktopStore(path, product_profile=True)
srv = McpServer(path, today=lambda: TODAY, notify=lambda: None)
_i = [0]


def call(name, **a):
    _i[0] += 1
    r = srv.handle({"jsonrpc": "2.0", "id": _i[0], "method": "tools/call", "params": {"name": name, "arguments": a}})["result"]
    return ("ERR " if r.get("isError") else "OK  ") + r["content"][0]["text"].replace("\n", " / ")[:420]


def titles():
    return [(t["id"], t["title"], t["status"]) for t in store.tasks()]


def p(tag, text):
    print(f"[{tag}] {text}", flush=True)


# M1: two AI batches, app-side undo of the newest, then undo_last
p("M1", call("add_task", title="AI 첫째", due="2026-12-20"))
p("M1", call("add_task", title="AI 둘째", due="2026-12-21"))
ids = {t["title"]: t["id"] for t in store.tasks()}
ch = CommandService(store).recent_task_change(ids["AI 둘째"])
p("M1", f"app history row for 둘째: {ch and (ch['transaction'], ch['closed'])}")
if ch:
    n = CommandService(store).restore_transaction(ch["transaction"])
    p("M1", f"app-side undo of 둘째 -> rows={n} tasks={titles()}")
p("M1", "then MCP undo_last: " + call("undo_last"))
p("M1", f"tasks={titles()}")
# M2: undo_last twice, nothing left
p("M2", call("undo_last"))
# M3: id floor: ids after undo deletion
p("M3", call("add_task", title="새 셋째", due="2026-12-22"))
p("M3", f"tasks={titles()} (ids must not reuse deleted 1,2)")
# M4: app edits an AI task, then undo_last
p("M4", call("add_task", title="AI 넷째", due="2026-12-23"))
tid = [t["id"] for t in store.tasks() if t["title"] == "AI 넷째"][0]
store.set_status(tid, "하는 중")
p("M4", "undo_last after app changed status: " + call("undo_last"))
p("M4", f"tasks={titles()}")
p("M4", "skip_blocked: " + call("undo_last", skip_blocked=True))
p("M4", f"tasks={titles()}")
# M5: reset then new id
before = max(t["id"] for t in store.tasks())
c = CommandService(store)
review = c.request_workspace_reset("업무 데이터 초기화")
p("M5", f"review summary head: {review['summary'][:80]!r}")
c.apply(review["id"], review["fingerprint"], permanent=True, skip_recovery_copy=True)
p("M5", f"after reset tasks={titles()}")
nid = store.add_manual("리셋 뒤 첫 업무", "2026-12-30")
p("M5", f"max id before reset={before} new id={nid} (floor ok if new>{before})")
# via MCP too (other process connection)
p("M5", call("add_task", title="MCP 리셋 뒤", due="2026-12-30"))
p("M5", f"tasks={titles()}")
# M6: undo registration of last task then add again: id never reused
t = [t for t in store.tasks() if t["title"] == "MCP 리셋 뒤"][0]["id"]
p("M6", call("undo_last"))
nid2 = store.add_manual("undo 뒤 등록", "2026-12-31")
p("M6", f"undone id={t}, next id={nid2}")
# M7 undo_last text: set_categories then undo
p("M7", call("set_categories", categories=["가", "나", "다"]))
p("M7", call("undo_last"))
p("M7", call("list_categories"))
# M8 30 category limit
p("M8", call("set_categories", categories=[f"c{i}" for i in range(31)]))
p("M8", call("set_categories", categories=[f"c{i}" for i in range(30)]))
# M9 josa in undo text
p("M9", call("set_habits", habits=[{"contains": "공문", "category": "가"}]) if True else "")
p("M9", call("list_habits"))
store.close()
