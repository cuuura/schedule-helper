"""Drive the MCP server over stdio with odd input."""
import json, os, subprocess, sys, tempfile, time, threading, sqlite3
from pathlib import Path
REPO = r"C:\Users\agent\work\sh-verify-20261206\repo\.claude\worktrees\agent-a1e92991c9145ac86"
PY = r"C:\Users\agent\work\sh-verify-20261206\py312direct\python.exe"
tmp = Path(tempfile.mkdtemp(prefix="mcp_"))
env = dict(os.environ)
for k in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "CODEX_HOME", "HOME"):
    (tmp / k).mkdir(exist_ok=True); env[k] = str(tmp / k)


sys.path.insert(0, REPO)
from schedule_helper.desktop_store import DesktopStore


def start(db):
    if Path(db).parent.exists() and not Path(db).exists() and "nodir" not in str(db):
        DesktopStore(db).close()
    return subprocess.Popen([PY, "-u", REPO + r"\schedule_helper_app.py", "--mcp", "--db", str(db)], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=str(tmp))


class C:
    def __init__(self, db):
        self.p = start(db); self.n = 0
        self.q = []
        threading.Thread(target=self._rd, daemon=True).start()
        self.err = []
        threading.Thread(target=lambda: [self.err.append(l) for l in self.p.stderr], daemon=True).start()

    def _rd(self):
        for l in self.p.stdout:
            self.q.append(l)

    def raw(self, data: bytes, wait=1.5):
        before = len(self.q)
        try:
            self.p.stdin.write(data); self.p.stdin.flush()
        except Exception as e:
            return f"WRITE FAIL {e!r}"
        t = time.time()
        while time.time() - t < wait:
            if len(self.q) > before and data.endswith(b"\n"): time.sleep(0.2); break
            time.sleep(0.05)
        return [l.decode("utf-8", "replace")[:3000000] for l in self.q[before:]]

    def rpc(self, method, params=None, wait=3):
        self.n += 1
        msg = {"jsonrpc": "2.0", "id": self.n, "method": method}
        if params is not None: msg["params"] = params
        return self.raw((json.dumps(msg, ensure_ascii=False) + "\n").encode(), wait)

    def call(self, name, args=None):
        return self.rpc("tools/call", {"name": name, "arguments": args if args is not None else {}})

    def alive(self): return self.p.poll() is None


def show(label, r):
    print(f"--- {label}\n   ", r if isinstance(r, str) else "\n    ".join(r) or "(no reply)")


