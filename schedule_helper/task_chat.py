"""A selected task and a user confirmation are authoritative for chat updates."""

from datetime import date, datetime, timedelta, timezone
import re
from uuid import uuid4

from .command_intent import explicitly_completed

from .workspace_settings import settings_table
from .waiting import close_waiting

CONTEXT_TURNS = 6
CONTEXT_CHARS = 2400
_DATE_IN_QUESTION = re.compile(r"(?<!\d)([0-9]{4})\s*[-./년]\s*([0-9]{1,2})\s*[-./월]\s*([0-9]{1,2})\s*일?(?!\d)")


def _stamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _mentioned_dates(question):
    for match in _DATE_IN_QUESTION.finditer(question):
        try:
            yield date(*map(int, match.groups())).isoformat()
        except ValueError:
            continue


def requested_deadlines(question, existing_due):
    explicit = tuple(_mentioned_dates(question))
    if explicit or not existing_due:
        return explicit
    # Resolve the short form shown in the dashboard mockup against the selected deadline.
    if re.search(r"다음|지난|이번|내년|올해|[0-9]\s*(?:월|년|[./-])", question):
        return ()
    match = re.search(r"(?:마감(?:일)?|기한)(?:을|를|은|는)?\s*([0-9]{1,2})일(?:로|까지)(?:\s|$)", question)
    if not match:
        return ()
    try:
        return (date.fromisoformat(existing_due).replace(day=int(match[1])).isoformat(),)
    except ValueError:
        return ()


_SHIFT = re.compile(r"(?P<n>[0-9]{1,3}|하루|이틀|사흘|나흘|일주일)\s*(?:일\s*)?(?:만\s*)?"
                    r"(?P<way>미뤄|미루|연기|뒤로|늦춰|늦추|앞당겨|당겨|앞으로)")
_SHIFT_WORDS = {"하루": 1, "이틀": 2, "사흘": 3, "나흘": 4, "일주일": 7}


def requested_days(question, existing_due, reference=None):
    """Every day the user's sentence names: full dates, 12월 18일, 12/18, 내일, 다음 주 수요일 and N일 미뤄/앞당겨.

    Relative and year-less dates are computed by the application from the reference day (``relative_dates``), so a
    model's date is only ever compared with them, never trusted. Shifts count from the task's current deadline.
    """
    from .planning import today
    from .relative_dates import mentions

    reference = reference or today()
    days = list(requested_deadlines(question, existing_due))
    for _, day in mentions(question, reference):
        if day is not None:
            days.append(day.isoformat())
            if day < reference:  # 1월 5일 said in December means next January
                try:
                    days.append(day.replace(year=day.year + 1).isoformat())
                except ValueError:
                    pass
    base = None
    if existing_due:
        try:
            base = date.fromisoformat(existing_due)
        except ValueError:
            pass
    for match in _SHIFT.finditer(question) if base else ():
        count = _SHIFT_WORDS.get(match["n"]) or int(match["n"])
        sign = -1 if match["way"] in ("앞당겨", "당겨", "앞으로") else 1
        days.append((base + timedelta(days=sign * count)).isoformat())
    return tuple(dict.fromkeys(days))


def _target(connection, task_id):
    return connection.execute("""
        SELECT t.id,t.title,t.completed_at,d.due_date,ti.instance
        FROM tasks t JOIN task_instances ti ON ti.task_id=t.id
        LEFT JOIN task_deadlines d ON d.task_id=t.id
        WHERE t.id=? AND NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=t.id)
        """, (task_id,)).fetchone()


def _session_key(target):
    return f"task_chat_session/{target['id']}/{target['instance']}"


def _current_session(connection, target):
    key = _session_key(target)
    row = connection.execute(
        f"SELECT value FROM {settings_table(connection)} WHERE key IN (?,'chat_session') "
        "ORDER BY CASE key WHEN ? THEN 0 ELSE 1 END LIMIT 1", (key, key),
    ).fetchone()
    return row[0] if row else "initial"


