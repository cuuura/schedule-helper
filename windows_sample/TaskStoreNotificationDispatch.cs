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
        }

        internal void RecoverPendingNotificationDispatches()
        {
            EnsureNotificationDispatchSchema();
            Execute("UPDATE notification_dispatch SET state='unknown' WHERE state='attempting'");
        }

        internal long? BeginNotificationDispatch(long taskId, DateTime intendedUtc)
        {
            using (var statement = Prepare("INSERT OR IGNORE INTO notification_dispatch (task_id,intended_utc,state) " +
                "SELECT ?1,?2,'attempting' WHERE EXISTS (SELECT 1 FROM tasks WHERE id=?1 AND completed_at IS NULL)"))
            {
                Check(Native.sqlite3_bind_int64(statement.Handle, 1, taskId), Ok);
                BindText(statement.Handle, 2, FormatDate(intendedUtc));
                Check(Native.sqlite3_step(statement.Handle), Done);
                if (Native.sqlite3_changes(database) == 0)
                    return null;
            }
            using (var row = Prepare("SELECT last_insert_rowid()"))
            {
                Check(Native.sqlite3_step(row.Handle), Row);
                return Native.sqlite3_column_int64(row.Handle, 0);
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
            EnsureNotificationDispatchSchema();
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
