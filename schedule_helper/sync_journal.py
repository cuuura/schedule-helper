"""동기화 1단계: 전역 ID, 변경 기록(outbox), 서버 없이 묶음 내보내기·적용.

동기화 단위(entity)는 업무(task)와 분류(category)·업무 묶음(group)·학사 일정(academic)·반복 규칙(repeat)·습관(habit)·
알림함 행(alert)·설정(setting)·알림 예정 목록(alert_plan)이다. 설계와 시나리오는 docs/qa/SYNC-PHASE1.md를 따른다.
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
from uuid import NAMESPACE_URL, uuid4, uuid5

from .command_store import _OPTIONAL_TASK_TABLES, _TASK_TABLES
from .workspace_settings import TASK_NOTIFICATION_PREFIX, settings_table, write_setting

ENTITY = "task"
FORMAT = 1
PLAN = "alert_plan"
_VALUE = ".value"
# 받는 순서: 분류·묶음·학사·설정 -> 반복·습관 -> 업무 -> 알림함·알림 예정 목록
_RANK = {"category": 0, "group": 0, "academic": 0, "setting": 0, "repeat": 1, "habit": 1, ENTITY: 2, "alert": 3, PLAN: 3}
_ORDER = sorted(_RANK, key=lambda name: (_RANK[name], name))
_EXTRA_TASK_TABLES = {"work_category_tasks": "task_id", "task_work_groups": "task_id", "annual_preparations": "task_id",
                      "task_recommendations": "task_id", "notification_snoozes": "task_id"}
_TASK_SYNC = {**_TASK_TABLES, **_EXTRA_TASK_TABLES}
_OPTIONAL = _OPTIONAL_TASK_TABLES | {"work_category_tasks", "task_work_groups", "annual_preparations", "task_recommendations"}
_REF_ENTITY = {"tasks": ENTITY, "work_categories": "category", "work_groups": "group", "academic_event_ids": "academic"}
_EXPLICIT_REFS = {("alert_inbox", "task_id"): ENTITY}  # 외래 키 선언이 없는 참조
# 행 단위 entity: 본체 표, 같은 키로 이어진 1:1 표(child), 목록 전체를 한 값으로 비교하는 묶음 필드(bundles), 받을 때 같은 행으로 볼 자연 키
_ROWS = {
    "category": dict(table="work_categories", natural=("name",)),
    "group": dict(table="work_groups", natural=()),
    "academic": dict(table="academic_events", natural=("name", "day")),
    "repeat": dict(table="recurrence_rules", natural=(), child=("recurrence_schedules", "rule_id"), owner="rule_id",
                   bundles={"slots": "recurrence_slots", "overrides": "recurrence_overrides",
                            "occurrences": "recurrence_occurrences"}, owned=("recurrence_schedule_history",)),
    "habit": dict(table="habit_proposals", natural=("title", "category", "interval_days"), owner="proposal_id",
                  bundles={"reminder_occurrences": "habit_reminder_occurrences", "evidence": "habit_evidence"}),
    "alert": dict(table="alert_inbox", natural=("task_id", "intended_utc", "kind")),
}
_PRESENT = {ENTITY: ("tasks", "id"), "category": ("work_categories", "id"), "group": ("work_groups", "id"),
            "academic": ("academic_event_ids", "id"), "repeat": ("recurrence_rules", "id"),
            "habit": ("habit_proposals", "id"), "alert": ("alert_inbox", "id")}
_SETTING_KEYS = ("work_end", "notification_mode", "notification_quiet_hours", "notification_grouping",
                 "notification_group_minutes", "notification_date_only_time", "notification_aggressive_minutes",
                 "reminder_channel")
_SETTING_PREFIXES = ("workday_override:", "annual_preparation_snooze:", "academic_edge:")
# 트리거가 dirty에 남기는 변경 시각(유닉스 밀리초). 같은 행이 다시 바뀌면 가장 최근 시각으로 갱신한다
_NOW_MS = "CAST((julianday('now')-2440587.5)*86400000 AS INTEGER)"
# 이 기기에서만 뜻이 있어 동기화하지 않는 열(기기별 알림 예약 표식)
_LOCAL_COLUMNS = {("tasks", "scheduled_utc")}
ROW = "@row"
DELETED = "@deleted"
NOTIFICATION = "settings.notification_task"
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS sync_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    """CREATE TABLE IF NOT EXISTS sync_ids(entity TEXT NOT NULL, local_key INTEGER NOT NULL, gid TEXT NOT NULL UNIQUE,
        PRIMARY KEY(entity,local_key))""",
    """CREATE TABLE IF NOT EXISTS sync_dirty(entity TEXT NOT NULL, local_key INTEGER NOT NULL, changed_ms INTEGER,
        PRIMARY KEY(entity,local_key))""",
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


def _tick(db, at_ms=None):
    """다음 논리 시각. at_ms(실제 수정 시각)가 있으면 max(at_ms, 마지막 시각+1)이다."""
    device = _meta(db, "device_id")
    ms, counter = _parse(_meta(db, "hlc"))
    now = int(time.time() * 1000) if at_ms is None else int(at_ms)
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

def _tspec(db, table, key):
    """한 표에서 동기화할 열을 정한다. 다른 entity를 가리키는 열은 refs(열 -> entity)로 전역 ID로 바꾸고,
    PC 전용 표를 가리키는 열은 뺀다. key 열(소유자)은 필드가 아니다."""
    info = db.execute(f'PRAGMA table_info("{table}")').fetchall()
    refs, local = {}, set()
    for foreign in db.execute(f'PRAGMA foreign_key_list("{table}")'):
        if foreign[3] != key:
            entity = _REF_ENTITY.get(foreign[2])
            if entity:
                refs[foreign[3]] = entity
            else:
                local.add(foreign[3])
    for (name, column), entity in _EXPLICIT_REFS.items():
        if name == table:
            refs[column] = entity
    columns = [row[1] for row in info if row[1] != key and row[1] not in local and (table, row[1]) not in _LOCAL_COLUMNS]
    required = [row[1] for row in info if row[3] and row[4] is None and not row[5] and row[1] != key]
    return dict(key=key, columns=columns, refs=refs, required=required, insertable=all(name in columns for name in required),
                pk=[row[1] for row in sorted(info, key=lambda row: row[5]) if row[5]])


def _layout(db):
    """존재하는 업무 표마다 동기화할 열을 정한다."""
    return {table: _tspec(db, table, key) for table, key in _TASK_SYNC.items() if _exists(db, table)}


def _entity_specs(db):
    """행 단위 entity마다 본체·child·묶음 표의 열 배치. 본체 표가 없는 entity는 뺀다."""
    found = {}
    for entity, row in _ROWS.items():
        if not _exists(db, row["table"]) or (entity == "academic" and not _exists(db, "academic_event_ids")):
            continue
        spec = dict(row, main=_tspec(db, row["table"], None if entity == "academic" else "id"), bundles={}, child=None)
        if "child" in row and _exists(db, row["child"][0]):
            spec["child"] = (row["child"][0], _tspec(db, *row["child"]))
        for name, table in row.get("bundles", {}).items():
            if _exists(db, table):
                spec["bundles"][name] = (table, _tspec(db, table, row["owner"]))
        found[entity] = spec
    return found


def _allowed(key):
    return isinstance(key, str) and (key in _SETTING_KEYS or key.startswith(_SETTING_PREFIXES))


def _allowed_sql(expr):
    keys = ",".join(f"'{key}'" for key in _SETTING_KEYS)
    return "(" + " OR ".join([f"{expr} IN ({keys})", *(f"{expr} GLOB '{prefix}*'" for prefix in _SETTING_PREFIXES)]) + ")"


def _sources(db):
    """변경 감시 대상. 각 항목은 트리거 이름 조각, 표, 이벤트별 dirty 표시 SELECT(tail), 기존 행을 모두 표시하는 SELECT(backfill)."""
    found = []

    def plain(table, entity, column):
        found.append(dict(name=table, table=table, backfill=f"SELECT '{entity}',{column} FROM {table}",
                          tail=lambda event, row: f"SELECT '{entity}',{row}.{column},{_NOW_MS} WHERE 1"))

    for table, key in _TASK_SYNC.items():
        if _exists(db, table):
            plain(table, ENTITY, key)
    settings = settings_table(db)
    if _exists(db, settings):
        offset = len(TASK_NOTIFICATION_PREFIX) + 1
        found.append(dict(
            name=settings, table=settings, when=lambda row: f"{row}.key GLOB '{TASK_NOTIFICATION_PREFIX}*'",
            backfill=f"SELECT '{ENTITY}',CAST(substr(key,{offset}) AS INTEGER) FROM {settings} WHERE key GLOB '{TASK_NOTIFICATION_PREFIX}*'",
            tail=lambda event, row: f"SELECT '{ENTITY}',CAST(substr({row}.key,{offset}) AS INTEGER),{_NOW_MS} WHERE 1"))
        found.append(dict(
            name=f"{settings}_set", table=settings, when=lambda row: _allowed_sql(f"{row}.key"),
            backfill=f"SELECT 'setting',key FROM {settings} WHERE {_allowed_sql('key')}",
            tail=lambda event, row: f"SELECT 'setting',{row}.key,{_NOW_MS} WHERE 1"))
    for entity, row in _ROWS.items():
        if entity == "academic":
            if _exists(db, "academic_event_ids"):
                plain("academic_event_ids", entity, "id")
            if _exists(db, "academic_events") and _exists(db, "academic_event_ids"):
                def tail(event, row):  # 이름·날짜 변경은 ON UPDATE CASCADE로 id가 유지되므로 새·옛 이름 모두로 id를 찾는다
                    match = f"(name={row}.name AND day={row}.day)"
                    if event == "update":
                        match += " OR (name=OLD.name AND day=OLD.day)"
                    return f"SELECT 'academic',id,{_NOW_MS} FROM academic_event_ids WHERE {match}"

                found.append(dict(name="academic_events", table="academic_events", tail=tail,
                                  backfill="SELECT 'academic',id FROM academic_event_ids"))
            continue
        if _exists(db, row["table"]):
            plain(row["table"], entity, "id")
        for table in [row["child"][0]] if "child" in row else []:
            if _exists(db, table):
                plain(table, entity, row["child"][1])
        for table in row.get("bundles", {}).values():
            if _exists(db, table):
                plain(table, entity, row["owner"])
    return found


def _trigger_names(source):
    return [(f"sync_dirty_{source['name']}_{name}", name, event, row) for name, event, row in _EVENTS]


def _missing_triggers(db):
    """트리거 3개가 다 갖춰지지 않은 감시 대상."""
    have = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name GLOB 'sync_dirty_*'")}
    return [source for source in _sources(db) if any(name not in have for name, _, _, _ in _trigger_names(source))]


def _dirty_has_time(db):
    return any(row[1] == "changed_ms" for row in db.execute("PRAGMA table_info(sync_dirty)"))


def _migrate_dirty(db):
    """changed_ms 열이 없는 옛 sync_dirty에 열을 더하고, 옛 형식의 트리거를 지워 _attach가 다시 달게 한다."""
    if _exists(db, "sync_dirty") and not _dirty_has_time(db):
        db.execute("ALTER TABLE sync_dirty ADD COLUMN changed_ms INTEGER")
        for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name GLOB 'sync_dirty_*'").fetchall():
            db.execute(f'DROP TRIGGER "{name}"')
        return True
    return False


def _attach(db, backfill=True):
    """빠진 트리거를 달고(바깥 문장이 ON CONFLICT를 쓰면 트리거 안의 OR IGNORE가 무시되므로 DO NOTHING을 쓴다), 새로 단 표의 기존 행을 모두 dirty로 표시한다."""
    for source in _missing_triggers(db):
        for name, event_name, event, row in _trigger_names(source):
            when = f" WHEN {source['when'](row)}" if "when" in source else ""
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS {name} AFTER {event} ON {source['table']}{when} BEGIN
                INSERT INTO sync_dirty(entity,local_key,changed_ms) {source['tail'](event_name, row)}
                ON CONFLICT(entity,local_key) DO UPDATE SET changed_ms=excluded.changed_ms; END""")
        if backfill:
            db.execute("INSERT OR IGNORE INTO sync_dirty(entity,local_key) " + source["backfill"])


