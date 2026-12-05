using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;

namespace ScheduleHelperSample
{
    internal sealed partial class TaskStore
    {
        private TaskStore(IntPtr readOnlyDatabase)
        {
            database = readOnlyDatabase;
        }

        internal void BackupTo(string path)
        {
            PublishSnapshot(database, Path.GetFullPath(path));
        }

        internal static void RestoreTo(string backupPath, string destinationPath)
        {
            string sourcePath = Path.GetFullPath(backupPath);
            string destination = Path.GetFullPath(destinationPath);
            if (String.Equals(sourcePath, destination, StringComparison.OrdinalIgnoreCase))
                throw new IOException("복원 대상은 원본 백업과 다른 경로여야 합니다.");
            RequireNewDestination(destination);

            IntPtr source = OpenBackupDatabase(sourcePath, 1);
            try
            {
                PublishSnapshot(source, destination);
            }
            finally
            {
                Native.sqlite3_close_v2(source);
            }
        }

        private static void RequireNewDestination(string path)
        {
            foreach (string suffix in new[] { "", "-journal", "-wal", "-shm" })
            {
                if (File.Exists(path + suffix) || Directory.Exists(path + suffix))
                    throw new IOException("이미 사용 중인 대상 경로입니다. 새 파일 이름을 선택하세요.");
            }
        }

