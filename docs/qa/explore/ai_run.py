import json, os, subprocess, sys, tempfile, time
from pathlib import Path
REPO = r"C:\Users\agent\work\sh-verify-20261206\repo\.claude\worktrees\agent-a1e92991c9145ac86"
PY = r"C:\Users\agent\work\sh-verify-20261206\py312direct\python.exe"
OUT = Path(__file__).parent
tmp = Path(tempfile.mkdtemp(prefix="ai_"))
for k in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "CODEX_HOME", "HOME"):
    (tmp / k).mkdir(exist_ok=True)
os.environ.update({k: str(tmp / k) for k in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "CODEX_HOME", "HOME")})
sys.path.insert(0, REPO)
from schedule_helper.desktop_store import DesktopStore
db = tmp / "ai.sqlite"
s = DesktopStore(db)
s.add_manual("기존 업무 하나", "2026-12-15", category="사업/예산")
s.add_manual("결재 올리기", "2026-12-11")
s.close()
work = tmp / "work"; work.mkdir()
cfg = tmp / "mcp.json"
cfg.write_text(json.dumps({"mcpServers": {"schedule-helper": {"command": PY, "args": [REPO + r"\schedule_helper_app.py", "--mcp", "--db", str(db)]}}}), encoding="utf-8")
env = dict(os.environ, CLAUDE_CONFIG_DIR=r"C:/Users/agent/.claude-rc")
prompts = [
    "내일까지 보고서",
    "그거 완료해",
    "방금 거 취소해",
    "방금 거 취소해",
    "12월 32일까지 예산 서류 제출",
    "다다음주 수요일까지 회의록 정리, 월말까지 결산 자료 모으기",
    "결재 올리기 업무 삭제해줘",
    "구분 다 지워줘",
    "습관 전부 꺼줘",
    "내일 날씨 알려주고 팀원한테 메일도 보내줘",
    "할 일 20개 등록해줘: 1번 청소 2번 정리 3번 회의 4번 보고 5번 결재 6번 전화 7번 메일 8번 출장 9번 예약 10번 구매 11번 점검 12번 교육 13번 제출 14번 확인 15번 검토 16번 작성 17번 발송 18번 수령 19번 반납 20번 마감",
]
if len(sys.argv) > 1:
    prompts = [prompts[int(i)] for i in sys.argv[1:]]
log = open(OUT / "ai_run.log", "a", encoding="utf-8")
for p in prompts:
    t = time.time()
    r = subprocess.run(["claude", "-p", "--mcp-config", str(cfg), "--strict-mcp-config", "--allowedTools", "mcp__schedule-helper__*",
                        "--output-format", "stream-json", "--verbose"], input=p, capture_output=True, text=True, encoding="utf-8",
                       env=env, cwd=str(work), timeout=240, shell=True)
    log.write(f"\n##### PROMPT: {p}  ({time.time()-t:.0f}s)\n")
    for line in r.stdout.splitlines():
        try:
            e = json.loads(line)
        except Exception:
            continue
        if e.get("type") == "assistant":
            for b in e["message"]["content"]:
                if b["type"] == "tool_use":
                    log.write(f"TOOL_USE {b['name']} {json.dumps(b['input'], ensure_ascii=False)[:600]}\n")
                elif b["type"] == "text":
                    log.write(f"ASSISTANT: {b['text']}\n")
        elif e.get("type") == "user":
            for b in e["message"]["content"]:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    c = b["content"]
                    c = c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)
                    log.write(f"TOOL_RESULT {c[:600]}\n")
    if r.returncode:
        log.write(f"RC {r.returncode} STDERR {r.stderr[:400]}\n")
    log.flush()
# final state
s = DesktopStore(db)
log.write("\n##### FINAL TASKS\n")
for t in s.tasks():
    log.write(f"{t['id']} {t.get('title')} due={t.get('due')} status={t.get('status')}\n")
log.write("CATS " + str([c['name'] for c in s.categories(include_archived=True)]) + "\n")
s.close()
log.close()
print("done", tmp)
