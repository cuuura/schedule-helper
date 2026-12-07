"""Source-free verification of an official Codex registration session."""

from contextlib import contextmanager
import json
import os
from pathlib import Path

from ._claude_process import CliProcess, ProcessInterrupted
from .claude import ClaudeError, _read_object

# Only versions whose native runtime and tagged configuration were inspected.
SUPPORTED_VERSION = "0.174.0"
_PROFILE = "schedule-helper-registration"
_DISABLED_FEATURES = (
    "apps", "artifact", "auth_elicitation", "code_mode", "code_mode_host", "code_mode_only", "context_management",
    "current_time_reminder", "deferred_executor", "enable_fanout", "goals", "hooks", "image_generation",
    "memories", "multi_agent_v2", "plugins", "remote_control", "remote_plugin", "request_permissions_tool",
    "shell_snapshot", "shell_tool", "standalone_web_search", "token_budget", "tool_suggest", "view_image",
)
_PAID_PLANS = {"go", "plus", "pro", "prolite", "promax", "team", "business", "enterprise", "edu", "edu_plus",
               "edu_pro", "ent26", "sci", "sci_plus", "self_serve_business_prolite",
               "self_serve_business_usage_based", "enterprise_cbp_automation", "enterprise_cbp_usage_based"}
_NOTIFICATIONS = {
    "remoteControl/status/changed", "thread/started", "thread/settings/updated",
}
_PROTOCOL_CHECK_BY_METHOD = {
    "initialize": "protocol_initialize",
    "account/read": "protocol_account",
    "configRequirements/read": "protocol_requirements",
    "config/read": "protocol_config",
    "experimentalFeature/list": "protocol_features",
    "thread/start": "protocol_thread",
    "mcpServerStatus/list": "protocol_mcp",
    "hooks/list": "protocol_hooks",
    "plugin/installed": "protocol_plugins",
    "thread/settings/update": "protocol_snapshot",
}
CAPABILITY_CHECKS = {
    "profile": "앱 전용 Codex 프로필을 격리하지 못했습니다.",
    "config": "관리 설정 또는 다른 프로필의 설정이 분석 세션에 영향을 주는지 확인하지 못했습니다.",
    "filesystem": "업무 파일 접근과 외부 연결을 제한한 전용 세션인지 확인하지 못했습니다.",
    "features": "셸, 확장 기능과 자료 접근 도구의 차단을 확인하지 못했습니다.",
    "mcp": "외부 MCP 도구가 비활성화됐는지 확인하지 못했습니다.",
    "hooks": "사용자 훅이 비활성화됐는지 확인하지 못했습니다.",
    "plugins": "외부 플러그인이 비활성화됐는지 확인하지 못했습니다.",
    "protocol": "CLI의 세션 검사 응답이 예상 형식과 다릅니다.",
    "protocol_initialize": "Codex 세션 초기화 응답이 예상 형식과 다릅니다.",
    "protocol_account": "Codex 계정 상태 조회 응답이 예상 형식과 다릅니다.",
    "protocol_requirements": "Codex 관리 설정 요건 조회 응답이 예상 형식과 다릅니다.",
    "protocol_config": "Codex 실효 설정 조회 응답이 예상 형식과 다릅니다.",
    "protocol_features": "Codex 기능 설정 목록 응답이 예상 형식과 다릅니다.",
    "protocol_thread": "Codex 분석 스레드 생성 응답이 예상 형식과 다릅니다.",
    "protocol_mcp": "Codex MCP 서버 상태 조회 응답이 예상 형식과 다릅니다.",
    "protocol_hooks": "Codex 사용자 훅 목록 응답이 예상 형식과 다릅니다.",
    "protocol_plugins": "Codex 설치 플러그인 조회 응답이 예상 형식과 다릅니다.",
    "protocol_snapshot": "Codex 분석 스레드의 실효 설정 확인 응답이 예상 형식과 다릅니다.",
    "protocol_shutdown": "Codex 진단 세션을 닫는 동안 예상과 다른 응답이 도착했습니다.",
    "response_server_request": "응답 중 앱이 허용하지 않은 서버 요청이 도착했습니다.",
    "response_model_route": "응답 중 Codex가 모델 변경을 보고해 등록을 중단했습니다.",
    "response_notification": "응답 중 앱이 확인하지 못한 종류의 서버 알림이 도착했습니다.",
    "response_item": "응답 중 앱이 허용하지 않은 작업 항목이 도착했습니다.",
    "response_turn": "응답을 현재 Codex 분석 요청과 연결하지 못했습니다.",
    "response_attestation": "응답 중 Codex 실행 환경 검증 요청(attestation/generate)이 도착했습니다.",
    "response_thread_settings": "응답 중 분석 세션 설정 변경 알림(thread/settings/updated)이 도착했습니다.",
    "response_command": "응답 중 셸 명령 실행 또는 승인 요청을 나타내는 이벤트가 도착했습니다.",
    "response_file": "응답 중 파일 변경 또는 승인 요청을 나타내는 이벤트가 도착했습니다.",
    "response_mcp": "응답 중 외부 도구 호출 또는 입력 요청을 나타내는 이벤트가 도착했습니다.",
    "response_account": "응답 중 이 분석에서 허용하지 않은 Codex 계정 상태 이벤트가 도착했습니다.",
    "response_moderation": "공급자가 응답의 표시를 제한해 등록을 중단했습니다.",
    "version": "검증된 버전(0.174.0) 이상의 공식 Codex CLI가 필요합니다.",
}


