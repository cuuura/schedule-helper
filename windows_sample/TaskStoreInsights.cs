using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;

namespace ScheduleHelperSample
{
    internal sealed class HabitProposal
    {
        internal long Id;
        internal string Title;
        internal string Category;
        internal int IntervalDays;
        internal string State;
        internal DateTime? FirstLocal;
        internal IReadOnlyList<DateTime> Evidence;
    }

    internal sealed class WorkspaceSearchHit
    {
        internal string Kind;
        internal long Id;
        internal string Name;
        internal string Detail;
        internal string Timestamp;
    }

    internal sealed class WorkspaceReportGroup
    {
        internal string Category;
        internal int Created;
        internal int Completed;
        internal int Archived;
    }

    internal sealed partial class TaskStore
    {
        private const string HabitLocalFormat = "yyyy-MM-dd'T'HH:mm";

        private void EnsureInsightsSchema()
        {
            Execute("CREATE TABLE IF NOT EXISTS habit_proposals (id INTEGER PRIMARY KEY, title TEXT NOT NULL, " +
                "category TEXT NOT NULL, interval_days INTEGER NOT NULL CHECK(interval_days IN (1,7)), " +
                "state TEXT NOT NULL CHECK(state IN ('pending','active','dismissed','stopped')), proposed_utc TEXT NOT NULL, " +
                "first_local TEXT, CHECK((state IN ('active','stopped'))=(first_local IS NOT NULL)), " +
                "UNIQUE(title,category,interval_days))");
            Execute("CREATE TABLE IF NOT EXISTS habit_evidence (proposal_id INTEGER NOT NULL REFERENCES habit_proposals(id), " +
                "task_id INTEGER NOT NULL REFERENCES tasks(id), completed_utc TEXT NOT NULL, PRIMARY KEY(proposal_id,task_id))");
            Execute("CREATE TABLE IF NOT EXISTS habit_reminder_occurrences (proposal_id INTEGER NOT NULL REFERENCES habit_proposals(id), " +
                "local_day TEXT NOT NULL, task_id INTEGER NOT NULL UNIQUE REFERENCES tasks(id), PRIMARY KEY(proposal_id,local_day))");
        }

        internal int RefreshHabitProposals()
        {
            int added = 0;
            WriteTransaction(delegate
            {
                WorkspaceChange("DELETE FROM habit_evidence WHERE proposal_id IN (SELECT h.id FROM habit_proposals h " +
                    "WHERE h.state='pending' AND EXISTS (SELECT 1 FROM habit_evidence e LEFT JOIN tasks t ON t.id=e.task_id " +
                    "WHERE e.proposal_id=h.id AND t.completed_at IS NOT e.completed_utc))");
                WorkspaceChange("DELETE FROM habit_proposals WHERE state='pending' AND NOT EXISTS (" +
                    "SELECT 1 FROM habit_evidence e WHERE e.proposal_id=habit_proposals.id)");
                var completed = WorkspaceRows("SELECT t.id,t.title,COALESCE(b.category,''),t.completed_at FROM tasks t " +
                    "LEFT JOIN task_board b ON b.task_id=t.id WHERE t.completed_at IS NOT NULL " +
                    "AND NOT EXISTS (SELECT 1 FROM recurrence_occurrences o WHERE o.task_id=t.id) " +
                    "AND NOT EXISTS (SELECT 1 FROM habit_reminder_occurrences h WHERE h.task_id=t.id)", 4);
                foreach (var series in completed.GroupBy(row => Tuple.Create(row[1], row[2])))
                {
                    var dates = series.GroupBy(row => ParseDate(row[3]).Value.ToKoreanTime().Date)
                        .OrderByDescending(group => group.Key).Take(3).ToArray();
                    if (dates.Length != 3)
                        continue;
                    int interval = (dates[0].Key - dates[1].Key).Days;
                    if ((interval != 1 && interval != 7) || (dates[1].Key - dates[2].Key).Days != interval)
                        continue;
                    WorkspaceChange("INSERT OR IGNORE INTO habit_proposals(title,category,interval_days,state,proposed_utc) " +
                        "VALUES(?,?,?,'pending',?)", series.Key.Item1, series.Key.Item2,
                        interval.ToString(CultureInfo.InvariantCulture), FormatDate(DateTime.UtcNow));
                    if (Native.sqlite3_changes(database) == 0)
                        continue;
                    string id = ArchiveKey(ReadLastInsertedRowId());
                    foreach (var date in dates)
                    {
                        string[] item = date.OrderByDescending(row => ParseDate(row[3]).Value).First();
                        WorkspaceChange("INSERT INTO habit_evidence(proposal_id,task_id,completed_utc) VALUES(?,?,?)",
                            id, item[0], item[3]);
                    }
                    added++;
                }
            });
            return added;
        }

