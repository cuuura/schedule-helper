using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

namespace ScheduleHelperSample
{
    internal sealed class SampleTask
    {
        public long Id;
        public string Title;
        public DateTime? ReminderUtc;
        public DateTime? CompletedUtc;
    }

    internal sealed class MissedReminder
    {
        public readonly long Id;
        public readonly long TaskId;
        public readonly string Title;
        public readonly DateTime ReminderUtc;

        internal MissedReminder(long id, long taskId, string title, DateTime reminderUtc)
        {
            Id = id;
            TaskId = taskId;
            Title = title;
            ReminderUtc = reminderUtc;
        }
    }

    internal sealed partial class TaskStore : IDisposable
    {
        private const int Ok = 0, Row = 100, Done = 101;
        private const string DatabaseSchema =
            "CREATE TABLE IF NOT EXISTS tasks (id INTEGER PRIMARY KEY, title TEXT NOT NULL, " +
            "created_at TEXT NOT NULL, reminder_at TEXT, completed_at TEXT, scheduled_utc TEXT)";
        private const string CheckpointSchema =
            "CREATE TABLE IF NOT EXISTS reminder_checkpoint (" +
            "id INTEGER PRIMARY KEY CHECK (id = 1), through_utc TEXT NOT NULL)";
        private const string MissedSchema =
            "CREATE TABLE IF NOT EXISTS missed_reminders (" +
            "id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL, title TEXT NOT NULL, " +
            "reminder_utc TEXT NOT NULL, acknowledged INTEGER NOT NULL DEFAULT 0, " +
            "UNIQUE(task_id, reminder_utc))";
        private IntPtr database;

