"""server.sqlite3: 계정, 기기, 토큰, 연결 코드, 변경 로그. 업무 내용은 계정별 사본 DB(workspaces/)에 있다."""
from __future__ import annotations

import calendar
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import secrets
import sqlite3
import time
from uuid import uuid4

PAIRING_SECONDS = 600
LAST_SEEN_INTERVAL = 60  # 기기당 last_seen_utc는 이 초 안에 두 번 쓰지 않는다
PHONE_KINDS = ("mobile",)  # 휴대폰 기기 종류(claim 본문의 kind 'phone'이 저장되는 값)
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS accounts(id TEXT PRIMARY KEY, created_utc TEXT NOT NULL)",
    """CREATE TABLE IF NOT EXISTS devices(id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES accounts(id),
        name TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('pc','mobile','mcp')), token_hash TEXT NOT NULL UNIQUE,
        created_utc TEXT NOT NULL, last_seen_utc TEXT)""",
    """CREATE TABLE IF NOT EXISTS pairings(code_hash TEXT PRIMARY KEY, account_id TEXT NOT NULL, created_by TEXT NOT NULL,
        expires_ts REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS changelog(server_seq INTEGER PRIMARY KEY AUTOINCREMENT, account_id TEXT NOT NULL,
        origin TEXT NOT NULL, source_device TEXT NOT NULL, source_seq INTEGER NOT NULL, generation TEXT NOT NULL,
        gid TEXT NOT NULL, entity TEXT NOT NULL, op TEXT NOT NULL, fields TEXT NOT NULL, hlc TEXT NOT NULL,
        UNIQUE(account_id, source_device, source_seq))""",
    "CREATE INDEX IF NOT EXISTS changelog_account ON changelog(account_id, server_seq)",
)


