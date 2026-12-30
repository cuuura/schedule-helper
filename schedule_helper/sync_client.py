"""동기화 2단계 PC 클라이언트 (docs/qa/SYNC-PHASE2.md): 본인 서버와 업무 변경을 주고받는다.

표준 라이브러리 ``urllib``만 쓴다. 전송은 ``transport(method, url, headers, body) -> (status, json)`` 함수로 바꿔 끼울 수 있다
(``body``는 JSON으로 보낼 dict 또는 None, 돌려주는 json은 해석된 값 또는 None). 연결 거부 같은 전송 실패는 ``SyncError``로 올린다.
설정은 ``DesktopStore.set_setting``에 ``sync_*`` 키로 저장한다. 이 키들은 ``sync_journal``의 설정 허용 목록에 없어 PC에만 남는다.
"""
from __future__ import annotations

import base64
import ipaddress
import json
import os
import platform
import sqlite3
import sys
import threading
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from urllib.parse import quote, urlsplit

TIMEOUT = 10.0
BULK_TIMEOUT = 60.0  # 변경 보내기·받기와 전체 상태: 첫 이관은 서버가 처리하는 데 오래 걸릴 수 있다
BATCH_BYTES = 1_000_000  # 한 번에 보내는 본문 크기(리버스 프록시 기본 한도 안쪽)
BATCH_CHANGES = 500
SERVER_MAX_BYTES = 8 * 1024 * 1024 - 4096  # server/app.py의 _MAX_BODY에서 묶음 머리말 몫을 뺀 값
PAGE_LIMIT = 40  # 한 번의 동기화에서 받는 최대 쪽 수(쪽당 최대 500건): 끝없이 도는 것을 막는다

K_URL, K_TOKEN, K_ACCOUNT, K_DEVICE = "sync_server_url", "sync_token", "sync_account_id", "sync_device_id"
K_SEQ, K_OK, K_ERROR = "sync_last_server_seq", "sync_last_ok_utc", "sync_last_error"
K_SNAPSHOT = "sync_snapshot_pending"  # 연결 코드로 새로 붙은 기기: 첫 동기화에서 전체 상태를 먼저 받는다
K_USERNAME = "sync_username"  # 로그인 아이디(화면 표시용). 비밀번호는 저장하지 않는다
K_UPLOAD = "sync_upload_total"  # 새 연결 뒤 첫 전체 올리기의 건수. "0"은 아직 세기 전
K_UPLOADED = "sync_upload_done"  # 첫 전체 올리기를 마쳤다(다음 성공한 동기화까지 화면에 알린다)
_KEYS = (K_URL, K_TOKEN, K_ACCOUNT, K_DEVICE, K_SEQ, K_OK, K_ERROR, K_SNAPSHOT, K_USERNAME, K_UPLOAD, K_UPLOADED)

Transport = Callable[[str, str, dict, Any], "tuple[int, Any]"]
_lock = threading.Lock()


