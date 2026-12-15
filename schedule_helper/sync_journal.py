"""동기화 1단계: 전역 ID, 변경 기록(outbox), 서버 없이 묶음 내보내기·적용.

동기화 단위는 업무 한 건(entity "task")이다. 설계와 시나리오는 docs/qa/SYNC-PHASE1.md를 따른다.
트리거는 sync_dirty에 "바뀌었을 수 있음"만 적고, flush가 현재 값과 sync_shadow를 비교해 실제로 바뀐 필드만 outbox에 넣는다.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import sys
import time
from uuid import uuid4

from .command_store import _OPTIONAL_TASK_TABLES, _TASK_TABLES
from .workspace_settings import TASK_NOTIFICATION_PREFIX, settings_table, write_setting

ENTITY = "task"
FORMAT = 1
ROW = "@row"
DELETED = "@deleted"
NOTIFICATION = "settings.notification_task"
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS sync_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    """CREATE TABLE IF NOT EXISTS sync_ids(entity TEXT NOT NULL, local_key INTEGER NOT NULL, gid TEXT NOT NULL UNIQUE,
        PRIMARY KEY(entity,local_key))""",
    "CREATE TABLE IF NOT EXISTS sync_dirty(entity TEXT NOT NULL, local_key INTEGER NOT NULL, PRIMARY KEY(entity,local_key))",
    """CREATE TABLE IF NOT EXISTS sync_shadow(gid TEXT NOT NULL, field TEXT NOT NULL, value TEXT, hlc TEXT NOT NULL,
        PRIMARY KEY(gid,field))""",
    """CREATE TABLE IF NOT EXISTS sync_outbox(seq INTEGER PRIMARY KEY AUTOINCREMENT, generation TEXT NOT NULL,
        gid TEXT NOT NULL, entity TEXT NOT NULL, op TEXT NOT NULL CHECK(op IN ('upsert','delete')),
        fields TEXT NOT NULL, hlc TEXT NOT NULL, created_utc TEXT NOT NULL)""",
)
_EVENTS = (("insert", "INSERT", "NEW"), ("update", "UPDATE", "NEW"), ("delete", "DELETE", "OLD"))


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _exists(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _meta(db, key):
    row = db.execute("SELECT value FROM sync_meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def _set_meta(db, key, value):
    db.execute("INSERT OR REPLACE INTO sync_meta(key,value) VALUES (?,?)", (key, value))


@contextmanager
def _atomic(db):
    """BEGIN IMMEDIATE로 한 트랜잭션을 열고, 호출자가 이미 트랜잭션 중이면 SAVEPOINT로 중첩한다."""
    if db.in_transaction:
        name = "sync_" + uuid4().hex[:8]
        db.execute(f"SAVEPOINT {name}")
        try:
            yield
        except BaseException:
            db.execute(f"ROLLBACK TO {name}")
            db.execute(f"RELEASE {name}")
            raise
        db.execute(f"RELEASE {name}")
        return
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


# ---- 논리 시각(HLC): 밀리초13자리-카운터4자리-기기ID ----

def _stamp(ms, counter, device):
    return "%013d-%04d-%s" % (ms, counter, device)


def _parse(hlc):
    return int(hlc[:13]), int(hlc[14:18])


def _tick(db):
    device = _meta(db, "device_id")
    ms, counter = _parse(_meta(db, "hlc"))
    now = int(time.time() * 1000)
    if now > ms:
        ms, counter = now, 0
    else:
        counter += 1
        if counter > 9999:
            ms, counter = ms + 1, 0
    hlc = _stamp(ms, counter, device)
    _set_meta(db, "hlc", hlc)
    return hlc


def _observe(db, hlc):
    """받은 hlc보다 로컬 시각이 앞서지 않게 마지막 논리 시각을 끌어올린다."""
    if _parse(hlc) > _parse(_meta(db, "hlc")):
        _set_meta(db, "hlc", _stamp(*_parse(hlc), _meta(db, "device_id")))


# ---- 표 배치와 트리거 ----

def _layout(db):
    """존재하는 포함 표마다 동기화할 열을 정한다. tasks 참조 열은 refs, 다른 표를 가리키는 열은 PC 전용이라 뺀다."""
    layout = {}
    for table, key in _TASK_TABLES.items():
        if not _exists(db, table):
            continue
        info = db.execute(f'PRAGMA table_info("{table}")').fetchall()
        refs, local = set(), set()
        for foreign in db.execute(f'PRAGMA foreign_key_list("{table}")'):
            if foreign[3] != key:
                (refs if foreign[2] == "tasks" else local).add(foreign[3])
        columns = [row[1] for row in info if row[1] != key and row[1] not in local]
        required = [row[1] for row in info if row[3] and row[4] is None and not row[5] and row[1] != key]
        layout[table] = dict(key=key, columns=columns, refs=refs, required=required,
                             insertable=all(name in columns for name in required))
    return layout


def _missing_triggers(db):
    """(표, 키 SQL) 중 트리거 3개가 다 갖춰지지 않은 것."""
    have = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name GLOB 'sync_dirty_*'")}
    missing = []
    targets = [(table, key) for table, key in _TASK_TABLES.items() if _exists(db, table)]
    if _exists(db, settings_table(db)):
        targets.append((settings_table(db), None))
    for table, key in targets:
        if any(f"sync_dirty_{table}_{name}" not in have for name, _, _ in _EVENTS):
            missing.append((table, key))
    return missing


def _attach(db):
    """빠진 트리거를 달고(바깥 문장이 ON CONFLICT를 쓰면 트리거 안의 OR IGNORE가 무시되므로 DO NOTHING을 쓴다), 새로 단 표의 기존 행을 모두 dirty로 표시한다."""
    for table, key in _missing_triggers(db):
        for name, event, row in _EVENTS:
            if key is None:
                local = f"CAST(substr({row}.key,{len(TASK_NOTIFICATION_PREFIX) + 1}) AS INTEGER)"
                when = f" WHEN {row}.key GLOB '{TASK_NOTIFICATION_PREFIX}*'"
            else:
                local, when = f"{row}.{key}", ""
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS sync_dirty_{table}_{name} AFTER {event} ON {table}{when} BEGIN
                INSERT INTO sync_dirty(entity,local_key) VALUES ('{ENTITY}',{local}) ON CONFLICT DO NOTHING; END""")
        if key is None:
            db.execute(f"""INSERT OR IGNORE INTO sync_dirty SELECT '{ENTITY}',CAST(substr(key,{len(TASK_NOTIFICATION_PREFIX) + 1})
                AS INTEGER) FROM {table} WHERE key GLOB '{TASK_NOTIFICATION_PREFIX}*'""")
        else:
            db.execute(f"INSERT OR IGNORE INTO sync_dirty SELECT '{ENTITY}',{key} FROM {table}")


