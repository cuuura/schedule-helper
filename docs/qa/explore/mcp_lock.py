import sys
sys.argv = ["x"]
exec(open(__file__.replace("mcp_lock.py", "mcp_direct.py"), encoding="utf-8").read().split("db = tmp / \"m.sqlite\"")[0])
init = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "e", "version": "1"}}
c4 = C(tmp / "l.sqlite")
c4.rpc("initialize", init)
c4.call("add_task", {"title": "a"})
lock = sqlite3.connect(tmp / "l.sqlite", timeout=1, isolation_level=None)
lock.execute("BEGIN EXCLUSIVE")
for tool, args in (("add_task", {"title": "locked add"}), ("list_tasks", {}), ("today_briefing", {}), ("undo_last", {})):
    t = time.time()
    r = c4.call(tool, args)
    n = 0
    while not r and time.time() - t < 90:
        time.sleep(1)
        r = [x.decode("utf-8","replace")[:300] for x in c4.q[-1:]]
        if r and f'"id":{c4.n}' not in r[0]:
            r = []
    print(tool, "->", [x[:250] for x in r], round(time.time() - t, 1), flush=True)
lock.execute("ROLLBACK")
print("after unlock", c4.call("list_tasks", {"query": "locked"})[0][:200])
c4.p.kill()