        private static void PublishSnapshot(IntPtr source, string destination)
        {
            RequireNewDestination(destination);

            string directory = Path.GetDirectoryName(destination);
            string temporary = Path.Combine(directory, ".schedule-helper-" + Guid.NewGuid().ToString("N") + ".tmp");
            using (File.Open(temporary, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
            }
            try
            {
                CreateBackup(source, temporary);
                // Validate the precise snapshot that will be published, even if the source changes.
                ValidateBackup(temporary);
                RequireNewDestination(destination);
                // Same-directory Move publishes the verified file without overwriting another file.
                File.Move(temporary, destination);
            }
            finally
            {
                File.Delete(temporary);
                File.Delete(temporary + "-journal");
                File.Delete(temporary + "-wal");
                File.Delete(temporary + "-shm");
            }
        }

        private static void CreateBackup(IntPtr source, string path)
        {
            IntPtr target = OpenBackupDatabase(path, 2);
            try
            {
                IntPtr backup = BackupNative.sqlite3_backup_init(target, Utf8("main"), source, Utf8("main"));
                if (backup == IntPtr.Zero)
                    throw BackupError(target, "백업을 시작하지 못했습니다.");

                int result;
                int finished;
                Stopwatch limit = Stopwatch.StartNew();
                try
                {
                    do
                    {
                        result = BackupNative.sqlite3_backup_step(backup, 128);
                        if (result == 5 || result == 6)
                            Thread.Sleep(25);
                    }
                    while ((result == Ok || result == 5 || result == 6) && limit.Elapsed < TimeSpan.FromSeconds(5));
                }
                finally
                {
                    finished = BackupNative.sqlite3_backup_finish(backup);
                }

                if (result == Ok || result == 5 || result == 6)
                    throw new TimeoutException("데이터베이스가 사용 중이어서 백업을 마치지 못했습니다.");
                if (result != Done || finished != Ok)
                    throw BackupError(target, "백업을 저장하지 못했습니다.");

                // Copying a WAL database can carry its journal mode into the snapshot.
                // A published snapshot must be usable as a single file.
                using (var journal = PrepareBackupValidation(target, "PRAGMA journal_mode=DELETE"))
                {
                    if (Native.sqlite3_step(journal.Handle) != Row || ReadText(journal.Handle, 0) != "delete" ||
                        Native.sqlite3_step(journal.Handle) != Done)
                        throw BackupError(target, "독립적인 스냅샷 파일을 만들지 못했습니다.");
                }
            }
            finally
            {
                Native.sqlite3_close_v2(target);
            }
        }

        private static void ValidateBackup(string path)
        {
            using (var store = new TaskStore(OpenBackupDatabase(path, 1)))
            {
                IntPtr backup = store.database;
                store.Execute("BEGIN");
                using (var check = PrepareBackupValidation(backup, "PRAGMA integrity_check"))
                {
                    if (Native.sqlite3_step(check.Handle) != Row || ReadText(check.Handle, 0) != "ok" ||
                        Native.sqlite3_step(check.Handle) != Done)
                        throw new IOException("백업 데이터의 무결성을 확인하지 못했습니다.");
                }
                using (var check = PrepareBackupValidation(backup, "PRAGMA foreign_key_check"))
                {
                    if (Native.sqlite3_step(check.Handle) != Done)
                        throw new IOException("백업의 참조 데이터가 올바르지 않습니다.");
                }
                RequireSnapshotTable(backup, "tasks", false, "id", "title", "created_at", "reminder_at", "completed_at");
                RequireSnapshotTable(backup, "reminder_checkpoint", false, "id", "through_utc");
                RequireSnapshotTable(backup, "missed_reminders", false, "id", "task_id", "title", "reminder_utc", "acknowledged");
                bool hasDeadlines = RequireSnapshotTable(backup, "task_deadlines", true, "task_id", "due_date");
                bool hasSettings = RequireSnapshotTable(backup, "sample_settings", true, "key", "value");
                bool hasRules = RequireSnapshotTable(backup, "recurrence_rules", true,
                    "id", "title", "first_date", "interval_days", "is_active");
                bool hasOccurrences = RequireSnapshotTable(backup, "recurrence_occurrences", true,
                    "rule_id", "occurrence_date", "task_id");
                if (hasRules != hasOccurrences)
                    throw new IOException("백업에 반복 규칙과 회차 정보가 함께 있어야 합니다.");
                bool hasAiRequests = RequireSnapshotTable(backup, "ai_registration_requests", true, "id", "input", "state");
                bool hasAiItems = RequireSnapshotTable(backup, "ai_registration_items", true, "request_id", "position", "title");
                if (hasAiRequests != hasAiItems)
                    throw new IOException("백업에 AI 등록 요청과 제안 정보가 함께 있어야 합니다.");
                bool hasAiImages = RequireSnapshotTable(backup, "ai_registration_images", true,
                    "request_id", "position", "media_type", "data");
                if (hasAiImages && !hasAiRequests)
                    throw new IOException("백업에 캡처의 원본 자료가 없습니다.");

                try
                {
                    store.List();
                    if (hasDeadlines)
                        store.ListDeadlineDates();
                    if (hasSettings)
                    {
                        TimeSpan? workEnd = store.ReadWorkEnd();
                        if (workEnd.HasValue && (workEnd.Value < TimeSpan.Zero || workEnd.Value >= TimeSpan.FromDays(1)))
                            throw new FormatException("근무 종료 시각이 하루의 범위를 벗어납니다.");
                    }

                    ValidateTimestamps(backup, "SELECT created_at FROM tasks " +
                        "UNION ALL SELECT through_utc FROM reminder_checkpoint " +
                        "UNION ALL SELECT reminder_utc FROM missed_reminders");
                    if (store.HasScheduledUtcColumn())
                        ValidateTimestamps(backup, "SELECT scheduled_utc FROM tasks WHERE scheduled_utc IS NOT NULL");
                    if (hasRules)
                        ValidateRecurrences(store);
                    if (hasAiRequests)
                        ValidateAiBackup(store, hasAiImages);
                }
                catch (Exception error)
                {
                    if (error is FormatException || error is ArgumentException || error is OverflowException)
                        throw new IOException("백업에 앱이 읽을 수 없는 날짜, 시각 또는 업무 데이터가 있습니다.", error);
                    throw;
                }
                store.Execute("COMMIT");
            }
        }

        private static void ValidateAiBackup(TaskStore store, bool hasImages)
        {
            var requests = ReadSnapshotColumns(store.database, "ai_registration_requests");
            var items = ReadSnapshotColumns(store.database, "ai_registration_items");
            foreach (string column in AiRequestExtensions)
                if (requests.Contains(column) != hasImages)
                    throw new IOException("백업에 AI 원본 자료의 열이 빠졌습니다.");
            foreach (string column in AiItemExtensions)
                if (items.Contains(column) != hasImages)
                    throw new IOException("백업에 AI 제안 날짜의 열이 빠졌습니다.");

            string children = "SELECT request_id FROM ai_registration_items";
            if (hasImages)
                children += " UNION ALL SELECT request_id FROM ai_registration_images";
            using (var orphan = store.Prepare("SELECT 1 FROM (" + children + ") c " +
                "LEFT JOIN ai_registration_requests r ON r.id=c.request_id WHERE r.id IS NULL LIMIT 1"))
                if (Native.sqlite3_step(orphan.Handle) != Done)
                    throw new IOException("백업의 AI 제안 또는 캡처에 원본 자료가 없습니다.");

            string metadata = hasImages ? "memo,created_utc,revision,failed" : "'',NULL,0,0";
            using (var request = store.Prepare("SELECT id,input,state," + metadata + " FROM ai_registration_requests"))
            {
                int result;
                while ((result = Native.sqlite3_step(request.Handle)) == Row)
                {
                    long id = Native.sqlite3_column_int64(request.Handle, 0);
                    string input = ReadText(request.Handle, 1);
                    string state = ReadText(request.Handle, 2);
                    bool active = state == "pending" || state == "ready";
                    long revision = Native.sqlite3_column_int64(request.Handle, 5);
                    long failed = Native.sqlite3_column_int64(request.Handle, 6);
                    if ((!active && state != "approved" && state != "dismissed") ||
                        revision < 0 || failed < 0 || failed > 1 || (failed == 1 && state != "pending"))
                        throw new IOException("백업의 AI 자료 상태가 올바르지 않습니다.");

                    ValidateAiMemo(ReadText(request.Handle, 3));
                    DateTime? created = ParseDate(ReadText(request.Handle, 4));
                    int imageCount = hasImages ? store.ReadAiImages(id).Count : 0;
                    // Legacy approved and dismissed requests had their originals and items cleared.
                    if (active || created.HasValue || !String.IsNullOrEmpty(input) || imageCount != 0)
                        ValidateAiInput(input, imageCount);
                    List<AiTaskProposal> proposals = store.ReadAiProposals(id, !hasImages);
                    if (state == "pending" && proposals.Count != 0)
                        throw new IOException("분석 대기 중인 자료에 AI 제안이 저장되어 있습니다.");
                    if (state == "ready" && proposals.Count > 0 && proposals.TrueForAll(proposal => proposal.IsApproved))
                        throw new IOException("모든 AI 제안이 승인됐지만 자료가 미처리 상태입니다.");
                }
                store.Check(result, Done);
            }
        }

        private static void ValidateRecurrences(TaskStore store)
        {
            store.ListRecurrences();
            using (var invalid = store.Prepare("SELECT 1 FROM recurrence_rules WHERE title IS NULL OR trim(title) = '' " +
                "OR interval_days IS NULL OR interval_days NOT IN (1, 7) OR is_active IS NULL OR is_active NOT IN (0, 1) LIMIT 1"))
            {
                if (Native.sqlite3_step(invalid.Handle) != Done)
                    throw new IOException("백업에 올바르지 않은 반복 규칙이 있습니다.");
            }
            using (var occurrences = store.Prepare("SELECT o.occurrence_date, r.first_date, r.interval_days, t.id IS NOT NULL " +
                "FROM recurrence_occurrences o LEFT JOIN recurrence_rules r ON r.id = o.rule_id LEFT JOIN tasks t ON t.id = o.task_id"))
            {
                int result;
                while ((result = Native.sqlite3_step(occurrences.Handle)) == Row)
                {
                    DateTime occurrence;
                    DateTime first;
                    int interval = (int)Native.sqlite3_column_int64(occurrences.Handle, 2);
                    if (Native.sqlite3_column_int64(occurrences.Handle, 3) == 0 || (interval != 1 && interval != 7) ||
                        !DateTime.TryParseExact(ReadText(occurrences.Handle, 0), "yyyy-MM-dd", CultureInfo.InvariantCulture,
                            DateTimeStyles.None, out occurrence) ||
                        !DateTime.TryParseExact(ReadText(occurrences.Handle, 1), "yyyy-MM-dd", CultureInfo.InvariantCulture,
                            DateTimeStyles.None, out first) || occurrence < first || (occurrence - first).Days % interval != 0)
                        throw new IOException("백업에 올바르지 않은 반복 회차 날짜가 있습니다.");
                }
                store.Check(result, Done);
            }
            using (var coverage = store.Prepare("SELECT r.first_date, r.interval_days, MAX(o.occurrence_date), " +
                "COUNT(o.occurrence_date), COUNT(DISTINCT o.occurrence_date) FROM recurrence_rules r " +
                "JOIN recurrence_occurrences o ON r.id = o.rule_id GROUP BY r.id"))
            {
                int result;
                while ((result = Native.sqlite3_step(coverage.Handle)) == Row)
                {
                    DateTime first = ParseRecurrenceDate(ReadText(coverage.Handle, 0));
                    int interval = (int)Native.sqlite3_column_int64(coverage.Handle, 1);
                    DateTime latest = ParseRecurrenceDate(ReadText(coverage.Handle, 2));
                    long count = Native.sqlite3_column_int64(coverage.Handle, 3);
                    long unique = Native.sqlite3_column_int64(coverage.Handle, 4);
                    if (count != unique || count != (latest - first).Days / interval + 1)
                        throw new IOException("백업의 반복 회차가 중간에 빠졌거나 중복되어 있습니다.");
                }
                store.Check(result, Done);
            }
        }

        private static void ValidateTimestamps(IntPtr backup, string sql)
        {
            using (var statement = PrepareBackupValidation(backup, sql))
            {
                int result;
                while ((result = Native.sqlite3_step(statement.Handle)) == Row)
                {
                    if (!ParseDate(ReadText(statement.Handle, 0)).HasValue)
                        throw new FormatException("필수 날짜 또는 시각이 없습니다.");
                }
                if (result != Done)
                    throw BackupError(backup, "백업 날짜 및 시각을 읽지 못했습니다.");
            }
        }

        private static bool RequireSnapshotTable(IntPtr backup, string table, bool optional, params string[] requiredColumns)
        {
            using (var entry = PrepareBackupValidation(backup,
                "SELECT type FROM sqlite_master WHERE name = '" + table + "' COLLATE NOCASE"))
            {
                int result = Native.sqlite3_step(entry.Handle);
                if (result == Done && optional)
                    return false;
                if (result != Row || ReadText(entry.Handle, 0) != "table")
                    throw new IOException("백업에 올바른 테이블이 없습니다. " + table);
            }

            var columns = ReadSnapshotColumns(backup, table);
            foreach (string column in requiredColumns)
                if (!columns.Contains(column))
                    throw new IOException("백업 테이블에 필요한 열이 없습니다. " + table);
            return true;
        }

        private static HashSet<string> ReadSnapshotColumns(IntPtr backup, string table)
        {
            var columns = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            using (var info = PrepareBackupValidation(backup, "PRAGMA table_info(" + table + ")"))
            {
                int result;
                while ((result = Native.sqlite3_step(info.Handle)) == Row)
                    columns.Add(ReadText(info.Handle, 1));
                if (result != Done)
                    throw BackupError(backup, "백업 테이블의 열을 읽지 못했습니다.");
            }
            return columns;
        }

        private static Statement PrepareBackupValidation(IntPtr backup, string sql)
        {
            IntPtr handle;
            if (Native.sqlite3_prepare_v2(backup, Utf8(sql), -1, out handle, IntPtr.Zero) != Ok)
                throw BackupError(backup, "백업 검증을 시작하지 못했습니다.");
            return new Statement(handle);
        }

        private static IntPtr OpenBackupDatabase(string path, int mode)
        {
            IntPtr handle;
            if (Native.sqlite3_open_v2(Utf8(path), out handle, mode, IntPtr.Zero) == Ok)
                return handle;
            try
            {
                throw BackupError(handle, "백업 파일을 열지 못했습니다.");
            }
            finally
            {
                if (handle != IntPtr.Zero)
                    Native.sqlite3_close_v2(handle);
            }
        }

        private static IOException BackupError(IntPtr handle, string message)
        {
            return new IOException(handle == IntPtr.Zero ? message
                : message + " " + ReadCString(Native.sqlite3_errmsg(handle)));
        }

        private static class BackupNative
        {
            private const string Dll = "winsqlite3.dll";

            [DllImport(Dll, CallingConvention = CallingConvention.Cdecl)]
            internal static extern IntPtr sqlite3_backup_init(IntPtr target, byte[] targetName, IntPtr source, byte[] sourceName);

            [DllImport(Dll, CallingConvention = CallingConvention.Cdecl)]
            internal static extern int sqlite3_backup_step(IntPtr backup, int pages);

            [DllImport(Dll, CallingConvention = CallingConvention.Cdecl)]
            internal static extern int sqlite3_backup_finish(IntPtr backup);
        }
    }
}
