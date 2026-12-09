"""Immutable copied originals, verified linked paths and portable SQLite snapshots."""
import hashlib
import os
from pathlib import Path
import re
import stat
from datetime import datetime, timezone
from tempfile import NamedTemporaryFile

from ._desktop_schema import HISTORY_IMPORT_FILES_SCHEMA
from .longpath import extended
from .desktop_lock import database_lock

_LIMIT = 20 * 1024 * 1024
_SHA = re.compile(r"[0-9a-f]{64}")
_MAINTAINED = {"image": "ai_registration_images", "document": "ai_registration_documents"}
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS attachment_storage_format (
        id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL CHECK(version=1), embedded_utc TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS attachment_objects (
        sha256 TEXT PRIMARY KEY CHECK(length(sha256)=64 AND sha256 NOT GLOB '*[^0-9a-f]*'),
        size_bytes INTEGER NOT NULL CHECK(size_bytes BETWEEN 1 AND 20971520)
    )""",
    """CREATE TABLE IF NOT EXISTS source_attachment_files (
        request_id INTEGER NOT NULL REFERENCES ai_registration_requests(id) ON DELETE CASCADE,
        kind TEXT NOT NULL CHECK(kind IN ('image','document')), position INTEGER NOT NULL CHECK(position>=0),
        mode TEXT NOT NULL CHECK(mode IN ('copy','path','extracted')), original_name TEXT NOT NULL,
        object_sha256 TEXT REFERENCES attachment_objects(sha256), external_locator TEXT, expected_sha256 TEXT,
        discard_after_review INTEGER NOT NULL DEFAULT 0 CHECK(discard_after_review IN (0,1)),
        PRIMARY KEY(request_id,kind,position),
        CHECK((mode='copy' AND object_sha256 IS NOT NULL AND external_locator IS NULL AND expected_sha256 IS NULL)
            OR (mode='path' AND object_sha256 IS NULL AND external_locator IS NOT NULL
                AND length(expected_sha256)=64 AND expected_sha256 NOT GLOB '*[^0-9a-f]*')
            OR (mode='extracted' AND object_sha256 IS NULL AND external_locator IS NULL AND expected_sha256 IS NULL))
    )""",
    """CREATE TABLE IF NOT EXISTS source_retention_choices (
        request_id INTEGER PRIMARY KEY REFERENCES ai_registration_requests(id) ON DELETE CASCADE,
        discard_text INTEGER NOT NULL CHECK(discard_text IN (0,1))
    )""",
    """CREATE TABLE IF NOT EXISTS history_attachment_files (
        draft_id INTEGER PRIMARY KEY REFERENCES history_import_drafts(id) ON DELETE CASCADE,
        file_name TEXT NOT NULL, detail TEXT NOT NULL,
        object_sha256 TEXT REFERENCES attachment_objects(sha256), external_locator TEXT, expected_sha256 TEXT,
        CHECK((object_sha256 IS NOT NULL AND external_locator IS NULL AND expected_sha256 IS NULL)
            OR (object_sha256 IS NULL AND external_locator IS NOT NULL
                AND length(expected_sha256)=64 AND expected_sha256 NOT GLOB '*[^0-9a-f]*'))
    )""",
    """CREATE INDEX IF NOT EXISTS attachment_files_by_object ON source_attachment_files(object_sha256)""",
)


def enabled(connection):
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE name='source_attachment_files' AND type='table'"
    ).fetchone() is not None


def has_embedded(connection):
    return (any(connection.execute(f"SELECT 1 FROM {table} WHERE length(data)>0 LIMIT 1").fetchone()
                for table in _MAINTAINED.values())
            or (_history_embedded(connection) and connection.execute("SELECT 1 FROM history_import_files LIMIT 1").fetchone()))


def _history_embedded(connection):
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='history_import_files'"
    ).fetchone() is not None


def history_enabled(connection):
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='history_attachment_files'"
    ).fetchone() is not None


def _relative_to_root(db, digest):
    if not isinstance(digest, str) or not _SHA.fullmatch(digest):
        raise ValueError("원본 저장소의 해시 형식이 올바르지 않습니다.")
    root = db.parent / "attachments" / db.name
    return root / digest[:2] / digest


def _reparse(path):
    info = os.lstat(extended(path))
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _read(path):
    for candidate in (path, *path.parents):
        if _reparse(candidate):
            raise OSError("원본 경로에 링크 또는 재분석 지점이 있습니다. "
                          "설정 › 백업·복원의 원본 보관을 '복사'로 바꾸면 추가할 수 있습니다.")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(extended(path), flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= _LIMIT:
            raise ValueError("원본 파일의 크기 또는 종류를 확인하세요.")
        data = stream.read(_LIMIT + 1)
    if len(data) != info.st_size:
        raise ValueError("원본 파일의 크기가 변경되었습니다.")
    return data


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _verified(data, digest, size=None):
    if (not data or len(data) > _LIMIT or (size is not None and len(data) != size) or _digest(data) != digest):
        raise ValueError("원본 파일의 해시 또는 크기가 일치하지 않습니다.")
    return data


def _publish(db, data, digest):
    path = _relative_to_root(db, digest)
    for directory in (path.parent.parent.parent, path.parent.parent, path.parent):
        if os.path.lexists(directory) and _reparse(directory):
            raise OSError("원본 저장소에 연결된 폴더를 사용할 수 없습니다.")
        directory.mkdir(exist_ok=True)
        if _reparse(directory):
            raise OSError("원본 저장소에 연결된 폴더를 사용할 수 없습니다.")
    if os.path.lexists(path):
        _verified(_read(path), digest, len(data))
        return
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".attachment-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            if os.name == "nt":
                temporary.rename(path)
            else:
                os.link(temporary, path)
        except FileExistsError:
            pass
        _verified(_read(path), digest, len(data))
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def add(connection, db, source_id, kind, position, name, data, external=None, *, discard=False):
    digest = _digest(data)
    if external is not None:
        locator = Path(external).expanduser().absolute()
        _verified(_read(locator), digest, len(data))
        mode, object_id, expected = "path", None, digest
    else:
        _publish(db, data, digest)
        connection.execute("INSERT OR IGNORE INTO attachment_objects(sha256,size_bytes) VALUES (?,?)",
                           (digest, len(data)))
        mode, object_id, locator, expected = "copy", digest, None, None
    connection.execute("""
        INSERT INTO source_attachment_files(request_id,kind,position,mode,original_name,object_sha256,
            external_locator,expected_sha256,discard_after_review) VALUES (?,?,?,?,?,?,?,?,?)
    """, (source_id, kind, position, mode, name, object_id, str(locator) if locator else None, expected, int(discard)))


def _object_rows(connection, table, kind):
    return connection.execute(f"""
        SELECT a.request_id,a.position,f.mode,f.object_sha256,f.expected_sha256,o.size_bytes
        FROM {table} a LEFT JOIN source_attachment_files f ON
            f.request_id=a.request_id AND f.position=a.position AND f.kind=?
        LEFT JOIN attachment_objects o ON o.sha256=f.object_sha256
        WHERE length(a.data)>0 ORDER BY a.request_id,a.position
    """, (kind,))


def add_history(connection, db, ident, name, detail, data, external=None):
    digest = _digest(data)
    if external is None:
        _publish(db, data, digest)
        connection.execute("INSERT OR IGNORE INTO attachment_objects(sha256,size_bytes) VALUES (?,?)",
                           (digest, len(data)))
        object_id, locator, expected = digest, None, None
    else:
        locator = Path(external).expanduser().absolute()
        _verified(_read(locator), digest, len(data))
        object_id, expected = None, digest
    connection.execute("""
        INSERT INTO history_attachment_files(draft_id,file_name,detail,object_sha256,external_locator,expected_sha256)
        VALUES (?,?,?,?,?,?)
    """, (ident, name, detail, object_id, str(locator) if locator else None, expected))


def _history_rows(connection, ident=None):
    if not history_enabled(connection):
        return []
    return connection.execute("""
        SELECT f.draft_id,f.file_name,f.detail,f.object_sha256,f.external_locator,f.expected_sha256,o.size_bytes
        FROM history_attachment_files f LEFT JOIN attachment_objects o ON o.sha256=f.object_sha256
        WHERE ? IS NULL OR f.draft_id=?
    """, (ident, ident)).fetchall()


def _history_blob(connection, ident):
    if _history_embedded(connection):
        saved = connection.execute("SELECT data FROM history_import_files WHERE draft_id=?", (ident,)).fetchone()
        if saved:
            return saved[0]
    return None


def history_data(connection, db, ident):
    known = _history_rows(connection, ident)
    if not known:
        return _history_blob(connection, ident)
    _, _, _, digest, locator, expected, size = known[0]
    if locator is not None:
        return _verified(_read(Path(locator)), expected)
    return _verified(_history_blob(connection, ident) or _read(_relative_to_root(db, digest)), digest, size)


def relink_history(connection, ident, external):
    known = _history_rows(connection, ident)
    if not known or known[0][4] is None:
        return False
    locator = Path(external).expanduser().absolute()
    _verified(_read(locator), known[0][5])
    connection.execute("UPDATE history_attachment_files SET external_locator=? WHERE draft_id=?", (str(locator), ident))
    return True


def install(connection, db):
    for statement in _SCHEMA:
        connection.execute(statement)
    connection.execute("INSERT OR IGNORE INTO attachment_storage_format(id,version) VALUES (1,1)")
    if connection.execute("SELECT version FROM attachment_storage_format WHERE id=1").fetchone()[0] != 1:
        raise ValueError("이 버전에서는 원본 저장소 형식을 열 수 없습니다.")
    for kind, table in _MAINTAINED.items():
        connection.execute(f"""
            CREATE TRIGGER IF NOT EXISTS clear_attachment_file_{kind} AFTER DELETE ON {table}
            BEGIN DELETE FROM source_attachment_files
                WHERE request_id=OLD.request_id AND kind='{kind}' AND position=OLD.position; END
        """)
        for source_id, position, mode, digest, _expected, size in _object_rows(connection, table, kind).fetchall():
            caption = "file_name" if kind == "document" else "media_type"
            name, data = connection.execute(
                f"SELECT {caption},data FROM {table} WHERE request_id=? AND position=?", (source_id, position)
            ).fetchone()
            if mode is None:
                add(connection, db, source_id, kind, position, name, data)
            elif mode == "copy":
                _publish(db, _verified(data, digest, size), digest)
            else:
                raise ValueError("저장한 원본의 파일 모드를 확인할 수 없습니다.")
            connection.execute(f"UPDATE {table} SET data=X'' WHERE request_id=? AND position=?",
                               (source_id, position))
    if _history_embedded(connection):
        for ident, name, detail in connection.execute(
                "SELECT draft_id,file_name,detail FROM history_import_files ORDER BY draft_id").fetchall():
            data = _history_blob(connection, ident)
            known = _history_rows(connection, ident)
            if known:
                _, _, _, digest, locator, _, size = known[0]
                if locator is not None:
                    raise ValueError("연결한 업무일지 원본은 백업에 복사하지 않습니다.")
                _publish(db, _verified(data, digest, size), digest)
            else:
                add_history(connection, db, ident, name, detail, data)
            connection.execute("DELETE FROM history_import_files WHERE draft_id=?", (ident,))
    connection.execute("UPDATE attachment_storage_format SET embedded_utc=NULL WHERE id=1")


def load(connection, db, source_id, images, documents):
    rows = connection.execute("""
        SELECT f.*,o.size_bytes FROM source_attachment_files f
        LEFT JOIN attachment_objects o ON o.sha256=f.object_sha256
        WHERE f.request_id=? ORDER BY f.kind,f.position
    """, (source_id,))
    files = []
    for stored in rows:
        row = dict(stored)
        kind, position, mode = row["kind"], row["position"], row["mode"]
        entries = images if kind == "image" else documents
        item = entries.get(position)
        if item is None:
            raise ValueError("저장한 원본의 위치를 찾을 수 없습니다.")
        data = item["data"]
        state = "available"
        try:
            if mode == "copy":
                digest = row["object_sha256"]
                data = _verified(data or _read(_relative_to_root(db, digest)), digest, row["size_bytes"])
            elif mode == "path":
                data = _verified(_read(Path(row["external_locator"])), row["expected_sha256"])
            else:
                data, state = b"", "extracted"
        except OSError:
            data, state = b"", "unavailable"
        except ValueError:
            data, state = b"", "changed"
        item["data"] = data
        item["attachment_state"] = state
        item["attachment_mode"] = mode
        files.append({"kind": kind, "position": position, "state": state, "mode": mode,
                      "name": row["original_name"], "data": data, "locator": row["external_locator"]})
    return files


def relink(connection, source_id, kind, position, external):
    row = connection.execute("""
        SELECT expected_sha256 FROM source_attachment_files
        WHERE request_id=? AND kind=? AND position=? AND mode='path'
    """, (source_id, kind, position)).fetchone()
    if row is None:
        return False
    locator = Path(external).expanduser().absolute()
    _verified(_read(locator), row[0])
    connection.execute("""
        UPDATE source_attachment_files SET external_locator=?
        WHERE request_id=? AND kind=? AND position=?
    """, (str(locator), source_id, kind, position))
    return True


def install_retention(connection):
    connection.execute("DROP TRIGGER IF EXISTS keep_extracted_only")
    connection.execute("""
        CREATE TRIGGER keep_extracted_only AFTER UPDATE OF state ON ai_registration_requests
        WHEN NEW.state IN ('approved','dismissed') AND OLD.state<>NEW.state
        BEGIN
            UPDATE source_attachment_files SET mode='extracted',object_sha256=NULL,
                external_locator=NULL,expected_sha256=NULL WHERE request_id=NEW.id AND discard_after_review=1;
            UPDATE ai_registration_requests SET input='[원본 미보관 · 추출 결과만 저장]',memo=''
                WHERE id=NEW.id AND EXISTS (
                    SELECT 1 FROM source_retention_choices WHERE request_id=NEW.id AND discard_text=1);
        END
    """)


def snapshot_bytes(connection, db):
    """Materialize verified copies inside a self-contained SQLite backup."""
    if not enabled(connection):
        return
    previous = connection.execute("SELECT embedded_utc FROM attachment_storage_format WHERE id=1").fetchone()
    embedded_backup = previous is not None and previous[0] is not None
    for kind, table in _MAINTAINED.items():
        rows = connection.execute(f"""
            SELECT f.request_id,f.position,f.object_sha256,o.size_bytes,length(a.data)
            FROM source_attachment_files f JOIN attachment_objects o ON o.sha256=f.object_sha256
            LEFT JOIN {table} a ON a.request_id=f.request_id AND a.position=f.position
            WHERE f.kind=? AND f.mode='copy'
        """, (kind,)).fetchall()
        for source, position, digest, size, embedded in rows:
            if embedded:
                data = connection.execute(f"SELECT data FROM {table} WHERE request_id=? AND position=?",
                                          (source, position)).fetchone()[0]
            elif embedded_backup:
                raise ValueError("백업에서 원본 파일 사본을 찾을 수 없습니다.")
            else:
                data = _read(_relative_to_root(db, digest))
            checked = _verified(data, digest, size)
            if not connection.execute(f"UPDATE {table} SET data=? WHERE request_id=? AND position=?",
                                      (checked, source, position)).rowcount:
                raise ValueError("백업과 연결된 원본 항목이 없습니다.")
    for ident, name, detail, digest, locator, _, size in _history_rows(connection):
        if locator is None:
            attached = _history_blob(connection, ident)
            if attached is None and embedded_backup:
                raise ValueError("백업에 업무일지 원본 사본이 없습니다.")
            data = _verified(attached or _read(_relative_to_root(db, digest)), digest, size)
            connection.execute(HISTORY_IMPORT_FILES_SCHEMA)
            connection.execute("INSERT OR REPLACE INTO history_import_files(draft_id,file_name,data,detail) VALUES (?,?,?,?)",
                               (ident, name, data, detail))
    connection.execute("UPDATE attachment_storage_format SET embedded_utc=? WHERE id=1",
                       (datetime.now(timezone.utc).isoformat(timespec="seconds"),))
    connection.commit()


def validate(connection):
    if not enabled(connection):
        return
    info = connection.execute("SELECT version,embedded_utc FROM attachment_storage_format WHERE id=1").fetchone()
    if info is None or info[0] != 1:
        raise ValueError("원본 저장소 형식을 확인할 수 없습니다.")
    snapshot = info[1] is not None
    if snapshot and history_enabled(connection) and _history_embedded(connection) and connection.execute("""
        SELECT 1 FROM history_import_files a
        WHERE NOT EXISTS (SELECT 1 FROM history_attachment_files f WHERE f.draft_id=a.draft_id) LIMIT 1
    """).fetchone() is not None:
        raise ValueError("백업의 업무일지 원본 참조 목록이 일부 누락되었습니다.")
    for ident, _, _, digest, locator, expected, size in _history_rows(connection):
        data = _history_blob(connection, ident)
        if locator is None:
            if not isinstance(digest, str) or not _SHA.fullmatch(digest) or not isinstance(size, int) or not 0 < size <= _LIMIT:
                raise ValueError("업무일지 원본의 해시 또는 크기가 올바르지 않습니다.")
            if data is not None:
                _verified(data, digest, size)
            elif snapshot:
                raise ValueError("백업에 업무일지 원본 사본이 없습니다.")
        elif data is not None or not Path(locator).is_absolute() or not _SHA.fullmatch(expected or ""):
            raise ValueError("연결한 업무일지 원본의 보관 방식을 확인할 수 없습니다.")
    for kind, table in _MAINTAINED.items():
        if connection.execute(f"""
            SELECT 1 FROM {table} a
            WHERE NOT EXISTS (SELECT 1 FROM source_attachment_files f
                WHERE f.request_id=a.request_id AND f.position=a.position AND f.kind=?)
            LIMIT 1
        """, (kind,)).fetchone() is not None:
            raise ValueError("백업의 원본 참조 목록이 일부 누락되었습니다.")
        references = connection.execute(f"""
            SELECT f.mode,f.object_sha256,f.external_locator,f.expected_sha256,o.size_bytes,length(a.data),
                f.request_id,f.position
            FROM source_attachment_files f LEFT JOIN attachment_objects o ON o.sha256=f.object_sha256
            LEFT JOIN {table} a ON a.request_id=f.request_id AND a.position=f.position
            WHERE f.kind=?
        """, (kind,)).fetchall()
        for mode, digest, locator, expected, size, embedded, source, position in references:
            if embedded is None:
                raise ValueError("백업과 연결된 원본 항목이 없습니다.")
            if mode == "copy":
                if not isinstance(digest, str) or not _SHA.fullmatch(digest) or not isinstance(size, int) or not 0 < size <= _LIMIT:
                    raise ValueError("원본 파일의 해시 또는 크기가 일치하지 않습니다.")
                if snapshot and embedded != size:
                    raise ValueError("백업에서 원본 파일 사본을 찾을 수 없습니다.")
                if embedded:
                    data = connection.execute(f"SELECT data FROM {table} WHERE request_id=? AND position=?",
                                              (source, position)).fetchone()[0]
                    _verified(data, digest, size)
            elif mode == "path":
                if embedded or not isinstance(locator, str) or not Path(locator).is_absolute() or not _SHA.fullmatch(expected or ""):
                    raise ValueError("연결한 원본 경로 정보를 읽을 수 없습니다.")
            elif mode != "extracted" or embedded:
                raise ValueError("백업의 원본 보관 방식을 확인할 수 없습니다.")


def storage_lock(path):
    return database_lock(path.with_name(path.name + ".objects"))


def collect(store, *, sweep=False):
    """Collect unreferenced objects independently from the committed logical deletion."""
    if not enabled(store._connection):
        return
    db = store.path
    candidates = """
            SELECT sha256 FROM attachment_objects o WHERE NOT EXISTS
                (SELECT 1 FROM source_attachment_files f WHERE f.object_sha256=o.sha256)
    """
    if history_enabled(store._connection):
        candidates += " AND NOT EXISTS (SELECT 1 FROM history_attachment_files h WHERE h.object_sha256=o.sha256)"
    if not sweep and store._connection.execute(candidates + " LIMIT 1").fetchone() is None:
        return
    with storage_lock(db), store._write() as connection:
        rows = connection.execute(candidates).fetchall()
        for (digest,) in rows:
            path = _relative_to_root(db, digest)
            if path.parent.is_dir() and path.parent.resolve() != path.parent:
                raise OSError("원본 저장소 폴더가 변경되었습니다.")
            path.unlink(missing_ok=True)
            connection.execute("DELETE FROM attachment_objects WHERE sha256=?", (digest,))
        if sweep:
            root = db.parent / "attachments" / db.name
            if not root.exists():
                return
            if root.resolve() != root or _reparse(root):
                raise OSError("원본 저장소 폴더가 변경되었습니다.")
            tracked = {row[0] for row in connection.execute("SELECT sha256 FROM attachment_objects")}
            for prefix in root.iterdir():
                if not re.fullmatch(r"[0-9a-f]{2}", prefix.name) or _reparse(prefix) or not prefix.is_dir():
                    continue
                for path in prefix.iterdir():
                    digest = path.name
                    if (digest.startswith(prefix.name) and _SHA.fullmatch(digest) and digest not in tracked
                            and not _reparse(path) and path.is_file() and _digest(_read(path)) == digest):
                        path.unlink()


FILE_TODO = {"unavailable": "원본 다시 연결…로 파일을 찾거나, 쓰지 않을 자료면 처리 제외하세요.",
             "changed": "원래 파일로 되돌려 다시 연결하거나, 처리 제외한 뒤 파일을 다시 추가하세요.",
             "extracted": "원본 파일은 보관되지 않았습니다. 필요하면 파일을 다시 추가하세요."}
_READ_STATE = {"extracted": "읽음", "partial": "일부 읽음", "unprocessed": "읽지 못함"}
_CAPTURE_NAMES = {"image/png": "png", "image/jpeg": "jpg"}


def file_label(position, name):
    """The name shown for a stored file: a capture stored without a file name is "캡처 N.png"."""
    if name in _CAPTURE_NAMES:
        return f"캡처 {position + 1}.{_CAPTURE_NAMES[name]}"
    return name or f"캡처 {position + 1}"


def describe_files(record):
    """DI-04: one entry per capture/document of a source: name, kind, read state and what to do when it is a problem."""
    files = {(item["kind"], item["position"]): item for item in record.get("attachment_files", ())}
    image_positions = sorted({*record.get("image_positions", ()), *(p for k, p in files if k == "image")})
    entries = [("image", position, None) for position in image_positions]
    entries.extend(("document", position, document) for position, document in zip(
        record.get("document_positions", range(len(record["documents"]))), record["documents"]))
    rows = []
    for kind, position, document in entries:
        stored = files.get((kind, position))
        name = file_label(position, stored["name"] if stored else document["file_name"] if document else None)
        state = stored["state"] if stored else "available"
        if state in ("changed", "unavailable"):
            status, hint = ("변경됨" if state == "changed" else "연결 끊김"), FILE_TODO[state]
        elif document is not None:
            status = _READ_STATE.get(document["status"], "읽음")
            hint = ""
            if document["status"] == "partial":
                hint = "일부만 읽었습니다. 원본을 확인하세요." + (" " + document["detail"] if document["detail"] else "")
            elif document["status"] == "unprocessed":
                hint = (document["detail"] + " " if document["detail"] else "") + \
                    "내용을 읽지 못했습니다. 필요한 글은 원문에 직접 붙여넣으세요."
        else:
            status, hint = "읽음", ""
        rows.append({"kind": kind, "position": position, "name": name, "state": state,
                     "kind_label": "캡처" if kind == "image" else "문서", "status": status, "hint": hint,
                     "mode": stored["mode"] if stored else "copy", "locator": stored["locator"] if stored else None})
    return rows


def export_for_open(data, name, folder):
    """DI-05: write a copied original to a temp folder (read-only, one folder per content) and return its path."""
    digest = _digest(data)[:16]
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(name).name).strip(" .") or "원본"
    folder = Path(folder)
    cutoff = datetime.now().timestamp() - 24 * 3600
    if folder.is_dir():
        for old in folder.iterdir():
            try:
                if old.is_dir() and old.stat().st_mtime < cutoff:
                    for leftover in old.iterdir():
                        os.chmod(leftover, stat.S_IWRITE)
                        leftover.unlink()
                    old.rmdir()
            except OSError:
                continue
    target = folder / digest / safe
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists() or target.read_bytes() != data:
        if target.exists():
            os.chmod(target, stat.S_IWRITE)
        target.write_bytes(data)
        os.chmod(target, stat.S_IREAD)
    return target
