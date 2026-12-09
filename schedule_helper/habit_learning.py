"""Durable, user-reviewed suggestions from repeated task corrections."""
from collections import Counter
import re

from .workspace_settings import settings_table

_TABLES = {
    "work_habit_corrections": """CREATE TABLE work_habit_corrections(
        task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE, kind TEXT NOT NULL,
        match_text TEXT NOT NULL, effect TEXT NOT NULL, PRIMARY KEY(task_id,kind))""",
    "work_task_split_preferences": """CREATE TABLE work_task_split_preferences(
        task_id INTEGER PRIMARY KEY REFERENCES tasks(id) ON DELETE CASCADE,
        preference TEXT NOT NULL CHECK(preference IN ('combine','separate')))""",
    "work_habit_learning_reviews": """CREATE TABLE work_habit_learning_reviews(
        id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, match_text TEXT NOT NULL, effect TEXT NOT NULL,
        observations INTEGER NOT NULL, state TEXT NOT NULL CHECK(state IN ('pending','accepted','dismissed','stale')),
        revision INTEGER NOT NULL DEFAULT 1, habit_id INTEGER REFERENCES work_habits(id), habit_revision INTEGER,
        UNIQUE(kind,match_text,effect))""",
}
# 업무 분리 (split) belonged to the removed AI analysis: it is no longer learned or suggested (old rows stay readable).
_KEYS = {"habit_start_days": "reminder_start", "habit_clock": "default_clock"}