db = tmp / "m.sqlite"
c = C(db)
show("call before initialize", c.call("today_briefing"))
show("initialize", c.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "explorer", "version": "1"}}))
c.raw(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
show("garbage", c.raw(b"this is not json\n"))
show("empty line", c.raw(b"\n"))
show("json array", c.raw(b"[1,2,3]\n"))
show("json null", c.raw(b"null\n"))
show("json number", c.raw(b"42\n"))
show("batch", c.raw(b'[{"jsonrpc":"2.0","id":900,"method":"tools/list"}]\n'))
show("invalid utf8", c.raw(b'\xff\xfe\x00\n'))
show("unknown method", c.rpc("nope"))
show("unknown tool", c.call("delete_task", {"task_id": 1}))
show("tools/call no params", c.rpc("tools/call"))
show("tools/call params list", c.rpc("tools/call", []))
show("tools/call name int", c.rpc("tools/call", {"name": 5}))
show("args string", c.rpc("tools/call", {"name": "add_task", "arguments": "x"}))
show("add_task title int", c.call("add_task", {"title": 123}))
show("add_task due 12-32", c.call("add_task", {"title": "x", "due": "2026-12-32"}))
show("add_task due 2026-02-30", c.call("add_task", {"title": "x", "due": "2026-02-30"}))
show("add_task due 2026-1-5", c.call("add_task", {"title": "x", "due": "2026-1-5"}))
show("add_task due far", c.call("add_task", {"title": "x", "due": "9999-12-31"}))
show("add_task due past", c.call("add_task", {"title": "과거", "due": "1999-01-01"}))
show("add_task title empty", c.call("add_task", {"title": ""}))
show("add_task title 201", c.call("add_task", {"title": "가" * 201}))
show("add_task title nul/ctrl", c.call("add_task", {"title": "a\u0000b\u0007"}))
show("add_task due_time 25:00", c.call("add_task", {"title": "t", "due": "2026-12-20", "due_time": "25:00"}))
show("add_task due_time w/o due", c.call("add_task", {"title": "t2", "due_time": "10:00"}))
show("add_task extra field", c.call("add_task", {"title": "t3", "bogus": 1}))
show("add_task category unknown", c.call("add_task", {"title": "t4", "category": "없는구분"}))
show("get_task 0/neg/huge/str/float", [c.call("get_task", {"task_id": v})[0][:140] for v in (0, -1, 2**70, "1", 1.5, True, None)])
show("set_status bad", c.call("set_status", {"task_id": 1, "status": "삭제"}))
show("undo_last twice", [c.call("undo_last")[0][:200], c.call("undo_last")[0][:200], c.call("undo_last")[0][:200]])
show("add_tasks 21", c.call("add_tasks", {"tasks": [{"title": f"t{i}"} for i in range(21)]}))
show("add_tasks 20", c.call("add_tasks", {"tasks": [{"title": f"n{i}", "due": "2026-12-31"} for i in range(20)]}))
show("add_tasks 20 again (dup)", c.call("add_tasks", {"tasks": [{"title": f"n{i}", "due": "2026-12-31"} for i in range(20)]}))
show("add_tasks with 1 bad", c.call("add_tasks", {"tasks": [{"title": "ok1"}, {"title": ""}, {"title": "ok3"}]}))
show("list_tasks query injection", c.call("list_tasks", {"query": "%' OR 1=1 --"}))
show("list_tasks due_from>due_to", c.call("list_tasks", {"due_from": "2026-12-31", "due_to": "2026-01-01"}))
show("list_tasks status bad", c.call("list_tasks", {"status": "삭제됨"}))
show("set_categories delete all", c.call("set_categories", {"categories": []}))
show("set_categories 1", c.call("set_categories", {"categories": ["하나"]}))
show("set_habits empty", c.call("set_habits", {}))
show("set_habits disable nonexistent", c.call("set_habits", {"disable": [9999]}))
show("set_habits all off none", c.call("set_habits", {"disable": []}))
show("list_inbox", c.call("list_inbox"))
show("read_inbox_item 999", c.call("read_inbox_item", {"source_id": 999}))
show("file_inbox_item 999", c.call("file_inbox_item", {"source_id": 999, "tasks": [{"title": "x"}]}))
# huge line
big = b'{"jsonrpc":"2.0","id":77,"method":"tools/call","params":{"name":"add_task","arguments":{"title":"' + b"a" * (6 * 1024 * 1024) + b'"}}}\n'
t = time.time(); r = c.raw(big, wait=10); print("--- huge 6MB line", [x[:200] for x in r] if not isinstance(r, str) else r, round(time.time() - t, 1), "alive", c.alive())
show("after huge: ping", c.rpc("ping"))
show("still alive today_briefing", c.call("today_briefing")[0][:200] if c.alive() else "DEAD")
print("stderr tail", [e.decode("utf-8", "replace")[:200] for e in c.err[-5:]])
c.p.stdin.close(); time.sleep(1); print("exit after EOF", c.p.poll())
# DB missing directory
c2 = C(tmp / "nodir" / "x.sqlite")
time.sleep(1.5)
show("missing dir db: init", c2.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "e", "version": "1"}}))
show("missing dir db: call", c2.call("today_briefing"))
print("alive", c2.alive(), [e.decode("utf-8", "replace")[:300] for e in c2.err[-5:]])
# DB removed while running
c3 = C(tmp / "r.sqlite")
c3.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "e", "version": "1"}})
show("ok before", c3.call("add_task", {"title": "살아있음"})[0][:150])
try:
    os.remove(tmp / "r.sqlite"); print("removed db file")
except Exception as e:
    print("cannot remove while open:", e)
show("after removal list", c3.call("list_tasks")[0][:250])
# locked db: external connection holds an exclusive write lock
c4 = C(tmp / "l.sqlite")
c4.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "e", "version": "1"}})
c4.call("add_task", {"title": "a"})
lock = sqlite3.connect(tmp / "l.sqlite", timeout=1, isolation_level=None)
lock.execute("BEGIN EXCLUSIVE")
t = time.time(); r = c4.call("add_task", {"title": "locked add"}); print("--- locked add", [x[:250] for x in r], round(time.time() - t, 1))
t = time.time(); r = c4.call("list_tasks"); print("--- locked list", [x[:250] for x in r], round(time.time() - t, 1))
lock.execute("ROLLBACK")
show("after unlock list", c4.call("list_tasks")[0][:200])
for x in (c, c2, c3, c4):
    try: x.p.kill()
    except Exception: pass