class SyncError(Exception):
    """사용자에게 그대로 보여 줄 수 있는 한국어 오류 문구를 담는다. ``status``는 서버가 거절한 경우의 HTTP 상태."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def device_name() -> str:
    """서버의 기기 목록에 보일 이 PC의 이름(Windows 컴퓨터 이름)."""
    name = (platform.node() or "").strip() or os.environ.get("COMPUTERNAME", "").strip()
    return name[:40].strip() or "PC"


def ai_labels(devices: list[dict]) -> dict[str, str]:
    """AI 연결(``mcp``) 기기의 표시 이름. 두 화면이 같은 규칙을 쓴다. 이름이 겹칠 때만 짧은 ID를 붙인다."""
    texts = {}
    for item in devices:
        if str(item.get("kind")) == "mcp":
            name = str(item.get("name") or "").strip()
            texts[str(item["id"])] = f"{name} · AI 연결" if name and name != "AI 연결" else "AI 연결"
    counts = Counter(texts.values())
    return {key: f"{text} · {key[:4]}" if counts[text] > 1 else text for key, text in texts.items()}


def _user_agent() -> str:
    """서버 앞의 Cloudflare가 파이썬 기본 값(Python-urllib)을 봇으로 막으므로(오류 1010) 앱 이름을 보낸다."""
    from . import __version__
    return f"ScheduleHelper/{__version__} (Windows)"


def default_transport(method: str, url: str, headers: dict, body: Any) -> tuple[int, Any]:
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=data, method=method, headers={"Accept": "application/json", "User-Agent": _user_agent(), **headers})
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        bulk = urlsplit(url).path.endswith(("/v1/changes", "/v1/snapshot"))
        with urllib.request.urlopen(request, timeout=BULK_TIMEOUT if bulk else TIMEOUT) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, raw = error.code, error.read()
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise SyncError("서버에 연결할 수 없습니다. 주소와 네트워크를 확인하세요.") from error
    try:
        return status, (json.loads(raw.decode("utf-8")) if raw else None)
    except ValueError:
        return status, None


# ---- 토큰 보호 -------------------------------------------------------------------------------------------------

def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    source = Blob(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char)))
    target = Blob()
    function = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    if not function(ctypes.byref(source), None, None, None, None, 0, ctypes.byref(target)):
        raise SyncError("저장된 연결 정보를 풀 수 없습니다. 다시 연결하세요.")
    try:
        return ctypes.string_at(target.pbData, target.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(target.pbData)


def protect_token(token: str) -> str:
    """Windows는 DPAPI(현재 사용자만 풀 수 있음), 그 밖의 OS는 base64(시험용)."""
    raw = token.encode("utf-8")
    if sys.platform == "win32":
        return "dpapi:" + base64.b64encode(_dpapi(raw, True)).decode("ascii")
    return "b64:" + base64.b64encode(raw).decode("ascii")


def unprotect_token(value: str | None) -> str | None:
    if not value:
        return None
    kind, _, body = value.partition(":")
    try:
        raw = base64.b64decode(body.encode("ascii"), validate=True)
    except ValueError:
        raise SyncError("저장된 연결 정보가 올바르지 않습니다. 다시 연결하세요.") from None
    if kind == "dpapi":
        if sys.platform != "win32":
            raise SyncError("이 컴퓨터에서는 저장된 연결 정보를 풀 수 없습니다. 다시 연결하세요.")
        raw = _dpapi(raw, False)
    elif kind != "b64":
        raise SyncError("저장된 연결 정보가 올바르지 않습니다. 다시 연결하세요.")
    return raw.decode("utf-8")


# ---- 설정 ------------------------------------------------------------------------------------------------------

def normalize_url(server_url: str) -> str:
    text = (server_url or "").strip().rstrip("/")
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment:
        raise SyncError("서버 주소를 http:// 또는 https://로 시작해 입력하세요.")
    return text


def insecure_warning(server_url: str) -> str | None:
    """HTTP이면서 사설망·localhost가 아닌 주소에는 경고 문구를 돌려준다."""
    parts = urlsplit((server_url or "").strip())
    host = (parts.hostname or "").lower()
    if parts.scheme != "http" or not host:
        return None
    if host == "localhost" or host.endswith((".localhost", ".local", ".lan", ".internal", ".home.arpa")) or "." not in host and ":" not in host:
        return None
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if address.is_private or address.is_loopback or address.is_link_local:
            return None
    return "암호화되지 않은 http:// 주소입니다. 인터넷을 거치면 업무 내용과 토큰이 그대로 노출됩니다. https:// 주소를 쓰세요."


def is_connected(store) -> bool:
    return bool(store.get_setting(K_URL) and store.get_setting(K_TOKEN))


def server_url(store) -> str | None:
    return store.get_setting(K_URL) or None


def status(store) -> dict:
    """설정 화면용 상태: 연결 여부, 서버 주소, 마지막 성공 시각(UTC datetime 또는 None), 마지막 오류."""
    ok = store.get_setting(K_OK)
    try:
        moment = datetime.fromisoformat(ok) if ok else None
    except ValueError:
        moment = None
    return dict(connected=is_connected(store), url=server_url(store), account=store.get_setting(K_ACCOUNT),
                device=store.get_setting(K_DEVICE), username=store.get_setting(K_USERNAME) or None, last_ok=moment, error=store.get_setting(K_ERROR) or None,
                last_seq=_int(store.get_setting(K_SEQ)), pending=_pending(store),
                upload_total=_int(store.get_setting(K_UPLOAD)), upload_done=bool(store.get_setting(K_UPLOADED)))


def _pending(store) -> int:
    """서버가 아직 확인하지 않은 변경 건수."""
    try:
        return store._connection.execute("SELECT COUNT(*) FROM sync_outbox").fetchone()[0]
    except sqlite3.Error:
        return 0


def _on_new_connection(store) -> None:
    """새 서버·계정에 붙은 직후(연결 설정을 저장한 뒤)에 부른다: 이 PC의 모든 항목을 다시 올리게 하고 진행 표시를 처음으로."""
    from . import sync_journal

    sync_journal.resend_all(store._connection)
    store.set_setting(K_UPLOADED, None)
    store.set_setting(K_UPLOAD, "0")


def _int(value) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


# ---- 요청 ------------------------------------------------------------------------------------------------------

def _error_text(status: int, payload: Any) -> str:
    detail = payload.get("detail") if isinstance(payload, dict) else None
    if status in (401, 403):
        return "서버가 이 PC의 연결을 거부했습니다. 설치 토큰이나 연결 상태를 확인하세요."
    if status == 404:
        return "서버에서 찾을 수 없습니다."
    if status == 410:
        return "만료되었거나 이미 쓴 코드입니다."
    if status >= 500:
        return f"서버 오류({status})입니다. 잠시 뒤 다시 시도하세요."
    return f"서버가 요청을 받지 않았습니다({status})." + (f" {detail}" if isinstance(detail, str) else "")


def _call(base: str, token: str | None, method: str, path: str, body: Any = None, transport: Transport | None = None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    status_code, payload = (transport or default_transport)(method, base + path, headers, body)
    if not 200 <= status_code < 300:
        raise SyncError(_error_text(status_code, payload), status_code)
    return payload


def _session(store, transport):
    base, token = server_url(store), unprotect_token(store.get_setting(K_TOKEN))
    if not base or not token:
        raise SyncError("서버에 연결되어 있지 않습니다.")
    return lambda method, path, body=None: _call(base, token, method, path, body, transport)


def _dict(payload) -> dict:
    if not isinstance(payload, dict):
        raise SyncError("서버 응답을 해석할 수 없습니다.")
    return payload


def connect(store, server_url_text: str, setup_token: str, *, transport: Transport | None = None,
            name: str | None = None) -> dict:
    """서버에 계정을 만들고 이 PC의 기기 토큰을 저장한다. 실패하면 설정을 바꾸지 않는다."""
    base = normalize_url(server_url_text)
    if not (setup_token or "").strip():
        raise SyncError("설치 토큰을 입력하세요.")
    payload = _dict(_call(base, None, "POST", "/v1/accounts", {"setup_token": setup_token.strip(), "name": name or device_name()}, transport))
    token = payload.get("token") or payload.get("device_token")
    if not isinstance(token, str) or not token:
        raise SyncError("서버 응답에 기기 토큰이 없습니다.")
    for key, value in ((K_URL, base), (K_TOKEN, protect_token(token)),
                       (K_ACCOUNT, str(payload.get("account_id") or payload.get("account") or "") or None),
                       (K_DEVICE, str(payload.get("device_id") or "") or None),
                       (K_SEQ, "0"), (K_OK, None), (K_ERROR, None), (K_USERNAME, None)):
        store.set_setting(key, value)
    _on_new_connection(store)
    return dict(account=store.get_setting(K_ACCOUNT), device=store.get_setting(K_DEVICE), url=base)


def pair(store, server_url_text: str, code: str, *, transport: Transport | None = None,
         name: str | None = None) -> dict:
    """다른 기기(두 번째 PC 등)가 연결 코드로 같은 계정에 붙는다. 첫 ``sync_once``가 서버 전체 상태(snapshot)를 먼저 받는다."""
    base = normalize_url(server_url_text)
    if not (code or "").strip():
        raise SyncError("연결 코드를 입력하세요.")
    payload = _dict(_call(base, None, "POST", "/v1/pairings/claim",
                         {"code": code.strip(), "name": name or device_name(), "kind": "pc"}, transport))
    token = payload.get("token")
    if not isinstance(token, str) or not token:
        raise SyncError("서버 응답에 기기 토큰이 없습니다.")
    for key, value in ((K_URL, base), (K_TOKEN, protect_token(token)), (K_ACCOUNT, str(payload.get("account_id") or "") or None),
                       (K_DEVICE, str(payload.get("device_id") or "") or None), (K_SEQ, "0"), (K_OK, None), (K_ERROR, None),
                       (K_SNAPSHOT, "1"), (K_USERNAME, None)):
        store.set_setting(key, value)
    _on_new_connection(store)
    return dict(account=store.get_setting(K_ACCOUNT), device=store.get_setting(K_DEVICE), url=base)


# ---- 아이디·비밀번호 --------------------------------------------------------------------------------------------

def _account_call(base: str, token: str | None, method: str, path: str, body: Any, transport: Transport | None) -> dict:
    """계정 요청: 서버가 알려 준 이유(아이디 중복, 비밀번호 틀림 등)를 그대로 보여 준다."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    status_code, payload = (transport or default_transport)(method, base + path, headers, body)
    if 200 <= status_code < 300:
        return _dict(payload)
    detail = payload.get("detail") if isinstance(payload, dict) else None
    if status_code == 404:
        raise SyncError("서버가 로그인을 지원하지 않습니다. 서버를 새 버전으로 업데이트하세요.")
    if isinstance(detail, str) and status_code < 500 and not (token and status_code == 401):
        raise SyncError(detail, status_code)
    raise SyncError(_error_text(status_code, payload), status_code)