def now_utc():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _seconds_between(earlier, later):
    """두 UTC 글자 사이의 초. 앞의 것이 없거나 읽을 수 없으면 무한대(=써야 함)."""
    try:
        return calendar.timegm(time.strptime(later, "%Y-%m-%dT%H:%M:%SZ")) - calendar.timegm(time.strptime(earlier, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return float("inf")


def hash_secret(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize_code(code):
    return "".join(ch for ch in str(code).upper() if ch.isalnum())


class ServerStore:
    def __init__(self, data_dir):
        self.root = Path(data_dir)
        (self.root / "workspaces").mkdir(parents=True, exist_ok=True)
        self.path = self.root / "server.sqlite3"
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            for statement in _SCHEMA:
                db.execute(statement)
            if "last_seen_utc" not in {row[1] for row in db.execute("PRAGMA table_info(devices)")}:  # 이 열이 없던 옛 DB
                db.execute("ALTER TABLE devices ADD COLUMN last_seen_utc TEXT")
            if "kind" not in {row[1] for row in db.execute("PRAGMA table_info(pairings)")}:  # 코드에 기기 종류를 박기 전 DB
                db.execute("ALTER TABLE pairings ADD COLUMN kind TEXT")

    def workspace_path(self, account_id):
        return self.root / "workspaces" / f"{account_id}.sqlite3"

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.execute("PRAGMA foreign_keys=ON")
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def transaction(self):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")

    # 계정과 기기
    def add_device(self, db, account_id, name, kind):
        token = secrets.token_hex(32)
        device_id = uuid4().hex
        db.execute("INSERT INTO devices(id,account_id,name,kind,token_hash,created_utc) VALUES(?,?,?,?,?,?)",
                   (device_id, account_id, (name or kind)[:80], kind, hash_secret(token), now_utc()))
        return device_id, token

    def create_account(self, name):
        account_id = uuid4().hex
        with self.transaction() as db:
            db.execute("INSERT INTO accounts(id,created_utc) VALUES(?,?)", (account_id, now_utc()))
            device_id, token = self.add_device(db, account_id, name, "pc")
        return account_id, device_id, token

    def authenticate(self, token):
        with self.connect() as db:
            row = db.execute("SELECT id,account_id,kind,name,last_seen_utc FROM devices WHERE token_hash=?",
                             (hash_secret(token),)).fetchone()
            if row:
                stamp = now_utc()
                if _seconds_between(row[4], stamp) >= LAST_SEEN_INTERVAL:  # 요청마다 쓰지 않는다(디스크 쓰기 절감)
                    db.execute("UPDATE devices SET last_seen_utc=? WHERE id=?", (stamp, row[0]))
        return dict(id=row[0], account=row[1], kind=row[2], name=row[3]) if row else None

    def devices(self, account_id):
        with self.connect() as db:
            return [dict(id=r[0], name=r[1], kind=r[2], created_utc=r[3], last_seen_utc=r[4]) for r in db.execute(
                "SELECT id,name,kind,created_utc,last_seen_utc FROM devices WHERE account_id=? ORDER BY created_utc,rowid",
                (account_id,))]

    def remove_device(self, account_id, device_id):
        with self.connect() as db:
            return db.execute("DELETE FROM devices WHERE id=? AND account_id=?", (device_id, account_id)).rowcount > 0

    # 연결 코드
    def create_pairing(self, account_id, device_id, kind=None):
        """kind('pc'·'mobile')를 정하면 코드를 받는 쪽이 고를 수 없다. None은 옛 PC 클라이언트(받는 쪽이 정함)."""
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        code = "".join(secrets.choice(alphabet) for _ in range(8))
        expires = time.time() + PAIRING_SECONDS
        with self.connect() as db:
            db.execute("DELETE FROM pairings WHERE expires_ts<?", (time.time() - 86400,))
            db.execute("INSERT INTO pairings(code_hash,account_id,created_by,expires_ts,kind) VALUES(?,?,?,?,?)",
                       (hash_secret(code), account_id, device_id, expires, kind))
        return code, expires

    def claim_pairing(self, code, name, kind="mobile"):
        """(상태, 결과). 상태: ok, unknown, used, expired. kind는 저장되는 기기 종류('pc' 또는 'mobile')."""
        with self.transaction() as db:
            row = db.execute("SELECT account_id,expires_ts,used,kind FROM pairings WHERE code_hash=?",
                             (hash_secret(normalize_code(code)),)).fetchone()
            if row is None:
                return "unknown", None
            if row[2]:
                return "used", None
            if row[1] < time.time():
                return "expired", None
            db.execute("UPDATE pairings SET used=1 WHERE code_hash=?", (hash_secret(normalize_code(code)),))
            device_id, token = self.add_device(db, row[0], name, row[3] or kind)  # 코드를 만든 PC가 정한 종류가 우선
            return "ok", (row[0], device_id, token)

    # 변경 로그
    def log_changes(self, db, account_id, origin, bundle):
        """묶음의 변경을 로그에 넣고 새로 들어간 것만 돌려준다(같은 기기·seq는 중복 저장 안 함)."""
        fresh = []
        for change in bundle["changes"]:
            cursor = db.execute(
                "INSERT OR IGNORE INTO changelog(account_id,origin,source_device,source_seq,generation,gid,entity,op,fields,hlc)"
                " VALUES(?,?,?,?,?,?,?,?,?,?)",
                (account_id, origin, bundle["device"], change["seq"], bundle.get("generation") or "", change["gid"],
                 change["entity"], change["op"], json.dumps(change.get("fields") or {}, ensure_ascii=False), change["hlc"]))
            if cursor.rowcount:
                fresh.append(change)
        return fresh

    def last_seq(self, db, account_id):
        return db.execute("SELECT COALESCE(MAX(server_seq),0) FROM changelog WHERE account_id=?", (account_id,)).fetchone()[0]

    def read_changes(self, account_id, device_id, after, limit=500):
        with self.connect() as db:
            rows = db.execute("SELECT server_seq,origin,source_device,source_seq,generation,gid,entity,op,fields,hlc FROM changelog"
                              " WHERE account_id=? AND server_seq>? ORDER BY server_seq LIMIT ?", (account_id, after, limit)).fetchall()
            tail = self.last_seq(db, account_id)
        bundles, current = [], None
        for seq, origin, source, source_seq, generation, gid, entity, op, fields, hlc in rows:
            if origin == device_id:
                continue
            key = (source, generation)
            if current is None or current[0] != key:
                current = (key, dict(format=1, device=source, generation=generation, changes=[]))
                bundles.append(current[1])
            current[1]["changes"].append(dict(seq=source_seq, gid=gid, entity=entity, op=op, fields=json.loads(fields), hlc=hlc))
        last = rows[-1][0] if rows else after
        return bundles, last, len(rows) == limit and last < tail