def _installed(db):
    return all(_exists(db, name) for name in ("sync_meta", "sync_ids", "sync_dirty", "sync_shadow", "sync_outbox")) \
        and _meta(db, "device_id") is not None and not _missing_triggers(db)


def install(db):
    """표·메타·트리거를 멱등으로 만든다. 이미 갖춰졌으면 쓰기 잠금을 잡지 않는다."""
    if _exists(db, "sync_meta") and _installed(db):
        return
    with _atomic(db):
        for statement in _SCHEMA:
            db.execute(statement)
        device = uuid4().hex
        db.execute("INSERT OR IGNORE INTO sync_meta VALUES ('device_id',?)", (device,))
        device = _meta(db, "device_id")
        db.execute("INSERT OR IGNORE INTO sync_meta VALUES ('generation',?)", (uuid4().hex,))
        db.execute("INSERT OR IGNORE INTO sync_meta VALUES ('hlc',?)", (_stamp(0, 0, device),))
        _attach(db)


# ---- 전역 ID ----

def gid_for_task(db, task_id):
    """로컬 업무 번호의 전역 ID. 없으면 업무가 있을 때만 새로 발급하고, 업무도 기록도 없으면 None."""
    row = db.execute("SELECT gid FROM sync_ids WHERE entity=? AND local_key=?", (ENTITY, task_id)).fetchone()
    if row:
        return row[0]
    if db.execute("SELECT 1 FROM tasks WHERE id=?", (task_id,)).fetchone() is None:
        return None
    gid = uuid4().hex
    db.execute("INSERT INTO sync_ids(entity,local_key,gid) VALUES (?,?,?)", (ENTITY, task_id, gid))
    return gid


def task_for_gid(db, gid):
    row = db.execute("SELECT local_key FROM sync_ids WHERE entity=? AND gid=?", (ENTITY, gid)).fetchone()
    return row[0] if row else None


# ---- 내보내기 ----

def _plain_board(columns, values):
    values = dict(zip(columns, values))
    return values.pop("state", None) == "할 일" and values.pop("category", None) == "" and not any(
        value is not None for value in values.values())


