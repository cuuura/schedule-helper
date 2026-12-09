"""Stable categories, source work groups, and reviewed user work habits."""
from __future__ import annotations

from datetime import datetime, time, timezone
import re
import unicodedata
from .korean_text import josa
from .workspace_settings import settings_table
from .habit_learning import HabitLearning, ensure_habit_learning, validate_habit_learning

SEED_CATEGORIES = (
    ("학사/학생/교무", "#3B82F6"), ("사업/예산", "#16A34A"), ("시설/서무", "#D97706"),
)
HABIT_LABELS = {
    "category": "업무 구분", "reminder_start": "알림 시작일", "split": "업무 분리", "default_clock": "기본 알림 시각",
}
LEGACY_HABIT_LABEL = "업무 분리 (현재 사용 안 함)"
# "split" belonged to the removed AI analysis: saved rows stay readable (and can be stopped) but nothing offers it any more.
OFFERED_HABIT_KINDS = tuple(kind for kind in HABIT_LABELS if kind != "split")

_SCHEMA = (
    """CREATE TABLE work_categories(
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, color TEXT NOT NULL,
        sort_order INTEGER NOT NULL, show_calendar INTEGER NOT NULL CHECK(show_calendar IN (0,1)),
        show_board INTEGER NOT NULL CHECK(show_board IN (0,1)), archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0,1)))""",
    """CREATE TABLE work_category_tasks(
        task_id INTEGER PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
        category_id INTEGER NOT NULL REFERENCES work_categories(id))""",
    """CREATE TABLE work_groups(id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL)""",
    """CREATE TABLE work_group_sources(request_id INTEGER NOT NULL REFERENCES ai_registration_requests(id) ON DELETE CASCADE,
        scope TEXT NOT NULL, group_id INTEGER NOT NULL REFERENCES work_groups(id) ON DELETE CASCADE,
        PRIMARY KEY(request_id,scope))""",
    """CREATE TABLE task_work_groups(task_id INTEGER PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
        group_id INTEGER NOT NULL REFERENCES work_groups(id) ON DELETE CASCADE)""",
    """CREATE TABLE work_group_proposals(request_id INTEGER NOT NULL, position INTEGER NOT NULL,
        scope TEXT NOT NULL, label TEXT NOT NULL, evidence TEXT NOT NULL, PRIMARY KEY(request_id,position),
        FOREIGN KEY(request_id,position) REFERENCES ai_registration_items(request_id,position) ON DELETE CASCADE)""",
    """CREATE TRIGGER clear_work_group_source AFTER INSERT ON ai_deleted_sources BEGIN
        UPDATE work_groups SET title=COALESCE((SELECT t.title FROM task_work_groups g JOIN tasks t ON t.id=g.task_id
            WHERE g.group_id=work_groups.id ORDER BY t.id LIMIT 1),'업무 묶음')
            WHERE id IN (SELECT group_id FROM work_group_sources WHERE request_id=NEW.request_id);
        DELETE FROM work_group_proposals WHERE request_id=NEW.request_id;
        DELETE FROM work_group_sources WHERE request_id=NEW.request_id;
        END""",
    """CREATE TABLE work_habits(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL,
        match_text TEXT NOT NULL, effect TEXT NOT NULL, priority INTEGER NOT NULL, enabled INTEGER NOT NULL,
        revision INTEGER NOT NULL, category_id INTEGER REFERENCES work_categories(id))""",
    """CREATE TABLE work_habit_history(habit_id INTEGER NOT NULL REFERENCES work_habits(id),
        revision INTEGER NOT NULL, kind TEXT NOT NULL, match_text TEXT NOT NULL, effect TEXT NOT NULL,
        priority INTEGER NOT NULL, enabled INTEGER NOT NULL, changed_utc TEXT NOT NULL,
        PRIMARY KEY(habit_id,revision))""",
    """CREATE TABLE work_habit_task_defaults(task_id INTEGER PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
        start_days INTEGER CHECK(start_days BETWEEN 0 AND 366), clock TEXT)""",
    """CREATE TABLE work_habit_source_defaults(request_id INTEGER PRIMARY KEY REFERENCES ai_registration_requests(id) ON DELETE CASCADE,
        revision INTEGER NOT NULL, start_days INTEGER CHECK(start_days BETWEEN 0 AND 366), clock TEXT,
        start_pattern TEXT, clock_pattern TEXT)""",
    """CREATE TRIGGER discard_work_habit_source_defaults
        AFTER UPDATE OF revision,state ON ai_registration_requests WHEN OLD.revision<>NEW.revision
        OR NEW.state='dismissed' BEGIN DELETE FROM work_habit_source_defaults WHERE request_id=NEW.id; END""",
    """CREATE TABLE work_habit_edits(task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        category_id INTEGER NOT NULL REFERENCES work_categories(id), title TEXT NOT NULL,
        PRIMARY KEY(task_id,category_id,title))""",
    """CREATE TABLE work_habit_suggestion_decisions(title TEXT NOT NULL, category_id INTEGER NOT NULL
        REFERENCES work_categories(id), PRIMARY KEY(title,category_id))""",
    """CREATE INDEX work_group_sources_group ON work_group_sources(group_id)""",
    """CREATE INDEX task_work_groups_group ON task_work_groups(group_id)""",
    """CREATE INDEX work_category_tasks_category ON work_category_tasks(category_id)""",
)
_CATEGORY_SYNC = """
    INSERT OR IGNORE INTO work_categories(name,color,sort_order,show_calendar,show_board)
        SELECT NEW.category,'#64748B',100,1,1 WHERE NEW.category<>'';
    DELETE FROM work_category_tasks WHERE task_id=NEW.task_id;
    INSERT INTO work_category_tasks(task_id,category_id) SELECT NEW.task_id,id FROM work_categories WHERE name=NEW.category;
"""
_TABLE_FIELDS = {
    "work_categories": "id name color sort_order show_calendar show_board archived",
    "work_category_tasks": "task_id category_id",
    "work_groups": "id title",
    "work_group_sources": "request_id scope group_id",
    "task_work_groups": "task_id group_id",
    "work_group_proposals": "request_id position scope label evidence",
    "work_habits": "id kind match_text effect priority enabled revision category_id",
    "work_habit_history": "habit_id revision kind match_text effect priority enabled changed_utc",
    "work_habit_task_defaults": "task_id start_days clock",
    "work_habit_source_defaults": "request_id revision start_days clock start_pattern clock_pattern",
    "work_habit_edits": "task_id category_id title",
    "work_habit_suggestion_decisions": "title category_id",
}


