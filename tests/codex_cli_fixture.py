"""A local one-shot `codex exec` fixture. Never contacts an external service."""

import json
import os
from pathlib import Path
import sys
import time

TASK = dict(title="안전점검표 제출", due_date="2028-05-12", date_status="explicit", date_evidence="제출 기한 2028-05-12",
            due_time=None, due_time_evidence=None, condition=None, category=None, category_evidence=None,
            group_label=None, group_evidence=None, schedule=None)
ANSWER = dict(tasks=[TASK], document=None, no_action_required=None)


def main():
    # A hosted runner's console code page cannot encode Korean; the fixture always speaks UTF-8.
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    mode, marker, command, *args = sys.argv[1:]
    assert command == "exec"
    assert all(name not in os.environ for name in ("OPENAI_API_KEY", "CODEX_API_KEY", "PYTHONPATH"))
    if mode.startswith("unknown_feature:"):
        name = mode.split(":", 1)[1]
        for index, item in enumerate(args[:-1]):
            if item == "--disable" and args[index + 1] == name:
                print(f"Error: Unknown feature flag: {name}", file=sys.stderr)
                return 1
    if mode.startswith("unknown_arg:"):
        flag = mode.split(":", 1)[1]
        if flag in args:
            print(f"error: unexpected argument '{flag}' found\n\n  tip: to pass '{flag}' as a value, use '-- {flag}'",
                  file=sys.stderr)
            return 1
    assert args[-1] == "-"
    assert args[args.index("-s") + 1] == "read-only"
    assert {"--skip-git-repo-check", "--ephemeral", "--output-schema", "-o"} <= set(args)
    settings = [args[i + 1] for i, item in enumerate(args[:-1]) if item == "-c"]
    instructions = next(value for value in settings if value.startswith("model_instructions_file="))
    path = json.loads(instructions.split("=", 1)[1])
    assert Path(path).read_text(encoding="utf-8").strip()
    schema = json.loads(Path(args[args.index("--output-schema") + 1]).read_text(encoding="utf-8"))
    assert schema["required"] == ["tasks", "document", "no_action_required"] and schema["additionalProperties"] is False
    images = [Path(args[i + 1]) for i, item in enumerate(args[:-1]) if item == "-i"]
    flags = sorted({item for item in args if item.startswith("-")} | {"-c:" + value.split("=")[0] for value in settings})
    Path(marker).with_suffix(".args").write_text(json.dumps(flags), encoding="utf-8")
    payload = sys.stdin.buffer.read().decode("utf-8")
    Path(marker).write_text(str(os.getpid()))
    answer_path = Path(args[args.index("-o") + 1])
    if mode == "stall":
        time.sleep(60)
        return 1
    if mode == "auth":
        print("ERROR: Not logged in. Please run `codex login`.", file=sys.stderr)
        return 1
    if mode == "limit":
        print("ERROR: You've hit your usage limit.", file=sys.stderr)
        return 1
    if mode == "network":
        print("ERROR: stream disconnected before completion: error sending request", file=sys.stderr)
        return 1
    if mode == "crash":
        print("fixture crash report", file=sys.stderr)
        return 3
    # Codex prints the prompt and progress on standard error; the app must not copy source text from it.
    print("workdir: fixture\nuser\n" + payload + "\ncodex\nfixture progress", file=sys.stderr)
    text = json.dumps(ANSWER, ensure_ascii=False)
    if mode == "malformed":
        answer_path.write_text("{not json", encoding="utf-8")
    elif mode == "empty":
        pass
    elif mode == "fenced":
        answer_path.write_text("결과\n```json\n" + text + "\n```\n", encoding="utf-8")
    elif mode == "events":
        # 0.174.0 prints these notifications in its protocol logs; the app reads only the final -o file.
        for event in ({"method": "remoteControl/status/changed", "params": {"status": "disabled"}},
                      {"method": "turn/moderationMetadata", "params": {"metadata": {"safety_block": {"x": 1}}}},
                      {"method": "model/verification", "params": {"verifications": ["unexpected"]}},
                      {"method": "warning", "params": {"message": "Code Mode is unavailable"}},
                      {"method": "mcpServer/startupStatus/updated", "params": {"status": "failed"}},
                      {"id": 7, "method": "item/commandExecution/requestApproval", "params": {}}):
            print(json.dumps(event))
            print(json.dumps(event), file=sys.stderr)
        answer_path.write_text(text, encoding="utf-8")
    elif mode == "stdout_only":
        print(text)
    elif mode == "oversized":
        answer_path.write_text(json.dumps(dict(ANSWER, no_action_required="x" * 70000)), encoding="utf-8")
    else:
        answer_path.write_text(text, encoding="utf-8")
        print("warning: fixture notice")
    if images:
        assert all(image.read_bytes().startswith(b"\x89PNG") for image in images)
    return 0


if __name__ == "__main__":
    sys.exit(main())