def _require_login(username: str, password: str) -> str:
    name = (username or "").strip()
    if not name:
        raise SyncError("아이디를 입력하세요.")
    if not password:
        raise SyncError("비밀번호를 입력하세요.")
    return name


def _save_login(store, base: str, payload: dict, username: str, snapshot: bool) -> dict:
    token = payload.get("token")
    if not isinstance(token, str) or not token:
        raise SyncError("서버 응답에 기기 토큰이 없습니다.")
    for key, value in ((K_URL, base), (K_TOKEN, protect_token(token)), (K_ACCOUNT, str(payload.get("account_id") or "") or None),
                       (K_DEVICE, str(payload.get("device_id") or "") or None), (K_SEQ, "0"), (K_OK, None), (K_ERROR, None),
                       (K_SNAPSHOT, "1" if snapshot else None), (K_USERNAME, str(payload.get("username") or username))):
        store.set_setting(key, value)
    _on_new_connection(store)
    return dict(account=store.get_setting(K_ACCOUNT), device=store.get_setting(K_DEVICE), url=base,
                username=store.get_setting(K_USERNAME))


def signup(store, server_url_text: str, invite: str, username: str, password: str, *,
           transport: Transport | None = None, name: str | None = None) -> dict:
    """초대 코드로 새 계정을 만들고 이 PC를 연결한다. 실패하면 설정을 바꾸지 않는다."""
    base = normalize_url(server_url_text)
    if not (invite or "").strip():
        raise SyncError("초대 코드를 입력하세요.")
    username = _require_login(username, password)
    payload = _account_call(base, None, "POST", "/v1/signup", {"invite": invite.strip(), "username": username,
                                                              "password": password, "device_name": name or device_name()},
                            transport)
    return _save_login(store, base, payload, username, snapshot=False)