def _installed(db):
    return all(_exists(db, name) for name in ("sync_meta", "sync_ids", "sync_dirty", "sync_shadow", "sync_outbox")) \
        and _dirty_has_time(db) and _meta(db, "device_id") is not None and not _missing_triggers(db)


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
        migrated = _migrate_dirty(db)
        _attach(db, backfill=not migrated)  # 옛 DB는 트리거만 다시 단다(이미 dirty였거나 shadow가 같은 값을 안다)


# ---- 전역 ID ----

def _present(db, entity, key):
    """그 로컬 키의 행이 지금 있는가(설정은 키 행, 알림 예정 목록은 항상)."""
    if entity == PLAN:
        return True
    if entity == "setting":
        table = settings_table(db)
        return _allowed(key) and _exists(db, table) and db.execute(f"SELECT 1 FROM {table} WHERE key=?", (key,)).fetchone() is not None
    table, column = _PRESENT.get(entity, (None, None))
    return table is not None and _exists(db, table) and \
        db.execute(f'SELECT 1 FROM "{table}" WHERE "{column}"=?', (key,)).fetchone() is not None


def _new_gid(db, entity, key):
    if entity == "setting":  # 기기마다 같은 설정 키가 같은 전역 ID를 갖는다
        return uuid5(NAMESPACE_URL, f"schedulehelper:setting:{key}").hex
    if entity == PLAN:
        return uuid5(NAMESPACE_URL, f"schedulehelper:alert_plan:{_meta(db, 'device_id')}").hex
    return uuid4().hex


def _gid(db, entity, key):
    row = db.execute("SELECT gid FROM sync_ids WHERE entity=? AND local_key=?", (entity, key)).fetchone()
    if row:
        return row[0]
    gid = _new_gid(db, entity, key)
    db.execute("INSERT OR IGNORE INTO sync_ids(entity,local_key,gid) VALUES (?,?,?)", (entity, key, gid))
    return gid


