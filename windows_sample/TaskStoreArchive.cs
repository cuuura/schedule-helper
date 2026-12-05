using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;

namespace ScheduleHelperSample
{
    internal sealed class ArchivedTask
    {
        internal long Id;
        internal string Title;
        internal DateTime ArchivedUtc;
        internal bool AnnualCancellation;
    }

    internal sealed class AnnualCancellationConfirmation
    {
        internal long TaskId;
        internal string Title;
        internal int Year;
    }

    internal sealed class ArchivedSourceCounts
    {
        internal int Removable;
        internal int Shared;
    }

    internal sealed partial class TaskStore
    {
        private const string ActiveTaskFilter = "NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=tasks.id)";

        private void EnsureArchiveSchema()
        {
            bool firstSourceSchema = ReadSnapshotColumns(database, "ai_task_sources").Count == 0;
            Execute("CREATE TABLE IF NOT EXISTS task_archive (" +
                "task_id INTEGER PRIMARY KEY REFERENCES tasks(id), archived_utc TEXT NOT NULL, " +
                "annual_cancellation INTEGER NOT NULL DEFAULT 0 CHECK(annual_cancellation IN (0,1)))");
            Execute("CREATE TABLE IF NOT EXISTS ai_task_sources (task_id INTEGER NOT NULL REFERENCES tasks(id), " +
                "request_id INTEGER NOT NULL REFERENCES ai_registration_requests(id), PRIMARY KEY(task_id,request_id))");
            Execute("CREATE INDEX IF NOT EXISTS ai_task_sources_request ON ai_task_sources(request_id)");
            Execute("CREATE TABLE IF NOT EXISTS ai_deleted_sources (request_id INTEGER PRIMARY KEY " +
                "REFERENCES ai_registration_requests(id), deleted_utc TEXT NOT NULL)");
            Execute("CREATE TABLE IF NOT EXISTS annual_cancellation_checks (task_id INTEGER PRIMARY KEY " +
                "REFERENCES task_archive(task_id), requested_utc TEXT NOT NULL, answered_utc TEXT, " +
                "answer TEXT CHECK(answer IN ('올해 해당 없음','다시 올 수 있음')), " +
                "CHECK((answered_utc IS NULL)=(answer IS NULL)))");

            // Before general source links existed, automatic registration retained exact task IDs.
            if (firstSourceSchema)
                Execute("INSERT OR IGNORE INTO ai_task_sources(task_id,request_id) SELECT task_id,request_id " +
                    "FROM ai_registration_auto_tasks WHERE task_id IS NOT NULL");
        }

        internal IReadOnlyList<ArchivedTask> ListArchivedTasks()
        {
            return WorkspaceRows("SELECT t.id,t.title,a.archived_utc,a.annual_cancellation FROM task_archive a " +
                "JOIN tasks t ON t.id=a.task_id ORDER BY a.archived_utc DESC,t.id DESC", 4)
                .Select(row => new ArchivedTask
                {
                    Id = Int64.Parse(row[0], CultureInfo.InvariantCulture),
                    Title = row[1],
                    ArchivedUtc = ParseDate(row[2]).Value,
                    AnnualCancellation = row[3] == "1"
                }).ToList();
        }

        internal bool ArchiveTask(long taskId)
        {
            bool archived = false;
            WriteTransaction(delegate { archived = ArchiveTaskCore(taskId, false); });
            return archived;
        }

        internal bool RestoreArchivedTask(long taskId)
        {
            bool restored = false;
            WriteTransaction(delegate
            {
                string id = ArchiveKey(taskId);
                WorkspaceChange("DELETE FROM task_archive WHERE task_id=? AND annual_cancellation=0", id);
                if (Native.sqlite3_changes(database) == 0)
                    return;
                WorkspaceChange("DELETE FROM workspace_cancelled WHERE task_id=?", id);
                WriteArchiveHistory(id, "보관 해제");
                restored = true;
            });
            return restored;
        }

        private bool ArchiveTaskCore(long taskId, bool annualCancellation)
        {
            string id = ArchiveKey(taskId);
            WorkspaceChange("INSERT OR IGNORE INTO task_archive(task_id,archived_utc,annual_cancellation) " +
                "SELECT id,?,? FROM tasks WHERE id=?", FormatDate(DateTime.UtcNow), annualCancellation ? "1" : "0", id);
            if (Native.sqlite3_changes(database) == 0)
                return false;
            WorkspaceChange("UPDATE missed_reminders SET acknowledged=1 WHERE task_id=? AND acknowledged=0", id);
            WriteArchiveHistory(id, annualCancellation ? "연간 전환 업무 취소" : "보관");
            return true;
        }

        private void WriteArchiveHistory(string id, string action)
        {
            WorkspaceChange("INSERT INTO task_history(task_id,title,event,at_utc) SELECT id,title,?,? FROM tasks WHERE id=?",
                action, FormatDate(DateTime.UtcNow), id);
        }

        private static string ArchiveKey(long taskId)
        {
            return taskId.ToString(CultureInfo.InvariantCulture);
        }

        private void LinkAiTaskSource(long taskId, long requestId)
        {
            WorkspaceChange("INSERT INTO ai_task_sources(task_id,request_id) " +
                "SELECT ?,id FROM ai_registration_requests WHERE id=? AND NOT EXISTS (" +
                "SELECT 1 FROM ai_deleted_sources d WHERE d.request_id=ai_registration_requests.id)",
                ArchiveKey(taskId), ArchiveKey(requestId));
        }

        internal ArchivedSourceCounts ReadArchivedSourceCounts(long taskId)
        {
            return CountArchiveSources(ReadArchiveSources(taskId));
        }