        internal TaskStore(string path)
        {
            Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(path)));
            try
            {
                Check(Native.sqlite3_open_v2(Utf8(path), out database, 2 | 4, IntPtr.Zero), Ok);
                Check(Native.sqlite3_busy_timeout(database, 3000), Ok);
                using (var secureDelete = Prepare("PRAGMA secure_delete=ON"))
                {
                    Check(Native.sqlite3_step(secureDelete.Handle), Row);
                    Check(Native.sqlite3_step(secureDelete.Handle), Done);
                }
                WriteTransaction(delegate
                {
                    Execute(DatabaseSchema);
                    if (!HasScheduledUtcColumn())
                        Execute("ALTER TABLE tasks ADD COLUMN scheduled_utc TEXT");
                    Execute(CheckpointSchema);
                    Execute(MissedSchema);
                    EnsureDeadlineSchema();
                    EnsureRecurrenceSchema();
                    EnsureAiRegistrationSchema();
                    EnsureWorkspaceSchema();
                    EnsureArchiveSchema();
                    EnsureWaitingSchema();
                    EnsureNotificationDispatchSchema();
                    EnsureDocumentKeys();
                    EnsureInsightsSchema();
                });
            }
            catch
            {
                Dispose();
                throw;
            }
        }

        internal IReadOnlyList<SampleTask> List(bool includeArchived = false)
        {
            var tasks = new List<SampleTask>();
            using (var statement = Prepare("SELECT id,title,reminder_at,completed_at FROM tasks" +
                (includeArchived ? "" : " WHERE " + ActiveTaskFilter) + " ORDER BY id"))
            {
                int result;
                while ((result = Native.sqlite3_step(statement.Handle)) == Row)
                {
                    tasks.Add(new SampleTask
                    {
                        Id = Native.sqlite3_column_int64(statement.Handle, 0),
                        Title = ReadText(statement.Handle, 1),
                        ReminderUtc = ParseDate(ReadText(statement.Handle, 2)),
                        CompletedUtc = ParseDate(ReadText(statement.Handle, 3))
                    });
                }
                Check(result, Done);
            }
            return tasks;
        }

        internal void Add(string title, DateTime? reminderUtc)
        {
            if (String.IsNullOrWhiteSpace(title))
                throw new ArgumentException("업무 제목을 입력하세요.", "title");
            string createdUtc = FormatDate(DateTime.UtcNow);
            using (var statement = Prepare("INSERT INTO tasks(title,created_at,reminder_at,scheduled_utc) VALUES(?,?,?,?)"))
            {
                BindText(statement.Handle, 1, title.Trim());
                BindText(statement.Handle, 2, createdUtc);
                BindText(statement.Handle, 3, reminderUtc.HasValue ? FormatDate(reminderUtc.Value) : null);
                BindText(statement.Handle, 4, reminderUtc.HasValue ? createdUtc : null);
                Check(Native.sqlite3_step(statement.Handle), Done);
            }
        }

        internal bool UpdateOpenTask(SampleTask expected, string title, DateTime? reminderUtc)
        {
            if (expected == null)
                throw new ArgumentNullException("expected");
            if (String.IsNullOrWhiteSpace(title))
                throw new ArgumentException("업무 제목을 입력하세요.", "title");

            long taskId = expected.Id;
            string expectedTitle = expected.Title;
            DateTime? expectedReminderUtc = expected.ReminderUtc.HasValue
                ? expected.ReminderUtc.Value.ToUniversalTime() : (DateTime?)null;
            DateTime? requestedUtc = reminderUtc.HasValue ? reminderUtc.Value.ToUniversalTime() : (DateTime?)null;
            string trimmedTitle = title.Trim();
            string requestedReminder = requestedUtc.HasValue ? FormatDate(requestedUtc.Value) : null;
            bool updated = false;
            WriteTransaction(delegate
            {
                string currentTitle, currentReminder, scheduledUtc;
                using (var current = Prepare(
                    "SELECT title, reminder_at, scheduled_utc FROM tasks WHERE id = ? AND completed_at IS NULL AND " + ActiveTaskFilter))
                {
                    Check(Native.sqlite3_bind_int64(current.Handle, 1, taskId), Ok);
                    int result = Native.sqlite3_step(current.Handle);
                    if (result == Done)
                        return;
                    Check(result, Row);
                    currentTitle = ReadText(current.Handle, 0);
                    currentReminder = ReadText(current.Handle, 1);
                    scheduledUtc = ReadText(current.Handle, 2);
                }

                DateTime? currentReminderUtc = ParseDate(currentReminder);
                if (!String.Equals(currentTitle, expectedTitle, StringComparison.Ordinal) ||
                    currentReminderUtc != expectedReminderUtc)
                    return;

                bool reminderChanged = currentReminderUtc != requestedUtc && currentReminderUtc != ParseDate(requestedReminder);
                if (reminderChanged)
                    scheduledUtc = requestedReminder == null ? null : FormatDate(DateTime.UtcNow);
                using (var statement = Prepare(
                    "UPDATE tasks SET title = ?, reminder_at = ?, scheduled_utc = ? WHERE id = ? AND completed_at IS NULL"))
                {
                    BindText(statement.Handle, 1, trimmedTitle);
                    BindText(statement.Handle, 2, reminderChanged ? requestedReminder : currentReminder);
                    BindText(statement.Handle, 3, scheduledUtc);
                    Check(Native.sqlite3_bind_int64(statement.Handle, 4, taskId), Ok);
                    Check(Native.sqlite3_step(statement.Handle), Done);
                    updated = Native.sqlite3_changes(database) == 1;
                }
            });
            return updated;
        }

        internal bool Complete(long id)
        {
            using (var statement = Prepare("UPDATE tasks SET completed_at = COALESCE(completed_at, ?) WHERE id = ? AND " + ActiveTaskFilter))
            {
                BindText(statement.Handle, 1, FormatDate(DateTime.UtcNow));
                Check(Native.sqlite3_bind_int64(statement.Handle, 2, id), Ok);
                Check(Native.sqlite3_step(statement.Handle), Done);
                return Native.sqlite3_changes(database) == 1;
            }
        }

        internal IReadOnlyList<MissedReminder> RecoverMissedReminders(DateTime nowUtc)
        {
            DateTime? previous;
            return RecoverMissedReminders(nowUtc, out previous);
        }

        internal IReadOnlyList<MissedReminder> RecoverMissedReminders(DateTime nowUtc, out DateTime? previousCheckpointUtc)
        {
            nowUtc = nowUtc.ToUniversalTime();
            DateTime? previous = null;
            List<MissedReminder> pending = null;
            WriteTransaction(delegate
            {
                previous = ReadReminderCheckpoint();
                if (previous.HasValue && nowUtc > previous.Value)
                    RecordMissedReminders(previous.Value, nowUtc);
                RecoverDueNotificationSnoozes(nowUtc);
                AdvanceReminderCheckpoint(nowUtc);
                pending = ReadPendingMissedReminders();
            });
            previousCheckpointUtc = previous;
            return pending;
        }

        internal void AdvanceReminderCheckpoint(DateTime nowUtc)
        {
            // A single conditional write also prevents a stale caller from moving the checkpoint back.
            using (var statement = Prepare(
                "INSERT OR REPLACE INTO reminder_checkpoint (id, through_utc) " +
                "SELECT 1, ?1 WHERE NOT EXISTS (" +
                "SELECT 1 FROM reminder_checkpoint WHERE id = 1 AND through_utc >= ?1)"))
            {
                BindText(statement.Handle, 1, FormatDate(nowUtc));
                Check(Native.sqlite3_step(statement.Handle), Done);
            }
        }

        internal void AcknowledgeMissedReminders(IEnumerable<long> reportIds)
        {
            WriteTransaction(delegate
            {
                foreach (long id in reportIds)
                {
                    using (var statement = Prepare("UPDATE missed_reminders SET acknowledged = 1 WHERE id = ?"))
                    {
                        Check(Native.sqlite3_bind_int64(statement.Handle, 1, id), Ok);
                        Check(Native.sqlite3_step(statement.Handle), Done);
                    }
                }
            });
        }

        private DateTime? ReadReminderCheckpoint()
        {
            using (var statement = Prepare("SELECT through_utc FROM reminder_checkpoint WHERE id = 1"))
            {
                int result = Native.sqlite3_step(statement.Handle);
                if (result == Done)
                    return null;
                Check(result, Row);
                return ParseDate(ReadText(statement.Handle, 0));
            }
        }

        private void RecordMissedReminders(DateTime previousUtc, DateTime nowUtc)
        {
            using (var tasks = Prepare(
                "SELECT id, title, COALESCE(scheduled_utc, created_at), reminder_at FROM tasks " +
                "WHERE completed_at IS NULL AND reminder_at IS NOT NULL AND " + ActiveTaskFilter +
                " AND NOT EXISTS (SELECT 1 FROM notification_snoozes s WHERE s.task_id=tasks.id)"))
            {
                int result;
                while ((result = Native.sqlite3_step(tasks.Handle)) == Row)
                {
                    // Parse legacy timestamps too, including rows with omitted fractional seconds.
                    DateTime due = ParseDate(ReadText(tasks.Handle, 3)).Value;
                    if (due <= previousUtc || due > nowUtc || ParseDate(ReadText(tasks.Handle, 2)).Value > due)
                        continue;
                    using (var report = Prepare(
                        "INSERT OR IGNORE INTO missed_reminders (task_id, title, reminder_utc) VALUES (?, ?, ?)"))
                    {
                        Check(Native.sqlite3_bind_int64(report.Handle, 1, Native.sqlite3_column_int64(tasks.Handle, 0)), Ok);
                        BindText(report.Handle, 2, ReadText(tasks.Handle, 1));
                        BindText(report.Handle, 3, FormatDate(due));
                        Check(Native.sqlite3_step(report.Handle), Done);
                    }
                }
                Check(result, Done);
            }
        }

        private List<MissedReminder> ReadPendingMissedReminders()
        {
            var reminders = new List<MissedReminder>();
            using (var statement = Prepare(
                "SELECT id, task_id, title, reminder_utc FROM missed_reminders " +
                "WHERE acknowledged = 0 ORDER BY reminder_utc, task_id, id"))
            {
                int result;
                while ((result = Native.sqlite3_step(statement.Handle)) == Row)
                {
                    reminders.Add(new MissedReminder(
                        Native.sqlite3_column_int64(statement.Handle, 0),
                        Native.sqlite3_column_int64(statement.Handle, 1),
                        ReadText(statement.Handle, 2),
                        ParseDate(ReadText(statement.Handle, 3)).Value));
                }
                Check(result, Done);
            }
            return reminders;
        }

        private void WriteTransaction(Action action)
        {
            Execute("BEGIN IMMEDIATE");
            try
            {
                action();
                Execute("COMMIT");
            }
            catch
            {
                if (Native.sqlite3_get_autocommit(database) == 0)
                    Execute("ROLLBACK");
                throw;
            }
        }

        private void Execute(string sql)
        {
            using (var statement = Prepare(sql))
                Check(Native.sqlite3_step(statement.Handle), Done);
        }

        private bool HasScheduledUtcColumn()
        {
            using (var statement = Prepare("PRAGMA table_info(tasks)"))
            {
                int result;
                while ((result = Native.sqlite3_step(statement.Handle)) == Row)
                {
                    if (String.Equals(ReadText(statement.Handle, 1), "scheduled_utc", StringComparison.OrdinalIgnoreCase))
                        return true;
                }
                Check(result, Done);
                return false;
            }
        }

        public void Dispose()
        {
            if (database != IntPtr.Zero)
            {
                Native.sqlite3_close_v2(database);
                database = IntPtr.Zero;
            }
        }

        private Statement Prepare(string sql)
        {
            IntPtr handle;
            Check(Native.sqlite3_prepare_v2(database, Utf8(sql), -1, out handle, IntPtr.Zero), Ok);
            return new Statement(handle);
        }

        private void BindText(IntPtr statement, int index, string value)
        {
            int status = value == null
                ? Native.sqlite3_bind_null(statement, index)
                : Native.sqlite3_bind_text(statement, index, Utf8(value),
                    Encoding.UTF8.GetByteCount(value), new IntPtr(-1));
            Check(status, Ok);
        }

        private void Check(int state, int expected)
        {
            if (state != expected)
            {
                string message = database == IntPtr.Zero ? null : ReadCString(Native.sqlite3_errmsg(database));
                throw new InvalidOperationException("SQLite " + state + ": " + message);
            }
        }

        private static DateTime? ParseDate(string value)
        {
            return value == null ? (DateTime?)null : DateTimeOffset.Parse(value, CultureInfo.InvariantCulture).UtcDateTime;
        }

        private static string FormatDate(DateTime value)
        {
            return value.ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss.ffffff'+00:00'", CultureInfo.InvariantCulture);
        }

        private static byte[] Utf8(string value)
        {
            return Encoding.UTF8.GetBytes(value + "\0");
        }

        private static string ReadCString(IntPtr pointer)
        {
            if (pointer == IntPtr.Zero)
                return null;
            int count = 0;
            while (Marshal.ReadByte(pointer, count) != 0)
                count++;
            return ReadBytes(pointer, count);
        }

        private static string ReadText(IntPtr statement, int column)
        {
            IntPtr pointer = Native.sqlite3_column_text(statement, column);
            return pointer == IntPtr.Zero ? null : ReadBytes(pointer, Native.sqlite3_column_bytes(statement, column));
        }

        private static string ReadBytes(IntPtr pointer, int count)
        {
            var bytes = new byte[count];
            Marshal.Copy(pointer, bytes, 0, count);
            return Encoding.UTF8.GetString(bytes);
        }

        private sealed class Statement : IDisposable
        {
            internal readonly IntPtr Handle;

            internal Statement(IntPtr handle)
            {
                Handle = handle;
            }

            public void Dispose()
            {
                Native.sqlite3_finalize(Handle);
            }
        }

        private static class Native
        {
            private const string Dll = "winsqlite3.dll";
            private const CallingConvention Cdecl = CallingConvention.Cdecl;
            [DllImport(Dll, CallingConvention = Cdecl)]
            internal static extern int sqlite3_open_v2(byte[] path, out IntPtr db, int flags, IntPtr vfs);
            [DllImport(Dll, CallingConvention = Cdecl)]
            internal static extern int sqlite3_close_v2(IntPtr db);
            [DllImport(Dll, CallingConvention = Cdecl)]
            internal static extern int sqlite3_busy_timeout(IntPtr db, int milliseconds);
            [DllImport(Dll, CallingConvention = Cdecl)]
            internal static extern int sqlite3_prepare_v2(IntPtr db, byte[] sql, int bytes, out IntPtr stmt, IntPtr tail);
            [DllImport(Dll, CallingConvention = Cdecl)]
            internal static extern int sqlite3_finalize(IntPtr stmt);
            [DllImport(Dll, CallingConvention = Cdecl)]
            internal static extern int sqlite3_step(IntPtr stmt);
            [DllImport(Dll, CallingConvention = Cdecl)]
            internal static extern int sqlite3_bind_text(IntPtr stmt, int index, byte[] value, int bytes, IntPtr destructor);
            [DllImport(Dll, CallingConvention = Cdecl)]
            internal static extern int sqlite3_bind_null(IntPtr stmt, int index);
            [DllImport(Dll, CallingConvention = Cdecl)]
            internal static extern int sqlite3_bind_int64(IntPtr stmt, int index, long value);
            [DllImport(Dll, CallingConvention = Cdecl)]
            internal static extern long sqlite3_column_int64(IntPtr stmt, int column);
            [DllImport(Dll, CallingConvention = Cdecl)]
            internal static extern IntPtr sqlite3_column_text(IntPtr stmt, int column);
            [DllImport(Dll, CallingConvention = Cdecl)]
            internal static extern int sqlite3_column_bytes(IntPtr stmt, int column);
            [DllImport(Dll, CallingConvention = Cdecl)]
            internal static extern IntPtr sqlite3_errmsg(IntPtr db);
            [DllImport(Dll, CallingConvention = Cdecl)]
            internal static extern int sqlite3_changes(IntPtr db);
            [DllImport(Dll, CallingConvention = Cdecl)]
            internal static extern int sqlite3_get_autocommit(IntPtr db);
        }
    }
}
