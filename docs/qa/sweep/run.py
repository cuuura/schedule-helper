"""run.py <script> <scenario...> : run each scenario in its own process with a hard timeout (py312direct only)."""
import os, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__))
script, names = sys.argv[1], sys.argv[2:] or [""]
env = dict(os.environ)
env.setdefault("SW_CAPTURES", r"C:\Users\agent\AppData\Local\Temp\claude\C--Users-agent-work\bd3275ad-77e1-547e-9280-7d5a8d96fbd3\scratchpad\rc62_sweep")
py = r"C:\Users\agent\work\sh-verify-20261206\py312direct\python.exe"
for n in names:
    cmd = [py, script] + ([n] if n else [])
    try:
        r = subprocess.run(cmd, cwd=here, env=env, capture_output=True, text=True, timeout=int(env.get("SW_RUN_TIMEOUT", "140")), encoding="utf8", errors="replace")
        out = r.stdout + r.stderr + "\n[exit code %s]" % r.returncode
    except subprocess.TimeoutExpired as e:
        out = "TIMEOUT " + str(e.stdout)[-500:]
    print(f"===== {script} {n}")
    print("\n".join(l for l in out.splitlines() if not l.startswith("[CAPTURE]"))[-6000:])