def login(store, server_url_text: str, username: str, password: str, *, transport: Transport | None = None,
          name: str | None = None) -> dict:
    """이미 있는 계정에 이 PC를 붙인다. 첫 ``sync_once``가 서버 전체 상태(snapshot)를 먼저 받는다."""
    base = normalize_url(server_url_text)
    username = _require_login(username, password)
    payload = _account_call(base, None, "POST", "/v1/login",
                            {"username": username, "password": password, "device_name": name or device_name()}, transport)
    return _save_login(store, base, payload, username, snapshot=True)


def _credentials_of(store) -> tuple[str, str]:
    base, token = server_url(store), unprotect_token(store.get_setting(K_TOKEN))
    if not base or not token:
        raise SyncError("서버에 연결되어 있지 않습니다.")
    return base, token


def set_credentials(store, username: str, password: str, current_password: str | None = None, *,
                    transport: Transport | None = None) -> dict:
    """연결된 계정의 아이디·비밀번호를 만들거나(예전 방식 계정) 바꾼다(지금 비밀번호 필요)."""
    base, token = _credentials_of(store)
    username = _require_login(username, password)
    body = {"username": username, "password": password}
    if current_password:
        body["current_password"] = current_password
    payload = _account_call(base, token, "POST", "/v1/account/credentials", body, transport)
    remember_username(store, str(payload.get("username") or username))
    return payload


