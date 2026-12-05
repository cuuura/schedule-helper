using System;
using System.Collections.Generic;

namespace ScheduleHelperSample
{
    internal sealed partial class TaskStore
    {
        private void EnsureNotificationDispatchSchema()
        {
            Execute("CREATE TABLE IF NOT EXISTS notification_dispatch (id INTEGER PRIMARY KEY, " +
                "task_id INTEGER NOT NULL, intended_utc TEXT NOT NULL, " +
                "state TEXT NOT NULL CHECK (state IN ('attempting','delivered','unknown')), " +
                "acknowledged INTEGER NOT NULL DEFAULT 0 CHECK (acknowledged IN (0,1)), " +
                "UNIQUE(task_id,intended_utc))");
            Execute("CREATE TABLE IF NOT EXISTS notification_snoozes (task_id INTEGER PRIMARY KEY REFERENCES tasks(id), " +
                "due_utc TEXT NOT NULL)");
            Execute("CREATE TRIGGER IF NOT EXISTS clear_snooze_on_task_delete AFTER DELETE ON tasks BEGIN " +
                "DELETE FROM notification_snoozes WHERE task_id=OLD.id; END");
            Execute("CREATE TRIGGER IF NOT EXISTS clear_snooze_on_task_complete AFTER UPDATE OF completed_at ON tasks " +
                "WHEN NEW.completed_at IS NOT NULL BEGIN DELETE FROM notification_snoozes WHERE task_id=NEW.id; END");
            Execute("CREATE TRIGGER IF NOT EXISTS clear_snooze_on_task_archive AFTER INSERT ON task_archive BEGIN " +
                "DELETE FROM notification_snoozes WHERE task_id=NEW.task_id; END");
        }

        internal void RecoverPendingNotificationDispatches()
        {
            Execute("UPDATE notification_dispatch SET state='unknown' WHERE state='attempting'");
        }

        internal bool SnoozeNotification(long taskId, DateTime dueUtc)
        {
            using (var statement = Prepare("INSERT OR REPLACE INTO notification_snoozes(task_id,due_utc) " +
                "SELECT id,?2 FROM tasks WHERE id=?1 AND completed_at IS NULL AND " + ActiveTaskFilter))
            {
                Check(Native.sqlite3_bind_int64(statement.Handle, 1, taskId), Ok);
                BindText(statement.Handle, 2, FormatDate(dueUtc));
                Check(Native.sqlite3_step(statement.Handle), Done);
                return Native.sqlite3_changes(database) == 1;
            }
        }

        internal IReadOnlyDictionary<long, DateTime> ListNotificationSnoozes()
        {
            var snoozes = new Dictionary<long, DateTime>();
            using (var statement = Prepare("SELECT task_id,due_utc FROM notification_snoozes"))
            {
                int result;
                while ((result = Native.sqlite3_step(statement.Handle)) == Row)
                    snoozes.Add(Native.sqlite3_column_int64(statement.Handle, 0), ParseDate(ReadText(statement.Handle, 1)).Value);
                Check(result, Done);
            }
            return snoozes;
        }

        private void RecoverDueNotificationSnoozes(DateTime nowUtc)
        {
            string through = FormatDate(nowUtc);
            WorkspaceChange("INSERT OR IGNORE INTO missed_reminders (task_id,title,reminder_utc) " +
                "SELECT tasks.id,tasks.title,s.due_utc FROM notification_snoozes s JOIN tasks ON tasks.id=s.task_id " +
                "WHERE s.due_utc<=? AND tasks.completed_at IS NULL AND " + ActiveTaskFilter, through);
            WorkspaceChange("DELETE FROM notification_snoozes WHERE due_utc<=?", through);
        }

        internal long? BeginNotificationDispatch(long taskId, DateTime intendedUtc, bool snoozed = false)
        {
            string when = FormatDate(intendedUtc);
            if (!snoozed)
                return BeginNotificationDispatchCore(taskId, when);

            long? dispatch = null;
            WriteTransaction(delegate
            {
                WorkspaceChange("DELETE FROM notification_snoozes WHERE task_id=? AND due_utc=?", ArchiveKey(taskId), when);
                if (Native.sqlite3_changes(database) == 1)
                    dispatch = BeginNotificationDispatchCore(taskId, when);
            });
            return dispatch;
        }

        private long? BeginNotificationDispatchCore(long taskId, string when)
        {
            using (var statement = Prepare("INSERT OR IGNORE INTO notification_dispatch (task_id,intended_utc,state) " +
                "SELECT ?1,?2,'attempting' WHERE EXISTS (SELECT 1 FROM tasks WHERE id=?1 AND completed_at IS NULL AND " +
                ActiveTaskFilter + ") AND NOT EXISTS (SELECT 1 FROM notification_snoozes WHERE task_id=?1)"))
            {
                Check(Native.sqlite3_bind_int64(statement.Handle, 1, taskId), Ok);
                BindText(statement.Handle, 2, when);
                Check(Native.sqlite3_step(statement.Handle), Done);
                return Native.sqlite3_changes(database) == 1 ? ReadLastInsertedRowId() : (long?)null;
            }
        }

        internal void FinishNotificationDispatch(IEnumerable<long> ids, bool displayed)
        {
            WriteTransaction(delegate
            {
                foreach (long id in ids)
                {
                    using (var statement = Prepare("UPDATE notification_dispatch SET state=?1 WHERE id=?2 AND state='attempting'"))
                    {
                        BindText(statement.Handle, 1, displayed ? "delivered" : "unknown");
                        Check(Native.sqlite3_bind_int64(statement.Handle, 2, id), Ok);
                        Check(Native.sqlite3_step(statement.Handle), Done);
                    }
                }
            });
        }

        internal IReadOnlyList<long> ListUnknownNotificationDispatches()
        {
            var ids = new List<long>();
            using (var rows = Prepare("SELECT id FROM notification_dispatch WHERE state='unknown' AND acknowledged=0 ORDER BY id"))
            {
                int result;
                while ((result = Native.sqlite3_step(rows.Handle)) == Row)
                    ids.Add(Native.sqlite3_column_int64(rows.Handle, 0));
                Check(result, Done);
            }
            return ids;
        }

        internal int CountUnknownNotificationDispatches()
        {
            return ListUnknownNotificationDispatches().Count;
        }

        internal void AcknowledgeUnknownNotificationDispatches()
        {
            AcknowledgeUnknownNotificationDispatches(ListUnknownNotificationDispatches());
        }

        internal void AcknowledgeUnknownNotificationDispatches(IEnumerable<long> ids)
        {
            WriteTransaction(delegate
            {
                foreach (long id in ids)
                {
                    using (var statement = Prepare("UPDATE notification_dispatch SET acknowledged=1 WHERE id=? AND state='unknown'"))
                    {
                        Check(Native.sqlite3_bind_int64(statement.Handle, 1, id), Ok);
                        Check(Native.sqlite3_step(statement.Handle), Done);
                    }
                }
            });
        }
    }
}