def _state(db, layout, key, fold=False):
    """업무 한 건의 현재 값을 {필드: 값}으로. 하위 표 행이 없으면 @row=False와 열 null.
    fold이면 기본값뿐인 task_board 행을 없는 것으로 본다(보드 행 없이 내보낸 업무에 상세 저장이 기본 행을 만들어도 변경이 아니다)."""
    fields = {}
    for table, spec in layout.items():
        names = "".join(f', "{name}"' for name in spec["columns"])
        row = db.execute(f'SELECT "{spec["key"]}"{names} FROM "{table}" WHERE "{spec["key"]}"=?', (key,)).fetchone()
        if fold and table == "task_board" and row is not None and _plain_board(spec["columns"], row[1:]):
            row = None  # 행이 없으면 '할 일'로 읽히므로 기본값 행은 없는 것과 같다
        if table != "tasks":
            fields[f"{table}.{ROW}"] = row is not None
        for index, name in enumerate(spec["columns"], 1):
            value = row[index] if row is not None else None
            if value is not None and name in spec["refs"]:
                value = gid_for_task(db, value)
            fields[f"{table}.{name}"] = value
    setting = db.execute(f"SELECT value FROM {settings_table(db)} WHERE key=?", (TASK_NOTIFICATION_PREFIX + str(key),)).fetchone()
    fields[NOTIFICATION] = setting[0] if setting else None
    return fields


def _is_empty(field, value):
    return value is False if field.endswith("." + ROW) else value is None


def _shadow(db, gid):
    return {row[0]: (row[1], row[2]) for row in db.execute("SELECT field,value,hlc FROM sync_shadow WHERE gid=?", (gid,))}


def _write_shadow(db, gid, values, hlc):
    db.executemany("INSERT OR REPLACE INTO sync_shadow(gid,field,value,hlc) VALUES (?,?,?,?)",
                   ((gid, field, _json(value), hlc) for field, value in values.items()))


def _record(db, gid, op, fields, hlc):
    db.execute("INSERT INTO sync_outbox(generation,gid,entity,op,fields,hlc,created_utc) VALUES (?,?,?,?,?,?,?)",
               (_meta(db, "generation"), gid, ENTITY, op, _json(fields), hlc,
                datetime.now(timezone.utc).isoformat(timespec="microseconds")))


def _flush_task(db, layout, key):
    row = db.execute("SELECT 1 FROM tasks WHERE id=?", (key,)).fetchone()
    mapped = db.execute("SELECT gid FROM sync_ids WHERE entity=? AND local_key=?", (ENTITY, key)).fetchone()
    if row is None:
        gid = mapped[0] if mapped else None
        known = _shadow(db, gid) if gid else {}
        if not known or DELETED in known:
            return 0
        hlc = _tick(db)
        _record(db, gid, "delete", {}, hlc)
        db.execute("DELETE FROM sync_shadow WHERE gid=?", (gid,))
        _write_shadow(db, gid, {DELETED: True}, hlc)
        return 1
    gid = gid_for_task(db, key)
    known = _shadow(db, gid)
    if DELETED in known:  # 지워진 업무 번호가 다시 쓰이면 새 전역 ID를 준다
        gid = uuid4().hex
        db.execute("UPDATE sync_ids SET gid=? WHERE entity=? AND local_key=?", (gid, ENTITY, key))
        known = {}
    changed = {}
    for field, value in _state(db, layout, key, bool(known) and known.get(f"task_board.{ROW}", ("false",))[0] != "true").items():
        if field in known:
            if known[field][0] != _json(value):
                changed[field] = value
        elif not _is_empty(field, value):
            changed[field] = value
    if not changed:
        return 0
    hlc = _tick(db)
    _record(db, gid, "upsert", changed, hlc)
    _write_shadow(db, gid, changed, hlc)
    return 1


def _flush(db):
    _attach(db)
    layout = _layout(db)
    keys = [row[0] for row in db.execute("SELECT local_key FROM sync_dirty WHERE entity=? ORDER BY local_key", (ENTITY,))]
    made = sum(_flush_task(db, layout, key) for key in keys)
    db.executemany("DELETE FROM sync_dirty WHERE entity=? AND local_key=?", ((ENTITY, key) for key in keys))
    return made


def flush(db):
    """dirty 업무를 shadow와 비교해 outbox에 넣고 만든 건수를 돌려준다."""
    install(db)
    with _atomic(db):
        return _flush(db)


