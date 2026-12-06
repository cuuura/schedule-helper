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
        print("2.1.337 (Claude Code)" if mode == "auth_profile" else "2.1.332 (Claude Code)")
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
        emit(dict(type="control_response", response=dict(subtype="success", request_id=command,
                  pending_permission_requests=[], pending_user_dialog_requests=[], response=answer)))

    incoming = receive()["message"]["content"]
    assert len(incoming) == 1 and incoming[0]["text"].startswith("Isolation preflight.")
    if mode == "stall":
        Path(marker).write_text(str(os.getpid()))
        time.sleep(60)
        return 1
    plugins = [{"name": "cc-plugin-verbs", "path": "builtin"}] if mode == "unexpected_plugin" else []
    emit(dict(type="system", subtype="init", tools=["Read"] if mode == "tool_inventory" else [],
              plugins=plugins, mcp_servers=[], skills=[], apiKeySource="none",
              permissionMode="dontAsk", cwd=os.getcwd()))
    if mode == "retry":
        emit(dict(type="system", subtype="api_retry", attempt=1, max_retries=2, retry_delay_ms=100.5,
                  error_status=None, error="unknown"))
    if mode == "bad_retry":
        emit(dict(type="system", subtype="api_retry", attempt="spoof", max_retries=2, retry_delay_ms=100,
                  error_status=None, error="unknown"))
    if mode == "startup_eof":
        return 1
    if mode == "startup_error":
        emit(dict(type="result", subtype="error_during_execution", is_error=True, permission_denials=[],
                  errors=["fake private diagnostic"]))
        return 1
    if mode == "tool_block":
        emit(dict(type="assistant", message=dict(content=[dict(type="tool_use", name="Read")])))
    result('{"tasks":[]}')
    incoming_raw = sys.stdin.buffer.readline()
    if not incoming_raw:
        return 0
    incoming = json.loads(incoming_raw.decode("utf-8"))["message"]["content"]
    Path(marker).write_text(str(os.getpid()))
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