def gid_for(db, entity, local_key):
    """로컬 키의 전역 ID. 없으면 행이 있을 때만 새로 발급하고, 행도 기록도 없으면 None."""
    row = db.execute("SELECT gid FROM sync_ids WHERE entity=? AND local_key=?", (entity, local_key)).fetchone()
    if row:
        return row[0]
    if not _present(db, entity, local_key):
        return None
    gid = _gid(db, entity, local_key)
    if entity in _PRESENT:  # 새로 참조된 행은 아직 내보내지 않았을 수 있으니 다음 비교에 넣는다
        db.execute("INSERT OR IGNORE INTO sync_dirty(entity,local_key) VALUES (?,?)", (entity, local_key))
    return gid


def local_for(db, entity, gid):
    row = db.execute("SELECT local_key FROM sync_ids WHERE entity=? AND gid=?", (entity, gid)).fetchone()
    return row[0] if row else None


def gid_for_task(db, task_id):
    """로컬 업무 번호의 전역 ID. 없으면 업무가 있을 때만 새로 발급하고, 업무도 기록도 없으면 None."""
    return gid_for(db, ENTITY, task_id)


def task_for_gid(db, gid):
    return local_for(db, ENTITY, gid)


def _resolve(db, entity, gid):
    """전역 ID가 가리키는 지금 있는 로컬 행의 키. 모르거나 지워졌으면 None."""
    key = local_for(db, entity, gid)
    return key if key is not None and _present(db, entity, key) else None


# ---- 내보내기 ----

def _plain_board(columns, values):
    values = dict(zip(columns, values))
    return values.pop("state", None) == "할 일" and values.pop("category", None) == "" and not any(
        value is not None for value in values.values())


def _put_table(db, fields, table, spec, row, flagged):
    """한 표의 행(없으면 None)을 필드로 옮긴다. 하위 표는 행 유무를 @row로 나타내고, 다른 entity를 가리키는 열은 전역 ID로 바꾼다."""
    if flagged:
        fields[f"{table}.{ROW}"] = row is not None
    for index, name in enumerate(spec["columns"], 1):
        value = row[index] if row is not None else None
        if value is not None and name in spec["refs"]:
            value = gid_for(db, spec["refs"][name], value)
        fields[f"{table}.{name}"] = value


def _fetch(db, table, spec, key):
    names = "".join(f', "{name}"' for name in spec["columns"])
    return db.execute(f'SELECT "{spec["key"]}"{names} FROM "{table}" WHERE "{spec["key"]}"=?', (key,)).fetchone()


def _state(db, layout, key, fold=False):
    """업무 한 건의 현재 값을 {필드: 값}으로. 하위 표 행이 없으면 @row=False와 열 null.
    fold이면 기본값뿐인 task_board 행을 없는 것으로 본다(보드 행 없이 내보낸 업무에 상세 저장이 기본 행을 만들어도 변경이 아니다)."""
    fields = {}
    for table, spec in layout.items():
        row = _fetch(db, table, spec, key)
        if fold and table == "task_board" and row is not None and _plain_board(spec["columns"], row[1:]):
            row = None  # 행이 없으면 '할 일'로 읽히므로 기본값 행은 없는 것과 같다
        _put_table(db, fields, table, spec, row, table != "tasks")
    setting = db.execute(f"SELECT value FROM {settings_table(db)} WHERE key=?", (TASK_NOTIFICATION_PREFIX + str(key),)).fetchone()
    fields[NOTIFICATION] = setting[0] if setting else None
    return fields


def _load(db, entity, key):
    """행 단위 entity의 본체 행을 {열: 값}으로. 없으면 None."""
    table = _ROWS[entity]["table"]
    if entity == "academic":
        cursor = db.execute("""SELECT e.* FROM academic_event_ids i JOIN academic_events e ON e.name=i.name AND e.day=i.day
            WHERE i.id=?""", (key,))
    else:
        cursor = db.execute(f'SELECT * FROM "{table}" WHERE id=?', (key,))
    row = cursor.fetchone()
    return None if row is None else dict(zip([item[0] for item in cursor.description], row))


def _convert(db, spec, row):
    return {name: gid_for(db, spec["refs"][name], row[name]) if name in spec["refs"] and row[name] is not None else row[name]
            for name in spec["columns"] if name in row}


def _entity_state(db, specs, entity, key, row):
    """행 단위 entity 한 건의 현재 값. 본체 열은 이름 그대로, 1:1 표는 `표.열`과 `표.@row`, 묶음은 행 목록 하나의 값이다."""
    spec = specs[entity]
    fields = _convert(db, spec["main"], row)
    if spec["child"]:
        table, child = spec["child"]
        _put_table(db, fields, table, child, _fetch(db, table, child, key), True)
    for name, (table, bundle) in spec["bundles"].items():
        cursor = db.execute(f'SELECT {",".join(chr(34) + c + chr(34) for c in bundle["columns"])} FROM "{table}" WHERE "{bundle["key"]}"=?',
                            (key,))
        rows = [_convert(db, bundle, dict(zip(bundle["columns"], values))) for values in cursor.fetchall()]
        fields[name] = sorted(rows, key=_json)  # 로컬 번호가 아닌 내용 순서라야 두 기기의 목록이 같다
    return fields


def _is_empty(field, value):
    return value is False if field.endswith("." + ROW) else value is None or value == []


def _shadow(db, gid):
    return {row[0]: (row[1], row[2]) for row in db.execute("SELECT field,value,hlc FROM sync_shadow WHERE gid=?", (gid,))}


def _write_shadow(db, gid, values, hlc):
    db.executemany("INSERT OR REPLACE INTO sync_shadow(gid,field,value,hlc) VALUES (?,?,?,?)",
                   ((gid, field, _json(value), hlc) for field, value in values.items()))


def _record(db, gid, op, fields, hlc, entity=ENTITY):
    db.execute("INSERT INTO sync_outbox(generation,gid,entity,op,fields,hlc,created_utc) VALUES (?,?,?,?,?,?,?)",
               (_meta(db, "generation"), gid, entity, op, _json(fields), hlc,
                datetime.now(timezone.utc).isoformat(timespec="microseconds")))


def _flush_one(db, entity, key, exists, state, at_ms=None):
    """entity 한 건: 행이 없어졌으면 delete, 있으면 shadow와 비교해 바뀐 필드만 upsert. state(known)는 현재 필드 값이다."""
    mapped = db.execute("SELECT gid FROM sync_ids WHERE entity=? AND local_key=?", (entity, key)).fetchone()
    if not exists:
        gid = mapped[0] if mapped else None
        known = _shadow(db, gid) if gid else {}
        if not known or DELETED in known:
            return 0
        hlc = _tick(db, at_ms)
        _record(db, gid, "delete", {}, hlc, entity)
        db.execute("DELETE FROM sync_shadow WHERE gid=?", (gid,))
        _write_shadow(db, gid, {DELETED: True}, hlc)
        return 1
    gid = _gid(db, entity, key)
    known = _shadow(db, gid)
    if DELETED in known:  # 지워진 번호가 다시 쓰이면 새 전역 ID를 준다
        gid = uuid4().hex
        db.execute("UPDATE sync_ids SET gid=? WHERE entity=? AND local_key=?", (gid, entity, key))
        known = {}
    changed = {}
    for field, value in state(known).items():
        if field in known:
            if known[field][0] != _json(value):
                changed[field] = value
        elif not _is_empty(field, value):
            changed[field] = value
    if not changed:
        return 0
    hlc = _tick(db, at_ms)
    _record(db, gid, "upsert", changed, hlc, entity)
    _write_shadow(db, gid, changed, hlc)
    return 1


