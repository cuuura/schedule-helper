"""A selected task and a user confirmation are authoritative for chat updates."""

from datetime import date, datetime, timezone
import re

_DATE_IN_QUESTION = re.compile(r"(?<!\d)([0-9]{4})\s*[-./년]\s*([0-9]{1,2})\s*[-./월]\s*([0-9]{1,2})\s*일?(?!\d)")


def _stamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _mentioned_dates(question):
    for match in _DATE_IN_QUESTION.finditer(question):
        try:
            yield date(*map(int, match.groups())).isoformat()
        except ValueError:
            continue


def _target(connection, task_id):
    return connection.execute("""
        SELECT t.id,t.title,t.completed_at,d.due_date,ti.instance
        FROM tasks t JOIN task_instances ti ON ti.task_id=t.id
        LEFT JOIN task_deadlines d ON d.task_id=t.id
        WHERE t.id=? AND NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=t.id)
        """, (task_id,)).fetchone()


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
            cursor = connection.execute("""
                INSERT INTO workspace_chat(task_id,title,original_due,question,state,instance,session)
                VALUES (?,?,?,?,'pending',?,COALESCE((SELECT value FROM sample_settings WHERE key='chat_session'),'initial'))
                """, (task_id, target["title"], target["due_date"], question, target["instance"]))
            return dict(id=cursor.lastrowid, task_id=task_id, title=target["title"], due_date=target["due_date"], question=question)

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
            row = connection.execute("SELECT question FROM workspace_chat WHERE id=? AND state='pending'", (chat_id,)).fetchone()
            if row is None:
                return False
            if action == "DEADLINE" and day not in _mentioned_dates(row["question"]):
                # A date supplied only by the model cannot become actionable.
                action, day, answer = "NONE", None, "요청에 변경할 마감일을 연도와 함께 적어 주세요."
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
                connection.execute("UPDATE tasks SET completed_at=? WHERE id=?", (now, chat["task_id"]))
                event = "대화에서 완료 확인"
            else:
                if day not in _mentioned_dates(chat["question"]):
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