def account_info(store, *, transport: Transport | None = None) -> dict:
    """``{"account_id", "username"}``. 로그인 정보가 없는 계정은 username이 None. 설정은 바꾸지 않는다."""
    base, token = _credentials_of(store)
    payload = _account_call(base, token, "GET", "/v1/account", None, transport)
    return dict(account_id=payload.get("account_id"), username=payload.get("username") or None)


def remember_username(store, username: str | None) -> None:
    if (store.get_setting(K_USERNAME) or None) != username:
        store.set_setting(K_USERNAME, username)


def disconnect(store) -> None:
    """이 PC의 연결 정보만 지운다(업무와 서버 쪽 기록은 그대로)."""
    for key in _KEYS:
        store.set_setting(key, None)


# ---- 동기화 ----------------------------------------------------------------------------------------------------

def _record(store, error: str | None, *, now: datetime | None = None) -> None:
    store.set_setting(K_ERROR, error)
    if error is None:
        store.set_setting(K_OK, (now or datetime.now(timezone.utc)).replace(microsecond=0).isoformat())


DUPLICATE_DETAIL = "같은 제목·마감 업무가 이미 있습니다. 하나를 정리해 주세요."


def flag_duplicates(db, created, now: datetime | None = None) -> int:
    """받은 묶음이 새로 만든 업무 중 제목·마감일(·마감 시각)이 같은 다른 미완료 업무가 있는 것에 알림함 '중복 의심' 줄을 남긴다.
    업무는 지우거나 합치지 않는다. 같은 묶음이 만든 두 업무가 서로 같으면 번호가 큰 쪽만 알린다. 만든 줄 수를 돌려준다."""
    from . import alert_inbox

    created = sorted(set(created or ()))
    if not created:
        return 0
    moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    added = 0
    for task in created:
        row = db.execute("""SELECT t.title,d.due_date,COALESCE(p.due_time,'') FROM tasks t
            JOIN task_deadlines d ON d.task_id=t.id LEFT JOIN task_plan p ON p.task_id=t.id
            WHERE t.id=? AND t.completed_at IS NULL AND d.due_date IS NOT NULL""", (task,)).fetchone()
        if row is None:
            continue
        same = db.execute("""SELECT t.id FROM tasks t JOIN task_deadlines d ON d.task_id=t.id LEFT JOIN task_plan p ON p.task_id=t.id
            WHERE t.id<>? AND t.completed_at IS NULL AND t.title=? AND d.due_date=? AND COALESCE(p.due_time,'')=?""",
                          (task, *row)).fetchall()
        if any(other not in created or other < task for (other,) in same):
            alert_inbox.add(db, task, alert_inbox.KIND_DUPLICATE, row[0], DUPLICATE_DETAIL, alert_inbox.stamp(moment),
                            "delivered", now=moment)
            added += 1
    return added


def _size(change) -> int:
    return len(json.dumps(change, ensure_ascii=False).encode("utf-8")) + 2  # 목록의 ", " 몫


def split_batches(changes: list) -> list[list]:
    """seq 순서를 지키며 크기(BATCH_BYTES)와 건수(BATCH_CHANGES) 안으로 나눈다. 한도보다 큰 한 건은 혼자 담는다."""
    batches: list[list] = []
    used = 0
    for change in changes:
        size = _size(change)
        if not batches or used + size > BATCH_BYTES or len(batches[-1]) >= BATCH_CHANGES:
            batches.append([])
            used = 0
        batches[-1].append(change)
        used += size
    return batches


def _too_big(db, change) -> str:
    from . import sync_journal

    names = dict(task="업무", category="분류", group="업무 묶음", academic="학사 일정", repeat="반복 규칙", habit="습관",
                 alert="알림", setting="설정", alert_plan="알림 예정 목록")
    title = change["fields"].get("tasks.title")
    if change["entity"] == "task" and title is None:
        key = sync_journal.task_for_gid(db, change["gid"])
        row = db.execute("SELECT title FROM tasks WHERE id=?", (key,)).fetchone()
        title = row[0] if row else None
    label = names.get(change["entity"], change["entity"]) + (f" '{str(title)[:40]}'" if title else "")
    return f"{label} 한 건이 서버가 받는 크기(8MB)를 넘어 올릴 수 없습니다. 내용을 줄인 뒤 다시 동기화하세요."