def _is_seed(row):
    """처음 설치가 만든 기본 분류 그대로인 행."""
    from .workspace_metadata import SEED_CATEGORIES

    order = next((index for index, (name, color) in enumerate(SEED_CATEGORIES) if (name, color) == (row["name"], row["color"])), None)
    return order is not None and (row["sort_order"], row["show_calendar"], row["show_board"], row["archived"]) == (order, 1, 1, 0)


def _default_catalog(db):
    """분류 목록이 설치 때의 기본 분류뿐인가. 모든 기기가 같은 기본 분류를 가지므로 이때는 내보내지 않는다
    (업무가 참조하거나 사용자가 분류를 더하거나 고치면 목록 전체를 내보낸다. 받는 쪽은 이름으로 합친다)."""
    cursor = db.execute("SELECT * FROM work_categories")
    names = [item[0] for item in cursor.description]
    return all(_is_seed(dict(zip(names, row))) for row in cursor.fetchall())


def _flush_setting(db, key, at_ms=None):
    if not _allowed(key):
        return 0
    table = settings_table(db)
    row = db.execute(f"SELECT value FROM {table} WHERE key=?", (key,)).fetchone() if _exists(db, table) else None
    value = row[0] if row else None
    gid = _gid(db, "setting", key)
    known = _shadow(db, gid)
    field = f"{key}{_VALUE}"
    if (field in known and known[field][0] == _json(value)) or (field not in known and value is None):
        return 0
    hlc = _tick(db, at_ms)
    fields = {f"{key}{_VALUE}": value}  # 필드 이름에 설정 키를 싣는다: 받는 쪽이 전역 ID만으로는 설정 이름을 알 수 없다
    _record(db, gid, "upsert", fields, hlc, "setting")
    _write_shadow(db, gid, fields, hlc)
    return 1


