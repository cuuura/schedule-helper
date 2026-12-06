"""A local executable protocol fixture. Never contacts an external service."""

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


def result(text):
    emit(dict(type="result", subtype="success", is_error=False, permission_denials=[], result=text))


def main():
    mode, marker, *args = sys.argv[1:]
    assert all(name not in os.environ for name in (
        "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN",
        "ANTHROPIC_BASE_URL", "PYTHONPATH", "CLAUDE_CONFIG_DIR",
    ))
    if args == ["--version"]:
        if mode == "connection_bad_version":
            print("fixture-private-version")
            return 0
        if mode == "scoped_version_unreadable":
            print("unrecognized fixture version")
            return 0
        if mode in ("scoped_unknown_without_inventory", "scoped_unknown_with_inventory"):
            version = "9.1.0"
        elif mode.startswith(("registration_", "connection_")):
            version = "2.1.309"
        else:
            version = "2.1.337" if mode == "auth_profile" else "2.1.332"
        print(f"{version} (Claude Code)")
        return 0
    if "auth" in args:
        if mode == "auth_exit":
            return 2
        if mode == "auth":
            emit(dict(loggedIn=False))
            return 1
        if mode == "auth_profile":
            assert all("fixture-auth-directory" not in value for value in args)
            emit(dict(loggedIn=False, configDirectory="fixture-auth-directory",
                      email="fixture-account@example.invalid", accessToken="fixture-token"))
            return 1
        emit(dict(loggedIn=True, authMethod="claude.ai", apiProvider="firstParty",
                  subscriptionType="pro", apiKeySource="none"))
        return 0
    for flag in ("--tools", "--setting-sources"):
        assert args[args.index(flag) + 1] == ""
    assert {"--restricted", "--safe-mode", "--strict-mcp-config", "--no-session-persistence"} <= set(args)
    if mode == "scoped_deny_controls":
        assert args[args.index("--disallowedTools") + 1] == "*"
        assert args[args.index("--permission-mode") + 1] == "dontAsk"
    assert json.loads(Path("mcp.json").read_text()) == {"mcpServers": {}}
    settings = json.loads(Path("settings.json").read_text())
    assert settings["disableAllHooks"] is True
    assert settings["enabledPlugins"] == {"cc-plugin-verbs@builtin": False}
    for command, answer in (
        ("initialize", dict(commands=[], account=dict(apiProvider="firstParty"))),
        ("mcp_status", dict(mcpServers=[])),
        ("get_context_usage", dict(memoryFiles=[], mcpTools=[])),
    ):
        message = receive()
        assert message["type"] == "control_request" and message["request_id"] == command
        if mode == "control_eof":
            return 1
        if mode in ("fixture_mcp", "connection_mcp") and command == "mcp_status":
            answer["mcpServers"] = [dict(name="fixture-private-server")]
        if mode == "fixture_context" and command == "get_context_usage":
            answer["memoryFiles"] = ["fixture-private-notes"]
        request_id = "fixture-private-control" if mode == "fixture_control" and command == "initialize" else command
        pending = ["fixture-private-request"] if mode == "fixture_pending" and command == "initialize" else []
        emit(dict(type="control_response", response=dict(subtype="success", request_id=request_id,
                  pending_permission_requests=pending, pending_user_dialog_requests=[], response=answer)))

    if mode.startswith("connection_"):
        assert Path(args[args.index("--system-prompt-file") + 1]).read_bytes() == b""
        assert sys.stdin.buffer.readline() == b"", "Connection check sent a non-control message"
        Path(marker).write_text("closed", encoding="ascii")
        if mode == "connection_hang":
            time.sleep(60)
        if mode == "connection_unexpected":
            emit(dict(type="system", subtype="fixture-private-event"))
        if mode == "connection_bad_exit":
            return 1
        return 0

    incoming = receive()["message"]["content"]
    assert len(incoming) == 1 and incoming[0]["text"].startswith("Isolation preflight.")
    if mode == "stall":
        Path(marker).write_text(str(os.getpid()))
        time.sleep(60)
        return 1
    plugins = [{"name": "cc-plugin-verbs", "path": "builtin"}] if mode == "unexpected_plugin" else []
    if mode == "registration_preflight_unknown":
        emit(dict(type="system", subtype="unknown_fixture_event"))
    tools = {"tool_inventory": ["Read"], "registration_preflight_tool": ["Read"],
             "scoped_shell_exposed": ["Bash"], "scoped_external_exposed": ["mcp__fixture__send"],
             "scoped_bad_global_inventory": None}.get(mode, [])
    init = dict(type="system", subtype="init", plugins=plugins, mcp_servers=[], skills=[], apiKeySource="none",
                permissionMode="dontAsk", cwd="fixture-private-directory" if mode == "fixture_cwd" else os.getcwd())
    if mode not in ("scoped_missing_global_inventory", "scoped_unknown_without_inventory"):
        init["tools"] = tools
    emit(init)
    if mode == "retry":
        emit(dict(type="system", subtype="api_retry", attempt=1, max_retries=2, retry_delay_ms=100.5,
                  error_status=None, error="unknown"))
    if mode == "bad_retry":
        emit(dict(type="system", subtype="api_retry", attempt="spoof", max_retries=2, retry_delay_ms=100,
                  error_status=None, error="unknown"))
    if mode in {"startup_eof", "registration_preflight_eof"}:
        return 1
    if mode == "startup_error":
        emit(dict(type="result", subtype="error_during_execution", is_error=True, permission_denials=[],
                  errors=["fake private diagnostic"]))
        return 1
    if mode == "tool_block":
        emit(dict(type="assistant", message=dict(content=[dict(type="tool_use", name="Read")])))
    result('fixture-private-reply' if mode == "fixture_preflight_reply" else '{"tasks":[]}')
    incoming_raw = sys.stdin.buffer.readline()
    if not incoming_raw:
        return 0
    incoming = json.loads(incoming_raw.decode("utf-8"))["message"]["content"]
    Path(marker).write_text(str(os.getpid()))
    if mode.startswith("registration_"):
        payload = json.loads(incoming[0]["text"])
        assert payload["user_instruction"] == "" and len(payload["materials"]) == 1
        assert "보존 상자 수량표를 2026. 12. 11.까지" in payload["materials"][0]
        if mode == "registration_response_tool":
            emit(dict(type="assistant", message=dict(content=[dict(type="tool_use", name="Read")])))
            return 0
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
    if mode == "limit":
        emit(dict(type="rate_limit_event", rate_limit_info=dict(status="rejected")))
    elif mode == "analysis_eof":
        return 1
    elif mode == "analysis_network":
        emit(dict(type="assistant", error="server_error",
                  message=dict(content=[dict(type="text", text="fake private provider diagnostic")])))
        return 1
    elif mode == "analysis_auth":
        emit(dict(type="assistant", error="authentication_failed",
                  message=dict(content=[dict(type="text", text="fake private provider diagnostic")])))
        return 1
    elif mode == "oversized":
        sys.stdout.buffer.write(b"X" * (600 * 1024))
        sys.stdout.buffer.flush()
    elif mode == "malformed":
        result("{not json")
    else:
        result(json.dumps({
            "tasks": [dict(title="안전점검표 제출", due_date="2028-05-12", date_status="explicit",
                           date_evidence="제출 기한 2028-05-12")],
            "document": dict(number="안전-33", sender="교육지원청", issued="2028-05-01", evidence="안전-33"),
        }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