def sync_once(store, *, transport: Transport | None = None) -> dict:
    """flush → 미확인 변경 보내기 → 확인 처리 → 마지막 위치 이후 받기 → 적용. 예외는 밖으로 내지 않고 ``error``에 담는다.

    돌려주는 값: ``{"ok", "sent", "received", "applied", "tasks"(새로 받은 업무 수), "error"}``. 실패하면 outbox와 받은 위치는 그대로다."""
    result = dict(ok=False, sent=0, received=0, applied=0, tasks=0, error=None)
    if not is_connected(store):
        result["error"] = "서버에 연결되어 있지 않습니다."
        return result
    if not _lock.acquire(blocking=False):
        result["error"] = "이미 동기화 중입니다."
        return result
    try:
        from . import sync_journal

        call = _session(store, transport)
        token = store.get_setting(K_TOKEN)
        first_done = store.get_setting(K_UPLOADED)
        db = store._connection
        if store.get_setting(K_SNAPSHOT):
            reply = _dict(call("GET", "/v1/snapshot"))
            whole = reply.get("bundle") if isinstance(reply.get("bundle"), dict) else reply
            outcome = sync_journal.apply_bundle(db, whole)
            flag_duplicates(db, outcome.get("created"))
            sync_journal.drop_superseded(db)  # 서버 값이 이긴 필드는 옛 값을 올리지 않는다
            result["received"] += len(whole.get("changes") or ())
            result["applied"] += outcome.get("applied", 0)
            result["tasks"] += len(outcome.get("created") or ())
            store.set_setting(K_SEQ, str(_int(reply.get("server_seq"))))
            store.set_setting(K_SNAPSHOT, None)
        bundle = sync_journal.export_bundle(db)
        batches = split_batches(bundle["changes"])
        if len(batches) > 1:
            sync_journal.order_outbox(db)
            bundle = sync_journal.export_bundle(db)
            batches = split_batches(bundle["changes"])
        if store.get_setting(K_UPLOAD) == "0":
            store.set_setting(K_UPLOAD, str(len(bundle["changes"])) if bundle["changes"] else None)
        for batch in batches:
            if store.get_setting(K_TOKEN) != token:  # 보내는 도중에 연결이 바뀌면 옛 서버로 더 보내지 않는다
                raise SyncError("동기화 중에 서버 연결이 바뀌었습니다.")
            if len(batch) == 1 and _size(batch[0]) > SERVER_MAX_BYTES:
                raise SyncError(_too_big(db, batch[0]))
            reply = _dict(call("POST", "/v1/changes", dict(bundle, changes=batch)))
            through = reply.get("accepted_through")
            if not isinstance(through, int) or through < batch[-1]["seq"]:
                raise SyncError("서버 응답을 해석할 수 없습니다.")
            sync_journal.acknowledge(db, batch[-1]["seq"])
            result["sent"] += len(batch)
        if first_done:  # 완료 안내는 다음 성공한 동기화까지만
            store.set_setting(K_UPLOADED, None)
            store.set_setting(K_UPLOAD, None)
        elif _int(store.get_setting(K_UPLOAD)):
            store.set_setting(K_UPLOADED, "1")
        after = _int(store.get_setting(K_SEQ))
        for _ in range(PAGE_LIMIT):
            reply = _dict(call("GET", f"/v1/changes?after={after}"))
            bundles = reply.get("bundles") or []
            last = reply.get("server_seq")
            for item in bundles:
                outcome = sync_journal.apply_bundle(db, item)
                flag_duplicates(db, outcome.get("created"))
                result["received"] += len(item.get("changes") or ())
                result["applied"] += outcome.get("applied", 0)
                result["tasks"] += len(outcome.get("created") or ())
            if isinstance(last, int) and last > after:
                after = last
                store.set_setting(K_SEQ, str(after))
            if not bundles:
                break
        _record(store, None)
        result["ok"] = True
    except SyncError as error:
        result["error"] = str(error)
    except Exception as error:  # noqa: BLE001 - 동기화 실패가 앱을 멈추게 하면 안 된다
        result["error"] = f"동기화 중 오류가 났습니다: {error}"
    finally:
        _lock.release()
    if result["error"] is not None:
        try:
            _record(store, result["error"])
        except Exception:  # noqa: BLE001
            pass
    return result