class CodexCapabilityError(ProcessInterrupted):
    def __init__(self, check):
        super().__init__("isolation")
        self.isolation_check = check if check in CAPABILITY_CHECKS else "protocol"


def _requested_config():
    return {
        "web_search": "disabled",
        "project_doc_max_bytes": 0,
        "approval_policy": "never",
        "model_provider": "openai",
        "default_permissions": _PROFILE,
        "cli_auth_credentials_store": "keyring",
        "analytics": {"enabled": False},
        "cloud": {"skills": {"enabled": False}},
        "skills": {"include_instructions": False},
        "agents": {"enabled": False},
        "tools": {"experimental_request_user_input": {"enabled": False}, "update_plan": {"enabled": False}},
        "permissions": {_PROFILE: {"filesystem": {":root": "deny"}}},
        "features": dict.fromkeys(_DISABLED_FEATURES, False),
    }


def _cli_overrides(values, prefix=""):
    for key, value in values.items():
        if isinstance(value, dict):
            yield from _cli_overrides(value, f"{prefix}{key}.")
        else:
            yield "-c"
            yield f"{prefix}{key}={json.dumps(value)}"


def _require(condition, code="isolation", *, check="protocol"):
    if not condition:
        if code == "isolation":
            raise CodexCapabilityError(check)
        raise ProcessInterrupted(code)


def _same_path(value, expected):
    if not isinstance(value, str):
        return False
    reported = os.path.normcase(value)
    if reported == os.path.normcase(str(expected)):
        return True
    # Resolve only our known path. A field returned by the child cannot trigger I/O.
    try:
        return reported == os.path.normcase(str(expected.resolve()))
    except (OSError, RuntimeError):
        return False


def _verify_config(response, profile):
    requested = _requested_config()
    layers = response.get("layers")
    _require(isinstance(layers, list), check="config")
    checked = set()
    for layer in layers:
        _require(isinstance(layer, dict) and isinstance(layer.get("name"), dict), check="config")
        name, settings = layer["name"], layer.get("config")
        layer_type = name.get("type")
        if layer_type == "sessionFlags":
            _require(layer_type not in checked and settings == requested, check="config")
        elif layer_type == "user":
            _require(layer_type not in checked and _same_path(name.get("file"), profile / "config.toml")
                     and settings == {}, check="config")
        else:
            # The pinned core takes its disabled-plugin early exits before loading
            # either a marketplace registration or any plugin hooks and skills.
            _require(layer_type == "system" and isinstance(settings, dict)
                     and settings.keys() <= {"plugins", "marketplaces"}, check="config")
        checked.add(layer_type)
    _require({"sessionFlags", "user"} <= checked, check="config")

    effective = response.get("config")
    _require(isinstance(effective, dict), check="config")
    _require(effective.get("mcp_servers", {}) == {}, check="mcp")
    # The wire Config omits the two utility-tool switches. The exact flags layer
    # above proves what the pinned build parses into the tool registry.
    for field in ("web_search", "project_doc_max_bytes", "approval_policy", "model_provider", "default_permissions",
                  "cli_auth_credentials_store", "analytics", "cloud", "skills"):
        _require(effective.get(field) == requested[field], check="config")
    agents = effective.get("agents")
    _require(isinstance(agents, dict) and agents.get("enabled") is False, check="features")
    features = effective.get("features")
    _require(isinstance(features, dict) and all(features.get(key) is False for key in _DISABLED_FEATURES), check="features")
    profiles = effective.get("permissions")
    _require(isinstance(profiles, dict) and set(profiles) == {_PROFILE}, check="filesystem")
    policy = profiles[_PROFILE]
    _require(isinstance(policy, dict) and policy.get("extends") is None and policy.get("network") is None
             and policy.get("credentials") is None, check="filesystem")
    filesystem = policy.get("filesystem")
    _require(filesystem in ({":root": "deny"}, {":root": "deny", "glob_scan_max_depth": None}), check="filesystem")