def export_bundle(db, after_seq=0):
    flush(db)
    changes = [dict(seq=row[0], gid=row[1], entity=row[2], op=row[3], fields=json.loads(row[4]), hlc=row[5])
               for row in db.execute("SELECT seq,gid,entity,op,fields,hlc FROM sync_outbox WHERE seq>? ORDER BY seq",
                                     (after_seq,))]
    return dict(format=FORMAT, device=_meta(db, "device_id"), generation=_meta(db, "generation"), changes=changes)


def acknowledge(db, through_seq):
    with _atomic(db):
        db.execute("DELETE FROM sync_outbox WHERE seq<=?", (through_seq,))


# ---- 적용 ----

def _create_table(db, table):
    """아직 없는 하위 표를 해당 모듈의 생성 함수로 만든다. 만들 수 없으면 False."""
    from . import task_links, task_semantics, waiting, workspace_metadata
    from .recurrence_schedule import has_schema as has_recurrences, prepare_schema as prepare_recurrences

    makers = {
        "task_deadline_data": lambda: db.execute(task_semantics._DEADLINE_SCHEMA),
        "task_importance": lambda: db.execute(task_semantics._IMPORTANCE_SCHEMA),
        "task_memo": lambda: db.execute(task_semantics._MEMO_SCHEMA),
        "task_links": lambda: db.execute(task_links._SCHEMA),
        "waiting_recheck_times": lambda: waiting.set_recheck_clock(db, 0, "00:00"),  # 업무 0번이라 행 없이 표·트리거만 생김
        "waiting_auto_returns": lambda: waiting.set_auto_return(db, 0, True),
        "work_habit_task_defaults": lambda: workspace_metadata.ensure_workspace_metadata(db),
        "task_academic_anchors": lambda: prepare_recurrences(db) if _exists(db, "recurrence_rules") else None,
    }
    if table not in _OPTIONAL_TASK_TABLES or table not in makers or not _exists(db, "task_board" if table.startswith("waiting_") else "tasks"):
        return False
    makers[table]()
    return _exists(db, table)


def _next_key(db):
    from .desktop_store import next_task_id

    return next_task_id(db) or db.execute("SELECT COALESCE(MAX(id),0)+1 FROM tasks").fetchone()[0]


def _create_task(db, layout, gid, fields, hlc):
    """처음 보는 업무의 tasks 행을 만든다. 제목·등록 시각이 없으면 만들지 못한다."""
    values = {name: fields[f"tasks.{name}"] for name in layout["tasks"]["columns"] if f"tasks.{name}" in fields}
    if values.get("title") is None or values.get("created_at") is None:
        return None
    key = _next_key(db)
    names = ["id", *values]
    db.execute(f'INSERT INTO tasks({",".join(names)}) VALUES ({",".join("?" * len(names))})', (key, *values.values()))
    db.execute("INSERT INTO sync_ids(entity,local_key,gid) VALUES (?,?,?)", (ENTITY, key, gid))
    _write_shadow(db, gid, {f"tasks.{name}": value for name, value in values.items()}, hlc)
    return key


def _local_refs(db, spec, values):
    """tasks를 가리키는 열의 전역 ID를 로컬 번호로 되돌린다. 풀지 못한 열은 빼고 이름을 알려준다."""
    resolved, dropped = {}, set()
    for name, value in values.items():
        if name in spec["refs"] and value is not None:
            local = task_for_gid(db, value)
            if local is None:
                dropped.add(name)
                continue
            value = local
        resolved[name] = value
    return resolved, dropped