        internal int CountHabitConfirmations()
        {
            return Int32.Parse(WorkspaceRows("SELECT COUNT(*) FROM habit_proposals WHERE state='pending'", 1).Single()[0],
                CultureInfo.InvariantCulture);
        }

        internal IReadOnlyList<HabitProposal> ListHabitProposals()
        {
            var evidence = WorkspaceRows("SELECT proposal_id,completed_utc FROM habit_evidence ORDER BY completed_utc DESC", 2)
                .ToLookup(row => row[0], row => ParseDate(row[1]).Value.ToKoreanTime());
            return WorkspaceRows("SELECT id,title,category,interval_days,state,first_local FROM habit_proposals " +
                "ORDER BY CASE state WHEN 'pending' THEN 0 WHEN 'active' THEN 1 ELSE 2 END, id DESC", 6)
                .Select(row => new HabitProposal
                {
                    Id = Int64.Parse(row[0], CultureInfo.InvariantCulture), Title = row[1], Category = row[2],
                    IntervalDays = Int32.Parse(row[3], CultureInfo.InvariantCulture), State = row[4],
                    FirstLocal = row[5] == null ? (DateTime?)null : ParseHabitTime(row[5]),
                    Evidence = evidence[row[0]].ToArray()
                }).ToList();
        }

        internal bool ResolveHabitProposal(long id, DateTime? firstLocal)
        {
            string start = null;
            if (firstLocal.HasValue)
            {
                var local = DateTime.SpecifyKind(firstLocal.Value, DateTimeKind.Unspecified);
                if (local <= ScheduleClock.Now || local.Year >= 9999 || ScheduleClock.Zone.IsInvalidTime(local))
                    throw new ArgumentException("앞으로의 올바른 알림 일시를 선택하세요.");
                start = local.ToString(HabitLocalFormat, CultureInfo.InvariantCulture);
                if (ParseHabitTime(start) <= ScheduleClock.Now)
                    throw new ArgumentException("앞으로의 알림 일시를 분 단위로 선택하세요.");
            }

            bool saved = false;
            WriteTransaction(delegate
            {
                if (start != null && WorkspaceRows("SELECT 1 FROM habit_evidence e LEFT JOIN tasks t ON t.id=e.task_id " +
                    "WHERE e.proposal_id=? AND t.completed_at IS NOT e.completed_utc LIMIT 1", 1, ArchiveKey(id)).Count != 0)
                    throw new InvalidOperationException("완료 기록이 변경되었습니다. 학습 제안을 다시 갱신하세요.");
                WorkspaceChange("UPDATE habit_proposals SET state=?,first_local=? WHERE id=? AND state='pending'",
                    start == null ? "dismissed" : "active", start, ArchiveKey(id));
                saved = Native.sqlite3_changes(database) == 1;
                if (saved && start != null)
                    MaterializeHabitRemindersCore(ScheduleClock.Now);
            });
            return saved;
        }

        internal bool StopHabitReminder(long id)
        {
            bool stopped = false;
            WriteTransaction(delegate
            {
                string key = ArchiveKey(id);
                WorkspaceChange("UPDATE habit_proposals SET state='stopped' WHERE id=? AND state='active'", key);
                if (Native.sqlite3_changes(database) == 0)
                    return;
                WorkspaceChange("UPDATE tasks SET reminder_at=NULL,scheduled_utc=NULL WHERE completed_at IS NULL " +
                    "AND id IN (SELECT task_id FROM habit_reminder_occurrences WHERE proposal_id=?) " +
                    "AND reminder_at>?", key, FormatDate(DateTime.UtcNow));
                stopped = true;
            });
            return stopped;
        }

        internal int MaterializeHabitReminders(DateTime localNow)
        {
            int created = 0;
            WriteTransaction(delegate { created = MaterializeHabitRemindersCore(localNow); });
            return created;
        }

