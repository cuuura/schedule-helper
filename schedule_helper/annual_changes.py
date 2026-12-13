"""Change-log support for 업무일지 observations (``annual_observations``) written by the AI tool ``add_annual_observations``.

The table has no integer id, so the SQLite ``rowid`` is the entity id of the ``annual_observation`` change kind.  An
observation is never deleted by a tool: undoing an addition removes the row again, undoing an anchor update puts the old
기준 학사일정 back.
"""
from __future__ import annotations

_FIELDS = ("title", "category", "observed", "anchor")
_STALE = "이후 변경이 있어 되돌릴 수 없습니다. 더 최근 변경을 먼저 되돌리세요."


def snapshot(db, rowid):
    """The stored state of one observation (title, category, observed, anchor); None when it does not exist."""
    row = db.execute("SELECT title,category,observed,anchor FROM annual_observations WHERE rowid=?", (rowid,)).fetchone()
    return None if row is None else dict(zip(_FIELDS, tuple(row)))


def record_change(db, rowid, before, actor):
    """Log one observation change (added or anchor updated) so a batch can undo it."""
    from .command_store import _ensure, _json, _stamp

    _ensure(db)
    after = snapshot(db, rowid)
    if before == after:
        return None
    transaction = db.execute("INSERT INTO change_transactions(actor,occurred_utc) VALUES (?,?)", (actor, _stamp())).lastrowid
    db.execute("INSERT INTO change_log VALUES (?,0,'annual_observation',?,NULL,?,?,1)",
               (transaction, rowid, _json(before), _json(after)))
    return transaction


def restore(db, key, before, after):
    """Undo one logged change of observation ``key`` (the caller checked that it still is as ``after`` says)."""
    if before is None:
        if after is not None:
            db.execute("DELETE FROM annual_observations WHERE rowid=? AND title=? AND category=? AND observed=?",
                       (key, after["title"], after["category"], after["observed"]))
    elif after is None:
        if db.execute("SELECT 1 FROM annual_observations WHERE rowid=? OR (title=? AND category=? AND observed=?)",
                      (key, before["title"], before["category"], before["observed"])).fetchone():
            raise ValueError(_STALE)
        db.execute("INSERT INTO annual_observations(rowid,title,category,observed,anchor) VALUES (?,?,?,?,?)",
                   (key, *(before[field] for field in _FIELDS)))
    else:
        db.execute("UPDATE annual_observations SET anchor=? WHERE rowid=?", (before["anchor"], key))