def _parse_utc(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _flush_plan(db, now):
    """PC가 계산한 앞으로 14일 알림 목록이 바뀌었을 때만 기록한다. 모듈이 아직 없으면 건너뛴다."""
    try:
        from .sync_alert_plan import compute_alert_plan
    except ImportError:
        return 0
    items = []
    for item in compute_alert_plan(db, now, days=14):
        gid = gid_for(db, ENTITY, item["task_id"])
        if gid is not None:
            items.append(dict(item, task_id=gid))
    gid = _gid(db, PLAN, 0)
    known = _shadow(db, gid)
    wanted = json.loads(_json(items))
    # 지난 항목만 빠진 변화는 기록하지 않는다(휴대폰이 지난 항목을 스스로 버린다). 다른 기기가 보내 준 목록과 같은 내용도 다시 보내지 않는다
    earlier = [json.loads(row[0]) for row in db.execute("SELECT value FROM sync_shadow WHERE field='items' AND gid<>?", (gid,))]
    if "items" in known:
        earlier.append(json.loads(known["items"][0]))
    elif not items:
        return 0
    if any([item for item in old if _parse_utc(item["at_utc"]) >= now] == wanted for old in earlier):
        return 0
    hlc = _tick(db)
    _record(db, gid, "upsert", dict(items=items), hlc, PLAN)
    _write_shadow(db, gid, dict(items=items), hlc)
    return 1


def _flush(db, now_utc=None, plan=False):
    _attach(db)
    layout = _layout(db)
    specs = _entity_specs(db)
    if "academic" in specs:  # 이름과 날짜만 있는 행에 번호를 주면 트리거가 dirty로 표시한다
        db.execute("INSERT OR IGNORE INTO academic_event_ids(name,day) SELECT name,day FROM academic_events")
    made = 0
    default_catalog = "category" in specs and _default_catalog(db)
    if "category" in specs and not default_catalog:  # 기본 분류 목록을 벗어나면 아직 내보내지 않은 기본 분류도 함께 보낸다
        db.execute("INSERT OR IGNORE INTO sync_dirty(entity,local_key) SELECT 'category',id FROM work_categories "
                   "WHERE id NOT IN (SELECT local_key FROM sync_ids WHERE entity='category')")
    for _ in range(4):  # 참조로 새 전역 ID가 생긴 행(gid_for가 dirty로 표시)은 한 번 더 비교한다
        worked = False
        for entity in _ORDER:
            if entity == PLAN or (entity not in specs and entity not in (ENTITY, "setting")):
                continue  # 이 DB에 표가 없는 entity의 dirty는 표가 생길 때까지 남긴다
            # 실제 수정 시각 순으로 처리해 논리 시각이 수정 순서를 따르게 한다(시각 없는 표시는 지금으로 본다)
            dirty = db.execute("SELECT local_key,changed_ms FROM sync_dirty WHERE entity=? "
                               "ORDER BY changed_ms IS NULL, changed_ms, local_key", (entity,)).fetchall()
            keys = [row[0] for row in dirty]
            for key, at_ms in dirty:
                if entity == ENTITY:
                    exists = db.execute("SELECT 1 FROM tasks WHERE id=?", (key,)).fetchone() is not None
                    made += _flush_one(db, entity, key, exists, lambda known: _state(
                        db, layout, key, bool(known) and known.get(f"task_board.{ROW}", ("false",))[0] != "true"), at_ms)
                elif entity == "setting":
                    made += _flush_setting(db, key, at_ms)
                else:
                    row = _load(db, entity, key)
                    if not (entity == "category" and row is not None and default_catalog and _is_seed(row) and db.execute(
                            "SELECT 1 FROM sync_ids WHERE entity='category' AND local_key=?", (key,)).fetchone() is None):
                        made += _flush_one(db, entity, key, row is not None,
                                           lambda known: _entity_state(db, specs, entity, key, row), at_ms)
            db.executemany("DELETE FROM sync_dirty WHERE entity=? AND local_key=?", ((entity, key) for key in keys))
            worked = worked or bool(keys)
        if not worked:
            break
    db.execute("DELETE FROM sync_dirty WHERE entity=?", (PLAN,))
    if plan:
        made += _flush_plan(db, (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc))
    return made


def flush(db, now_utc=None):
    """dirty entity를 shadow와 비교해 outbox에 넣고 만든 건수를 돌려준다. 알림 예정 목록도 이때 다시 계산한다(now_utc는 시험용)."""
    install(db)
    with _atomic(db):
        return _flush(db, now_utc, plan=True)


def export_bundle(db, after_seq=0, now_utc=None):
    flush(db, now_utc)
    changes = [dict(seq=row[0], gid=row[1], entity=row[2], op=row[3], fields=json.loads(row[4]), hlc=row[5])
               for row in db.execute("SELECT seq,gid,entity,op,fields,hlc FROM sync_outbox WHERE seq>? ORDER BY seq",
                                     (after_seq,))]
    return dict(format=FORMAT, device=_meta(db, "device_id"), generation=_meta(db, "generation"), changes=changes)


# 나눠 보낼 때의 순서: 가리키는 대상이 먼저 가야 받는 쪽이 참조를 풀 수 있다(묶음 사이에서는 다시 풀지 않는다)
_SEND_RANK = {"category": 0, "group": 0, "academic": 0, "setting": 0, ENTITY: 1, "repeat": 3, "habit": 3, "alert": 4, PLAN: 5}


def order_outbox(db):
    """여러 묶음으로 나눠 보내기 전에 outbox를 참조 순서로 다시 번호 매긴다. 분류·묶음·학사·설정 -> 업무 -> 업무끼리의 참조
    (anchor_task 등, 별도 기록으로 뗀다) -> 반복·습관 -> 알림함 -> 알림 예정 목록 -> 삭제(반대 순서). 이미 그 순서면 그대로 둔다."""
    with _atomic(db):
        task_refs = {f"{table}.{column}" for table, spec in _layout(db).items()
                     for column, entity in spec["refs"].items() if entity == ENTITY}
        rows = db.execute("SELECT generation,gid,entity,op,fields,hlc,created_utc FROM sync_outbox ORDER BY seq").fetchall()
        wanted, split = [], False
        for row in map(tuple, rows):
            entity, op = row[2], row[3]
            rank = _SEND_RANK.get(entity, 5)
            if op == "delete":
                wanted.append(((6, -rank), row))
                continue
            fields = json.loads(row[4])
            late = {name: fields[name] for name in task_refs & set(fields) if fields[name] is not None} if entity == ENTITY else {}
            if not late:
                wanted.append(((rank, 0), row))
            elif len(late) == len(fields):
                wanted.append(((2, 0), row))
            else:
                split = True
                head = {name: value for name, value in fields.items() if name not in late}
                wanted.append(((rank, 0), (*row[:4], _json(head), *row[5:])))
                wanted.append(((2, 0), (*row[:4], _json(late), *row[5:])))
        keys = [key for key, _ in wanted]
        if not split and keys == sorted(keys):
            return
        db.execute("DELETE FROM sync_outbox")
        db.executemany("INSERT INTO sync_outbox(generation,gid,entity,op,fields,hlc,created_utc) VALUES (?,?,?,?,?,?,?)",
                       [row for _, row in sorted(wanted, key=lambda item: item[0])])


def drop_superseded(db):
    """받은 값이 이미 덮은 필드(shadow의 hlc가 더 새것)와 받은 삭제가 있는 항목의 미전송 upsert를 뺀다.
    전체 상태(snapshot)를 먼저 받은 뒤에 부른다: 빼지 않으면 이 PC는 서버 값을 쓰는데 서버에는 옛 값이 올라가 서로 달라진다."""
    with _atomic(db):
        for seq, gid, text, hlc in db.execute("SELECT seq,gid,fields,hlc FROM sync_outbox WHERE op='upsert'").fetchall():
            known = _shadow(db, gid)
            fields = json.loads(text)
            kept = {} if DELETED in known else {name: value for name, value in fields.items()
                                                if name not in known or known[name][1] <= hlc}
            if not kept:
                db.execute("DELETE FROM sync_outbox WHERE seq=?", (seq,))
            elif len(kept) != len(fields):
                db.execute("UPDATE sync_outbox SET fields=? WHERE seq=?", (_json(kept), seq))


def acknowledge(db, through_seq):
    with _atomic(db):
        db.execute("DELETE FROM sync_outbox WHERE seq<=?", (through_seq,))


# ---- 적용 ----

def _create_table(db, table):
    """아직 없는 하위 표를 해당 모듈의 생성 함수로 만든다. 만들 수 없으면 False."""
    from . import annual_preparation, task_links, task_recommendations, task_semantics, waiting, workspace_metadata
    from .recurrence_schedule import prepare_schema as prepare_recurrences

    makers = {
        "task_deadline_data": lambda: db.execute(task_semantics._DEADLINE_SCHEMA),
        "task_importance": lambda: db.execute(task_semantics._IMPORTANCE_SCHEMA),
        "task_memo": lambda: db.execute(task_semantics._MEMO_SCHEMA),
        "task_links": lambda: db.execute(task_links._SCHEMA),
        "waiting_recheck_times": lambda: waiting.set_recheck_clock(db, 0, "00:00"),  # 업무 0번이라 행 없이 표·트리거만 생김
        "waiting_auto_returns": lambda: waiting.set_auto_return(db, 0, True),
        "work_habit_task_defaults": lambda: workspace_metadata.ensure_workspace_metadata(db),
        "work_category_tasks": lambda: workspace_metadata.ensure_workspace_metadata(db),
        "task_work_groups": lambda: workspace_metadata.ensure_workspace_metadata(db),
        "annual_preparations": lambda: annual_preparation.ensure_annual_preparations(db),
        "task_recommendations": lambda: task_recommendations.ensure_task_recommendations(db),
        "task_academic_anchors": lambda: prepare_recurrences(db) if _exists(db, "recurrence_rules") else None,
    }
    if table not in _OPTIONAL or table not in makers or not _exists(db, "task_board" if table.startswith("waiting_") else "tasks"):
        return False
    makers[table]()
    return _exists(db, table)


def _ensure_entity(db, entity):
    """받은 entity의 표가 없으면 해당 모듈의 생성 함수로 만든다(있는 표는 건드리지 않는다)."""
    from . import alert_inbox, workspace_metadata
    from .recurrence_schedule import has_schema, prepare_schema

    table = _ROWS.get(entity, {}).get("table")
    if table is None or (_exists(db, table) and (entity not in ("academic", "repeat") or has_schema(db))):
        return
    if entity in ("category", "group"):
        workspace_metadata.ensure_workspace_metadata(db)
    elif entity in ("academic", "repeat") and _exists(db, "recurrence_rules") and _exists(db, "academic_events"):
        prepare_schema(db)
    elif entity == "alert":
        alert_inbox.ensure(db)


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
    """다른 entity를 가리키는 열의 전역 ID를 로컬 키로 되돌린다. 풀지 못한 열은 빼고 이름을 알려준다."""
    resolved, dropped = {}, set()
    for name, value in values.items():
        if name in spec["refs"] and value is not None:
            local = _resolve(db, spec["refs"][name], value)
            if local is None:
                dropped.add(name)
                continue
            value = local
        resolved[name] = value
    return resolved, dropped


def _apply_table(db, layout, table, key, new, known):
    """한 표의 받은 열을 반영하고 (실제 반영한 열 이름 집합, 참조를 못 풀어 나중에 다시 해 볼 열 집합)을 돌려준다
    (반영 못 한 열은 shadow도 건드리지 않는다)."""
    spec = layout.get(table)
    if spec is None:
        return set(), set()
    if table == "tasks":
        values, dropped = _local_refs(db, spec, {n: v for n, v in new.items() if n in spec["columns"]})
        if values:
            db.execute(f'UPDATE tasks SET {",".join(f"{n}=?" for n in values)} WHERE id=?', (*values.values(), key))
        return set(values), dropped
    exists = db.execute(f'SELECT 1 FROM "{table}" WHERE "{spec["key"]}"=?', (key,)).fetchone() is not None
    given = {n: v for n, v in new.items() if n in spec["columns"]}
    if new.get(ROW) is False:
        db.execute(f'DELETE FROM "{table}" WHERE "{spec["key"]}"=?', (key,))
        return set(given) | {ROW}, set()
    if exists:
        values, dropped = _local_refs(db, spec, given)
        if values:
            db.execute(f'UPDATE "{table}" SET {",".join(f"{n}=?" for n in values)} WHERE "{spec["key"]}"=?',
                       (*values.values(), key))
        return set(values) | ({ROW} if ROW in new else set()), dropped
    wanted = new.get(ROW, json.loads(known[f"{table}.{ROW}"][0]) if f"{table}.{ROW}" in known else False)
    if not wanted or not spec["insertable"]:
        return set(), set()
    merged = {n: json.loads(known[f"{table}.{n}"][0]) for n in spec["columns"] if f"{table}.{n}" in known}
    merged.update(given)
    values, dropped = _local_refs(db, spec, merged)
    if any(name not in values or values[name] is None for name in spec["required"]):
        return set(), (set(given) | ({ROW} if ROW in new else set())) if dropped & set(spec["required"]) else set()
    names = [spec["key"], *values]
    db.execute(f'INSERT INTO "{table}"({",".join(chr(34) + n + chr(34) for n in names)}) VALUES ({",".join("?" * len(names))})',
               (key, *values.values()))
    return set(given) | ({ROW} if ROW in new else set()), dropped & set(given)


def _apply_upsert(db, layout, gid, fields, hlc, created):
    """한 업무 변경의 필드별 LWW 반영. ('applied' / 'skipped' / 'conflicts', 나중에 다시 해 볼 필드)를 돌려준다."""
    known = _shadow(db, gid)
    if DELETED in known:
        return "conflicts", {}
    key = task_for_gid(db, gid)
    if key is not None and db.execute("SELECT 1 FROM tasks WHERE id=?", (key,)).fetchone() is None:
        return "conflicts", {}  # 이 기기에서 지웠고 아직 내보내지 않은 업무
    fresh = {field: value for field, value in fields.items() if field not in known or hlc > known[field][1]}
    if key is None:
        return "skipped", {}
    by_table, applied, pending = defaultdict(dict), {}, {}
    for field, value in fresh.items():
        table, _, name = field.partition(".")
        by_table[table][name] = value
    for table in layout:
        if table in by_table:
            done, later = _apply_table(db, layout, table, key, by_table[table], known)
            applied.update({f"{table}.{name}": fresh[f"{table}.{name}"] for name in done})
            pending.update({f"{table}.{name}": fresh[f"{table}.{name}"] for name in later if name not in done})
    if NOTIFICATION in fresh:
        write_setting(db, TASK_NOTIFICATION_PREFIX + str(key), fresh[NOTIFICATION])
        applied[NOTIFICATION] = fresh[NOTIFICATION]
    _write_shadow(db, gid, applied, hlc)
    if applied and gid not in created and "task_board" in layout:  # 기본 행은 없는 것과 같지만, 두 기기의 저장 모양을 맞춘다
        db.execute("INSERT OR IGNORE INTO task_board(task_id,state,category) VALUES (?,'할 일','')", (key,))
    return ("applied" if applied or gid in created else "skipped"), pending


def _apply_delete(db, gid, hlc):
    from .task_deletion import _DEPENDENTS

    known = _shadow(db, gid)
    if DELETED in known:
        return "skipped", {}
    key = task_for_gid(db, gid)
    live = key is not None and db.execute("SELECT 1 FROM tasks WHERE id=?", (key,)).fetchone() is not None
    if live and any(_exists(db, table) and db.execute(f'SELECT 1 FROM "{table}" WHERE "{column}"=? LIMIT 1', (key,)).fetchone()
                    for table, column in _DEPENDENTS.items()):
        return "conflicts", {}  # 반복·연간·습관 규칙이나 다른 업무가 쓰는 업무는 지우지 않는다
    if live:
        if _blocking_references(db, key):
            return "conflicts", {}  # NOT NULL이라 연결을 풀 수 없는 PC 전용 기록이 있으면 지우지 않는다
        _release_references(db, key)
        _delete_local(db, key)
    db.execute("DELETE FROM sync_shadow WHERE gid=?", (gid,))
    _write_shadow(db, gid, {DELETED: True}, hlc)
    return ("applied" if live else "skipped"), {}


def _delete_local(db, key):
    for table, spec in reversed(list(_layout(db).items())):
        db.execute(f'DELETE FROM "{table}" WHERE "{spec["key"]}"=?', (key,))
    # PC 전용 기록(task_history, task_instances, task_change_versions 등)은 지우지 않는다. 업무 번호는 다시 쓰이지 않는다
    db.execute(f"DELETE FROM {settings_table(db)} WHERE key=?", (TASK_NOTIFICATION_PREFIX + str(key),))


def _references(db):
    """tasks(id)를 가리키는 다른 표의 (표, 열, NOT NULL 여부). 이미 지운 포함 표는 뺀다."""
    found = []
    for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'").fetchall():
        if table in _TASK_SYNC:
            continue
        columns = {row[1]: row[3] for row in db.execute(f'PRAGMA table_info("{table}")')}
        found.extend((table, foreign[3], columns[foreign[3]]) for foreign in db.execute(f'PRAGMA foreign_key_list("{table}")')
                     if foreign[2] == "tasks")
    return found


def _blocking_references(db, key):
    """연결을 NULL로 풀 수 없는(NOT NULL) 참조 열을 가진 PC 전용 표 중 이 업무를 가리키는 행이 있는 표."""
    return [table for table, column, required in _references(db) if required and
            db.execute(f'SELECT 1 FROM "{table}" WHERE "{column}"=? LIMIT 1', (key,)).fetchone()]


def _release_references(db, key):
    """남은 PC 전용 기록이 지운 업무를 붙잡지 않게 참조 열을 NULL로 푼다(행은 지우지 않는다). 풀 수 없는 표는 먼저 막았다."""
    for table, column, required in _references(db):
        if not required:
            db.execute(f'UPDATE "{table}" SET "{column}"=NULL WHERE "{column}"=?', (key,))


# ---- 행 단위 entity(분류·묶음·학사·반복·습관·알림함) 적용 ----

def _find_natural(db, spec, values):
    columns = spec["natural"]
    if not columns or any(values.get(name) is None for name in columns):
        return None
    clause = " AND ".join(f'e."{name}"=?' for name in columns)
    if spec["table"] == "academic_events":
        row = db.execute(f"SELECT i.id FROM academic_events e JOIN academic_event_ids i ON i.name=e.name AND i.day=e.day WHERE {clause}",
                         tuple(values[name] for name in columns)).fetchone()
    else:
        row = db.execute(f'SELECT e.id FROM "{spec["table"]}" e WHERE {clause}', tuple(values[name] for name in columns)).fetchone()
    return row[0] if row else None


def _insert_row(db, entity, spec, values):
    table = spec["table"]
    names = list(values)
    cursor = db.execute(f'INSERT INTO "{table}"({",".join(chr(34) + n + chr(34) for n in names)}) VALUES ({",".join("?" * len(names))})',
                        tuple(values.values()))
    if entity == "academic":
        db.execute("INSERT OR IGNORE INTO academic_event_ids(name,day) VALUES (?,?)", (values["name"], values["day"]))
        return db.execute("SELECT id FROM academic_event_ids WHERE name=? AND day=?", (values["name"], values["day"])).fetchone()[0]
    return cursor.lastrowid


def _update_row(db, entity, spec, key, values):
    if not values:
        return
    assignments = ",".join(f'"{name}"=?' for name in values)
    if entity == "academic":  # 이름·날짜를 바꾸면 ON UPDATE CASCADE가 번호를 그대로 둔다
        name, day = db.execute("SELECT name,day FROM academic_event_ids WHERE id=?", (key,)).fetchone()
        db.execute(f"UPDATE academic_events SET {assignments} WHERE name=? AND day=?", (*values.values(), name, day))
    else:
        db.execute(f'UPDATE "{spec["table"]}" SET {assignments} WHERE id=?', (*values.values(), key))


def _adopt(db, entity, local, gid):
    """이 기기에 같은 행(이름·날짜 등 자연 키)이 이미 있으면 받은 전역 ID로 합친다. 먼저 붙여 둔 ID가 있으면 바꾸고 그 기록은 버린다."""
    old = db.execute("SELECT gid FROM sync_ids WHERE entity=? AND local_key=?", (entity, local)).fetchone()
    if old is None:
        db.execute("INSERT INTO sync_ids(entity,local_key,gid) VALUES (?,?,?)", (entity, local, gid))
    elif old[0] != gid:
        db.execute("UPDATE sync_ids SET gid=? WHERE entity=? AND local_key=?", (gid, entity, local))
        db.execute("DELETE FROM sync_shadow WHERE gid=?", (old[0],))
        db.execute("DELETE FROM sync_outbox WHERE gid=?", (old[0],))
        # 아직 보내지 않은 업무 기록 등이 옛 ID를 가리키면 받는 쪽이 풀 수 없으므로 새 ID로 바꾼다
        swap = (_json(old[0]), _json(gid))
        db.execute("UPDATE sync_outbox SET fields=replace(fields,?,?)", swap)
        db.execute("UPDATE sync_shadow SET value=replace(value,?,?)", swap)


def _apply_row(db, specs, entity, gid, fields, hlc):
    """행 단위 entity 한 건의 필드별 LWW 반영. (결과, 나중에 다시 해 볼 필드)를 돌려준다."""
    spec = specs.get(entity)
    if spec is None:
        return "skipped", {}
    known = _shadow(db, gid)
    if DELETED in known:
        return "conflicts", {}
    key = local_for(db, entity, gid)
    if key is not None and not _present(db, entity, key):
        return "conflicts", {}  # 이 기기에서 지웠고 아직 내보내지 않은 행
    fresh = {field: value for field, value in fields.items() if field not in known or hlc > known[field][1]}
    main = spec["main"]
    values, pending = {}, {}
    for name in main["columns"]:
        if name in fresh:
            value = fresh[name]
            if value is not None and name in main["refs"]:
                value = _resolve(db, main["refs"][name], value)
                if value is None:
                    pending[name] = fresh[name]
                    continue
            values[name] = value
    created = False
    if key is None:
        local = _find_natural(db, spec, values)
        if local is not None:
            _adopt(db, entity, local, gid)
            key, known = local, {}
            fresh = dict(fields)  # 새 전역 ID에는 shadow가 없으니 받은 필드를 모두 반영한다
            values = {name: v for name, v in (_local_refs(db, main, {n: fields[n] for n in main["columns"] if n in fields})[0]).items()}
            pending = {}
        else:
            if any(values.get(name) is None for name in main["required"]):
                return "skipped", (dict(fresh) if pending else {})
            key = _insert_row(db, entity, spec, values)
            db.execute("INSERT INTO sync_ids(entity,local_key,gid) VALUES (?,?,?)", (entity, key, gid))
            created = True
    if not created:
        _update_row(db, entity, spec, key, values)
    applied = {name: fresh[name] for name in values if name in fresh}
    if spec["child"]:
        table, child = spec["child"]
        prefix = table + "."
        new = {field[len(prefix):]: value for field, value in fresh.items() if field.startswith(prefix)}
        if new:
            done, later = _apply_table(db, {table: child}, table, key, new, known)
            applied.update({prefix + name: fresh[prefix + name] for name in done})
            pending.update({prefix + name: fresh[prefix + name] for name in later if name not in done})
    for name, (table, bundle) in spec["bundles"].items():
        if name not in fresh:
            continue
        rows, unresolved = [], False
        for row in fresh[name]:
            local, dropped = _local_refs(db, bundle, row)
            unresolved = unresolved or bool(dropped)
            rows.append(local)
        if unresolved:
            pending[name] = fresh[name]
            continue
        db.execute(f'DELETE FROM "{table}" WHERE "{bundle["key"]}"=?', (key,))
        for row in rows:
            names = [bundle["key"], *row]
            db.execute(f'INSERT INTO "{table}"({",".join(chr(34) + n + chr(34) for n in names)}) VALUES ({",".join("?" * len(names))})',
                       (key, *row.values()))
        applied[name] = fresh[name]
    _write_shadow(db, gid, applied, hlc)
    return ("applied" if applied or created else "skipped"), pending


def _in_use(db, table, column, key, ignore=()):
    """다른 표의 행이 이 행을 외래 키로 가리키고 있는가."""
    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'").fetchall():
        if name in ignore or name == table:
            continue
        for foreign in db.execute(f'PRAGMA foreign_key_list("{name}")').fetchall():
            if foreign[2] == table and db.execute(f'SELECT 1 FROM "{name}" WHERE "{foreign[3]}"=? LIMIT 1', (key,)).fetchone():
                return True
    return False


def _apply_row_delete(db, specs, entity, gid, hlc):
    """('applied'/'skipped'/'conflicts', 다시 해 볼 필드). 다른 행이 아직 가리키면 conflicts로 두되, 같은 묶음의 뒷부분이 그 참조를 풀 수 있게 한 번 더 시도한다."""
    spec = specs.get(entity)
    known = _shadow(db, gid)
    if spec is None or DELETED in known:
        return "skipped", {}
    key = local_for(db, entity, gid)
    live = key is not None and _present(db, entity, key)
    if live:
        owned = [spec["child"][0]] if spec["child"] else []
        owned += [table for table, _ in spec["bundles"].values()] + list(spec.get("owned", ()))
        if _in_use(db, *_PRESENT[entity], key, ignore=owned):
            return "conflicts", {DELETED: True}
        for table in owned:
            if _exists(db, table):
                db.execute(f'DELETE FROM "{table}" WHERE "{spec["owner"] if "owner" in spec else "rule_id"}"=?', (key,))
        if entity == "academic":
            name, day = db.execute("SELECT name,day FROM academic_event_ids WHERE id=?", (key,)).fetchone()
            if _exists(db, "reference_reminders"):
                db.execute("DELETE FROM reference_reminders WHERE kind='학사' AND title=? AND day=?", (name, day))
            db.execute("DELETE FROM academic_events WHERE name=? AND day=?", (name, day))
            db.execute("DELETE FROM academic_event_ids WHERE id=?", (key,))
        else:
            db.execute(f'DELETE FROM "{spec["table"]}" WHERE id=?', (key,))
    db.execute("DELETE FROM sync_shadow WHERE gid=?", (gid,))
    _write_shadow(db, gid, {DELETED: True}, hlc)
    return ("applied" if live else "skipped"), {}


def _apply_setting(db, gid, fields, hlc):
    """설정 한 건. 필드 이름이 `<설정 키>.value`이고 허용 목록 밖의 키는 받지 않는다."""
    known = _shadow(db, gid)
    applied = False
    for field, value in fields.items():
        key = field[:-len(_VALUE)] if field.endswith(_VALUE) else None
        if not _allowed(key) or (field in known and hlc <= known[field][1]):
            continue
        db.execute("INSERT OR IGNORE INTO sync_ids(entity,local_key,gid) VALUES ('setting',?,?)", (key, gid))
        write_setting(db, key, value)
        _write_shadow(db, gid, {field: value}, hlc)
        applied = True
    return ("applied" if applied else "skipped"), {}


def _apply_plan(db, gid, fields, hlc):
    """다른 기기의 알림 예정 목록은 이 PC에 적용할 곳이 없어 마지막 값만 기억한다."""
    known = _shadow(db, gid)
    if "items" not in fields or ("items" in known and hlc <= known["items"][1]):
        return "skipped", {}
    _write_shadow(db, gid, dict(items=fields["items"]), hlc)
    return "applied", {}


def _apply_change(db, layout, specs, change, created):
    entity, gid, fields, hlc = change["entity"], change["gid"], change.get("fields") or {}, change["hlc"]
    if entity == ENTITY:
        return _apply_delete(db, gid, hlc) if change["op"] == "delete" else _apply_upsert(db, layout, gid, fields, hlc, created)
    try:
        with _atomic(db):  # 이 한 건이 제약에 걸려도 묶음의 나머지는 적용한다
            if entity == "setting":
                return _apply_setting(db, gid, fields, hlc)
            if entity == PLAN:
                return _apply_plan(db, gid, fields, hlc)
            if entity not in _ROWS:
                return "skipped", {}
            if change["op"] == "delete":
                return _apply_row_delete(db, specs, entity, gid, hlc)
            return _apply_row(db, specs, entity, gid, fields, hlc)
    except sqlite3.IntegrityError:
        return "conflicts", {}


def apply_bundle(db, bundle):
    """다른 기기의 묶음을 한 트랜잭션으로 적용한다. 변경 한 건은 applied/skipped/conflicts 중 하나로만 센다."""
    if not isinstance(bundle, dict) or bundle.get("format") != FORMAT or not isinstance(bundle.get("changes"), list):
        raise ValueError("지원하지 않는 동기화 묶음 형식입니다.")
    install(db)
    result = dict(applied=0, skipped=0, conflicts=0, created=[])  # created: 이 묶음이 새로 만든 업무의 로컬 번호
    if bundle.get("device") == _meta(db, "device_id"):
        return result
    changes = sorted(bundle["changes"], key=lambda change: (_RANK.get(change["entity"], 9), change["seq"]))
    with _atomic(db):
        _flush(db)  # 내보내지 않은 로컬 수정에 먼저 시각을 줘서 받은 값과 공정하게 비교한다
        for table in {name.partition(".")[0] for change in changes if change["entity"] == ENTITY
                      for name in change.get("fields") or ()} & set(_TASK_SYNC):
            if not _exists(db, table):
                _create_table(db, table)
        for entity in {change["entity"] for change in changes}:
            _ensure_entity(db, entity)
        layout, specs = _layout(db), _entity_specs(db)
        created = set()
        for change in changes:  # 1차: 새 업무의 tasks 행을 먼저 만들어 anchor_task 같은 참조가 순서와 무관하게 풀리게 한다
            gid = change["gid"]
            if change["entity"] == ENTITY and change["op"] == "upsert" and task_for_gid(db, gid) is None \
                    and DELETED not in _shadow(db, gid) and _create_task(db, layout, gid, change["fields"], change["hlc"]):
                created.add(gid)
        later = []
        for change in changes:
            outcome, pending = _apply_change(db, layout, specs, change, created)
            if pending:
                later.append((change, outcome, pending))
            else:
                result[outcome] += 1
            _observe(db, change["hlc"])
        for change, first, pending in later:  # 아직 모르던 전역 ID는 같은 묶음 뒷부분이 만들었을 수 있으니 끝에서 다시 푼다
            if DELETED in pending:
                outcome, _ = _apply_change(db, layout, specs, change, set())
            else:
                outcome, _ = _apply_change(db, layout, specs, dict(change, fields=pending), set())
            result["applied" if "applied" in (first, outcome) else first if first == "conflicts" else outcome] += 1
        _attach(db)  # 받으면서 새로 생긴 표에도 변경 감시를 단다
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise sqlite3.IntegrityError("받은 변경이 연결된 업무 정보와 맞지 않아 적용하지 않았습니다.")
        result["created"] = sorted(key for key in (task_for_gid(db, gid) for gid in created) if key is not None)
    return result


def mark_replaced(db, reason):
    """파일이 통째로 바뀐 뒤(복원 등) 새 generation을 발급하고 모든 entity를 다시 비교하도록 dirty 표시한다."""
    install(db)
    with _atomic(db):
        generation = uuid4().hex
        # 복원된 파일은 다른 PC나 옛 시점의 것일 수 있어 기기 ID도 새로 받는다. 옛 ID로 보낸 묶음은 '다른 기기'의 것이 된다.
        # 미전송 outbox는 그대로 두고, 내보낼 때 새 기기 ID로 나간다. shadow가 남으므로 차이만 다시 보낸다
        device = uuid4().hex
        _set_meta(db, "device_id", device)
        _set_meta(db, "hlc", _stamp(*_parse(_meta(db, "hlc")), device))
        _set_meta(db, "generation", generation)
        _set_meta(db, "replaced", reason)
        _mark_all(db)
        _tick(db)
    return generation


def _mark_all(db):
    """지금 있는 모든 entity와 한 번이라도 ID를 받은 항목을 다시 비교하도록 표시한다."""
    for source in _sources(db):
        db.execute("INSERT OR IGNORE INTO sync_dirty(entity,local_key) " + source["backfill"])
    db.execute("INSERT OR IGNORE INTO sync_dirty(entity,local_key) SELECT entity,local_key FROM sync_ids WHERE entity<>?", (PLAN,))


def resend_all(db):
    """새 서버·계정에 붙었을 때: 다음 flush가 지금 있는 모든 항목을 모든 필드와 함께 내보내게 한다.

    - 전역 ID(sync_ids), 기기 ID, generation은 그대로 둔다. 같은 항목은 같은 ID여야 다시 연결해도 겹치지 않고,
      파일이 바뀐 것이 아니며 outbox 번호(AUTOINCREMENT)는 계속 커지므로 서버의 중복 제거에 걸리지 않는다.
    - 삭제는 다시 만들지 않는다(새 서버에는 현재 상태만 필요). 이 PC의 삭제 표시(shadow)는 남겨, 받은 값이 지운 항목을
      되살리거나 지운 번호를 다시 쓴 새 항목이 옛 ID를 물려받지 않게 한다.
    - 아직 서버가 확인하지 않은 삭제 기록만 남긴다(같은 계정에 다시 붙은 경우 필요. 새 서버에서는 건너뛴다)."""
    install(db)
    with _atomic(db):
        _flush(db)  # 아직 비교하지 않은 삭제를 삭제 기록으로 만든다
        db.execute("DELETE FROM sync_outbox WHERE op<>'delete'")
        db.execute("DELETE FROM sync_shadow WHERE field<>?", (DELETED,))
        _mark_all(db)
        _flush(db)  # 연결한 시점의 논리 시각을 준다: 이 뒤에 만드는 서버 전체 상태가 같은 ID의 항목에서는 이긴다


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
