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
                bool hasAiDocuments = RequireSnapshotTable(backup, "ai_registration_documents", true,
                    "request_id", "position", "file_name", "data", "extracted_text", "status", "detail");
                if (hasAiDocuments && !hasAiImages)
                    throw new IOException("백업에 첨부 문서의 원본 자료가 없습니다.");
                bool hasAiPolicy = RequireSnapshotTable(backup, "ai_registration_policy", true,
                    "request_id", "mode", "applied_utc", "undone_utc");
                bool hasAutoTasks = RequireSnapshotTable(backup, "ai_registration_auto_tasks", true,
                    "request_id", "position", "task_id", "created_utc");
                if (hasAiPolicy != hasAutoTasks || (hasAiPolicy && (!hasAiImages || !hasDeadlines || !hasSettings)))
                    throw new IOException("백업에 AI 자동 등록과 실행 취소 정보가 함께 있어야 합니다.");
                bool hasArchive = RequireSnapshotTable(backup, "task_archive", true, "task_id", "archived_utc", "annual_cancellation");
                bool hasSourceLinks = RequireSnapshotTable(backup, "ai_task_sources", true, "task_id", "request_id");
                bool hasSourceDeletes = RequireSnapshotTable(backup, "ai_deleted_sources", true, "request_id", "deleted_utc");
                bool hasAnnualChecks = RequireSnapshotTable(backup, "annual_cancellation_checks", true,
                    "task_id", "requested_utc", "answered_utc", "answer");
                if (hasArchive != hasSourceLinks || hasArchive != hasSourceDeletes || hasArchive != hasAnnualChecks ||
                    (hasArchive && !hasAiPolicy))
                    throw new IOException("백업에 보관 업무, 원본 연결과 취소 확인 정보가 함께 있어야 합니다.");

                try
                {
                    store.List(includeArchived: true);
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
                        ValidateAiBackup(store, hasAiImages, hasSourceDeletes, hasAiDocuments);
                    ValidateAiReceiptBackup(store, hasAiImages);
                    ValidateAiDocumentSuggestionBackup(store, hasAiRequests);
                    ValidateAiReferenceNoticeBackup(store, hasAiRequests);
                    if (hasAiPolicy)
                        ValidateAiReviewBackup(store);
                    if (hasArchive)
                        ValidateArchiveBackup(store, hasAiDocuments);
                    ValidateDocumentKeyBackup(store, hasArchive);
                    ValidateWorkspaceBackup(store);
                    ValidateChatBackup(store);
                    ValidateInsightsBackup(store);
                    ValidateTaskPlanBackup(store, hasArchive);
                    ValidateNotificationBackup(store, hasSettings, hasArchive);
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

        private static void ValidateAiReceiptBackup(TaskStore store, bool hasRevision)
        {
            if (!RequireSnapshotTable(store.database, "ai_registration_receipts", true,
                "request_id", "revision", "review_mode", "response"))
                return;
            if (!hasRevision)
                throw new IOException("백업에 저장된 분석 응답의 원본 자료가 없습니다.");

            RejectBackupRows(store, "SELECT 1 FROM ai_registration_receipts a " +
                "LEFT JOIN ai_registration_requests r ON r.id=a.request_id WHERE r.id IS NULL OR r.state IS NOT 'pending' " +
                "OR typeof(a.revision)<>'integer' OR a.revision<0 OR a.revision IS NOT r.revision " +
                "OR typeof(a.review_mode)<>'integer' OR a.review_mode NOT IN (0,1,2) " +
                "OR typeof(a.response)<>'text' OR instr(a.response,char(0))>0 OR length(CAST(a.response AS BLOB))>" +
                MaxAiReceiptBytes.ToString(CultureInfo.InvariantCulture) +
                " UNION ALL SELECT 1 FROM ai_registration_receipts GROUP BY request_id HAVING COUNT(*)<>1 LIMIT 1",
                "백업에 원본과 일치하지 않는 분석 응답이 있습니다.");
            using (var receipts = store.Prepare("SELECT CAST(response AS BLOB) FROM ai_registration_receipts"))
            {
                int state;
                while ((state = Native.sqlite3_step(receipts.Handle)) == Row)
                {
                    IntPtr value = AiNative.sqlite3_column_blob(receipts.Handle, 0);
                    int count = Native.sqlite3_column_bytes(receipts.Handle, 0);
                    if (count == 0)
                        continue;
                    if (value == IntPtr.Zero || count < 0 || count > MaxAiReceiptBytes)
                        throw new IOException("백업의 분석 응답을 읽지 못했습니다.");
                    var bytes = new byte[count];
                    Marshal.Copy(value, bytes, 0, count);
                    ReceiptEncoding.GetString(bytes);
                }
                store.Check(state, Done);
            }
        }

        private static void ValidateAiDocumentSuggestionBackup(TaskStore store, bool hasAiRequests)
        {
            if (!RequireSnapshotTable(store.database, "ai_document_suggestions", true,
                "request_id", "number", "sender", "issued", "evidence"))
                return;
            if (!hasAiRequests)
                throw new IOException("백업에 공문 식별 제안의 원본 자료가 없습니다.");
            RejectBackupRows(store, "SELECT 1 FROM ai_document_suggestions d " +
                "LEFT JOIN ai_registration_requests r ON r.id=d.request_id WHERE r.id IS NULL OR r.state IS NOT 'ready' " +
                "OR (d.number IS NULL AND d.sender IS NULL AND d.issued IS NULL) " +
                "OR (d.number IS NOT NULL AND (typeof(d.number)<>'text' OR trim(d.number)='' OR length(d.number)>160)) " +
                "OR (d.sender IS NOT NULL AND (typeof(d.sender)<>'text' OR trim(d.sender)='' OR length(d.sender)>160)) " +
                "OR typeof(d.evidence)<>'text' OR trim(d.evidence)='' OR length(d.evidence)>300 " +
                "OR instr(d.evidence,char(0))>0 OR instr(d.number,char(0))>0 OR instr(d.sender,char(0))>0 " +
                "UNION ALL SELECT 1 FROM ai_document_suggestions GROUP BY request_id HAVING COUNT(*)<>1 LIMIT 1",
                "백업에 올바르지 않은 공문 식별 제안이 있습니다.");
            ValidateCalendarDates(store, "SELECT issued FROM ai_document_suggestions WHERE issued IS NOT NULL");
        }

        private static void ValidateAiReferenceNoticeBackup(TaskStore store, bool hasAiRequests)
        {
            if (!RequireSnapshotTable(store.database, "ai_reference_notices", true, "request_id", "reason"))
                return;
            if (!hasAiRequests)
                throw new IOException("백업에 참고 표시의 원본 자료가 없습니다.");
            RejectBackupRows(store, "SELECT 1 FROM ai_reference_notices n " +
                "LEFT JOIN ai_registration_requests r ON r.id=n.request_id WHERE r.id IS NULL OR r.state IS NOT 'ready' " +
                "OR typeof(n.reason)<>'text' OR trim(n.reason)='' OR length(n.reason)>300 OR instr(n.reason,char(0))>0 " +
                "OR EXISTS (SELECT 1 FROM ai_registration_items i WHERE i.request_id=n.request_id) " +
                "UNION ALL SELECT 1 FROM ai_reference_notices GROUP BY request_id HAVING COUNT(*)<>1 LIMIT 1",
                "백업에 올바르지 않은 참고 표시가 있습니다.");
        }

        private static void ValidateTaskPlanBackup(TaskStore store, bool hasArchive)
        {
            IntPtr db = store.database;
            bool plans = RequireSnapshotTable(db, "task_plan", true, "task_id", "internal_due", "due_time", "condition",
                "completion_check", "priority", "lead_days", "anchor_task", "anchor_event");
            bool cancelled = RequireSnapshotTable(db, "workspace_cancelled", true, "task_id", "at_utc");
            if (plans != cancelled || (plans && !hasArchive))
                throw new IOException("백업에 업무 상세 및 취소 정보가 함께 있어야 합니다.");
            if (!plans)
                return;

            RejectBackupRows(store, "SELECT 1 FROM task_plan p LEFT JOIN tasks t ON t.id=p.task_id " +
                "LEFT JOIN tasks a ON a.id=p.anchor_task WHERE t.id IS NULL OR p.condition IS NULL " +
                "OR length(p.condition)>500 OR p.completion_check IS NULL OR length(p.completion_check)>500 " +
                "OR p.priority IS NULL OR p.priority NOT BETWEEN 0 AND 2 OR p.lead_days IS NULL " +
                "OR p.lead_days NOT BETWEEN 0 AND 366 OR (p.anchor_task IS NOT NULL AND " +
                "(a.id IS NULL OR p.anchor_task=p.task_id OR p.anchor_event IS NOT NULL)) " +
                "UNION ALL SELECT 1 FROM workspace_cancelled c LEFT JOIN task_archive a ON a.task_id=c.task_id " +
                "WHERE a.task_id IS NULL OR a.annual_cancellation<>0 LIMIT 1",
                "백업에 올바르지 않은 업무 상세 또는 취소 정보가 있습니다.");
            ValidateTimestamps(db, "SELECT at_utc FROM workspace_cancelled");
            ValidateCalendarDates(store, "SELECT internal_due FROM task_plan WHERE internal_due IS NOT NULL");
            foreach (string[] row in store.WorkspaceRows("SELECT due_time FROM task_plan WHERE due_time IS NOT NULL", 1))
                ParseBackupClock(row[0]);
            store.ReadTaskPlans();
        }

        private static void ValidateNotificationBackup(TaskStore store, bool hasSettings, bool hasArchive)
        {
            IntPtr db = store.database;
            bool hasDispatch = RequireSnapshotTable(db, "notification_dispatch", true,
                "id", "task_id", "intended_utc", "state", "acknowledged");
            if (hasDispatch)
            {
                RejectBackupRows(store, "SELECT 1 FROM notification_dispatch WHERE task_id IS NULL OR task_id<1 " +
                    "OR state IS NULL OR state NOT IN ('attempting','delivered','unknown') " +
                    "OR acknowledged IS NULL OR acknowledged NOT IN (0,1) OR (acknowledged=1 AND state<>'unknown') " +
                    "UNION ALL SELECT 1 FROM notification_dispatch GROUP BY task_id,intended_utc HAVING COUNT(*)<>1 LIMIT 1",
                    "백업에 올바르지 않은 알림 발송 기록이 있습니다.");
                ValidateTimestamps(db, "SELECT intended_utc FROM notification_dispatch");
            }
            if (RequireSnapshotTable(db, "notification_snoozes", true, "task_id", "due_utc"))
            {
                if (!hasDispatch || !hasArchive)
                    throw new IOException("백업에 연기된 알림의 발송 또는 보관 정보가 없습니다.");
                RejectBackupRows(store, "SELECT 1 FROM notification_snoozes s LEFT JOIN tasks t ON t.id=s.task_id " +
                    "LEFT JOIN task_archive a ON a.task_id=s.task_id WHERE t.id IS NULL OR t.completed_at IS NOT NULL " +
                    "OR a.task_id IS NOT NULL UNION ALL SELECT 1 FROM notification_snoozes " +
                    "GROUP BY task_id HAVING COUNT(*)<>1 LIMIT 1", "백업에 올바르지 않은 알림 연기 기록이 있습니다.");
                foreach (string[] row in store.WorkspaceRows("SELECT due_utc FROM notification_snoozes", 1))
                {
                    DateTime? due = ParseDate(row[0]);
                    if (!due.HasValue || FormatDate(due.Value) != row[0])
                        throw new IOException("백업의 연기된 알림 시각 형식이 올바르지 않습니다.");
                }
            }
            if (!hasSettings)
                return;

            RejectBackupRows(store, "SELECT 1 FROM sample_settings WHERE key GLOB 'workday_override:*' AND value IS NULL LIMIT 1",
                "백업의 근무일 설정이 올바르지 않습니다.");
            store.ListWorkdayOverrides();
            foreach (string[] row in store.WorkspaceRows("SELECT key,value FROM sample_settings WHERE key IN " +
                "('notification_mode','notification_quiet_hours','source_retention') " +
                "OR key GLOB 'notification_task:*' OR key GLOB 'notification_category:*'", 2))
            {
                string key = row[0];
                string value = row[1];
                if (key == "source_retention")
                {
                    if (value != "all" && value != "extracted")
                        throw new FormatException("자료 보관 설정을 읽을 수 없습니다.");
                }
                else if (key == "notification_quiet_hours")
                {
                    string[] pair = value == null ? new string[0] : value.Split('/');
                    if (pair.Length != 2 || ParseBackupClock(pair[0]) == ParseBackupClock(pair[1]))
                        throw new FormatException("조용한 시간 설정을 읽을 수 없습니다.");
                }
                else
                {
                    int mode;
                    if (!Int32.TryParse(value, NumberStyles.None, CultureInfo.InvariantCulture, out mode) || mode > 3)
                        throw new FormatException("알림 강도 설정을 읽을 수 없습니다.");
                    const string taskPrefix = "notification_task:";
                    if (key.StartsWith(taskPrefix, StringComparison.Ordinal))
                    {
                        long taskId;
                        if (!Int64.TryParse(key.Substring(taskPrefix.Length), NumberStyles.None,
                            CultureInfo.InvariantCulture, out taskId) || taskId < 1)
                            throw new FormatException("업무별 알림 설정을 읽을 수 없습니다.");
                    }
                }
            }
        }

        private static TimeSpan ParseBackupClock(string value)
        {
            return TimeSpan.ParseExact(value, @"hh\:mm", CultureInfo.InvariantCulture);
        }

        private static void ValidateDocumentKeyBackup(TaskStore store, bool hasArchive)
        {
            if (!RequireSnapshotTable(store.database, "source_document_keys", true, "request_id", "number", "sender", "issued"))
                return;
            if (!hasArchive)
                throw new IOException("백업에 공문 식별 정보와 원본 연결이 함께 있어야 합니다.");
            RejectBackupRows(store, "SELECT 1 FROM source_document_keys k " +
                "LEFT JOIN ai_registration_requests r ON r.id=k.request_id " +
                "LEFT JOIN ai_deleted_sources d ON d.request_id=k.request_id " +
                "WHERE r.id IS NULL OR d.request_id IS NOT NULL OR k.number IS NULL OR trim(k.number)='' " +
                "OR length(k.number)>160 OR k.sender IS NULL OR trim(k.sender)='' OR length(k.sender)>160 LIMIT 1",
                "백업에 올바르지 않은 공문 식별 정보가 있습니다.");
            ValidateCalendarDates(store, "SELECT issued FROM source_document_keys");
        }

        private static void ValidateWorkspaceBackup(TaskStore store)
        {
            IntPtr backup = store.database;
            bool board = RequireSnapshotTable(backup, "task_board", true, "task_id", "state", "category", "recheck_date");
            bool history = RequireSnapshotTable(backup, "task_history", true, "id", "task_id", "title", "event", "at_utc");
            bool observations = RequireSnapshotTable(backup, "annual_observations", true, "title", "category", "observed", "anchor");
            bool academic = RequireSnapshotTable(backup, "academic_events", true, "name", "day");
            bool decisions = RequireSnapshotTable(backup, "annual_decisions", true, "title", "category", "year", "state", "task_id");
            if (board != history || board != observations || board != academic || board != decisions)
                throw new IOException("백업에 업무 진행판, 기록 및 연간 업무 정보가 함께 있어야 합니다.");
            if (!board)
                return;

            RejectBackupRows(store, "SELECT 1 FROM task_board b LEFT JOIN tasks t ON t.id=b.task_id " +
                "WHERE t.id IS NULL OR b.category IS NULL OR b.state IS NULL OR b.state NOT IN ('할 일','하는 중','기다리는 중') " +
                "OR (b.recheck_date IS NOT NULL AND b.state<>'기다리는 중') " +
                "UNION ALL SELECT 1 FROM task_history WHERE task_id IS NULL OR task_id<1 OR title IS NULL " +
                "OR trim(title)='' OR event IS NULL OR trim(event)='' " +
                "UNION ALL SELECT 1 FROM annual_observations WHERE title IS NULL OR trim(title)='' " +
                "OR category IS NULL OR anchor IS NULL " +
                "UNION ALL SELECT 1 FROM academic_events WHERE name IS NULL OR trim(name)='' " +
                "UNION ALL SELECT 1 FROM annual_decisions d LEFT JOIN tasks t ON t.id=d.task_id WHERE d.title IS NULL " +
                "OR trim(d.title)='' OR d.category IS NULL OR d.year IS NULL OR d.year NOT BETWEEN 1 AND 9999 " +
                "OR d.state IS NULL OR d.state NOT IN ('올해도 진행','아직 모름','올해 해당 없음','다시 올 수 있음') " +
                "OR (d.task_id IS NOT NULL AND (d.state<>'올해도 진행' OR t.id IS NULL)) " +
                "OR (d.task_id IS NULL AND d.state='올해도 진행') LIMIT 1",
                "백업에 올바르지 않은 업무 진행판, 기록 또는 연간 정보가 있습니다.");
            ValidateTimestamps(backup, "SELECT at_utc FROM task_history");
            ValidateCalendarDates(store, "SELECT recheck_date FROM task_board WHERE recheck_date IS NOT NULL " +
                "UNION ALL SELECT observed FROM annual_observations UNION ALL SELECT day FROM academic_events");
            ValidateWaitingBackup(store);
        }

        private static void ValidateChatBackup(TaskStore store)
        {
            IntPtr backup = store.database;
            bool chat = RequireSnapshotTable(backup, "workspace_chat", true, "id", "task_id", "title", "original_due",
                "question", "answer", "action", "new_due", "state", "applied_at");
            bool instances = RequireSnapshotTable(backup, "task_instances", true, "task_id", "instance");
            bool imports = RequireSnapshotTable(backup, "history_import_drafts", true, "id", "original", "draft", "state");
            if (instances)
            {
                if (!chat || !ReadSnapshotColumns(backup, "workspace_chat").Contains("instance"))
                    throw new IOException("백업의 업무 인스턴스와 AI 대화 연결이 올바르지 않습니다.");
                RejectBackupRows(store, "SELECT 1 FROM task_instances i LEFT JOIN tasks t ON t.id=i.task_id " +
                    "WHERE t.id IS NULL OR i.instance IS NULL OR length(i.instance)<>32 OR i.instance GLOB '*[^0-9A-F]*' " +
                    "UNION ALL SELECT 1 FROM tasks t LEFT JOIN task_instances i ON i.task_id=t.id WHERE i.task_id IS NULL " +
                    "UNION ALL SELECT 1 FROM workspace_chat c LEFT JOIN task_instances i ON i.task_id=c.task_id " +
                    "WHERE c.state IN ('pending','review','applied') AND (i.instance IS NULL OR i.instance IS NOT c.instance) LIMIT 1",
                    "백업에 연결을 확인할 수 없는 AI 대화가 있습니다.");
            }
            if (chat)
            {
                RejectBackupRows(store, "SELECT 1 FROM workspace_chat WHERE task_id IS NULL OR task_id<1 OR title IS NULL " +
                    "OR trim(title)='' OR question IS NULL OR trim(question)='' OR length(question)>4000 " +
                    "OR instr(question,char(0))>0 OR state IS NULL " +
                    "OR state NOT IN ('pending','review','answered','applied','dismissed','undone') " +
                    "OR (state IN ('review','applied','undone') AND (action IS NULL OR action NOT IN ('COMPLETE','DEADLINE'))) " +
                    "OR (state='answered' AND action IS NOT 'NONE') " +
                    "OR (action='DEADLINE' AND new_due IS NULL) OR (action IS NOT 'DEADLINE' AND new_due IS NOT NULL) " +
                    "OR (state IN ('applied','undone') AND applied_at IS NULL) LIMIT 1",
                    "백업에 올바르지 않은 AI 대화 또는 적용 기록이 있습니다.");
                ValidateCalendarDates(store, "SELECT original_due FROM workspace_chat WHERE original_due IS NOT NULL " +
                    "UNION ALL SELECT new_due FROM workspace_chat WHERE new_due IS NOT NULL");
                ValidateTimestamps(backup, "SELECT applied_at FROM workspace_chat WHERE applied_at IS NOT NULL");
            }
            if (imports)
                RejectBackupRows(store, "SELECT 1 FROM history_import_drafts WHERE original IS NULL OR trim(original)='' " +
                    "OR length(original)>8000 OR state IS NULL OR state NOT IN ('pending','ready','done') " +
                    "OR (state IN ('ready','done') AND draft IS NULL) LIMIT 1",
                    "백업에 올바르지 않은 업무일지 가져오기 초안이 있습니다.");
        }

        private static void ValidateInsightsBackup(TaskStore store)
        {
            IntPtr backup = store.database;
            bool proposals = RequireSnapshotTable(backup, "habit_proposals", true, "id", "title", "category",
                "interval_days", "state", "proposed_utc", "first_local");
            bool evidence = RequireSnapshotTable(backup, "habit_evidence", true, "proposal_id", "task_id", "completed_utc");
            bool occurrences = RequireSnapshotTable(backup, "habit_reminder_occurrences", true, "proposal_id", "local_day", "task_id");
            if (proposals != evidence || proposals != occurrences)
                throw new IOException("백업에 학습 제안, 완료 근거 및 알림 정보가 함께 있어야 합니다.");
            if (!proposals)
                return;

            RejectBackupRows(store, "SELECT 1 FROM habit_proposals h WHERE h.title IS NULL OR trim(h.title)='' " +
                "OR h.category IS NULL OR h.interval_days IS NULL OR h.interval_days NOT IN (1,7) OR h.state IS NULL " +
                "OR h.state NOT IN ('pending','active','dismissed','stopped') " +
                "OR (h.state IN ('active','stopped'))<>(h.first_local IS NOT NULL) " +
                "OR (SELECT COUNT(*) FROM habit_evidence e WHERE e.proposal_id=h.id)<>3 " +
                "UNION ALL SELECT 1 FROM habit_evidence e LEFT JOIN tasks t ON t.id=e.task_id " +
                "LEFT JOIN habit_proposals h ON h.id=e.proposal_id WHERE t.id IS NULL OR h.id IS NULL " +
                "UNION ALL SELECT 1 FROM habit_reminder_occurrences o LEFT JOIN tasks t ON t.id=o.task_id " +
                "LEFT JOIN habit_proposals h ON h.id=o.proposal_id WHERE t.id IS NULL OR h.id IS NULL " +
                "OR h.state NOT IN ('active','stopped') LIMIT 1", "백업에 올바르지 않은 학습 제안이 있습니다.");
            ValidateTimestamps(backup, "SELECT proposed_utc FROM habit_proposals UNION ALL SELECT completed_utc FROM habit_evidence");
            foreach (string[] row in store.WorkspaceRows("SELECT first_local FROM habit_proposals WHERE first_local IS NOT NULL", 1))
                ParseHabitTime(row[0]);
            foreach (string[] row in store.WorkspaceRows("SELECT h.first_local,h.interval_days,o.local_day " +
                "FROM habit_reminder_occurrences o JOIN habit_proposals h ON h.id=o.proposal_id", 3))
            {
                DateTime start = ParseHabitTime(row[0]);
                DateTime day = ParseCalendar(row[2]);
                int interval = Int32.Parse(row[1], CultureInfo.InvariantCulture);
                if (day < start.Date || (day - start.Date).Days % interval != 0)
                    throw new IOException("백업의 준비 알림 날짜와 반복 간격이 일치하지 않습니다.");
            }
        }

        private static void ValidateCalendarDates(TaskStore store, string sql)
        {
            foreach (string[] row in store.WorkspaceRows(sql, 1))
                ParseCalendar(row[0]);
        }

        private static void RejectBackupRows(TaskStore store, string sql, string error)
        {
            using (var statement = store.Prepare(sql))
                if (Native.sqlite3_step(statement.Handle) != Done)
                    throw new IOException(error);
        }

        private static void ValidateAiReviewBackup(TaskStore store)
        {
            ValidateTimestamps(store.database, "SELECT applied_utc FROM ai_registration_policy WHERE applied_utc IS NOT NULL " +
                "UNION ALL SELECT undone_utc FROM ai_registration_policy WHERE undone_utc IS NOT NULL " +
                "UNION ALL SELECT created_utc FROM ai_registration_auto_tasks");
            using (var invalid = store.Prepare("SELECT 1 FROM ai_registration_policy p " +
                "LEFT JOIN ai_registration_requests r ON r.id=p.request_id WHERE r.id IS NULL " +
                "OR r.state='pending' OR p.mode IS NULL OR p.mode NOT IN (1,2) " +
                "OR (p.undone_utc IS NOT NULL AND p.applied_utc IS NULL) " +
                "UNION ALL SELECT 1 FROM ai_registration_auto_tasks a " +
                "LEFT JOIN ai_registration_policy p ON p.request_id=a.request_id " +
                "LEFT JOIN ai_registration_items i ON i.request_id=a.request_id AND i.position=a.position " +
                "LEFT JOIN tasks t ON t.id=a.task_id WHERE p.applied_utc IS NULL OR i.position IS NULL " +
                "OR (a.task_id IS NULL AND p.undone_utc IS NULL) " +
                "OR (a.task_id IS NOT NULL AND (p.undone_utc IS NOT NULL OR t.id IS NULL " +
                "OR t.created_at<>a.created_utc OR i.approved<>1)) LIMIT 1"))
                if (Native.sqlite3_step(invalid.Handle) != Done)
                    throw new IOException("백업의 AI 자동 등록과 실행 취소 정보가 올바르지 않습니다.");
        }

        private static void ValidateArchiveBackup(TaskStore store, bool hasDocuments)
        {
            RequireSnapshotTable(store.database, "annual_decisions", false, "task_id", "year", "state");
            ValidateTimestamps(store.database, "SELECT archived_utc FROM task_archive " +
                "UNION ALL SELECT deleted_utc FROM ai_deleted_sources " +
                "UNION ALL SELECT requested_utc FROM annual_cancellation_checks " +
                "UNION ALL SELECT answered_utc FROM annual_cancellation_checks WHERE answered_utc IS NOT NULL");
            using (var invalid = store.Prepare("SELECT 1 FROM task_archive a LEFT JOIN tasks t ON t.id=a.task_id " +
                "LEFT JOIN annual_cancellation_checks c ON c.task_id=a.task_id WHERE t.id IS NULL " +
                "OR a.annual_cancellation IS NULL OR a.annual_cancellation NOT IN (0,1) " +
                "OR a.annual_cancellation<>(c.task_id IS NOT NULL) " +
                "UNION ALL SELECT 1 FROM annual_cancellation_checks c LEFT JOIN task_archive a ON a.task_id=c.task_id " +
                "WHERE a.task_id IS NULL OR (c.answered_utc IS NULL)<>(c.answer IS NULL) " +
                "OR (c.answer IS NOT NULL AND c.answer NOT IN ('올해 해당 없음','다시 올 수 있음')) " +
                "OR (c.answer IS NULL AND (SELECT COUNT(*) FROM annual_decisions d WHERE d.task_id=c.task_id AND d.state='올해도 진행')<>1) " +
                "UNION ALL SELECT 1 FROM ai_deleted_sources d LEFT JOIN ai_registration_requests r ON r.id=d.request_id " +
                "WHERE r.id IS NULL OR r.state NOT IN ('approved','dismissed') " +
                "OR r.input<>'' OR r.memo<>'' OR EXISTS (SELECT 1 FROM ai_registration_images i WHERE i.request_id=r.id) " +
                (hasDocuments ? "OR EXISTS (SELECT 1 FROM ai_registration_documents doc WHERE doc.request_id=r.id) " : "") +
                "UNION ALL SELECT 1 FROM ai_task_sources s LEFT JOIN tasks t ON t.id=s.task_id " +
                "LEFT JOIN ai_registration_requests r ON r.id=s.request_id WHERE t.id IS NULL OR r.id IS NULL " +
                "OR EXISTS (SELECT 1 FROM ai_deleted_sources d WHERE d.request_id=s.request_id) LIMIT 1"))
                if (Native.sqlite3_step(invalid.Handle) != Done)
                    throw new IOException("백업의 보관 업무 또는 원본 연결이 올바르지 않습니다.");
        }

        private static void ValidateAiBackup(TaskStore store, bool hasImages, bool hasSourceDeletes, bool hasDocuments)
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
            if (hasDocuments)
                children += " UNION ALL SELECT request_id FROM ai_registration_documents";
            using (var orphan = store.Prepare("SELECT 1 FROM (" + children + ") c " +
                "LEFT JOIN ai_registration_requests r ON r.id=c.request_id WHERE r.id IS NULL LIMIT 1"))
                if (Native.sqlite3_step(orphan.Handle) != Done)
                    throw new IOException("백업의 AI 제안 또는 캡처에 원본 자료가 없습니다.");

            string metadata = hasImages ? "memo,created_utc,revision,failed" : "'',NULL,0,0";
            string sourceDeleted = hasSourceDeletes
                ? "EXISTS (SELECT 1 FROM ai_deleted_sources d WHERE d.request_id=r.id)" : "0";
            using (var request = store.Prepare("SELECT id,input,state," + metadata + "," + sourceDeleted +
                " FROM ai_registration_requests r"))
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
                    int documentCount = hasDocuments ? store.ReadAiDocuments(id, includeData: false).Count : 0;
                    // Legacy approved and dismissed requests had their originals and items cleared.
                    bool removed = Native.sqlite3_column_int64(request.Handle, 7) == 1;
                    if (!removed && (active || created.HasValue || !String.IsNullOrEmpty(input) || imageCount != 0 || documentCount != 0))
                        ValidateAiInput(input, imageCount, documentCount);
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