def _private_home(profile):
    # The CLI owns credentials. Never open auth storage, and refuse an integration
    # profile with local instructions or startup settings the app did not install.
    _require(profile.is_dir() and not profile.is_symlink(), check="profile")
    for name in ("config.toml", "AGENTS.md", "AGENTS.override.md", "hooks.json", "hooks", "rules",
                 "plugins", "agents", ".agents"):
        _require(not os.path.lexists(profile / name), check="profile")


def _environment(work, profile):
    names = ("SystemRoot", "SystemDrive", "WINDIR", "ProgramFiles", "ProgramW6432", "ProgramData")
    env = {name: os.environ[name] for name in names if os.environ.get(name)}
    home = work / "profile-home"
    for path in (home / "Local", home / "Roaming"):
        path.mkdir(parents=True)
    env.update(HOME=str(home), USERPROFILE=str(home), CODEX_HOME=str(profile), TEMP=str(work), TMP=str(work),
               TMPDIR=str(work), LOCALAPPDATA=str(home / "Local"), APPDATA=str(home / "Roaming"),
               CODEX_TELEMETRY_DISABLED="1", DO_NOT_TRACK="1")
    env["PATH"] = str(Path(env["SystemRoot"]) / "System32") if "SystemRoot" in env else "/usr/bin:/bin"
    return env


def _workspace_routing_plan(params):
    if (not isinstance(params, dict) or params.keys() != {"authMode", "planType", "reason"}
            or params["reason"] != "workspaceRoutingReady" or params["authMode"] != "chatgpt"):
        return None
    plan = params["planType"]
    return plan if isinstance(plan, str) and plan in _PAID_PLANS else None


