"""A local one-shot `claude -p` fixture. Never contacts an external service."""

import json
import os
from pathlib import Path
import sys
import time


def receive():
    return json.loads(sys.stdin.buffer.readline().decode("utf-8"))


def emit(value):
    data = json.dumps(value, ensure_ascii=False).encode("utf-8")
    sys.stdout.buffer.write(data + b"\n")
    sys.stdout.buffer.flush()


def result(text, **extra):
    emit(dict(type="result", subtype="success", is_error=False, result=text, **extra))


def failure(text, **extra):
    emit(dict(type="result", subtype="error_during_execution", is_error=True, result=text, **extra))


_VERSIONS = {"old_version": "2.0.1", "new_version": "2.9.9", "auth_profile": "2.1.337"}


def main():
    # A hosted runner's console code page cannot encode Korean; the fixture always speaks UTF-8.
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    mode, marker, *args = sys.argv[1:]
    assert all(name not in os.environ for name in (
        "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN",
        "ANTHROPIC_BASE_URL", "PYTHONPATH", "CLAUDE_CONFIG_DIR",
    ))
    if args == ["--version"]:
        if mode == "bad_version":
            print("fixture-private-version")
            return 0
        print(f"{_VERSIONS.get(mode, '2.1.332')} (Claude Code)")
        return 0
    if "auth" in args:
        if mode == "auth_exit":
            return 2
        if mode == "auth":
            emit(dict(loggedIn=False))
            return 1
        if mode == "auth_profile":
            emit(dict(loggedIn=False, configDirectory="fixture-auth-directory",
                      email="fixture-account@example.invalid", accessToken="fixture-token"))
            return 1
        emit(dict(loggedIn=True, authMethod="claude.ai", apiProvider="firstParty",
                  subscriptionType="pro", apiKeySource="none"))
        return 0
    if mode.startswith("unknown_flag:"):
        flag = mode.split(":", 1)[1]
        if flag in args:
            print(f"error: unknown option '{flag}'", file=sys.stderr)
            return 1
    assert args[:1] == ["-p"] and args[args.index("--output-format") + 1] == "stream-json"
    assert args[args.index("--input-format") + 1] == "stream-json"
    if mode != "minimal_cli":
        assert args[args.index("--tools") + 1] == ""
        assert {"--strict-mcp-config", "--no-session-persistence", "--disable-slash-commands"} <= set(args)
        assert args[args.index("--permission-mode") + 1] == "dontAsk"
        assert json.loads(Path(args[args.index("--mcp-config") + 1]).read_text()) == {"mcpServers": {}}
    schema = json.loads(args[args.index("--json-schema") + 1]) if "--json-schema" in args else None
    assert schema is None or schema["required"] == ["tasks"]
    assert Path(args[args.index("--system-prompt-file") + 1]).read_text(encoding="utf-8").strip()
    Path(marker).with_suffix(".args").write_text(json.dumps(args[:1] + [a for a in args if a.startswith("-")]))
    incoming_raw = sys.stdin.buffer.readline()
    incoming = json.loads(incoming_raw.decode("utf-8"))["message"]["content"]
    if mode == "analysis_auth":
        emit(dict(type="assistant", error="authentication_failed",
                  message=dict(content=[dict(type="text", text="fake private provider diagnostic")])))
        failure("Invalid API key · Please run /login")
        return 1
    if mode == "limit":
        failure("Claude AI usage limit reached|1700000000")
        return 1
    Path(marker).write_text(str(os.getpid()))
    if mode == "stall":
        time.sleep(60)
        return 1
    if mode == "analysis_eof":
        print("fixture crash report", file=sys.stderr)
        return 1
    if mode == "analysis_network":
        emit(dict(type="assistant", error="server_error",
                  message=dict(content=[dict(type="text", text="fake private provider diagnostic")])))
        failure("API Error: 500")
        return 1
    if mode == "oversized":
        sys.stdout.buffer.write(b"X" * (600 * 1024))
        sys.stdout.buffer.flush()
        return 0
    if mode == "malformed":
        result("{not json")
        return 0
    if mode == "empty":
        result("")
        return 0
    if mode.startswith("registration_"):
        payload = json.loads(incoming[0]["text"])
        assert payload["user_instruction"] == "" and len(payload["materials"]) == 1
        assert "보존 상자 수량표를 2026. 12. 11.까지" in payload["materials"][0]
        if mode == "registration_invalid_receipt":
            result("{not json")
            return 0
        task = dict(title="기록기획실에 보존상자 수량표 제출", due_date="2026-12-11",
                    date_status="explicit", date_evidence="2026. 12. 11.까지")
        if mode == "registration_verified_reply":
            task.update(title="보존 상자 수량표 회신")
        if mode == "registration_verified_year_end":
            task.update(title="연말 보존 상자 수량표 제출")
        if mode == "registration_prepare_and_send":
            task.update(title="보존 상자 수량표 작성 후 제출")
        if mode == "registration_wrong_date":
            task.update(due_date="2026-12-12", date_evidence="2026. 12. 12.까지")
        if mode == "registration_wrong_title":
            task.update(title="보존 상자 수량표 폐기")
        if mode == "registration_wrong_title_negated":
            task.update(title="보존 상자 수량표 제출 금지")
        if mode == "registration_wrong_evidence":
            task.update(date_evidence="2026-12-11")
        if mode == "registration_unsupported_details":
            task.update(due_time="15:30", due_time_evidence="2026. 12. 11. 15:30까지", condition="신규 상자만")
        tasks = [task]
        if mode == "registration_wrong_count":
            tasks.append(dict(title="별도 업무", due_date=None, date_status="none", date_evidence=None))
        result(json.dumps({"tasks": tasks}, ensure_ascii=False))
        return 0
    assert incoming[0]["text"] == "한국어 합성 원문"
    image = incoming[1]["source"]
    assert image == {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}
    answer = {
        "tasks": [dict(title="안전점검표 제출", due_date="2028-05-12", date_status="explicit",
                       date_evidence="제출 기한 2028-05-12")],
        "document": dict(number="안전-33", sender="교육지원청", issued="2028-05-01", evidence="안전-33"),
    }
    text = json.dumps(answer, ensure_ascii=False)
    if mode == "structured":
        result("", structured_output=answer)
    elif mode == "fenced":
        result("여기 결과입니다.\n```json\n" + text + "\n```\n끝")
    elif mode == "noise":
        print("warning: fixture notice that is not JSON")
        print("fixture progress line", file=sys.stderr)
        emit(dict(type="system", subtype="fixture-new-event", note="ignored"))
        emit(dict(type="rate_limit_event", rate_limit_info=dict(status="allowed")))
        emit(dict(type="rate_limit_event", rate_limit_info=dict(status="rejected", resetsAt=1700000000)))
        emit(dict(type="system", subtype="init", tools=["Read", "Bash"], mcp_servers=[dict(name="x")], plugins=[]))
        emit(dict(type="control_request", request_id="r1", request=dict(subtype="can_use_tool")))
        emit(dict(type="control_response", response=dict(subtype="error", request_id="r1")))
        emit(dict(type="stream_event", event=dict(type="content_block_delta")))
        emit(dict(type="system", subtype="api_retry", attempt="spoof", max_retries=2))
        emit(dict(type="assistant", message=dict(content=[dict(type="tool_use", name="Read")])))
        result(text)
        print("fixture trailing notice")
    else:
        result(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
