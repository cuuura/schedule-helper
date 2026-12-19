"""ScheduleHelper 동기화 서버: 기기 하나처럼 계정별 업무 DB 사본을 갖고 변경을 중계하며 /mcp로 AI 클라이언트를 받는다."""
from __future__ import annotations

from contextlib import closing
import hmac
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from schedule_helper import __version__, sync_journal
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.mcp_server import McpServer

from .policy import filter_changes
from .store import PHONE_KINDS, ServerStore

SERVER = "server"
_MAX_BODY = 8 * 1024 * 1024


def _open(path):
    db = sqlite3.connect(path, isolation_level=None, timeout=10)
    db.execute("PRAGMA foreign_keys=ON")
    return db


def create_app(data_dir, setup_token):
    if not isinstance(setup_token, str) or len(setup_token.strip()) < 8:
        raise RuntimeError("SH_SETUP_TOKEN 환경변수에 8자 이상(권장 32자 이상)의 설치 토큰을 설정해야 서버가 시작합니다.")
    setup_token = setup_token.strip()
    store = ServerStore(data_dir)
    app = FastAPI(title="ScheduleHelper Sync Server", version=__version__)
    locks, guard = {}, threading.Lock()
    failures = []  # 연결 코드 대입 공격을 늦추기 위한 최근 실패 시각

    def account_lock(account_id):
        with guard:
            return locks.setdefault(account_id, threading.RLock())

    def workspace(account_id):
        """계정 사본 DB 경로. 없으면 만든다(DesktopStore가 표와 동기화 트리거를 설치)."""
        path = store.workspace_path(account_id)
        if not path.exists():
            DesktopStore(path, product_profile=True).close()
        return path

    def relay_server_changes(db, account_id, workspace_db):
        """서버 기기(계정 사본)의 미전송 변경을 로그에 넣는다. 로그와 사본 flush는 호출자가 같은 락 안에서 부른다."""
        bundle = sync_journal.export_bundle(workspace_db)
        if bundle["changes"]:
            store.log_changes(db, account_id, SERVER, bundle)
            sync_journal.acknowledge(workspace_db, bundle["changes"][-1]["seq"])
        return len(bundle["changes"])

    def current(request: Request):
        header = request.headers.get("authorization", "")
        scheme, _, token = header.partition(" ")
        device = store.authenticate(token.strip()) if scheme.lower() == "bearer" and token.strip() else None
        if device is None:
            raise HTTPException(401, "인증이 필요합니다.", headers={"WWW-Authenticate": "Bearer"})
        return device

    def sync_device(device=Depends(current)):
        if device["kind"] == "mcp":
            raise HTTPException(403, "AI 연결용 토큰은 /mcp에만 쓸 수 있습니다.")
        return device

    def pc_device(device=Depends(sync_device)):
        if device["kind"] != "pc":
            raise HTTPException(403, "PC에서만 할 수 있습니다.")
        return device

    async def body_json(request: Request):
        raw = await request.body()
        if len(raw) > _MAX_BODY:
            raise HTTPException(413, "요청이 너무 큽니다.")
        try:
            return json.loads(raw.decode("utf-8")) if raw.strip() else {}
        except (ValueError, UnicodeDecodeError):
            raise HTTPException(400, "JSON 형식이 아닙니다.")

    @app.get("/v1/health")
    def health():
        return {"status": "ok", "version": __version__}

    @app.post("/v1/accounts")
    async def create_account(request: Request):
        header = request.headers.get("authorization", "")
        body = await body_json(request)
        body = body if isinstance(body, dict) else {}
        given = header[7:].strip() if header.lower().startswith("bearer ") else str(body.get("setup_token") or "")
        if not hmac.compare_digest(given.encode("utf-8"), setup_token.encode("utf-8")):
            raise HTTPException(401, "설치 토큰이 맞지 않습니다.")
        account_id, device_id, token = store.create_account(str(body.get("name") or "PC"))
        workspace(account_id)
        return {"account_id": account_id, "device_id": device_id, "token": token}

    @app.post("/v1/pairings")
    async def create_pairing(request: Request, device=Depends(pc_device)):
        kind = (await body_json(request)).get("kind")
        if kind not in (None, "pc", "phone"):
            raise HTTPException(422, "kind는 'pc' 또는 'phone'이어야 합니다.")
        code, expires = store.create_pairing(device["account"], device["id"],
                                             None if kind is None else (PHONE_KINDS[0] if kind == "phone" else "pc"))
        return {"code": code, "expires_in": 600, "expires_ts": int(expires),
                "expires_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(expires))}

    @app.post("/v1/pairings/claim")
    async def claim_pairing(request: Request):
        body = await body_json(request)
        body = body if isinstance(body, dict) else {}
        kind = body.get("kind")
        if kind not in (None, "pc", "phone"):
            raise HTTPException(422, "kind는 'pc' 또는 'phone'이어야 합니다.")
        now = time.time()
        failures[:] = [t for t in failures if now - t < 60]
        if len(failures) >= 20:
            raise HTTPException(429, "시도가 너무 많습니다. 잠시 뒤 다시 시도해 주세요.")
        status, result = store.claim_pairing(str(body.get("code") or ""), str(body.get("name") or "휴대폰"),
                                              PHONE_KINDS[0] if kind == "phone" else "pc")  # kind 없음 = 옛 클라이언트 = PC
        if status != "ok":
            failures.append(now)
            raise HTTPException(410 if status in ("used", "expired") else 401,
                                {"used": "이미 쓴 연결 코드입니다.", "expired": "연결 코드가 만료되었습니다."}.get(status, "연결 코드가 맞지 않습니다."))
        account_id, device_id, token = result
        return {"account_id": account_id, "device_id": device_id, "token": token}

    @app.get("/v1/devices")
    def list_devices(device=Depends(sync_device)):
        return {"devices": [dict(item, current=item["id"] == device["id"]) for item in store.devices(device["account"])]}

    @app.post("/v1/devices")
    async def create_mcp_token(request: Request, device=Depends(pc_device)):
        """명세 외 추가: 'AI 연결용 토큰 만들기'. 본문 {"name": 표시 이름}. 토큰은 이 응답에서만 보인다."""
        body = await body_json(request)
        name = str(body.get("name") or "AI 연결") if isinstance(body, dict) else "AI 연결"
        with store.transaction() as db:
            device_id, token = store.add_device(db, device["account"], name, "mcp")
        return {"device_id": device_id, "token": token, "kind": "mcp"}

    @app.delete("/v1/devices/{device_id}")
    def delete_device(device_id: str, device=Depends(pc_device)):
        if not store.remove_device(device["account"], device_id):
            raise HTTPException(404, "그런 기기가 없습니다.")
        return {"ok": True}

    @app.post("/v1/changes")
    async def post_changes(request: Request, device=Depends(sync_device)):
        bundle = await body_json(request)
        try:
            assert isinstance(bundle, dict) and bundle.get("format") == 1 and isinstance(bundle.get("device"), str) and bundle["device"]
            for change in bundle["changes"]:
                assert isinstance(change["seq"], int) and not isinstance(change["seq"], bool)
                assert all(isinstance(change[key], str) and change[key] for key in ("gid", "entity", "hlc"))
                assert change["op"] in ("upsert", "delete") and isinstance(change.get("fields") or {}, dict)
        except (AssertionError, KeyError, TypeError):
            raise HTTPException(422, "지원하지 않는 동기화 묶음 형식입니다.")
        account = device["account"]
        with account_lock(account):
            path = workspace(account)
            with closing(_open(path)) as work:
                sync_journal.install(work)
                if bundle["device"] == sync_journal._meta(work, "device_id"):
                    raise HTTPException(422, "서버 기기와 같은 기기 ID입니다.")
                result = dict(applied=0, skipped=0, conflicts=0)
                allowed, rejected = filter_changes(work, device["kind"], bundle["changes"])
                with store.transaction() as db:
                    fresh = store.log_changes(db, account, device["id"], dict(bundle, changes=allowed))
                    if fresh:
                        try:
                            result = sync_journal.apply_bundle(work, dict(bundle, changes=fresh))
                            result.pop("created", None)
                        except (ValueError, sqlite3.DatabaseError) as error:
                            raise HTTPException(422, f"변경을 적용하지 못했습니다: {error}")
                    relay_server_changes(db, account, work)
                    seq = store.last_seq(db, account)
        last = max((change["seq"] for change in bundle["changes"]), default=0)
        return {"accepted_through": last, "server_seq": seq, **result, "rejected": rejected.as_dict()}

    @app.get("/v1/changes")
    def get_changes(after: int = 0, device=Depends(sync_device)):
        bundles, last, more = store.read_changes(device["account"], device["id"], max(after, 0))
        return {"bundles": bundles, "server_seq": last, "more": more}

    @app.get("/v1/snapshot")
    def snapshot(device=Depends(sync_device)):
        account = device["account"]
        with account_lock(account):
            path = workspace(account)
            with store.connect() as db:
                seq = store.last_seq(db, account)
            with tempfile.TemporaryDirectory() as folder:
                copy = Path(folder) / "snapshot.sqlite3"
                with closing(_open(path)) as source, closing(_open(copy)) as target:
                    source.backup(target)
                    sync_journal.install(target)
                    for table in ("sync_shadow", "sync_outbox"):
                        target.execute(f"DELETE FROM {table}")
                    sync_journal.mark_replaced(target, "snapshot")
                    bundle = sync_journal.export_bundle(target)
        return {"bundle": bundle, "server_seq": seq, **bundle}

    @app.post("/mcp")
    async def mcp(request: Request, device=Depends(current)):
        if device["kind"] != "mcp":
            raise HTTPException(403, "/mcp에는 AI 연결용 토큰이 필요합니다.")
        message = await body_json(request)
        account = device["account"]

        def run():
            with account_lock(account):
                server = McpServer(workspace(account), notify=lambda: None, remote=True)
                batch = message if isinstance(message, list) else [message]
                replies = [reply for item in batch if (reply := server.handle(item)) is not None]
                if any(isinstance(item, dict) and item.get("method") == "tools/call" for item in batch):
                    with closing(_open(store.workspace_path(account))) as work, store.transaction() as db:
                        relay_server_changes(db, account, work)
                return replies

        from starlette.concurrency import run_in_threadpool
        replies = await run_in_threadpool(run)
        if not replies:
            return Response(status_code=202)
        return JSONResponse(replies if isinstance(message, list) else replies[0])

    @app.get("/mcp")
    def mcp_get():
        return Response(status_code=405, headers={"Allow": "POST"})

    return app


def __getattr__(name):
    """uvicorn server.app:app 용. 환경변수로 처음 접근할 때 만든다(설치 토큰이 없으면 여기서 시작을 거부)."""
    if name == "app":
        instance = create_app(os.environ.get("SH_DATA_DIR", "/data"), os.environ.get("SH_SETUP_TOKEN", ""))
        globals()["app"] = instance
        return instance
    raise AttributeError(name)