def has_workspace_metadata(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='work_categories'").fetchone() is not None


def validate_workspace_metadata(db):
    """Validate optional product metadata without writing to a restore source."""
    objects = dict(db.execute("SELECT name,type FROM sqlite_master"))
    if not _TABLE_FIELDS.keys() & objects.keys():
        return
    validate_habit_learning(db)
    for table, fields in _TABLE_FIELDS.items():
        if objects.get(table) != "table" or not set(fields.split()) <= {
            row[1] for row in db.execute(f'PRAGMA table_info("{table}")')
        }:
            raise ValueError("업무 구분·묶음·습관의 저장 구조를 확인할 수 없습니다.")
    for trigger in ("sync_workspace_category_insert", "sync_workspace_category_update", "sync_workspace_category_setting",
                    "redact_extracted_group_title", "clear_work_group_source", "discard_work_habit_source_defaults"):
        if objects.get(trigger) != "trigger":
            raise ValueError("업무 구분·묶음·습관의 연결 정책을 확인할 수 없습니다.")
    if db.execute("""SELECT 1 FROM work_habits WHERE kind NOT IN ('category','reminder_start','split','default_clock')
        OR enabled NOT IN (0,1) OR priority NOT BETWEEN 0 AND 100 OR revision<1
        OR (kind='category')<>(category_id IS NOT NULL)
        OR (kind='category' AND effect<>CAST(category_id AS TEXT)) LIMIT 1""").fetchone():
        raise ValueError("저장한 업무 습관을 읽을 수 없습니다.")
    if db.execute("""SELECT 1 FROM work_category_tasks l JOIN work_categories c ON c.id=l.category_id
        LEFT JOIN task_board b ON b.task_id=l.task_id WHERE b.category IS NOT c.name
        UNION ALL SELECT 1 FROM task_board b WHERE b.category<>'' AND NOT EXISTS (
            SELECT 1 FROM work_category_tasks l WHERE l.task_id=b.task_id) LIMIT 1""").fetchone():
        raise ValueError("업무와 업무 구분의 연결이 일치하지 않습니다.")


def ensure_workspace_metadata(db):
    """Create the additive metadata schema inside the caller's transaction."""
    if has_workspace_metadata(db):
        ensure_habit_learning(db)
        return
    for ddl in _SCHEMA:
        db.execute(ddl)
    db.executemany("INSERT INTO work_categories(name,color,sort_order,show_calendar,show_board) VALUES (?,?,?,1,1)",
                   ((name, color, order) for order, (name, color) in enumerate(SEED_CATEGORIES)))
    settings = settings_table(db)
    db.execute(f"""INSERT OR IGNORE INTO work_categories(name,color,sort_order,show_calendar,show_board)
        SELECT name,'#64748B',100,1,1 FROM (
            SELECT category AS name FROM task_board UNION SELECT category FROM annual_observations
            UNION SELECT category FROM annual_decisions UNION SELECT category FROM habit_proposals
            UNION SELECT substr(key,23) FROM {settings} WHERE instr(key,'notification_category:')=1
        ) WHERE name<>'' ORDER BY name""")
    db.execute("""INSERT INTO work_category_tasks(task_id,category_id)
        SELECT b.task_id,c.id FROM task_board b JOIN work_categories c ON c.name=b.category""")
    for operation, suffix in (("INSERT", "insert"), ("UPDATE OF category", "update")):
        db.execute(f"CREATE TRIGGER sync_workspace_category_{suffix} AFTER {operation} ON task_board BEGIN {_CATEGORY_SYNC} END")
    db.execute(f"""CREATE TRIGGER sync_workspace_category_setting AFTER INSERT ON {settings}
        WHEN instr(NEW.key,'notification_category:')=1 AND substr(NEW.key,23)<>'' BEGIN
        INSERT OR IGNORE INTO work_categories(name,color,sort_order,show_calendar,show_board)
            VALUES(substr(NEW.key,23),'#64748B',100,1,1); END""")
    db.execute(f"""CREATE TRIGGER redact_extracted_group_title AFTER UPDATE OF state ON ai_registration_requests
        WHEN NEW.state IN ('approved','dismissed') AND OLD.state<>NEW.state
            AND (SELECT value FROM {settings} WHERE key='source_retention')='extracted'
        BEGIN
        UPDATE work_groups SET title=COALESCE((SELECT t.title FROM task_work_groups g JOIN tasks t ON t.id=g.task_id
            WHERE g.group_id=work_groups.id ORDER BY t.id LIMIT 1),'업무 묶음')
            WHERE id IN (SELECT group_id FROM work_group_sources WHERE request_id=NEW.id);
        END""")
    # A historical link alone is enough to reconstruct a group. If several sources
    # already link to one task, keep them under the first deterministically.
    for task_id, source_id in db.execute("SELECT task_id,request_id FROM ai_task_sources ORDER BY task_id,request_id").fetchall():
        _attach(db, source_id, task_id, strict=False)
    ensure_habit_learning(db)


def _source_group_title(db, source_id):
    row = db.execute("SELECT input FROM ai_registration_requests WHERE id=?", (source_id,)).fetchone()
    if row is None:
        raise ValueError("원본 자료를 찾을 수 없습니다.")
    lines = [line.strip() for line in row[0].splitlines() if line.strip()]
    title = next((line for line in lines if not line.startswith(("공문번호:", "발신처:", "시행일:", "[원본 미보관"))), "")
    if not title:
        file = db.execute("SELECT file_name FROM ai_registration_documents WHERE request_id=? ORDER BY position LIMIT 1",
                          (source_id,)).fetchone()
        title = file[0] if file else f"원본 자료 {source_id}"
    return " ".join(title.split())[:200]


def _attach(db, source_id, task_id, *, position=None, strict=True):
    proposal = db.execute("SELECT scope,label FROM work_group_proposals WHERE request_id=? AND position=?",
                          (source_id, position)).fetchone() if position is not None else None
    scope = proposal["scope"] if proposal else ""
    source = db.execute("SELECT group_id FROM work_group_sources WHERE request_id=? AND scope=?", (source_id, scope)).fetchone()
    task = db.execute("SELECT group_id FROM task_work_groups WHERE task_id=?", (task_id,)).fetchone() if task_id is not None else None
    if source and task and source[0] != task[0]:
        if strict:
            raise ValueError("자료와 업무가 서로 다른 묶음에 연결되어 있습니다.")
        return source[0]
    group_id = (source or task)[0] if source or task else db.execute(
        "INSERT INTO work_groups(title) VALUES (?)", (proposal["label"] if proposal else _source_group_title(db, source_id),),
    ).lastrowid
    db.execute("INSERT OR IGNORE INTO work_group_sources(request_id,scope,group_id) VALUES (?,?,?)", (source_id, scope, group_id))
    if task_id is not None:
        db.execute("INSERT OR IGNORE INTO task_work_groups(task_id,group_id) VALUES (?,?)", (task_id, group_id))
    return group_id


def attach_work_group(db, source_id, task_id=None, *, position=None):
    """Bind a source and/or task to one group without merging two approved groups."""
    ensure_workspace_metadata(db)
    return _attach(db, source_id, task_id, position=position)


def group_proposal_fields(label, evidence):
    if label is None and evidence is None:
        return None
    label = _name(label)
    if (not isinstance(evidence, str) or not evidence.strip() or len(evidence) > 300
            or any(char not in "\t\r\n" and unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in evidence)):
        raise ValueError("업무 묶음의 원문 인용을 확인하세요.")
    return label, " ".join(evidence.split())


def store_group_proposals(db, source_id, sections, originals):
    """Use a unique original heading, with its quoted context, as the local scope."""
    ensure_workspace_metadata(db)
    headings = {" ".join(section[0].split()) for _, section in sections if section}
    materials = [[" ".join(line.split()) for line in text.splitlines()] for text in originals]
    boundaries = [[index for index, line in enumerate(lines)
                   if line.startswith("제목:") or line in headings or line.startswith("제목 ") and line[3:] in headings]
                  for lines in materials]
    for position, (title, section) in enumerate(sections):
        if section is None:
            continue
        label, evidence = section
        heading = " ".join(label.split())
        candidates = [(part, line) for part, lines in enumerate(materials)
                      for line in boundaries[part] for value in (lines[line],)
                      if " ".join(value.split()) in {heading, f"제목: {heading}", f"제목 {heading}"}
                      and heading in evidence]
        if len(candidates) == 1:
            part, line = candidates[0]
            stop = next((end for end in boundaries[part] if end > line), len(materials[part]))
            text = " ".join(value for value in materials[part][line:stop] if value)
            if evidence in text and title in text:
                db.execute("INSERT INTO work_group_proposals VALUES (?,?,?,?,?)",
                           (source_id, position, f"{part}:{line}", label, evidence))


def _category(db, category_id):
    row = db.execute("SELECT * FROM work_categories WHERE id=?", (category_id,)).fetchone()
    if row is None or row["archived"]:
        raise ValueError("사용 가능한 업무 구분을 선택하세요.")
    return row


def set_task_category(db, task_id, category_id):
    ensure_workspace_metadata(db)
    if db.execute("SELECT 1 FROM tasks WHERE id=?", (task_id,)).fetchone() is None:
        raise ValueError("업무를 찾을 수 없습니다.")
    name = _category(db, category_id)["name"] if category_id is not None else ""
    # An upsert makes the category-sync trigger inherit ABORT, so an existing row is updated on its own.
    if not db.execute("UPDATE task_board SET category=? WHERE task_id=?", (name, task_id)).rowcount:
        db.execute("INSERT INTO task_board(task_id,state,category) VALUES (?,'할 일',?)", (task_id, name))


def _fold(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _name(value, label="업무 구분 이름"):
    """A trimmed name of 1-100 characters without control characters; the message names ``label`` and the problem."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}{josa(label, '을/를')} 입력하세요.")
    if any(unicodedata.category(char) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for char in value):
        raise ValueError(f"{label}에 줄바꿈이나 탭 같은 보이지 않는 문자는 쓸 수 없습니다.")
    if len(value.encode("utf-16-le")) // 2 > 100:
        raise ValueError(f"{label}{josa(label, '은/는')} 100자까지 입력할 수 있습니다(이모지는 2자로 셉니다).")
    return value.strip()


def _habits(db, material):
    effects, patterns, conflicts = {}, {}, []
    if not has_workspace_metadata(db) or not material:
        return {"effects": effects, "patterns": patterns, "conflicts": (), "rules": []}
    selected = {}
    text = _fold(material)
    for row in db.execute("""SELECT h.*,c.name AS category_name FROM work_habits h
            LEFT JOIN work_categories c ON c.id=h.category_id WHERE h.enabled=1
            AND (h.category_id IS NULL OR c.archived=0) ORDER BY h.priority DESC,h.id"""):
        if _fold(row["match_text"]) not in text:
            continue
        kind = row["kind"]
        current = selected.setdefault(kind, [])
        if not current or current[0]["priority"] == row["priority"]:
            current.append(row)
    rules = []
    for kind, matched in selected.items():
        if len({row["effect"] for row in matched}) > 1:
            conflicts.append(kind)
            continue
        row = matched[0]
        effects[kind] = row["effect"]
        patterns[kind] = row["match_text"]
        rules.append({"kind": kind, "effect": row["category_name"] if kind == "category" else row["effect"]})
    return {"effects": effects, "patterns": patterns, "conflicts": tuple(sorted(conflicts)), "rules": rules}


def habit_plan(db, material):
    """The habits that fill a new task's fields from ``material`` (title + source text): the same matching, priority and
    conflict rules for every registration path.  ``{kind: {"value", "pattern"}}`` for category / reminder_start /
    default_clock; a kind whose best rules disagree (equal priority, different effects) is left out."""
    found = _habits(db, material)
    plan = {}
    for kind in OFFERED_HABIT_KINDS:
        if kind not in found["effects"]:
            continue
        value = found["effects"][kind]
        if kind == "category":
            value = next((rule["effect"] for rule in found["rules"] if rule["kind"] == "category"), None)
            if not value or not db.execute("SELECT 1 FROM work_categories WHERE name=? AND archived=0", (value,)).fetchone():
                continue
        elif kind == "reminder_start":
            value = int(value)
        plan[kind] = {"value": value, "pattern": found["patterns"][kind]}
    return plan


def store_habit_defaults(db, task_id, source_id, position):
    row = db.execute("""SELECT h.* FROM work_habit_source_defaults h JOIN ai_registration_requests r ON r.id=h.request_id
        WHERE r.id=? AND h.revision=r.revision AND r.state='ready'""", (source_id,)).fetchone()
    if row is None:
        return
    days, clock = row["start_days"], row["clock"]
    if db.execute("SELECT COUNT(*) FROM ai_registration_items WHERE request_id=?", (source_id,)).fetchone()[0] > 1:
        title = db.execute("SELECT title FROM tasks WHERE id=?", (task_id,)).fetchone()[0]
        group = db.execute("SELECT label FROM work_group_proposals WHERE request_id=? AND position=?",
                           (source_id, position)).fetchone()
        scope = [_fold(title), _fold(group[0]) if group else ""]
        if not row["start_pattern"] or not any(_fold(row["start_pattern"]) in part for part in scope):
            days = None
        if not row["clock_pattern"] or not any(_fold(row["clock_pattern"]) in part for part in scope):
            clock = None
    if days is not None or clock is not None:
        db.execute("INSERT INTO work_habit_task_defaults VALUES (?,?,?)", (task_id, days, clock))


def _set_category_notification(db, name, value):
    """Delete + plain insert: ``INSERT OR REPLACE`` would make the category-sync trigger replace the category row itself
    (new id, default color and order) because an outer REPLACE overrides the trigger's own OR IGNORE."""
    key = "notification_category:" + name
    db.execute(f"DELETE FROM {settings_table(db)} WHERE key=?", (key,))
    db.execute(f"INSERT INTO {settings_table(db)}(key,value) VALUES (?,?)", (key, value))


def save_category_in_transaction(db, name, color=None, *, category_id=None, sort_order=None,
                                 show_calendar=None, show_board=None, notification=None):
    ensure_workspace_metadata(db)
    existing = db.execute("SELECT * FROM work_categories WHERE id=?", (category_id,)).fetchone() if category_id is not None else None
    if category_id is not None and existing is None:
        raise ValueError("업무 구분을 찾을 수 없습니다.")
    color = color if color is not None else existing["color"] if existing else "#64748B"
    sort_order = sort_order if sort_order is not None else existing["sort_order"] if existing else 100
    show_calendar = show_calendar if show_calendar is not None else existing["show_calendar"] if existing else True
    show_board = show_board if show_board is not None else existing["show_board"] if existing else True
    name = _name(name)
    if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise ValueError("색상을 #RRGGBB 형식으로 입력하세요.")
    if type(sort_order) is not int or not 0 <= sort_order <= 9999 or notification not in (None, -1, 0, 1, 2, 3):
        raise ValueError("업무 구분의 정렬과 알림 설정을 확인하세요.")
    if any(row[0] != category_id and _fold(row[1]) == _fold(name)
           for row in db.execute("SELECT id,name FROM work_categories")):
        raise ValueError("이미 같은 이름의 업무 구분이 있습니다.")
    values = (name, color.upper(), sort_order, int(bool(show_calendar)), int(bool(show_board)))
    if category_id is None:
        if db.execute("SELECT count(*) FROM work_categories WHERE archived=0").fetchone()[0] >= CATEGORY_LIMIT:
            # the AI's set_categories takes at most CATEGORY_LIMIT names: the app keeps the same ceiling (ES-07)
            raise ValueError(f"업무 구분은 {CATEGORY_LIMIT}개까지 둘 수 있습니다. 쓰지 않는 구분을 보관한 뒤 추가하세요.")
        category_id = db.execute("""INSERT INTO work_categories(name,color,sort_order,show_calendar,show_board)
            VALUES (?,?,?,?,?)""", values).lastrowid
    else:
        old_name = existing["name"]
        db.execute("UPDATE work_categories SET name=?,color=?,sort_order=?,show_calendar=?,show_board=? WHERE id=?",
                   (*values, category_id))
        if name != old_name:
            for table in ("task_board", "annual_observations", "annual_decisions", "habit_proposals"):
                db.execute(f"UPDATE {table} SET category=? WHERE category=?", (name, old_name))
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='ai_registration_categories'").fetchone():
                db.execute("UPDATE ai_registration_categories SET category=? WHERE category=?", (name, old_name))
            db.execute(f"UPDATE {settings_table(db)} SET key=? WHERE key=?",
                       ("notification_category:" + name, "notification_category:" + old_name))
    if notification == -1:
        db.execute(f"DELETE FROM {settings_table(db)} WHERE key=?", ("notification_category:" + name,))
    elif notification is not None:
        _set_category_notification(db, name, str(notification))
    return category_id


CATEGORY_LIMIT = 30
_NEW_COLORS = ("#3B82F6", "#16A34A", "#D97706", "#8B5CF6", "#0EA5E9", "#EC4899", "#64748B")


def category_in_use(db, category_id, name):
    """True while a task, rule or saved proposal still points at the category (a hard delete would orphan it)."""
    used = any(db.execute(f"SELECT 1 FROM {table} WHERE category=? LIMIT 1", (name,)).fetchone()
               for table in ("annual_observations", "annual_decisions", "habit_proposals"))
    used |= db.execute("""SELECT 1 FROM work_category_tasks WHERE category_id=?
        UNION ALL SELECT 1 FROM work_habits WHERE category_id=?
        UNION ALL SELECT 1 FROM work_habit_edits WHERE category_id=?
        UNION ALL SELECT 1 FROM work_habit_suggestion_decisions WHERE category_id=? LIMIT 1""",
                       (category_id,) * 4).fetchone() is not None
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='ai_registration_categories'").fetchone():
        used |= db.execute("SELECT 1 FROM ai_registration_categories WHERE category=? LIMIT 1", (name,)).fetchone() is not None
    return used


def delete_category_in_transaction(db, category_id):
    """The 구분 삭제 rule: a category that anything still refers to is refused (ValueError), never silently emptied."""
    ensure_workspace_metadata(db)
    row = db.execute("SELECT name FROM work_categories WHERE id=?", (category_id,)).fetchone()
    if row is None:
        return False
    if category_in_use(db, category_id, row[0]):
        raise ValueError("연결된 업무나 규칙이 있습니다. 구분을 보관하거나 연결을 이전하세요.")
    db.execute(f"DELETE FROM {settings_table(db)} WHERE key=?", ("notification_category:" + row[0],))
    db.execute("DELETE FROM work_categories WHERE id=?", (category_id,))
    return True


def move_category_tasks_in_transaction(db, source_id, target_id, actor="category-move"):
    if source_id == target_id:
        raise ValueError("다른 업무 구분을 선택하세요.")
    ensure_workspace_metadata(db)
    if not db.execute("SELECT 1 FROM work_categories WHERE id=?", (source_id,)).fetchone():
        raise ValueError("업무 구분을 찾을 수 없습니다.")
    name = _category(db, target_id)["name"]
    from .command_store import record_task_change, task_change_before
    from .desktop_store import _utc_now

    moved = [row[0] for row in db.execute("""SELECT task_id FROM work_category_tasks WHERE category_id=?
        ORDER BY task_id""", (source_id,))]
    for task_id in moved:
        before = task_change_before(db, task_id)
        db.execute("UPDATE task_board SET category=? WHERE task_id=?", (name, task_id))
        db.execute("INSERT INTO task_history(task_id,title,event,at_utc) SELECT id,title,?,? FROM tasks WHERE id=?",
                   ("구분 이동 · " + (before["state"]["task_board"] or {}).get("category", "") + " → " + name,
                    _utc_now(), task_id))
        record_task_change(db, task_id, before, actor)
    return len(moved)


def category_usage(db):
    """{category id: (open tasks, all tasks)} for tasks still on the list (archived tasks are not counted)."""
    if not has_workspace_metadata(db):
        return {}
    return {row[0]: (row[1] or 0, row[2]) for row in db.execute(
        """SELECT l.category_id,SUM(t.completed_at IS NULL),COUNT(*) FROM work_category_tasks l JOIN tasks t ON t.id=l.task_id
        WHERE NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=t.id) GROUP BY l.category_id""")}


def _open_task_samples(db, category_id, limit=3):
    return [(row[0], row[1]) for row in db.execute(
        """SELECT t.id,t.title FROM work_category_tasks l JOIN tasks t ON t.id=l.task_id
        WHERE l.category_id=? AND t.completed_at IS NULL AND NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=t.id)
        ORDER BY t.id LIMIT ?""", (category_id, limit))]


def _list_name(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}의 이름이 비어 있습니다.")
    try:
        return _name(value)
    except ValueError:
        raise ValueError(f"{label} '{value.strip()[:30]}'{josa(value.strip()[:30], '은/는')} 업무 구분 이름으로 쓸 수 없습니다"
                         "(100자까지, 제어 문자 불가).") from None


def replace_categories_in_transaction(db, names, renames=(), *, actor):
    """Make the active category list exactly ``names`` (in that order); one transaction, nothing changes on error.

    ``renames`` ({from, to}) carries tasks along: ``to`` new -> the category is renamed in place; ``to`` already a kept
    category -> its tasks move there and ``from`` goes away.  A category dropped from the list is deleted when nothing
    refers to it, archived (구분 보관, reversible) when only finished tasks or rules do, and refused while unfinished
    tasks still use it.  Every touched category (and every moved task) is written to the change log for ``actor``.
    """
    from .command_store import category_change_before, record_category_change

    ensure_workspace_metadata(db)
    if not names:
        raise ValueError("categories가 비어 있습니다. 업무 구분을 한 개 이상 넘겨 주세요.")
    if len(names) > CATEGORY_LIMIT:
        raise ValueError(f"업무 구분은 {CATEGORY_LIMIT}개까지 둘 수 있습니다(받은 개수 {len(names)}).")
    wanted = [_list_name(value, f"categories[{i}]") for i, value in enumerate(names)]
    folds = [_fold(name) for name in wanted]
    for index, fold in enumerate(folds):
        if fold in folds[:index]:
            raise ValueError(f"같은 이름이 두 번 들어 있습니다: {wanted[index]}")
    rows = [dict(row) for row in db.execute("SELECT * FROM work_categories ORDER BY sort_order,id")]
    by_fold = {_fold(row["name"]): row for row in rows}
    current = ", ".join(row["name"] for row in rows if not row["archived"]) or "없음"
    sources, targets = {}, {}
    for index, item in enumerate(renames or ()):
        label = f"rename[{index}]"
        old, new = _list_name(item["from"], label + ".from"), _list_name(item["to"], label + ".to")
        source = by_fold.get(_fold(old))
        if source is None or source["archived"]:
            raise ValueError(f"{label}.from '{old}'{josa(old, '은/는')} 지금 쓰는 업무 구분이 아닙니다. 현재 구분: {current}")
        if _fold(new) not in folds:
            raise ValueError(f"{label}.to '{new}'{josa(new, '은/는')} categories에도 들어 있어야 합니다.")
        if _fold(old) in folds:
            raise ValueError(f"{label}.from '{old}'{josa(old, '은/는')} 새 목록에도 있어 이름을 바꿀 수 없습니다. rename에서 빼거나 categories에서 빼세요.")
        if source["id"] in sources or _fold(new) in targets:
            raise ValueError(f"{label}: 같은 구분을 두 번 바꾸거나 한 이름으로 두 번 모을 수 없습니다. 나누어 호출하세요.")
        sources[source["id"]] = new
        targets[_fold(new)] = source
    plan = []
    for index, (name, fold) in enumerate(zip(wanted, folds)):
        existing, source = by_fold.get(fold), targets.get(fold)
        if source is not None and existing is not None and existing["archived"]:
            raise ValueError(f"'{name}'{josa(name, '은/는')} 보관된 구분이라 이름을 바꿔 합칠 수 없습니다. rename 없이 목록에 넣으면 다시 사용합니다.")
        plan.append((index, name, existing, source))
    kept = {existing["id"] for _, _, existing, source in plan if existing is not None}
    kept |= {source["id"] for _, _, existing, source in plan if source is not None and existing is None}
    merging = {source["id"] for _, _, existing, source in plan if source is not None and existing is not None}
    usage = category_usage(db)
    blocked = []
    for row in rows:
        if row["archived"] or row["id"] in kept or row["id"] in merging or not usage.get(row["id"], (0, 0))[0]:
            continue
        samples = "; ".join(f"#{task} {title[:30]}" for task, title in _open_task_samples(db, row["id"]))
        blocked.append(f"'{row['name']}' 미완료 업무 {usage[row['id']][0]}건({samples}{' …' if usage[row['id']][0] > 3 else ''})")
    if blocked:
        raise ValueError("미완료 업무가 쓰는 구분은 목록에서 뺄 수 없어 아무것도 바꾸지 않았습니다: " + " · ".join(blocked)
                         + ". 새 이름으로 옮기려면 rename=[{from, to}]을 넣고(to가 이미 있는 구분이면 그쪽으로 합쳐집니다), "
                         "업무만 다른 구분으로 옮기려면 update_task로 category를 바꾼 뒤 다시 호출하세요.")
    before = {row["id"]: category_change_before(db, row["id"]) for row in rows}
    outcome = {"created": [], "renamed": [], "merged": [], "restored": [], "deleted": [], "archived": [], "reordered": 0}
    colors = len(rows)
    for index, name, existing, source in plan:
        if source is not None and existing is not None:
            moved = move_category_tasks_in_transaction(db, source["id"], existing["id"], actor)
            outcome["merged"].append({"from": source["name"], "to": existing["name"], "moved_tasks": moved,
                                      "open_tasks": usage.get(source["id"], (0, 0))[0]})
            if existing["sort_order"] != index:
                save_category_in_transaction(db, existing["name"], category_id=existing["id"], sort_order=index)
        elif source is not None:
            outcome["renamed"].append({"from": source["name"], "to": name, "tasks": usage.get(source["id"], (0, 0))[1]})
            save_category_in_transaction(db, name, category_id=source["id"], sort_order=index)
        elif existing is None:
            colors += 1
            before[save_category_in_transaction(db, name, _NEW_COLORS[colors % len(_NEW_COLORS)], sort_order=index)] = None
            outcome["created"].append(name)
        else:
            if existing["archived"]:
                db.execute("UPDATE work_categories SET archived=0 WHERE id=?", (existing["id"],))
                outcome["restored"].append(name)
            if existing["name"] != name or existing["sort_order"] != index:
                if existing["name"] != name:
                    outcome["renamed"].append({"from": existing["name"], "to": name, "tasks": usage.get(existing["id"], (0, 0))[1]})
                elif not existing["archived"]:
                    outcome["reordered"] += 1
                save_category_in_transaction(db, name, category_id=existing["id"], sort_order=index)
    for row in rows:
        if row["archived"] or row["id"] in kept:
            continue
        habits = db.execute("SELECT COUNT(*) FROM work_habits WHERE category_id=? AND enabled=1", (row["id"],)).fetchone()[0]
        try:
            delete_category_in_transaction(db, row["id"])
            outcome["deleted"].append(row["name"])
        except ValueError:
            db.execute("UPDATE work_categories SET archived=1 WHERE id=?", (row["id"],))
            outcome["archived"].append({"name": row["name"], "tasks": usage.get(row["id"], (0, 0))[1], "habits": habits})
    changed = False
    for identifier in sorted(before):
        changed |= record_category_change(db, identifier, before[identifier], actor) is not None
    outcome["changed"] = changed
    return outcome


def restore_category_in_transaction(db, category_id, before):
    """Undo of a logged category change: put the row back exactly as it was (name, color, order, flags, archived)."""
    values = before["values"]
    if db.execute("SELECT 1 FROM work_categories WHERE id=?", (category_id,)).fetchone() is None:
        if any(_fold(row[0]) == _fold(values["name"]) for row in db.execute("SELECT name FROM work_categories")):
            raise ValueError("이미 같은 이름의 업무 구분이 있어 되돌릴 수 없습니다.")
        db.execute("""INSERT INTO work_categories(id,name,color,sort_order,show_calendar,show_board,archived)
            VALUES (?,?,?,?,?,?,?)""", (category_id, values["name"], values["color"], values["sort_order"],
                                        values["show_calendar"], values["show_board"], values["archived"]))
        if before.get("notification") is not None:
            _set_category_notification(db, values["name"], before["notification"])
        return
    save_category_in_transaction(db, values["name"], values["color"], category_id=category_id,
                                 sort_order=values["sort_order"], show_calendar=bool(values["show_calendar"]),
                                 show_board=bool(values["show_board"]))
    db.execute("UPDATE work_categories SET archived=? WHERE id=?", (values["archived"], category_id))


def disable_habit_in_transaction(db, habit_id, expected_revision):
    ensure_workspace_metadata(db)
    row = db.execute("SELECT * FROM work_habits WHERE id=?", (habit_id,)).fetchone()
    if row is None or row["revision"] != expected_revision or not row["enabled"]:
        raise ValueError("습관이 변경되었습니다. 다시 확인하세요.")
    revision = row["revision"] + 1
    db.execute("UPDATE work_habits SET enabled=0,revision=? WHERE id=?", (revision, habit_id))
    db.execute("INSERT INTO work_habit_history VALUES (?,?,?,?,?,?,?,?)", (
        habit_id, revision, row["kind"], row["match_text"], row["effect"], row["priority"], 0,
        datetime.now(timezone.utc).isoformat(),
    ))
    return revision


def _refuse_overlap(db, kind, match_text, effect, priority, enabled, habit_id):
    """The same habit twice, or one that contradicts a habit of the same scope and priority, is never saved silently."""
    if not enabled:
        return
    phrase = _fold(match_text)
    for row in db.execute("SELECT id,match_text,effect FROM work_habits WHERE kind=? AND enabled=1 AND priority=? "
                          "AND id IS NOT ?", (kind, priority, habit_id)):
        other = _fold(row["match_text"])
        if phrase == other and row["effect"] == effect:
            raise ValueError("같은 업무 습관을 이미 사용하고 있습니다. 기존 습관을 편집하세요.")
        if row["effect"] != effect and (phrase in other or other in phrase):
            raise ValueError(f"‘{row['match_text']}’에 이미 다른 값의 습관이 있습니다. 기존 습관을 편집하거나 중지한 뒤 "
                             "저장하고, 둘 다 필요하면 우선순위를 다르게 정하세요.")


def save_habit_in_transaction(db, kind, match_text, effect, *, priority=None, habit_id=None,
                              expected_revision=None, enabled=None):
    match_text = _name(match_text, "습관 문구")
    if (kind not in HABIT_LABELS or not isinstance(effect, str)
            or priority is not None and (type(priority) is not int or not 0 <= priority <= 100)):
        raise ValueError("습관의 동작과 우선순위를 확인하세요.")
    ensure_workspace_metadata(db)
    category_id = None
    if kind in {"category", "reminder_start"}:
        if not re.fullmatch(r"[0-9]{1,12}", effect):
            raise ValueError("업무 구분 또는 시작일을 확인하세요.")
        number = int(effect)
        if kind == "category":
            # Editing a rule whose category was archived since keeps that category; only a new choice must be usable.
            kept = db.execute("SELECT 1 FROM work_habits WHERE id=? AND category_id=?", (habit_id, number)).fetchone() \
                if habit_id is not None else None
            category_id = number if kept else _category(db, number)["id"]
        elif number > 366:
            raise ValueError("알림 시작일은 0–366일 사이로 입력하세요.")
        effect = str(number)
    elif kind == "split" and effect not in {"combine", "separate"}:
        raise ValueError("업무 분리 방법을 선택하세요.")
    elif kind == "default_clock":
        try:
            if time.fromisoformat(effect).isoformat(timespec="minutes") != effect:
                raise ValueError
        except ValueError:
            raise ValueError("기본 시각을 HH:MM으로 입력하세요.") from None
    revision = 1
    if habit_id is None:
        priority = 0 if priority is None else priority
        enabled = enabled is None or enabled
        _refuse_overlap(db, kind, match_text, effect, priority, enabled, None)
        habit_id = db.execute("""INSERT INTO work_habits(kind,match_text,effect,priority,enabled,revision,category_id)
            VALUES (?,?,?,?,?,?,?)""", (kind, match_text, effect, priority, int(bool(enabled)), revision, category_id)).lastrowid
    else:
        row = db.execute("SELECT revision,priority,enabled FROM work_habits WHERE id=?", (habit_id,)).fetchone()
        if not row or row["revision"] != expected_revision:
            raise ValueError("습관이 변경되었습니다. 다시 선택하세요.")
        revision = row["revision"] + 1
        priority = row["priority"] if priority is None else priority
        enabled = row["enabled"] if enabled is None else enabled
        _refuse_overlap(db, kind, match_text, effect, priority, enabled, habit_id)
        db.execute("""UPDATE work_habits SET kind=?,match_text=?,effect=?,priority=?,enabled=?,revision=?,category_id=?
            WHERE id=?""", (kind, match_text, effect, priority, int(bool(enabled)), revision, category_id, habit_id))
    db.execute("INSERT INTO work_habit_history VALUES (?,?,?,?,?,?,?,?)", (
        habit_id, revision, kind, match_text, effect, priority, int(bool(enabled)), datetime.now(timezone.utc).isoformat(),
    ))
    return habit_id



def habit_effect_text(row, category_names):
    """The effect of a saved habit as a short Korean phrase (shared by the settings list and the AI tools)."""
    kind, effect = row["kind"], row["effect"]
    if kind == "category":
        return f"분류 {category_names.get(effect, '보관한 구분')}"
    if kind == "reminder_start":
        return f"알림을 마감 {effect}일 전부터"
    if kind == "default_clock":
        return f"기본 알림 시각 {effect}"
    return {"combine": "한 업무로 묶기", "separate": "업무를 나누기"}.get(effect, effect)


def apply_habit_changes_in_transaction(db, add=(), update=(), disable=(), *, actor):
    """Several habit changes as one unit (an AI tool call): all validated by ``save_habit_in_transaction`` and logged for
    ``actor`` so one batch can undo them.  ``add`` items are {kind, match_text, effect, priority}; ``update`` items
    {id, match_text?, effect?, priority?, enabled?}; ``disable`` habit ids.  Returns a summary per change."""
    from .command_store import habit_change_before, record_habit_change

    ensure_workspace_metadata(db)
    outcome = {"added": [], "updated": [], "disabled": []}
    touched = {}

    def remember(habit_id):
        touched.setdefault(habit_id, habit_change_before(db, habit_id))

    def current(habit_id):
        row = db.execute("SELECT * FROM work_habits WHERE id=?", (habit_id,)).fetchone()
        if row is None:
            known = ", ".join(str(r[0]) for r in db.execute("SELECT id FROM work_habits ORDER BY id")) or "없음"
            raise ValueError(f"습관 #{habit_id}{josa(habit_id, '을/를')} 찾을 수 없습니다. list_habits의 id를 확인하세요(있는 id: {known}).")
        return row

    for item in disable:
        row = current(item)
        if not row["enabled"]:
            raise ValueError(f"습관 #{item}{josa(item, '은/는')} 이미 사용하지 않는 상태입니다.")
        remember(item)
        disable_habit_in_transaction(db, item, row["revision"])
        outcome["disabled"].append(item)
    for item in update:
        row = current(item["id"])
        if row["kind"] not in OFFERED_HABIT_KINDS and any(key in item for key in ("effect", "match_text")):
            raise ValueError(f"습관 #{item['id']}{josa(item['id'], '은/는')} 더 이상 쓰지 않는 '{LEGACY_HABIT_LABEL}' 종류라 사용 중지(disable)만 할 수 있습니다.")
        remember(item["id"])
        save_habit_in_transaction(db, row["kind"], item.get("match_text", row["match_text"]),
                                  item.get("effect", row["effect"]), priority=item.get("priority"),
                                  habit_id=item["id"], expected_revision=row["revision"], enabled=item.get("enabled"))
        outcome["updated"].append(item["id"])
    for item in add:
        if item["kind"] not in OFFERED_HABIT_KINDS:
            raise ValueError("습관 종류는 category, reminder_start, default_clock 중 하나여야 합니다.")
        habit_id = save_habit_in_transaction(db, item["kind"], item["match_text"], item["effect"], priority=item.get("priority"))
        touched.setdefault(habit_id, None)
        outcome["added"].append(habit_id)
    outcome["changed"] = False
    for habit_id, before in touched.items():
        outcome["changed"] |= record_habit_change(db, habit_id, before, actor) is not None
    return outcome


def restore_habit_in_transaction(db, habit_id, snapshot, expected_revision):
    if snapshot is None:
        return disable_habit_in_transaction(db, habit_id, expected_revision)
    return save_habit_in_transaction(db, snapshot["kind"], snapshot["match_text"], snapshot["effect"],
                                    priority=snapshot["priority"], enabled=bool(snapshot["enabled"]),
                                    habit_id=habit_id, expected_revision=expected_revision)


class WorkspaceMetadata(HabitLearning):
    def initialize_metadata(self):
        if not has_workspace_metadata(self._connection):
            if self._connection.in_transaction:
                ensure_workspace_metadata(self._connection)
            else:
                with self._write() as db:
                    ensure_workspace_metadata(db)

    def categories(self, *, include_archived=False):
        self.initialize_metadata()
        return [dict(row) for row in self._connection.execute(
            "SELECT * FROM work_categories WHERE archived=0 OR ? ORDER BY sort_order,id", (include_archived,),
        )]

    def save_category(self, name, color=None, *, category_id=None, sort_order=None, show_calendar=None,
                      show_board=None, notification=None):
        with self._write() as db:
            return save_category_in_transaction(db, name, color, category_id=category_id, sort_order=sort_order,
                                                show_calendar=show_calendar, show_board=show_board,
                                                notification=notification)

    def restore_category(self, category_id):
        with self._write() as db:
            ensure_workspace_metadata(db)
            return db.execute("UPDATE work_categories SET archived=0 WHERE id=? AND archived=1", (category_id,)).rowcount == 1

    def delete_category(self, category_id, *, archive=False):
        with self._write() as db:
            ensure_workspace_metadata(db)
            if archive:
                return db.execute("UPDATE work_categories SET archived=1 WHERE id=? AND archived=0",
                                  (category_id,)).rowcount == 1
            return delete_category_in_transaction(db, category_id)

    def assign_category(self, task_id, category_id):
        with self._write() as db:
            set_task_category(db, task_id, category_id)

    def move_category_tasks(self, source_id, target_id):
        if source_id == target_id:
            raise ValueError("다른 업무 구분을 선택하세요.")
        with self._write() as db:
            return move_category_tasks_in_transaction(db, source_id, target_id)

    def category_usage(self):
        """{category id: (open tasks, all tasks)}"""
        return category_usage(self._connection)

    def replace_categories(self, names, renames=(), *, actor):
        with self._write() as db:
            return replace_categories_in_transaction(db, names, renames, actor=actor)

    def category_task_count(self, category_id):
        if not has_workspace_metadata(self._connection):
            return 0
        return self._connection.execute("SELECT COUNT(*) FROM work_category_tasks WHERE category_id=?",
                                        (category_id,)).fetchone()[0]

    def work_group_for_source(self, source_id):
        groups = self.work_groups_for_source(source_id)
        return groups[0] if len(groups) == 1 else None

    def work_groups_for_source(self, source_id):
        if not has_workspace_metadata(self._connection):
            return []
        return [row[0] for row in self._connection.execute(
            "SELECT DISTINCT group_id FROM work_group_sources WHERE request_id=? ORDER BY group_id", (source_id,),
        )]

    def work_group(self, group_id):
        if not has_workspace_metadata(self._connection):
            return None
        db = self._connection
        group = db.execute("SELECT * FROM work_groups WHERE id=?", (group_id,)).fetchone()
        if not group:
            return None
        tasks = [dict(row) for row in db.execute("""SELECT t.id,t.title,d.due_date AS due,
            CASE WHEN x.task_id IS NOT NULL OR a.annual_cancellation=1 THEN '취소' WHEN a.task_id IS NOT NULL THEN '보관'
            WHEN t.completed_at IS NOT NULL THEN '끝남' ELSE COALESCE(b.state,'할 일') END AS status
            FROM task_work_groups g JOIN tasks t ON t.id=g.task_id LEFT JOIN task_board b ON b.task_id=t.id
            LEFT JOIN task_deadlines d ON d.task_id=t.id LEFT JOIN workspace_cancelled x ON x.task_id=t.id
            LEFT JOIN task_archive a ON a.task_id=t.id
            WHERE g.group_id=? ORDER BY t.id""", (group_id,))]
        done = sum(row["status"] == "끝남" for row in tasks)
        cancelled = sum(row["status"] == "취소" for row in tasks)
        archived = sum(row["status"] == "보관" for row in tasks)
        opened = len(tasks) - done - cancelled - archived
        sources = [row[0] for row in db.execute("""SELECT DISTINCT g.request_id FROM work_group_sources g
            WHERE g.group_id=? AND NOT EXISTS (SELECT 1 FROM ai_deleted_sources d WHERE d.request_id=g.request_id)
            ORDER BY g.request_id""", (group_id,))]
        state = ("진행 중" if opened else "끝남" if done else "취소" if cancelled else "보관" if archived else "등록 전")
        return {**dict(group), "tasks": tasks, "sources": sources, "state": state, "progress": (done, opened, cancelled),
                "archived": archived}

    def work_group_progress(self):
        if not has_workspace_metadata(self._connection):
            return {}
        return {group: (done, count - cancelled - archived, cancelled)
                for group, done, count, cancelled, archived in self._connection.execute(
            """SELECT g.group_id,SUM(t.completed_at IS NOT NULL AND a.task_id IS NULL),
                COUNT(*),SUM(x.task_id IS NOT NULL OR COALESCE(a.annual_cancellation,0)=1),
                SUM(a.task_id IS NOT NULL AND x.task_id IS NULL AND a.annual_cancellation=0)
                FROM task_work_groups g JOIN tasks t ON t.id=g.task_id
                LEFT JOIN task_archive a ON a.task_id=t.id
                LEFT JOIN workspace_cancelled x ON x.task_id=t.id GROUP BY g.group_id""",
        )}

    def work_group_archived(self):
        """Archived (not cancelled) task counts per group; the progress counts leave them out."""
        if not has_workspace_metadata(self._connection):
            return {}
        return dict(self._connection.execute(
            """SELECT g.group_id,COUNT(*) FROM task_work_groups g JOIN task_archive a ON a.task_id=g.task_id
                LEFT JOIN workspace_cancelled x ON x.task_id=g.task_id
                WHERE x.task_id IS NULL AND a.annual_cancellation=0 GROUP BY g.group_id"""))

    def work_habits(self):
        self.initialize_metadata()
        return [dict(row) for row in self._connection.execute("SELECT * FROM work_habits ORDER BY id")]

    def habits_for(self, material):
        return _habits(self._connection, material)

    def habit_plan(self, material):
        return habit_plan(self._connection, material)

    def apply_habit_changes(self, add=(), update=(), disable=(), *, actor):
        with self._write() as db:
            return apply_habit_changes_in_transaction(db, add, update, disable, actor=actor)

    def save_habit(self, kind, match_text, effect, *, priority=None, habit_id=None, expected_revision=None, enabled=None):
        with self._write() as db:
            return save_habit_in_transaction(db, kind, match_text, effect, priority=priority, habit_id=habit_id,
                                             expected_revision=expected_revision, enabled=enabled)

    def undo_habit(self, habit_id, expected_revision):
        """One step back to the state before the latest change. A habit just created is cancelled (stopped);
        pressing again right after an undo is refused instead of flipping between the same two states."""
        def fetch(revision):
            return self._connection.execute("SELECT * FROM work_habit_history WHERE habit_id=? AND revision=?",
                                            (habit_id, revision)).fetchone()

        if expected_revision == 1:
            with self._write() as db:
                return disable_habit_in_transaction(db, habit_id, expected_revision)
        row = fetch(expected_revision - 1)
        if not row:
            raise ValueError("돌아갈 이전 습관 기록이 없습니다.")
        before, current = fetch(expected_revision - 2), fetch(expected_revision)
        fields = ("kind", "match_text", "effect", "priority", "enabled")
        if (before and current and all(before[key] == current[key] for key in fields)
                and any(row[key] != current[key] for key in fields)):
            raise ValueError("직전 변경을 이미 되돌렸습니다. 더 이전 상태는 습관 편집에서 직접 고치세요.")
        return self.save_habit(row["kind"], row["match_text"], row["effect"], priority=row["priority"],
                               enabled=bool(row["enabled"]), habit_id=habit_id, expected_revision=expected_revision)