def _apply_table(db, layout, table, key, new, known):
    """한 표의 받은 열을 반영하고 실제 반영한 열 이름 집합을 돌려준다(반영 못 한 열은 shadow도 건드리지 않는다)."""
    spec = layout.get(table)
    if spec is None:
        return set()
    if table == "tasks":
        values, _ = _local_refs(db, spec, {n: v for n, v in new.items() if n in spec["columns"]})
        if values:
            db.execute(f'UPDATE tasks SET {",".join(f"{n}=?" for n in values)} WHERE id=?', (*values.values(), key))
        return set(values)
    exists = db.execute(f'SELECT 1 FROM "{table}" WHERE "{spec["key"]}"=?', (key,)).fetchone() is not None
    given = {n: v for n, v in new.items() if n in spec["columns"]}
    if new.get(ROW) is False:
        db.execute(f'DELETE FROM "{table}" WHERE "{spec["key"]}"=?', (key,))
        return set(given) | {ROW}
    if exists:
        values, _ = _local_refs(db, spec, given)
        if values:
            db.execute(f'UPDATE "{table}" SET {",".join(f"{n}=?" for n in values)} WHERE "{spec["key"]}"=?',
                       (*values.values(), key))
        return set(values) | ({ROW} if ROW in new else set())
    wanted = new.get(ROW, json.loads(known[f"{table}.{ROW}"][0]) if f"{table}.{ROW}" in known else False)
    if not wanted or not spec["insertable"]:
        return set()
    merged = {n: json.loads(known[f"{table}.{n}"][0]) for n in spec["columns"] if f"{table}.{n}" in known}
    merged.update(given)
    values, _ = _local_refs(db, spec, merged)
    if any(name not in values or values[name] is None for name in spec["required"]):
        return set()
    names = [spec["key"], *values]
    db.execute(f'INSERT INTO "{table}"({",".join(chr(34) + n + chr(34) for n in names)}) VALUES ({",".join("?" * len(names))})',
               (key, *values.values()))
    return set(given) | ({ROW} if ROW in new else set())


def _apply_upsert(db, layout, gid, fields, hlc, created):
    """한 업무 변경의 필드별 LWW 반영. 'applied' / 'skipped' / 'conflicts' 중 하나를 돌려준다."""
    known = _shadow(db, gid)
    if DELETED in known:
        return "conflicts"
    key = task_for_gid(db, gid)
    if key is not None and db.execute("SELECT 1 FROM tasks WHERE id=?", (key,)).fetchone() is None:
        return "conflicts"  # 이 기기에서 지웠고 아직 내보내지 않은 업무
    fresh = {field: value for field, value in fields.items() if field not in known or hlc > known[field][1]}
    if key is None:
        return "skipped"
    by_table, applied = defaultdict(dict), {}
    for field, value in fresh.items():
        table, _, name = field.partition(".")
        by_table[table][name] = value
    for table in layout:
        if table in by_table:
            for name in _apply_table(db, layout, table, key, by_table[table], known):
                applied[f"{table}.{name}"] = fresh[f"{table}.{name}"]
    if NOTIFICATION in fresh:
        write_setting(db, TASK_NOTIFICATION_PREFIX + str(key), fresh[NOTIFICATION])
        applied[NOTIFICATION] = fresh[NOTIFICATION]
    _write_shadow(db, gid, applied, hlc)
    if applied and gid not in created and "task_board" in layout:  # 기본 행은 없는 것과 같지만, 두 기기의 저장 모양을 맞춘다
        db.execute("INSERT OR IGNORE INTO task_board(task_id,state,category) VALUES (?,'할 일','')", (key,))
    return "applied" if applied or gid in created else "skipped"


def _apply_delete(db, gid, hlc):
    from .task_deletion import _DEPENDENTS

    known = _shadow(db, gid)
    if DELETED in known:
        return "skipped"
    key = task_for_gid(db, gid)
    live = key is not None and db.execute("SELECT 1 FROM tasks WHERE id=?", (key,)).fetchone() is not None
    if live and any(_exists(db, table) and db.execute(f'SELECT 1 FROM "{table}" WHERE "{column}"=? LIMIT 1', (key,)).fetchone()
                    for table, column in _DEPENDENTS.items()):
        return "conflicts"  # 반복·연간·습관 규칙이나 다른 업무가 쓰는 업무는 지우지 않는다
    if live:
        _release_references(db, key)
        _delete_local(db, key)
    db.execute("DELETE FROM sync_shadow WHERE gid=?", (gid,))
    _write_shadow(db, gid, {DELETED: True}, hlc)
    return "applied" if live else "skipped"


def _delete_local(db, key):
    for table, spec in reversed(list(_layout(db).items())):
        db.execute(f'DELETE FROM "{table}" WHERE "{spec["key"]}"=?', (key,))
    for table in ("task_instances", "task_change_versions"):
        if _exists(db, table):
            db.execute(f'DELETE FROM "{table}" WHERE task_id=?', (key,))
    db.execute(f"DELETE FROM {settings_table(db)} WHERE key=?", (TASK_NOTIFICATION_PREFIX + str(key),))