def has_habit_learning(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='work_habit_corrections'").fetchone() is not None


def ensure_habit_learning(db):
    if has_habit_learning(db):
        return
    for sql in _TABLES.values():
        db.execute(sql)
    db.execute("""INSERT OR IGNORE INTO work_habit_corrections
        SELECT e.task_id,'category',e.title,CAST(e.category_id AS TEXT)
        FROM work_habit_edits e JOIN tasks t ON t.id=e.task_id AND t.title=e.title
        JOIN work_category_tasks k ON k.task_id=e.task_id AND k.category_id=e.category_id""")
    db.execute("""INSERT OR IGNORE INTO work_habit_learning_reviews(kind,match_text,effect,observations,state)
        SELECT 'category',title,CAST(category_id AS TEXT),0,'dismissed' FROM work_habit_suggestion_decisions""")


def validate_habit_learning(db):
    objects = dict(db.execute("SELECT name,type FROM sqlite_master"))
    if _TABLES.keys() & objects.keys() and any(objects.get(name) != "table" for name in _TABLES):
        raise ValueError("업무 습관의 교정 기록 구조를 확인할 수 없습니다.")


def _split(db, task_id):
    row = db.execute("SELECT preference FROM work_task_split_preferences WHERE task_id=?", (task_id,)).fetchone()
    return row[0] if row else None


def _value(db, task_id, kind):
    if kind == "category":
        row = db.execute("""SELECT c.id FROM work_category_tasks k JOIN work_categories c ON c.id=k.category_id
            WHERE k.task_id=? AND c.archived=0""", (task_id,)).fetchone()
        return str(row[0]) if row else None
    if kind == "split":
        return _split(db, task_id)
    row = db.execute("SELECT start_days,clock FROM work_habit_task_defaults WHERE task_id=?", (task_id,)).fetchone()
    return str(row[0]) if row and kind == "reminder_start" and row[0] is not None else (
        row[1] if row and kind == "default_clock" else None
    )


def _record(db, task_id, title, kind, effect):
    if effect is None:
        db.execute("DELETE FROM work_habit_corrections WHERE task_id=? AND kind=?", (task_id, kind))
    else:
        db.execute("""INSERT INTO work_habit_corrections VALUES (?,?,?,?) ON CONFLICT(task_id,kind)
            DO UPDATE SET match_text=excluded.match_text,effect=excluded.effect""", (task_id, kind, title, effect))


def _eligible(db):
    proposal = {(kind, phrase, effect): count for kind, phrase, effect, count in db.execute("""
        SELECT e.kind,e.match_text,e.effect,COUNT(*) FROM work_habit_corrections e
        JOIN tasks t ON t.id=e.task_id AND t.title=e.match_text
        LEFT JOIN work_category_tasks k ON k.task_id=t.id
        LEFT JOIN work_categories c ON c.id=k.category_id AND c.archived=0
        LEFT JOIN work_habit_task_defaults d ON d.task_id=t.id
        LEFT JOIN work_task_split_preferences s ON s.task_id=t.id
        WHERE e.kind<>'split' AND NOT EXISTS (SELECT 1 FROM workspace_cancelled c WHERE c.task_id=t.id)
          AND NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=t.id AND a.annual_cancellation=1)
          AND e.effect=CASE e.kind WHEN 'category' THEN CAST(c.id AS TEXT)
            WHEN 'reminder_start' THEN CAST(d.start_days AS TEXT) WHEN 'default_clock' THEN d.clock
            WHEN 'split' THEN s.preference END
        GROUP BY e.kind,e.match_text,e.effect HAVING COUNT(*)>=3
    """)}
    # Competing corrections in the same scope require a manually authored rule.
    scopes = Counter(key[:2] for key in proposal)
    return {key: count for key, count in proposal.items() if scopes[key[:2]] == 1}


def _refresh(db):
    eligible = _eligible(db)
    for key, count in eligible.items():
        db.execute("""INSERT INTO work_habit_learning_reviews(kind,match_text,effect,observations,state)
            VALUES (?,?,?,?,'pending') ON CONFLICT(kind,match_text,effect) DO UPDATE SET
            observations=excluded.observations,state='pending',revision=revision+1
            WHERE work_habit_learning_reviews.state IN ('pending','stale') AND
                (work_habit_learning_reviews.observations<>excluded.observations OR work_habit_learning_reviews.state='stale')""", (*key, count))
    for ident, kind, phrase, effect in db.execute(
        "SELECT id,kind,match_text,effect FROM work_habit_learning_reviews WHERE state='pending'"
    ).fetchall():
        if (kind, phrase, effect) not in eligible:
            db.execute("UPDATE work_habit_learning_reviews SET state='stale',revision=revision+1 WHERE id=?", (ident,))


def record_task_habit_corrections(db, task_id, title, previous, category, submitted):
    from .workspace_metadata import ensure_workspace_metadata

    changes = {key: submitted[key] for key in _KEYS if key in submitted}
    if not changes and previous.get("category") == category:
        return
    ensure_workspace_metadata(db)
    ensure_habit_learning(db)
    if previous.get("category") != category:
        _record(db, task_id, title, "category", _value(db, task_id, "category"))
    days = changes.get("habit_start_days", previous.get("habit_start_days"))
    clock = changes.get("habit_clock", previous.get("habit_clock"))
    split = changes.get("habit_split", _split(db, task_id))
    if days is not None and (type(days) is not int or not 0 <= days <= 366):
        raise ValueError("습관 알림 시작일은 0–366일로 입력하세요.")
    if clock is not None and (not isinstance(clock, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", clock)):
        raise ValueError("습관 기본 시각을 HH:MM으로 입력하세요.")
    if split not in (None, "combine", "separate"):
        raise ValueError("업무 분리 기준을 확인하세요.")
    if "habit_start_days" in changes or "habit_clock" in changes:
        db.execute("DELETE FROM work_habit_task_defaults WHERE task_id=?", (task_id,))
        if days is not None or clock is not None:
            db.execute("INSERT INTO work_habit_task_defaults VALUES (?,?,?)", (task_id, days, clock))
    if "habit_split" in changes:
        db.execute("DELETE FROM work_task_split_preferences WHERE task_id=?", (task_id,))
        if split:
            db.execute("INSERT INTO work_task_split_preferences VALUES (?,?)", (task_id, split))
    values = {"habit_start_days": str(days) if days is not None else None, "habit_clock": clock, "habit_split": split}
    for field, kind in _KEYS.items():
        if field in changes and previous.get(field) != changes[field]:
            _record(db, task_id, title, kind, values[field])
    setting = settings_table(db)
    if db.execute(f"SELECT 1 FROM {setting} WHERE key='rule_auto_learning' AND value='1'").fetchone():
        _refresh(db)


class HabitLearning:
    def refresh_habit_suggestions(self):
        from .workspace_metadata import ensure_workspace_metadata

        with self._write() as db:
            ensure_workspace_metadata(db)
            ensure_habit_learning(db)
            _refresh(db)

    def habit_suggestions(self, *, include_resolved=False):
        if not has_habit_learning(self._connection):
            return []
        return [dict(row) for row in self._connection.execute("""SELECT * FROM work_habit_learning_reviews
            WHERE state IN ('pending','accepted') AND (state='pending' OR ?) ORDER BY id""", (include_resolved,))]

    def accept_habit_suggestion(self, suggestion_id, revision):
        from .workspace_metadata import save_habit_in_transaction

        with self._write() as db:
            row = db.execute("SELECT * FROM work_habit_learning_reviews WHERE id=?", (suggestion_id,)).fetchone()
            if not row or row["state"] == "accepted":
                return None
            key = (row["kind"], row["match_text"], row["effect"])
            if row["state"] != "pending" or row["revision"] != revision or _eligible(db).get(key) != row["observations"]:
                raise ValueError("반복 수정 근거가 변경되었습니다. 제안을 다시 검토하세요.")
            existing = db.execute("SELECT id,revision FROM work_habits WHERE kind=? AND match_text=? AND effect=? AND enabled=1",
                                  key).fetchone()
            if existing:
                raise ValueError("같은 업무 습관을 이미 사용하고 있습니다.")
            habit_id = save_habit_in_transaction(db, *key)
            db.execute("""UPDATE work_habit_learning_reviews SET state='accepted',revision=revision+1,habit_id=?,habit_revision=1
                WHERE id=?""", (habit_id, suggestion_id))
            return habit_id

    def dismiss_habit_suggestion(self, suggestion_id, revision):
        with self._write() as db:
            return db.execute("""UPDATE work_habit_learning_reviews SET state='dismissed',revision=revision+1
                WHERE id=? AND revision=? AND state='pending'""", (suggestion_id, revision)).rowcount == 1

    def undo_habit_suggestion(self, suggestion_id, revision):
        from .workspace_metadata import disable_habit_in_transaction

        with self._write() as db:
            row = db.execute("SELECT * FROM work_habit_learning_reviews WHERE id=?", (suggestion_id,)).fetchone()
            if not row or row["revision"] != revision or row["state"] != "accepted":
                raise ValueError("제안의 승인 상태가 변경되었습니다.")
            disable_habit_in_transaction(db, row["habit_id"], row["habit_revision"])
            db.execute("""UPDATE work_habit_learning_reviews SET state='pending',revision=revision+1,
                habit_id=NULL,habit_revision=NULL WHERE id=?""", (suggestion_id,))
            _refresh(db)
            return True
