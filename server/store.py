"""server.sqlite3: 계정, 기기, 토큰, 연결 코드, 변경 로그. 업무 내용은 계정별 사본 DB(workspaces/)에 있다."""
from __future__ import annotations

import base64
import calendar
from contextlib import contextmanager
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import sqlite3
import time
from uuid import uuid4

PAIRING_SECONDS = 600
LAST_SEEN_INTERVAL = 60  # 기기당 last_seen_utc는 이 초 안에 두 번 쓰지 않는다
PHONE_KINDS = ("mobile",)  # 휴대폰 기기 종류(claim 본문의 kind 'phone'이 저장되는 값)
INVITE_DAYS = 7
CODE_SECONDS = 300  # OAuth 인가 코드
ACCESS_SECONDS = 3600
REFRESH_SECONDS = 30 * 86400
PASSWORD_MIN, PASSWORD_MAX = 8, 256
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # 연결 코드와 초대 코드 공용
_USERNAME = re.compile(r"[A-Za-z0-9._-]{3,32}")
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2 ** 14, 8, 1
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
    """CREATE TABLE IF NOT EXISTS users(account_id TEXT PRIMARY KEY REFERENCES accounts(id),
        username TEXT NOT NULL UNIQUE COLLATE NOCASE, password_hash TEXT NOT NULL, created_utc TEXT, updated_utc TEXT)""",
    """CREATE TABLE IF NOT EXISTS invites(code_hash TEXT PRIMARY KEY, created_utc TEXT, expires_ts REAL, used_by TEXT NULL,
        note TEXT)""",
    # OAuth (AI 앱 승인 연결). 승인 하나(grant)는 mcp 기기 하나이고, 기기를 지우면 grant와 토큰도 지워진다
    """CREATE TABLE IF NOT EXISTS oauth_clients(client_id TEXT PRIMARY KEY, secret_hash TEXT, client_name TEXT NOT NULL,
        auth_method TEXT NOT NULL, redirect_uris TEXT NOT NULL, created_ts REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS oauth_grants(id TEXT PRIMARY KEY, client_id TEXT NOT NULL,
        device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE)""",
    """CREATE TABLE IF NOT EXISTS oauth_codes(code_hash TEXT PRIMARY KEY, client_id TEXT NOT NULL, account_id TEXT NOT NULL,
        redirect_uri TEXT NOT NULL, challenge TEXT NOT NULL, expires_ts REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0,
        grant_id TEXT)""",
    """CREATE TABLE IF NOT EXISTS oauth_tokens(token_hash TEXT PRIMARY KEY,
        grant_id TEXT NOT NULL REFERENCES oauth_grants(id) ON DELETE CASCADE, kind TEXT NOT NULL,
        expires_ts REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0)""",
    "CREATE INDEX IF NOT EXISTS oauth_tokens_grant ON oauth_tokens(grant_id)",
)