        private int MaterializeHabitRemindersCore(DateTime localNow)
        {
            int created = 0;
            foreach (string[] rule in WorkspaceRows("SELECT h.id,h.title,h.interval_days,h.first_local,MAX(o.local_day) " +
                "FROM habit_proposals h LEFT JOIN habit_reminder_occurrences o ON o.proposal_id=h.id " +
                "WHERE h.state='active' GROUP BY h.id,h.title,h.interval_days,h.first_local", 5))
            {
                DateTime first = ParseHabitTime(rule[3]);
                int interval = Int32.Parse(rule[2], CultureInfo.InvariantCulture);
                int days = Math.Max(0, (localNow.Date - first.Date).Days);
                DateTime slot = first.AddDays(days / interval * interval);
                if (slot < localNow)
                    slot = slot.AddDays(interval);
                if (rule[4] != null && ParseCalendar(rule[4]) >= slot.Date)
                    continue;

                DateTime reminder = slot;
                while (ScheduleClock.Zone.IsInvalidTime(reminder))
                    reminder = reminder.AddMinutes(1);
                Add("준비 알림 · " + rule[1], reminder.ToKoreanUtc());
                long task = ReadLastInsertedRowId();
                WorkspaceChange("INSERT INTO habit_reminder_occurrences(proposal_id,local_day,task_id) VALUES(?,?,?)",
                    rule[0], CalendarDate(slot), ArchiveKey(task));
                created++;
            }
            return created;
        }

        private static DateTime ParseHabitTime(string value)
        {
            return DateTime.ParseExact(value, HabitLocalFormat, CultureInfo.InvariantCulture);
        }

        internal IReadOnlyList<WorkspaceSearchHit> SearchWorkspace(string query)
        {
            query = query == null ? "" : query.Trim();
            if (query.Length == 0)
                return new WorkspaceSearchHit[0];
            if (query.Length > 200 || query.IndexOf('\0') >= 0)
                throw new ArgumentException("검색어를 200자 이내로 입력하세요.");

            return WorkspaceRows("SELECT kind,id,name,detail,at FROM (" +
                "SELECT '업무' AS kind,t.id,t.title AS name,COALESCE(b.category,'') || CASE WHEN a.task_id IS NULL THEN '' ELSE ' · 보관' END AS detail," +
                "t.created_at AS at FROM tasks t LEFT JOIN task_board b ON b.task_id=t.id LEFT JOIN task_archive a ON a.task_id=t.id " +
                "WHERE instr(lower(t.title),lower(?1))>0 OR instr(lower(COALESCE(b.category,'')),lower(?1))>0 " +
                "UNION ALL SELECT '업무 기록',id,title,event,at_utc FROM task_history " +
                "WHERE instr(lower(title),lower(?1))>0 OR instr(lower(event),lower(?1))>0 " +
                "UNION ALL SELECT '원본',r.id,'자료 #' || r.id,CASE WHEN r.input<>'' THEN substr(r.input,1,140) ELSE substr(r.memo,1,140) END," +
                "COALESCE(r.created_utc,'') FROM ai_registration_requests r WHERE " +
                "NOT EXISTS (SELECT 1 FROM ai_deleted_sources d WHERE d.request_id=r.id) AND (" +
                "instr(lower(r.input),lower(?1))>0 OR instr(lower(r.memo),lower(?1))>0 OR EXISTS (" +
                "SELECT 1 FROM ai_registration_documents d WHERE d.request_id=r.id AND (" +
                "instr(lower(d.file_name),lower(?1))>0 OR instr(lower(d.extracted_text),lower(?1))>0)) OR EXISTS (" +
                "SELECT 1 FROM ai_task_sources s JOIN tasks t ON t.id=s.task_id " +
                "WHERE s.request_id=r.id AND instr(lower(t.title),lower(?1))>0))) ORDER BY at DESC LIMIT 200", 5, query)
                .Select(row => new WorkspaceSearchHit
                {
                    Kind = row[0], Id = Int64.Parse(row[1], CultureInfo.InvariantCulture), Name = row[2],
                    Detail = row[3], Timestamp = row[4]
                }).ToList();
        }

        internal string[] ReadSearchSource(long id)
        {
            return WorkspaceRows("SELECT input,memo FROM ai_registration_requests r WHERE id=? " +
                "AND NOT EXISTS (SELECT 1 FROM ai_deleted_sources d WHERE d.request_id=r.id)", 2, ArchiveKey(id)).SingleOrDefault();
        }

        internal IReadOnlyList<AiAnalysisImage> ReadSearchSourceImages(long id)
        {
            if (ReadSearchSource(id) == null)
                return new AiAnalysisImage[0];
            return ReadAiImages(id);
        }

