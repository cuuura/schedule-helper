using System;
using System.Collections.Generic;
using System.Globalization;

namespace ScheduleHelperSample
{
    internal enum DeadlineStatus
    {
        Pending,
        AdvanceWarning,
        Overdue
    }

    internal sealed partial class TaskStore
    {
        private void EnsureDeadlineSchema()
        {
            Execute("CREATE TABLE IF NOT EXISTS task_deadlines (task_id INTEGER PRIMARY KEY, due_date TEXT NOT NULL)");
            Execute("CREATE TABLE IF NOT EXISTS sample_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)");
        }

        internal TimeSpan? ReadWorkEnd()
        {
            using (var setting = Prepare("SELECT value FROM sample_settings WHERE key = 'work_end'"))
            {
                int result = Native.sqlite3_step(setting.Handle);
                if (result == Done)
                    return null;
                Check(result, Row);
                return TimeSpan.ParseExact(ReadText(setting.Handle, 0), @"hh\:mm", CultureInfo.InvariantCulture);
            }
        }

        internal void SetWorkEnd(TimeSpan? workEnd)
        {
            if (!workEnd.HasValue)
            {
                Execute("DELETE FROM sample_settings WHERE key = 'work_end'");
                return;
            }
            TimeSpan value = workEnd.Value;
            if (value < TimeSpan.Zero || value >= TimeSpan.FromDays(1) || value.Ticks % TimeSpan.TicksPerMinute != 0)
                throw new ArgumentException("근무 종료 시각을 분 단위로 지정하세요.");
            using (var setting = Prepare("INSERT OR REPLACE INTO sample_settings (key, value) VALUES ('work_end', ?)"))
            {
                BindText(setting.Handle, 1, value.ToString(@"hh\:mm", CultureInfo.InvariantCulture));
                Check(Native.sqlite3_step(setting.Handle), Done);
            }
        }

        internal IReadOnlyDictionary<long, DateTime> ListDeadlineDates()
        {
            var dates = new Dictionary<long, DateTime>();
            using (var statement = Prepare("SELECT task_id, due_date FROM task_deadlines"))
            {
                int result;
                while ((result = Native.sqlite3_step(statement.Handle)) == Row)
                {
                    dates.Add(Native.sqlite3_column_int64(statement.Handle, 0),
                        DateTime.ParseExact(ReadText(statement.Handle, 1), "yyyy-MM-dd", CultureInfo.InvariantCulture));
                }
                Check(result, Done);
            }
            return dates;
        }

        internal bool SetOpenTaskDeadline(long taskId, DateTime? expected, DateTime? dueDate)
        {
            string before = FormatLocalDate(expected);
            string after = FormatLocalDate(dueDate);
            bool updated = false;
            WriteTransaction(delegate
            {
                using (var task = Prepare("SELECT d.due_date FROM tasks t LEFT JOIN task_deadlines d ON t.id = d.task_id " +
                    "WHERE t.id = ? AND t.completed_at IS NULL AND NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=t.id)"))
                {
                    Check(Native.sqlite3_bind_int64(task.Handle, 1, taskId), Ok);
                    int result = Native.sqlite3_step(task.Handle);
                    if (result == Done)
                        return;
                    Check(result, Row);
                    if (!String.Equals(ReadText(task.Handle, 0), before, StringComparison.Ordinal))
                        return;
                }
                string sql = after == null
                    ? "DELETE FROM task_deadlines WHERE task_id = ?"
                    : "INSERT OR REPLACE INTO task_deadlines (task_id, due_date) VALUES (?, ?)";
                using (var change = Prepare(sql))
                {
                    Check(Native.sqlite3_bind_int64(change.Handle, 1, taskId), Ok);
                    if (after != null)
                        BindText(change.Handle, 2, after);
                    Check(Native.sqlite3_step(change.Handle), Done);
                }
                updated = true;
            });
            return updated;
        }

        private static string FormatLocalDate(DateTime? date)
        {
            return date.HasValue ? date.Value.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture) : null;
        }

        internal static DeadlineStatus ClassifyDeadline(DateTime localNow, DateTime dueDate, TimeSpan? workEnd)
        {
            if (!workEnd.HasValue)
                return DeadlineStatus.Pending;

            DateTime cutoff = dueDate.Date + workEnd.Value;
            if (localNow >= cutoff)
                return DeadlineStatus.Overdue;

            DateTime warning = dueDate.Date.AddHours(17);
            return warning < cutoff && localNow >= warning ? DeadlineStatus.AdvanceWarning : DeadlineStatus.Pending;
        }
    }
}