class _Metadata:
    def __init__(self, pipe, *, allow_workspace_routing=False):
        self.pipe = pipe
        self.serial = 0
        self.notifications = []
        self.allow_workspace_routing = allow_workspace_routing
        self.routing_plan = None
        self.subscription_plan = None

    def send(self, message):
        self.pipe.send((json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8"))

    def notification(self, response):
        method = response.get("method")
        if "id" in response or not isinstance(method, str):
            return False
        if method != "account/updated":
            return method in _NOTIFICATIONS
        # The pinned server can finish routing discovery before or after account/read.
        # A generic account update can indicate a different authentication owner.
        plan = _workspace_routing_plan(response.get("params"))
        if (not self.allow_workspace_routing or plan is None
                or self.routing_plan not in (None, plan) or self.subscription_plan not in (None, plan)):
            return False
        self.routing_plan = plan
        return True

    def read(self, *, check):
        line = self.pipe.read()
        if line is None:
            return None
        try:
            return _read_object(line)
        except ClaudeError:
            raise CodexCapabilityError(check) from None

    def request(self, method, params=None):
        check = _PROTOCOL_CHECK_BY_METHOD.get(method)
        _require(check is not None)
        self.serial += 1
        message = {"id": self.serial, "method": method}
        if params is not None:
            message["params"] = params
        self.send(message)
        for _ in range(32):
            response = self.read(check=check)
            _require(response is not None, "cli_error")
            if self.notification(response):
                self.notifications.append(response)
                continue
            _require(type(response.get("id")) is int and response["id"] == self.serial
                     and "error" not in response and isinstance(response.get("result"), dict), check=check)
            return response["result"]
        raise CodexCapabilityError(check)

    def finish(self):
        check = "protocol_shutdown"
        self.pipe.send(None)
        for _ in range(32):
            response = self.read(check=check)
            if response is None:
                _require(self.pipe.wait() == 0, "cli_error")
                return
            _require(self.notification(response), check=check)
        raise CodexCapabilityError(check)


def _verify_thread(response, project):
    thread = response.get("thread")
    _require(isinstance(thread, dict) and isinstance(thread.get("id"), str) and thread["id"]
             and thread.get("ephemeral") is True and thread.get("turns") == [], check="protocol_thread")
    _require(response.get("approvalPolicy") == "never" and _same_path(response.get("cwd"), project)
             and response.get("modelProvider") == "openai" and response.get("runtimeWorkspaceRoots") == []
             and response.get("instructionSources") == [] and response.get("disabledPluginIds") == []
             and response.get("sandbox") == {"type": "readOnly", "networkAccess": False}
             and response.get("activePermissionProfile") == {"id": _PROFILE, "extends": None}, check="filesystem")
    return thread["id"]


def _verify_environment_snapshot(metadata, thread_id, project):
    metadata.notifications.clear()
    response = metadata.request("thread/settings/update", {"threadId": thread_id, "environments": [], "summary": "detailed"})
    _require(response == {}, check="protocol_snapshot")
    # A change to the non-executing reasoning summary emits an effective snapshot.
    # No turn starts here and no approval or permission policy changes.
    def matches(event):
        params = event.get("params")
        if event.get("method") == "thread/settings/updated" and isinstance(params, dict) and params.get("threadId") == thread_id:
            state = params.get("threadSettings")
            _require(isinstance(state, dict) and state.get("environments") == [] and state.get("approvalPolicy") == "never"
                     and state.get("modelProvider") == "openai" and _same_path(state.get("cwd"), project)
                     and state.get("sandboxPolicy") == {"type": "readOnly", "networkAccess": False}
                     and state.get("activePermissionProfile") == {"id": _PROFILE, "extends": None}
                     and state.get("summary") == "detailed", check="filesystem")
            return True
        return False

    if any(matches(event) for event in metadata.notifications):
        return
    for _ in range(32):
        event = metadata.read(check="protocol_snapshot")
        _require(event is not None, check="filesystem")
        _require(metadata.notification(event), check="protocol_snapshot")
        if matches(event):
            return
    raise CodexCapabilityError("filesystem")


def _check_thread_capabilities(rpc, profile, project, base_instructions):
    _require(rpc.request("configRequirements/read").get("requirements", False) is None, check="config")
    _verify_config(rpc.request("config/read", {"cwd": str(project), "includeLayers": True}), profile)
    features = rpc.request("experimentalFeature/list", {})
    observed = features.get("data")
    _require(isinstance(observed, list) and features.get("nextCursor", False) is None, check="protocol_features")
    disabled = {entry.get("name") for entry in observed if isinstance(entry, dict)
                and isinstance(entry.get("name"), str) and entry.get("enabled") is False}
    _require(set(_DISABLED_FEATURES) <= disabled, check="features")

    response = rpc.request("thread/start", {"cwd": str(project), "modelProvider": "openai", "ephemeral": True,
                                           "approvalPolicy": "never", "permissions": _PROFILE, "runtimeWorkspaceRoots": [],
                                           "environments": [], "dynamicTools": [], "selectedCapabilityRoots": [],
                                           "baseInstructions": base_instructions})
    thread_id = _verify_thread(response, project)
    mcp = rpc.request("mcpServerStatus/list", {"threadId": thread_id})
    _require(mcp == {"data": [], "nextCursor": None}, check="mcp")
    hooks = rpc.request("hooks/list", {"threadId": thread_id}).get("data")
    _require(isinstance(hooks, list) and len(hooks) == 1 and isinstance(hooks[0], dict)
             and _same_path(hooks[0].get("cwd"), project)
             and all(hooks[0].get(name) == [] for name in ("hooks", "warnings", "errors")), check="hooks")
    _require(rpc.request("plugin/installed", {"cwds": [str(project)]}) == {"marketplaces": [], "marketplaceLoadErrors": []},
             check="plugins")
    _verify_environment_snapshot(rpc, thread_id, project)
    return thread_id


@contextmanager
def restricted_session(binary, profile, work, deadline, *, require_subscription, handoff=False, base_instructions="",
                       max_line=None):
    _require(not handoff or require_subscription)
    _private_home(profile)
    project = work / "empty-project"
    project.mkdir()
    env = _environment(work, profile)
    command = [str(binary), "app-server", "--listen", "stdio://", "--strict-config", *_cli_overrides(_requested_config())]
    options = {} if max_line is None else {"max_line": max_line}
    with CliProcess(command, str(binary), str(project), env, deadline, **options) as pipe:
        rpc = _Metadata(pipe, allow_workspace_routing=require_subscription)
        start = rpc.request("initialize", {"clientInfo": {"name": "schedule-helper", "version": "1.0.0"},
                                           "capabilities": {"experimentalApi": True}})
        _require(_same_path(start.get("codexHome"), profile), check="profile")
        rpc.send({"method": "initialized"})
        account_reply = rpc.request("account/read", {"refreshToken": False})
        _require("account" in account_reply and account_reply.get("requiresOpenaiAuth") is True,
                 check="protocol_account")
        account = account_reply["account"]
        if require_subscription:
            _require(isinstance(account, dict) and account.get("type") == "chatgpt"
                     and isinstance(account.get("planType"), str) and account["planType"] in _PAID_PLANS, "auth")
            rpc.subscription_plan = account["planType"]
            _require(rpc.routing_plan in (None, rpc.subscription_plan), check="protocol_account")
        else:
            _require(account is None, check="protocol_account")
        try:
            thread_id = _check_thread_capabilities(rpc, profile, project, base_instructions)
            if not handoff:
                rpc.finish()
        except (OSError, ProcessInterrupted) as error:
            error.subscription_verified = require_subscription
            raise
        if handoff:
            pipe.verified_subscription_plan = rpc.subscription_plan
            pipe.verified_code_mode_host_disabled = True
            yield pipe, thread_id, rpc.serial + 1
        else:
            yield None


def inspect_restricted_session(path, profile, work, deadline, *, require_subscription=False):
    """Exercise and close the actual source-free session without a model turn."""
    with restricted_session(Path(path), Path(profile), Path(work), deadline, require_subscription=require_subscription):
        pass