class AccountError(Exception):
    """계정 요청을 받을 수 없는 이유. ``status``는 HTTP 상태, 글은 사용자에게 그대로 보이는 한국어 문구."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def check_username(username):
    if not isinstance(username, str) or not _USERNAME.fullmatch(username):
        raise AccountError(422, "아이디는 3~32자의 영문, 숫자, 점(.), 밑줄(_), 붙임표(-)만 쓸 수 있습니다.")
    return username


def check_password(password):
    if not isinstance(password, str) or not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        raise AccountError(422, f"비밀번호는 {PASSWORD_MIN}자 이상 {PASSWORD_MAX}자 이하로 입력하세요.")
    return password


def _scrypt(password, salt, n, r, p):
    return hashlib.scrypt(password.encode("utf-8", "surrogatepass"), salt=salt, n=n, r=r, p=p, dklen=32)


def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = _scrypt(password, salt, _SCRYPT_N, _SCRYPT_R, _SCRYPT_P)
    return "$".join(["scrypt", str(_SCRYPT_N), str(_SCRYPT_R), str(_SCRYPT_P),
                     base64.b64encode(salt).decode("ascii"), base64.b64encode(digest).decode("ascii")])


def password_matches(password, stored):
    try:
        kind, n, r, p, salt, digest = stored.split("$")
        if kind != "scrypt":
            return False
        expected = base64.b64decode(digest)
        return hmac.compare_digest(_scrypt(password, base64.b64decode(salt), int(n), int(r), int(p)), expected)
    except (ValueError, TypeError, AttributeError):
        return False


_DUMMY_HASH = hash_password(secrets.token_hex(16))  # 없는 아이디도 같은 시간이 걸리게 비교하는 값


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
            return self._seen(db, row)

    def authenticate_access(self, token):
        """OAuth 접근 토큰의 기기(kind 'mcp'). 만료·해제되었으면 None."""
        with self.connect() as db:
            row = db.execute(
                "SELECT d.id,d.account_id,d.kind,d.name,d.last_seen_utc FROM oauth_tokens t JOIN oauth_grants g ON g.id=t.grant_id"
                " JOIN devices d ON d.id=g.device_id WHERE t.token_hash=? AND t.kind='access' AND t.expires_ts>?",
                (hash_secret(token), time.time())).fetchone()
            return self._seen(db, row)

    def _seen(self, db, row):
        if not row:
            return None
        stamp = now_utc()
        if _seconds_between(row[4], stamp) >= LAST_SEEN_INTERVAL:  # 요청마다 쓰지 않는다(디스크 쓰기 절감)
            db.execute("UPDATE devices SET last_seen_utc=? WHERE id=?", (stamp, row[0]))
        return dict(id=row[0], account=row[1], kind=row[2], name=row[3])

    def devices(self, account_id):
        with self.connect() as db:
            self._drop_dead_grants(db)
            return [dict(id=r[0], name=r[1], kind=r[2], created_utc=r[3], last_seen_utc=r[4]) for r in db.execute(
                "SELECT id,name,kind,created_utc,last_seen_utc FROM devices WHERE account_id=? ORDER BY created_utc,rowid",
                (account_id,))]

    def remove_device(self, account_id, device_id):
        with self.connect() as db:
            return db.execute("DELETE FROM devices WHERE id=? AND account_id=?", (device_id, account_id)).rowcount > 0

    # 로그인 계정
    def create_invite(self, days=INVITE_DAYS, note=None):
        """1회용 초대 코드. ``(코드, 만료 epoch 초)``."""
        code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(10))
        expires = time.time() + days * 86400
        with self.connect() as db:
            db.execute("INSERT INTO invites(code_hash,created_utc,expires_ts,note) VALUES(?,?,?,?)",
                       (hash_secret(code), now_utc(), expires, (note or None) and str(note)[:200]))
        return code, expires

    def signup(self, invite, username, password, device_name):
        """초대 코드로 계정, 로그인 정보, PC 기기를 한 번에 만든다. ``(account_id, device_id, token)``. ``device_name``이 None이면 기기 없이."""
        check_username(username)
        check_password(password)
        hashed = hash_password(password)  # 느린 계산은 쓰기 잠금 밖에서
        code_hash = hash_secret(normalize_code(invite))
        with self.transaction() as db:
            row = db.execute("SELECT expires_ts,used_by FROM invites WHERE code_hash=?", (code_hash,)).fetchone()
            if row is None:
                raise AccountError(403, "초대 코드가 맞지 않습니다.")
            if row[1] is not None:
                raise AccountError(410, "이미 쓴 초대 코드입니다.")
            if row[0] < time.time():
                raise AccountError(410, "초대 코드가 만료되었습니다.")
            self._require_free_username(db, username)
            account_id = uuid4().hex
            db.execute("INSERT INTO accounts(id,created_utc) VALUES(?,?)", (account_id, now_utc()))
            self._insert_user(db, account_id, username, hashed)
            db.execute("UPDATE invites SET used_by=? WHERE code_hash=?", (account_id, code_hash))
            if device_name is None:  # 웹 가입: 기기 없이 계정만
                return account_id, None, None
            device_id, token = self.add_device(db, account_id, device_name, "pc")
        return account_id, device_id, token

    def password_hash(self, account_id):
        """웹 로그인 쿠키가 비밀번호 변경 뒤 무효가 되도록 서명에 섞는 값. 로그인 정보가 없으면 None."""
        with self.connect() as db:
            row = db.execute("SELECT password_hash FROM users WHERE account_id=?", (account_id,)).fetchone()
        return row[0] if row else None

    def login_device(self, account_id, device_name):
        """비밀번호를 확인한 계정에 새 PC 기기를 붙인다. ``(device_id, token)``."""
        with self.transaction() as db:
            return self.add_device(db, account_id, device_name, "pc")

    def verify_password(self, username, password):
        """맞으면 account_id, 아니면 None. 아이디는 대소문자를 가리지 않는다."""
        if not isinstance(username, str) or not isinstance(password, str) or len(password) > PASSWORD_MAX:
            return None
        row = None
        if _USERNAME.fullmatch(username):
            with self.connect() as db:
                row = db.execute("SELECT account_id,password_hash FROM users WHERE username=?", (username,)).fetchone()
        if row is None:
            password_matches(password, _DUMMY_HASH)
            return None
        return row[0] if password_matches(password, row[1]) else None

    def account_username(self, account_id):
        with self.connect() as db:
            row = db.execute("SELECT username FROM users WHERE account_id=?", (account_id,)).fetchone()
        return row[0] if row else None

    def account_username_exists(self, username):
        with self.connect() as db:
            return db.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone() is not None

    def set_credentials(self, account_id, username, password, current_password=None):
        """로그인 정보가 없는 계정(설치 토큰으로 만든 것)은 새로 만들고, 있으면 지금 비밀번호를 확인한 뒤 바꾼다."""
        check_username(username)
        check_password(password)
        with self.connect() as db:
            row = db.execute("SELECT password_hash FROM users WHERE account_id=?", (account_id,)).fetchone()
        previous = row[0] if row else None
        if previous is not None and not (isinstance(current_password, str) and len(current_password) <= PASSWORD_MAX
                                         and password_matches(current_password, previous)):
            raise AccountError(403, "지금 비밀번호가 맞지 않습니다.")
        hashed = hash_password(password)
        with self.transaction() as db:
            row = db.execute("SELECT password_hash FROM users WHERE account_id=?", (account_id,)).fetchone()
            if (row[0] if row else None) != previous:  # 확인하는 사이에 다른 요청이 바꿨다
                raise AccountError(409, "로그인 정보가 방금 바뀌었습니다. 다시 시도해 주세요.")
            self._require_free_username(db, username, account_id)
            if previous is None:
                self._insert_user(db, account_id, username, hashed)
            else:
                db.execute("UPDATE users SET username=?,password_hash=?,updated_utc=? WHERE account_id=?",
                           (username, hashed, now_utc(), account_id))

    def reset_password(self, username, password):
        """관리자용. 아이디가 없으면 False. 연결된 기기는 그대로 둔다."""
        check_password(password)
        hashed = hash_password(password)
        with self.connect() as db:
            return db.execute("UPDATE users SET password_hash=?,updated_utc=? WHERE username=?",
                              (hashed, now_utc(), username)).rowcount > 0

    def users(self):
        with self.connect() as db:
            return [dict(username=r[0], account_id=r[1], created_utc=r[2]) for r in db.execute(
                "SELECT username,account_id,created_utc FROM users ORDER BY created_utc,rowid")]

    def _require_free_username(self, db, username, own_account=None):
        row = db.execute("SELECT account_id FROM users WHERE username=?", (username,)).fetchone()
        if row and row[0] != own_account:
            raise AccountError(409, "이미 쓰는 아이디입니다.")

    def _insert_user(self, db, account_id, username, hashed):
        stamp = now_utc()
        db.execute("INSERT INTO users(account_id,username,password_hash,created_utc,updated_utc) VALUES(?,?,?,?,?)",
                   (account_id, username, hashed, stamp, stamp))

    # OAuth
    def add_client(self, client_id, secret, auth_method, name, redirect_uris, cap):
        """총수가 ``cap``에 차면 연결이 없고 1시간이 지난 것부터 지운다. 지울 것이 없으면 False."""
        now = time.time()
        with self.transaction() as db:
            self._drop_dead_grants(db)
            excess = db.execute("SELECT COUNT(*) FROM oauth_clients").fetchone()[0] - cap + 1
            if excess > 0:
                removed = db.execute(
                    "DELETE FROM oauth_clients WHERE client_id IN (SELECT client_id FROM oauth_clients WHERE created_ts<?"
                    " AND client_id NOT IN (SELECT client_id FROM oauth_grants) ORDER BY created_ts LIMIT ?)",
                    (now - 3600, excess)).rowcount
                if removed < excess:
                    return False
            db.execute("INSERT INTO oauth_clients(client_id,secret_hash,client_name,auth_method,redirect_uris,created_ts)"
                       " VALUES(?,?,?,?,?,?)",
                       (client_id, None if secret is None else hash_secret(secret), name, auth_method,
                        json.dumps(redirect_uris), now))
        return True

    def client(self, client_id):
        with self.connect() as db:
            row = db.execute("SELECT secret_hash,client_name,redirect_uris FROM oauth_clients WHERE client_id=?",
                             (client_id,)).fetchone()
        return dict(client_id=client_id, secret_hash=row[0], name=row[1], redirect_uris=json.loads(row[2])) if row else None

    def add_code(self, client_id, account_id, redirect_uri, challenge):
        code = secrets.token_urlsafe(32)
        with self.connect() as db:
            db.execute("DELETE FROM oauth_codes WHERE expires_ts<?", (time.time() - 86400,))
            db.execute("INSERT INTO oauth_codes(code_hash,client_id,account_id,redirect_uri,challenge,expires_ts)"
                       " VALUES(?,?,?,?,?,?)",
                       (hash_secret(code), client_id, account_id, redirect_uri, challenge, time.time() + CODE_SECONDS))
        return code

    def exchange_code(self, code, client, redirect_uri, verifier):
        """``(접근 토큰, 갱신 토큰)`` 또는 None. 코드는 한 번만 시도할 수 있고, 다시 쓰면 그 코드로 만든 연결을 해제한다."""
        digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("utf-8")).digest()).rstrip(b"=").decode("ascii")
        code_hash = hash_secret(code)
        with self.transaction() as db:
            row = db.execute("SELECT client_id,account_id,redirect_uri,challenge,expires_ts,used,grant_id FROM oauth_codes"
                             " WHERE code_hash=?", (code_hash,)).fetchone()
            if row is None or row[0] != client["client_id"]:
                return None
            if row[5]:
                self._revoke_grant(db, row[6])
                return None
            db.execute("UPDATE oauth_codes SET used=1 WHERE code_hash=?", (code_hash,))
            if row[4] < time.time() or row[2] != redirect_uri or len(verifier) < 43 or len(verifier) > 128 \
                    or not hmac.compare_digest(digest, row[3]):
                return None
            self._drop_dead_grants(db)
            device_id, _ = self.add_device(db, row[1], client["name"], "mcp")  # 고정 토큰은 버린다(승인 토큰만 쓴다)
            grant_id = uuid4().hex
            db.execute("INSERT INTO oauth_grants(id,client_id,device_id) VALUES(?,?,?)", (grant_id, row[0], device_id))
            db.execute("UPDATE oauth_codes SET grant_id=? WHERE code_hash=?", (grant_id, code_hash))
            return self._issue_tokens(db, grant_id)

    def rotate_refresh(self, token, client_id):
        """새 ``(접근 토큰, 갱신 토큰)`` 또는 None. 이미 쓴 갱신 토큰이 다시 오면 훔친 것으로 보고 연결을 해제한다."""
        token_hash = hash_secret(token)
        with self.transaction() as db:
            row = db.execute("SELECT t.grant_id,t.expires_ts,t.used,g.client_id FROM oauth_tokens t JOIN oauth_grants g"
                             " ON g.id=t.grant_id WHERE t.token_hash=? AND t.kind='refresh'", (token_hash,)).fetchone()
            if row is None or row[3] != client_id:
                return None
            if row[2]:
                self._revoke_grant(db, row[0])
                return None
            if row[1] < time.time():
                return None
            db.execute("UPDATE oauth_tokens SET used=1 WHERE token_hash=?", (token_hash,))
            db.execute("DELETE FROM oauth_tokens WHERE grant_id=? AND expires_ts<?", (row[0], time.time()))
            return self._issue_tokens(db, row[0])

    def revoke_token(self, token, client_id):
        """RFC 7009. 그 클라이언트의 토큰이면 연결 전체를 해제하고, 모르는 토큰은 무시한다."""
        with self.transaction() as db:
            row = db.execute("SELECT g.id FROM oauth_tokens t JOIN oauth_grants g ON g.id=t.grant_id"
                             " WHERE t.token_hash=? AND g.client_id=?", (hash_secret(token), client_id)).fetchone()
            if row:
                self._revoke_grant(db, row[0])

    def _issue_tokens(self, db, grant_id):
        access, refresh = secrets.token_hex(32), secrets.token_hex(32)
        now = time.time()
        db.executemany("INSERT INTO oauth_tokens(token_hash,grant_id,kind,expires_ts) VALUES(?,?,?,?)",
                       [(hash_secret(access), grant_id, "access", now + ACCESS_SECONDS),
                        (hash_secret(refresh), grant_id, "refresh", now + REFRESH_SECONDS)])
        return access, refresh

    def _revoke_grant(self, db, grant_id):
        db.execute("DELETE FROM devices WHERE id IN (SELECT device_id FROM oauth_grants WHERE id=?)", (grant_id,))

    def _drop_dead_grants(self, db):
        """갱신할 수 없게 된 연결(갱신 토큰 만료)은 기기 목록에서 지운다."""
        db.execute("DELETE FROM devices WHERE id IN (SELECT g.device_id FROM oauth_grants g WHERE NOT EXISTS"
                   " (SELECT 1 FROM oauth_tokens t WHERE t.grant_id=g.id AND t.used=0 AND t.expires_ts>?))", (time.time(),))

    # 연결 코드
    def create_pairing(self, account_id, device_id, kind=None):
        """kind('pc'·'mobile')를 정하면 코드를 받는 쪽이 고를 수 없다. None은 옛 PC 클라이언트(받는 쪽이 정함)."""
        code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))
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