def sync_path(path, *, transport: Transport | None = None) -> dict:
    """다른 스레드용: 같은 업무 DB를 따로 열어 ``sync_once``를 실행한다(SQLite 연결은 스레드 사이에서 공유하지 않는다)."""
    from .desktop_store import DesktopStore

    try:
        store = DesktopStore(path, product_profile=True)
    except Exception as error:  # noqa: BLE001
        return dict(ok=False, sent=0, received=0, applied=0, error=f"업무 저장소를 열 수 없습니다: {error}")
    try:
        return sync_once(store, transport=transport)
    finally:
        store.close()


def run_reading(path, action: Callable[[Any], Any]):
    """다른 스레드의 서버 요청용: 업무 DB를 읽기 전용으로 열어 ``action(store)``을 부른다.

    읽기 전용이라 저장 구조 점검의 쓰기 잠금을 잡지 않는다(잠금 대기는 DesktopStore의 5초). 그래도 잠겨 있으면 한 번 더 한다.
    ``action``은 업무 DB에 쓰지 않아야 한다."""
    from .desktop_store import DesktopStore

    for attempt in (1, 2):
        store = None
        try:
            store = DesktopStore(path, read_only=True)
            return action(store)
        except sqlite3.OperationalError as error:
            if attempt == 2 or not any(word in str(error) for word in ("locked", "busy")):
                raise
        finally:
            if store is not None:
                store.close()


# ---- 기기 연결과 관리 ------------------------------------------------------------------------------------------

def _expiry(payload: dict, now: datetime) -> datetime:
    for key in ("expires_utc", "expires_at", "expires"):
        value = payload.get(key)
        if isinstance(value, str):
            try:
                moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                continue
            return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    seconds = payload.get("expires_in")
    return now + timedelta(seconds=seconds if isinstance(seconds, (int, float)) else 600)


def create_pairing(store, *, transport: Transport | None = None, now: datetime | None = None,
                   kind: str = "phone") -> tuple[str, str, datetime]:
    """1회용 연결 코드(10분)를 만든다. ``(QR에 넣을 주소, 코드 글자, 만료 시각 UTC)``.
    kind('phone' 또는 'pc')는 서버가 코드에 박아 두므로, 휴대폰 코드로는 쓰기 제한 없는 PC 기기를 만들 수 없다."""
    payload = _dict(_session(store, transport)("POST", "/v1/pairings", {"kind": kind}))
    code = payload.get("code")
    if not isinstance(code, str) or not code:
        raise SyncError("서버 응답에 연결 코드가 없습니다.")
    uri = f"schedulehelper://pair?server={quote(server_url(store) or '', safe='')}&code={quote(code, safe='')}"
    return uri, code, _expiry(payload, now or datetime.now(timezone.utc))


def create_mcp_token(store, *, transport: Transport | None = None) -> tuple[str, str]:
    """AI 연결용(``mcp`` 종류) 토큰. ``(토큰, MCP 주소)``. 토큰은 이때 한 번만 받는다."""
    payload = _dict(_session(store, transport)("POST", "/v1/devices", {"kind": "mcp", "name": "AI 연결"}))
    token = payload.get("token") or payload.get("device_token")
    if not isinstance(token, str) or not token:
        raise SyncError("서버 응답에 토큰이 없습니다.")
    return token, f"{server_url(store)}/mcp"


def list_devices(store, *, transport: Transport | None = None) -> list[dict]:
    payload = _session(store, transport)("GET", "/v1/devices")
    items = payload.get("devices") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        raise SyncError("서버 응답을 해석할 수 없습니다.")
    own = store.get_setting(K_DEVICE)
    devices = []
    for item in items:
        if isinstance(item, dict) and item.get("id") is not None:
            identifier = str(item["id"])
            devices.append(dict(item, id=identifier, current=bool(item.get("current")) or identifier == own))
    return devices


def remove_device(store, device_id: str, *, transport: Transport | None = None) -> None:
    _session(store, transport)("DELETE", f"/v1/devices/{quote(str(device_id), safe='')}")