        internal IReadOnlyList<ImportedDocument> ReadSearchSourceDocuments(long id)
        {
            if (ReadSearchSource(id) == null)
                return new ImportedDocument[0];
            return ReadAiDocuments(id, includeData: false);
        }

        internal IReadOnlyList<WorkspaceReportGroup> GetWorkspaceReport(DateTime fromLocal, DateTime throughLocal)
        {
            if (throughLocal.Date < fromLocal.Date)
                throw new ArgumentException("종료일은 시작일과 같거나 그 이후여야 합니다.");
            var groups = new Dictionary<string, WorkspaceReportGroup>(StringComparer.Ordinal);
            foreach (string[] row in WorkspaceRows("SELECT COALESCE(NULLIF(b.category,''),'미분류'),t.created_at,t.completed_at,a.archived_utc " +
                "FROM tasks t LEFT JOIN task_board b ON b.task_id=t.id LEFT JOIN task_archive a ON a.task_id=t.id", 4))
            {
                int created = IsInReport(row[1], fromLocal, throughLocal) ? 1 : 0;
                int completed = IsInReport(row[2], fromLocal, throughLocal) ? 1 : 0;
                int archived = IsInReport(row[3], fromLocal, throughLocal) ? 1 : 0;
                if (created + completed + archived == 0)
                    continue;
                WorkspaceReportGroup group;
                if (!groups.TryGetValue(row[0], out group))
                {
                    group = new WorkspaceReportGroup { Category = row[0] };
                    groups.Add(row[0], group);
                }
                group.Created += created;
                group.Completed += completed;
                group.Archived += archived;
            }
            return groups.Values.OrderBy(group => group.Category).ToList();
        }

        internal IReadOnlyList<string[]> ExportWorkspaceRows(DateTime? fromLocal = null, DateTime? throughLocal = null)
        {
            if (fromLocal.HasValue != throughLocal.HasValue ||
                (fromLocal.HasValue && fromLocal.Value.Date > throughLocal.Value.Date))
                throw new ArgumentException("내보낼 기간의 시작일과 종료일을 확인하세요.");

            var rows = new List<string[]>
            {
                new[] { "업무 번호", "업무명", "분류", "상태", "등록 시각 (KST)", "실제 마감일", "실제 마감 시각",
                    "내부 마감일", "알림 (KST)", "완료 (KST)", "보관 (KST)" }
            };
            foreach (var row in WorkspaceRows("SELECT t.id,t.title,COALESCE(b.category,''),COALESCE(b.state,'할 일')," +
                "t.created_at,d.due_date,p.due_time,p.internal_due,t.reminder_at,t.completed_at,a.archived_utc," +
                "a.annual_cancellation,c.task_id FROM tasks t LEFT JOIN task_board b ON b.task_id=t.id " +
                "LEFT JOIN task_deadlines d ON d.task_id=t.id LEFT JOIN task_plan p ON p.task_id=t.id " +
                "LEFT JOIN task_archive a ON a.task_id=t.id LEFT JOIN workspace_cancelled c ON c.task_id=t.id ORDER BY t.id", 13))
            {
                if (fromLocal.HasValue && !IsInReport(row[4], fromLocal.Value, throughLocal.Value) &&
                    !IsInReport(row[9], fromLocal.Value, throughLocal.Value) && !IsInReport(row[10], fromLocal.Value, throughLocal.Value))
                    continue;
                string state = row[11] == "1" || row[12] != null ? "취소" :
                    row[10] != null ? "보관" : row[9] != null ? "완료" : row[3];
                rows.Add(new[] { row[0], row[1], row[2], state, ExportTimestamp(row[4]), row[5] ?? "", row[6] ?? "",
                    row[7] ?? "", ExportTimestamp(row[8]), ExportTimestamp(row[9]), ExportTimestamp(row[10]) });
            }
            return rows;
        }

        private static string ExportTimestamp(string raw)
        {
            DateTime? timestamp = ParseDate(raw);
            return timestamp.HasValue
                ? timestamp.Value.ToKoreanTime().ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture) : "";
        }

        private static bool IsInReport(string raw, DateTime start, DateTime end)
        {
            DateTime? utc = ParseDate(raw);
            if (!utc.HasValue)
                return false;
            DateTime day = utc.Value.ToKoreanTime().Date;
            return day >= start.Date && day <= end.Date;
        }
    }
}