def _references(db):
    """tasks(id)를 가리키는 다른 표의 (표, 열, NOT NULL 여부). 이미 지운 포함 표는 뺀다."""
    found = []
    for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'").fetchall():
        if table in _TASK_TABLES:
            continue
        columns = {row[1]: row[3] for row in db.execute(f'PRAGMA table_info("{table}")')}
        found.extend((table, foreign[3], columns[foreign[3]]) for foreign in db.execute(f'PRAGMA foreign_key_list("{table}")')
                     if foreign[2] == "tasks")
    return found


def _release_references(db, key):
    """남은 PC 전용 기록(이력 등)이 지운 업무를 붙잡지 않게 NULL로 풀거나 행을 지운다."""
    for table, column, required in _references(db):
        if required:
            db.execute(f'DELETE FROM "{table}" WHERE "{column}"=?', (key,))
        else:
            db.execute(f'UPDATE "{table}" SET "{column}"=NULL WHERE "{column}"=?', (key,))


def apply_bundle(db, bundle):
    """다른 기기의 묶음을 한 트랜잭션으로 적용한다. 변경 한 건은 applied/skipped/conflicts 중 하나로만 센다."""
    if not isinstance(bundle, dict) or bundle.get("format") != FORMAT or not isinstance(bundle.get("changes"), list):
        raise ValueError("지원하지 않는 동기화 묶음 형식입니다.")
    install(db)
    result = dict(applied=0, skipped=0, conflicts=0)
    if bundle.get("device") == _meta(db, "device_id"):
        return result
    changes = sorted(bundle["changes"], key=lambda change: change["seq"])
    with _atomic(db):
        _flush(db)  # 내보내지 않은 로컬 수정에 먼저 시각을 줘서 받은 값과 공정하게 비교한다
        for table in {name.partition(".")[0] for change in changes for name in change["fields"]} & set(_TASK_TABLES):
            if not _exists(db, table):
                _create_table(db, table)
        layout = _layout(db)
        created = set()
        for change in changes:  # 1차: 새 업무의 tasks 행을 먼저 만들어 anchor_task 같은 참조가 순서와 무관하게 풀리게 한다
            gid = change["gid"]
            if change["entity"] == ENTITY and change["op"] == "upsert" and task_for_gid(db, gid) is None \
                    and DELETED not in _shadow(db, gid) and _create_task(db, layout, gid, change["fields"], change["hlc"]):
                created.add(gid)
        for change in changes:
            if change["entity"] != ENTITY:
                outcome = "skipped"
            elif change["op"] == "delete":
                outcome = _apply_delete(db, change["gid"], change["hlc"])
            else:
                outcome = _apply_upsert(db, layout, change["gid"], change["fields"], change["hlc"], created)
            result[outcome] += 1
            _observe(db, change["hlc"])
        _attach(db)  # 받으면서 새로 생긴 표에도 변경 감시를 단다
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise sqlite3.IntegrityError("받은 변경이 연결된 업무 정보와 맞지 않아 적용하지 않았습니다.")
    return result


def mark_replaced(db, reason):
    """파일이 통째로 바뀐 뒤(복원 등) 새 generation을 발급하고 모든 업무를 다시 비교하도록 dirty 표시한다."""
    install(db)
    with _atomic(db):
        generation = uuid4().hex
        _set_meta(db, "generation", generation)
        _set_meta(db, "replaced", reason)
        db.execute(f"INSERT OR IGNORE INTO sync_dirty SELECT '{ENTITY}',id FROM tasks")
        db.execute("INSERT OR IGNORE INTO sync_dirty SELECT entity,local_key FROM sync_ids")
        _tick(db)
    return generation


# ---- 명령줄 ----

def _open(path):
    db = sqlite3.connect(path, isolation_level=None, timeout=5)
    db.execute("PRAGMA foreign_keys=ON")
    return db


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m schedule_helper.sync_journal")
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export")
    export.add_argument("database")
    export.add_argument("output")
    export.add_argument("--after", type=int, default=0)
    apply = commands.add_parser("apply")
    apply.add_argument("database")
    apply.add_argument("input")
    args = parser.parse_args(argv)
    db = _open(args.database)
    try:
        if args.command == "export":
            bundle = export_bundle(db, args.after)
            Path(args.output).write_text(json.dumps(bundle, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"변경 {len(bundle['changes'])}건을 내보냈습니다.")
        else:
            result = apply_bundle(db, json.loads(Path(args.input).read_text(encoding="utf-8")))
            print("적용 {applied}건, 건너뜀 {skipped}건, 충돌 {conflicts}건".format(**result))
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