def _context(connection, target, session):
    rows = connection.execute(
        "SELECT question,answer FROM workspace_chat WHERE task_id=? AND instance=? AND session=? "
        "AND state IN ('answered','review','applied','undone') AND answer IS NOT NULL "
        "ORDER BY id DESC LIMIT ?", (target["id"], target["instance"], session, CONTEXT_TURNS),
    )
    remaining = CONTEXT_CHARS
    bounded = []
    for row in rows:
        if remaining < 24:
            break
        question = " ".join(row["question"].split())[:min(240, remaining // 2)]
        answer = " ".join(row["answer"].split())[:min(280, remaining - len(question))]
        remaining -= len(question) + len(answer)
        bounded.append(dict(question=question, answer=answer))
    return list(reversed(bounded))


class TaskChatStore:
    def start_task_chat(self, task_id, question):
        if not isinstance(question, str) or not question.strip() or len(question) > 4000 or "\0" in question:
            raise ValueError("대화 요청을 4,000자 이내로 입력하세요.")
        try:
            question.encode("utf-8")
        except UnicodeError:
            raise ValueError("대화 요청의 문자를 확인하세요.") from None
        with self._write() as connection:
            # Older task records can predate the instance trigger.
            connection.execute(
                "INSERT OR IGNORE INTO task_instances(task_id,instance) SELECT id,hex(randomblob(16)) FROM tasks WHERE id=?",
                (task_id,),
            )
            target = _target(connection, task_id)
            if target is None or target["completed_at"] is not None:
                raise ValueError("현재 진행 중인 업무를 선택하세요.")
            session = _current_session(connection, target)
            context = _context(connection, target, session)
            cursor = connection.execute("""
                INSERT INTO workspace_chat(task_id,title,original_due,question,state,instance,session)
                VALUES (?,?,?,?,'pending',?,?)
                """, (task_id, target["title"], target["due_date"], question, target["instance"], session))
            return dict(id=cursor.lastrowid, task_id=task_id, title=target["title"], due_date=target["due_date"],
                        question=question, context=context)

    def new_task_chat(self, task_id):
        with self._write() as connection:
            target = _target(connection, task_id)
            if target is None:
                raise ValueError("대화할 업무를 선택하세요.")
            current = _current_session(connection, target)
            connection.execute(
                "UPDATE workspace_chat SET state='dismissed' WHERE task_id=? AND instance=? "
                "AND session=? AND state IN ('pending','review')", (task_id, target["instance"], current),
            )
            connection.execute(f"INSERT OR REPLACE INTO {settings_table(connection)}(key,value) VALUES (?,?)",
                               (_session_key(target), uuid4().hex))

    def current_task_chat_rows(self, task_id, *, limit=20):
        target = _target(self._connection, task_id)
        if target is None:
            return []
        return [dict(row) for row in self._connection.execute(
            "SELECT * FROM workspace_chat WHERE task_id=? AND instance=? AND session=? ORDER BY id DESC LIMIT ?",
            (task_id, target["instance"], _current_session(self._connection, target), max(1, min(limit, 50))),
        )]

    def shared_chat_rows(self, limit=30):
        """One local timeline, including prior desktop sessions for extant tasks."""
        return [dict(row) for row in self._connection.execute("""
            SELECT c.* FROM workspace_chat c JOIN task_instances ti
              ON ti.task_id=c.task_id AND ti.instance=c.instance
            WHERE NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=c.task_id)
            ORDER BY c.id DESC LIMIT ?
        """, (max(1, min(limit, 200)),))]

    def pending_chat_review(self, task_id, request_id=None):
        row = self._connection.execute("""
            SELECT c.* FROM workspace_chat c JOIN task_instances ti
              ON ti.task_id=c.task_id AND ti.instance=c.instance
            WHERE c.task_id=? AND c.state='review' AND (? IS NULL OR c.id=?)
              AND NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=c.task_id)
            ORDER BY c.id DESC LIMIT 1
        """, (task_id, request_id, request_id)).fetchone()
        return dict(row) if row else None

    def task_chat_rows(self, task_id=None, *, limit=50):
        if type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError("대화 기록 표시 범위를 확인하세요.")
        return [dict(row) for row in self._connection.execute(
            "SELECT * FROM workspace_chat WHERE (? IS NULL OR "
            "(task_id=? AND instance=(SELECT instance FROM task_instances WHERE task_id=workspace_chat.task_id))) "
            "ORDER BY id DESC LIMIT ?",
            (task_id, task_id, limit),
        )]

    def finish_task_chat_without_response(self, chat_id, description):
        if not isinstance(description, str) or not description.strip() or "\0" in description or len(description) > 1000:
            raise ValueError("대화 결과 설명을 확인하세요.")
        return self._connection.execute(
            "UPDATE workspace_chat SET answer=?,action='NONE',state='dismissed' WHERE id=? AND state='pending'",
            (description, chat_id),
        ).rowcount == 1

    def save_task_chat(self, chat_id, proposal):
        from .claude import parse_task_update

        analysis = parse_task_update(proposal)
        action, day, answer = analysis["action"], analysis["date"], analysis["answer"]
        with self._write() as connection:
            row = connection.execute("SELECT question,original_due FROM workspace_chat WHERE id=? AND state='pending'", (chat_id,)).fetchone()
            if row is None:
                return False
            if action == "DEADLINE" and day not in requested_deadlines(row["question"], row["original_due"]):
                # A date supplied only by the model cannot become actionable.
                action, day, answer = "NONE", None, "요청에 변경할 마감일을 연도와 함께 적어 주세요."
            if action == "COMPLETE" and not explicitly_completed(row["question"]):
                action, day, answer = "NONE", None, "완료 상태는 명시적으로 요청하거나 완료했다고 알려 주세요."
            connection.execute(
                "UPDATE workspace_chat SET answer=?,action=?,new_due=?,state=? WHERE id=?",
                (answer, action, day, "answered" if action == "NONE" else "review", chat_id),
            )
            return True

    def review_task_chat(self, chat_id, *, approve, expected_action=None, expected_date=None):
        """Apply only an explicitly confirmed action with the original target intact."""
        if not isinstance(approve, bool):
            raise ValueError("업무 변경의 승인 여부를 확인하세요.")
        with self._write() as connection:
            chat = connection.execute("SELECT * FROM workspace_chat WHERE id=? AND state='review'", (chat_id,)).fetchone()
            if chat is None:
                return False
            if not approve:
                connection.execute("UPDATE workspace_chat SET state='dismissed' WHERE id=?", (chat_id,))
                return True
            action = chat["action"]
            day = chat["new_due"]
            if (action, day) != (expected_action, expected_date) or action not in ("COMPLETE", "DEADLINE"):
                raise ValueError("확인한 변경 내용이 일치하지 않습니다.")
            target = _target(connection, chat["task_id"])
            if (target is None or target["completed_at"] is not None
                or (target["instance"], target["title"], target["due_date"])
                != (chat["instance"], chat["title"], chat["original_due"])):
                raise ValueError("대상 업무가 변경되었습니다. 현재 상태를 확인하세요.")
            now = _stamp()
            if action == "COMPLETE":
                if not explicitly_completed(chat["question"]):
                    raise ValueError("요청에서 명시한 완료를 확인할 수 없습니다.")
                connection.execute("UPDATE tasks SET completed_at=? WHERE id=?", (now, chat["task_id"]))
                close_waiting(connection, chat["task_id"])
                event = "대화에서 완료 확인"
            else:
                if day not in requested_deadlines(chat["question"], chat["original_due"]):
                    raise ValueError("요청에서 마감일을 확인할 수 없습니다.")
                connection.execute(
                    "INSERT OR REPLACE INTO task_deadlines(task_id,due_date) VALUES (?,?)", (chat["task_id"], day)
                )
                event = "대화에서 마감일 변경 확인"
            connection.execute("UPDATE workspace_chat SET state='applied',applied_at=? WHERE id=?", (now, chat_id))
            connection.execute(
                "INSERT INTO task_history(task_id,title,event,at_utc) VALUES (?,?,?,?)",
                (chat["task_id"], chat["title"], event, now),
            )
            return True

    def last_task_chat_update(self, task_id):
        target = _target(self._connection, task_id)
        if target is None:
            return None
        row = self._connection.execute(
            "SELECT * FROM workspace_chat WHERE task_id=? AND instance=? AND state='applied' "
            "ORDER BY applied_at DESC,id DESC LIMIT 1", (task_id, target["instance"]),
        ).fetchone()
        return dict(row) if row else None

    def undo_task_chat(self, chat_id, *, expected_action, expected_date):
        with self._write() as connection:
            chat = connection.execute("SELECT * FROM workspace_chat WHERE id=? AND state='applied'", (chat_id,)).fetchone()
            if chat is None:
                return False
            action, new_due = chat["action"], chat["new_due"]
            if (action, new_due) != (expected_action, expected_date) or action not in ("COMPLETE", "DEADLINE"):
                raise ValueError("취소할 변경 내용이 일치하지 않습니다.")
            target = _target(connection, chat["task_id"])
            if target is None or (target["instance"], target["title"]) != (chat["instance"], chat["title"]):
                raise ValueError("대상 업무가 변경되어 되돌릴 수 없습니다.")
            original = chat["original_due"]
            newer = connection.execute("""
                SELECT 1 FROM task_history WHERE task_id=? AND id >
                    (SELECT MAX(id) FROM task_history WHERE task_id=? AND at_utc=? AND event IN
                        ('대화에서 완료 확인','대화에서 마감일 변경 확인'))
                LIMIT 1
                """, (target["id"], target["id"], chat["applied_at"])).fetchone()
            if newer is not None:
                raise ValueError("이후 변경 기록이 있어 되돌릴 수 없습니다.")
            if action == "COMPLETE":
                if target["completed_at"] != chat["applied_at"] or target["due_date"] != original:
                    raise ValueError("완료 이후 업무가 바뀌어서 되돌릴 수 없습니다.")
                connection.execute("UPDATE tasks SET completed_at=NULL WHERE id=?", (target["id"],))
            else:
                if target["completed_at"] is not None or target["due_date"] != new_due:
                    raise ValueError("적용한 마감일 이후 업무가 바뀌어서 되돌릴 수 없습니다.")
                if original is None:
                    connection.execute("DELETE FROM task_deadlines WHERE task_id=?", (target["id"],))
                else:
                    connection.execute("UPDATE task_deadlines SET due_date=? WHERE task_id=?", (original, target["id"]))
            connection.execute("UPDATE workspace_chat SET state='undone' WHERE id=?", (chat_id,))
            connection.execute(
                "INSERT INTO task_history(task_id,title,event,at_utc) VALUES (?,?,?,?)",
                (target["id"], target["title"], "대화 변경 실행 취소", _stamp()),
            )
            return True