        private List<string[]> ReadArchiveSources(long taskId)
        {
            return WorkspaceRows("SELECT r.id, r.state IN ('pending','ready') OR EXISTS (" +
                "SELECT 1 FROM ai_task_sources other WHERE other.request_id=r.id AND other.task_id<>a.task_id) " +
                "FROM task_archive a JOIN ai_task_sources s ON s.task_id=a.task_id " +
                "JOIN ai_registration_requests r ON r.id=s.request_id WHERE a.task_id=? ORDER BY r.id", 2, ArchiveKey(taskId));
        }

        private static ArchivedSourceCounts CountArchiveSources(List<string[]> sources)
        {
            return new ArchivedSourceCounts
            {
                Removable = sources.Count(row => row[1] == "0"),
                Shared = sources.Count(row => row[1] == "1")
            };
        }

        internal ArchivedSourceCounts DeleteArchivedTaskSources(long taskId, ArchivedSourceCounts expected)
        {
            if (expected == null)
                throw new ArgumentNullException("expected");

            // Clear deleted record contents from reusable pages of the live SQLite file.
            using (var secureDelete = Prepare("PRAGMA secure_delete=ON"))
            {
                Check(Native.sqlite3_step(secureDelete.Handle), Row);
                Check(Native.sqlite3_step(secureDelete.Handle), Done);
            }

            ArchivedSourceCounts removed = null;
            WriteTransaction(delegate
            {
                var sources = ReadArchiveSources(taskId);
                removed = CountArchiveSources(sources);
                if (removed.Removable != expected.Removable || removed.Shared != expected.Shared ||
                    WorkspaceRows("SELECT 1 FROM task_archive WHERE task_id=?", 1, ArchiveKey(taskId)).Count != 1)
                    throw new InvalidOperationException("원본 연결이 변경되었습니다. 보관함에서 다시 확인하세요.");

                foreach (string[] source in sources)
                {
                    string requestId = source[0];
                    if (source[1] != "0")
                        continue; // Keep a copy for another task or unresolved proposals.
                    WorkspaceChange("DELETE FROM ai_registration_images WHERE request_id=?", requestId);
                    WorkspaceChange("DELETE FROM ai_registration_documents WHERE request_id=?", requestId);
                    WorkspaceChange("UPDATE ai_registration_requests SET input='',memo='' WHERE id=?", requestId);
                    WorkspaceChange("INSERT INTO ai_deleted_sources(request_id,deleted_utc) VALUES (?,?)",
                        requestId, FormatDate(DateTime.UtcNow));
                }

                if (sources.Count != 0)
                {
                    WorkspaceChange("DELETE FROM ai_task_sources WHERE task_id=?", ArchiveKey(taskId));
                    WriteArchiveHistory(ArchiveKey(taskId), "원본 삭제 또는 연결 해제");
                }
            });
            return removed;
        }

        internal bool CanCancelAnnualTask(long taskId)
        {
            return ReadAnnualCancellationTarget(taskId).Count != 0;
        }

        private List<string[]> ReadAnnualCancellationTarget(long taskId)
        {
            return WorkspaceRows("SELECT d.title,d.category,d.year FROM annual_decisions d " +
                "JOIN tasks t ON t.id=d.task_id WHERE t.id=? AND t.completed_at IS NULL " +
                "AND d.state='올해도 진행' AND NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=t.id)", 3,
                ArchiveKey(taskId));
        }

        internal bool CancelAnnualTask(long taskId)
        {
            bool cancelled = false;
            WriteTransaction(delegate
            {
                if (ReadAnnualCancellationTarget(taskId).Count != 1 || !ArchiveTaskCore(taskId, true))
                    return;
                WorkspaceChange("INSERT INTO annual_cancellation_checks(task_id,requested_utc) VALUES (?,?)",
                    ArchiveKey(taskId), FormatDate(DateTime.UtcNow));
                cancelled = true;
            });
            return cancelled;
        }

        internal IReadOnlyList<AnnualCancellationConfirmation> ListAnnualCancellationConfirmations()
        {
            return WorkspaceRows("SELECT c.task_id,t.title,d.year FROM annual_cancellation_checks c " +
                "JOIN tasks t ON t.id=c.task_id JOIN annual_decisions d ON d.task_id=c.task_id " +
                "WHERE c.answer IS NULL ORDER BY c.requested_utc,c.task_id", 3)
                .Select(row => new AnnualCancellationConfirmation
                {
                    TaskId = Int64.Parse(row[0], CultureInfo.InvariantCulture),
                    Title = row[1],
                    Year = Int32.Parse(row[2], CultureInfo.InvariantCulture)
                }).ToList();
        }

        internal bool ResolveAnnualCancellation(long taskId, bool returnsThisYear)
        {
            bool answered = false;
            WriteTransaction(delegate
            {
                string id = ArchiveKey(taskId);
                string choice = returnsThisYear ? "다시 올 수 있음" : "올해 해당 없음";
                WorkspaceChange("UPDATE annual_cancellation_checks SET answered_utc=?,answer=? " +
                    "WHERE task_id=? AND answer IS NULL", FormatDate(DateTime.UtcNow), choice, id);
                if (Native.sqlite3_changes(database) == 0)
                    return;
                WorkspaceChange("UPDATE annual_decisions SET state=?,task_id=NULL WHERE task_id=? AND state='올해도 진행'",
                    choice, id);
                if (Native.sqlite3_changes(database) != 1)
                    throw new InvalidOperationException("연간 업무 연결이 변경되어 취소 확인을 저장할 수 없습니다.");
                WriteArchiveHistory(id, choice);
                answered = true;
            });
            return answered;
        }
    }
}
