using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text.RegularExpressions;

namespace ScheduleHelperSample
{
    internal enum AiReviewMode
    {
        AlwaysReview, ImportantOnly, Automatic
    }

    internal sealed class AiAutomaticRegistration
    {
        internal readonly long RequestId;
        internal readonly DateTime AppliedUtc;
        internal readonly DateTime? UndoneUtc;
        internal readonly int Count;

        internal AiAutomaticRegistration(long requestId, DateTime appliedUtc, DateTime? undoneUtc, int count)
        {
            RequestId = requestId;
            AppliedUtc = appliedUtc;
            UndoneUtc = undoneUtc;
            Count = count;
        }
    }

    internal sealed partial class TaskStore
    {
        private static readonly Regex OriginalDate = new Regex(
            @"(?<![0-9])(?<year>[0-9]{4})[ \t]*(?:[-./]|년)[ \t]*(?<month>[0-9]{1,2})" +
            @"[ \t]*(?:[-./]|월)[ \t]*(?<day>[0-9]{1,2})(?![0-9])", RegexOptions.CultureInvariant);
        private static readonly Regex DeadlineLabel = new Regex(@"(?:기한|마감일자?|마감|제출일|제출기일)[ \t:：]*$",
            RegexOptions.CultureInvariant);
        private static readonly Regex DeadlineEnding = new Regex(@"^[ \t.]*일?[ \t]*까지", RegexOptions.CultureInvariant);

        private void EnsureAiReviewSchema()
        {
            Execute("CREATE TABLE IF NOT EXISTS ai_registration_policy (" +
                "request_id INTEGER PRIMARY KEY REFERENCES ai_registration_requests(id), " +
                "mode INTEGER NOT NULL CHECK(mode IN (1,2)), applied_utc TEXT, undone_utc TEXT, " +
                "CHECK(undone_utc IS NULL OR applied_utc IS NOT NULL))");
            Execute("CREATE TABLE IF NOT EXISTS ai_registration_auto_tasks (" +
                "request_id INTEGER NOT NULL REFERENCES ai_registration_policy(request_id), " +
                "position INTEGER NOT NULL, task_id INTEGER UNIQUE REFERENCES tasks(id), " +
                "created_utc TEXT NOT NULL, PRIMARY KEY(request_id,position), " +
                "FOREIGN KEY(request_id,position) REFERENCES ai_registration_items(request_id,position))");
        }

        internal AiReviewMode ReadAiReviewMode()
        {
            using (var statement = Prepare("SELECT value FROM sample_settings WHERE key='ai_review_mode'"))
            {
                int result = Native.sqlite3_step(statement.Handle);
                if (result == Done)
                    return AiReviewMode.AlwaysReview;
                Check(result, Row);
                return ParseAiReviewMode(ReadText(statement.Handle, 0));
            }
        }

        internal void SetAiReviewMode(AiReviewMode mode)
        {
            if (!Enum.IsDefined(typeof(AiReviewMode), mode))
                throw new ArgumentException("AI 등록 확인 방식을 선택하세요.");
            using (var statement = Prepare("INSERT OR REPLACE INTO sample_settings (key,value) VALUES ('ai_review_mode',?)"))
            {
                BindText(statement.Handle, 1, ((int)mode).ToString(CultureInfo.InvariantCulture));
                Check(Native.sqlite3_step(statement.Handle), Done);
            }
        }

        private static AiReviewMode ParseAiReviewMode(string value)
        {
            switch (value)
            {
                case "1": return AiReviewMode.ImportantOnly;
                case "2": return AiReviewMode.Automatic;
                default: return AiReviewMode.AlwaysReview;
            }
        }

        private void SaveAiReviewPolicy(long id, AiReviewMode mode)
        {
            if (mode == AiReviewMode.AlwaysReview)
                return;
            using (var statement = Prepare("INSERT INTO ai_registration_policy (request_id,mode) VALUES (?,?)"))
            {
                Check(Native.sqlite3_bind_int64(statement.Handle, 1, id), Ok);
                Check(Native.sqlite3_bind_int64(statement.Handle, 2, (int)mode), Ok);
                Check(Native.sqlite3_step(statement.Handle), Done);
            }
        }

        internal int CountAiConfirmations()
        {
            using (var statement = Prepare("SELECT (SELECT COUNT(*) FROM ai_registration_requests r WHERE r.state='ready' AND NOT EXISTS " +
                "(SELECT 1 FROM ai_registration_items i WHERE i.request_id=r.id)) + COUNT(*) FROM ai_registration_items i " +
                "JOIN ai_registration_requests r ON r.id=i.request_id WHERE r.state='ready' AND i.approved=0"))
            {
                Check(Native.sqlite3_step(statement.Handle), Row);
                return checked((int)Native.sqlite3_column_int64(statement.Handle, 0));
            }
        }

        internal int ApplyPendingAiReviewPolicies()
        {
            var ids = new List<long>();
            using (var statement = Prepare("SELECT p.request_id FROM ai_registration_policy p " +
                "JOIN ai_registration_requests r ON r.id=p.request_id " +
                "WHERE p.applied_utc IS NULL AND r.state='ready' ORDER BY p.request_id"))
            {
                int result;
                while ((result = Native.sqlite3_step(statement.Handle)) == Row)
                    ids.Add(Native.sqlite3_column_int64(statement.Handle, 0));
                Check(result, Done);
            }

            int applied = 0;
            foreach (long id in ids)
                applied += ApplyAiReviewPolicy(id);
            return applied;
        }

        internal int ApplyAiReviewPolicy(long id)
        {
            int added = 0;
            WriteTransaction(delegate
            {
                string input;
                AiReviewMode mode;
                using (var statement = Prepare("SELECT r.input,p.mode FROM ai_registration_policy p " +
                    "JOIN ai_registration_requests r ON r.id=p.request_id WHERE r.state='ready' " +
                    "AND p.applied_utc IS NULL AND p.request_id=?"))
                {
                    Check(Native.sqlite3_bind_int64(statement.Handle, 1, id), Ok);
                    int result = Native.sqlite3_step(statement.Handle);
                    if (result == Done)
                        return;
                    Check(result, Row);
                    input = ReadText(statement.Handle, 0);
                    mode = ParseAiReviewMode(ReadText(statement.Handle, 1));
                }
                foreach (ImportedDocument document in ReadAiDocuments(id, includeData: false)
                    .Where(attachment => attachment.Status == "extracted"))
                    input += "\n" + document.ExtractedText;

                if (SimilarDocumentTasks(id).Count > 0 ||
                    (SourceKey(id)[0].Length == 0 && ReadAiDocumentSuggestion(id) != null))
                {
                    UpdateAiPolicyTimestamp(id, false);
                    return;
                }
                List<AiTaskProposal> proposals = ReadAiProposals(id);
                int outstanding = 0;
                for (int index = 0; index < proposals.Count; index++)
                {
                    AiTaskProposal proposal = proposals[index];
                    if (proposal.IsApproved)
                        continue;
                    outstanding++;
                    if (!CanAutoRegisterAiProposal(input, proposal, mode))
                        continue;
                    long taskId = AddAiTask(id, proposal.Title, proposal.DueDate);
                    RecordAiAutomaticRegistration(id, index, taskId);
                    MarkAiProposalApproved(id, index);
                    added++;
                }
                if (added != 0 && added == outstanding)
                    SetAiState(id, "approved");
                UpdateAiPolicyTimestamp(id, false);
            });
            return added;
        }

        private static bool CanAutoRegisterAiProposal(string input, AiTaskProposal proposal, AiReviewMode mode)
        {
            if (mode == AiReviewMode.AlwaysReview || proposal.DateStatus == AiDateStatus.Unreadable ||
                proposal.DateStatus == AiDateStatus.Inferred || String.IsNullOrWhiteSpace(input))
                return false;

            // Date labels from the model are untrusted. Require the source line to contain the literal
            // title and evidence, with no competing dates for that title anywhere in the saved text.
            bool grounded = false;
            foreach (string line in input.Split('\n'))
            {
                if (line.IndexOf(proposal.Title, StringComparison.Ordinal) < 0)
                    continue;
                MatchCollection dates = OriginalDate.Matches(line);
                if (proposal.DateStatus == AiDateStatus.None)
                {
                    if (mode != AiReviewMode.Automatic || dates.Count != 0)
                        return false;
                    grounded = true;
                    continue;
                }
                if (dates.Count != 1 || !MatchesAiOriginalDate(dates[0], proposal.DueDate.Value))
                    return false;
                Match date = dates[0];
                int end = date.Index + date.Length;
                if (!DeadlineLabel.IsMatch(line.Substring(0, date.Index)) && !DeadlineEnding.IsMatch(line.Substring(end)))
                    return false;
                int evidenceStart = line.IndexOf(proposal.DateEvidence, StringComparison.Ordinal);
                if (evidenceStart >= 0 && date.Index >= evidenceStart && end <= evidenceStart + proposal.DateEvidence.Length)
                    grounded = true;
            }
            return grounded;
        }

        private static bool MatchesAiOriginalDate(Match token, DateTime expected)
        {
            return Int32.Parse(token.Groups["year"].Value, CultureInfo.InvariantCulture) == expected.Year &&
                Int32.Parse(token.Groups["month"].Value, CultureInfo.InvariantCulture) == expected.Month &&
                Int32.Parse(token.Groups["day"].Value, CultureInfo.InvariantCulture) == expected.Day;
        }

        private void RecordAiAutomaticRegistration(long id, int position, long taskId)
        {
            using (var statement = Prepare("INSERT INTO ai_registration_auto_tasks " +
                "(request_id,position,task_id,created_utc) SELECT ?,?,id,created_at FROM tasks WHERE id=?"))
            {
                Check(Native.sqlite3_bind_int64(statement.Handle, 1, id), Ok);
                Check(Native.sqlite3_bind_int64(statement.Handle, 2, position), Ok);
                Check(Native.sqlite3_bind_int64(statement.Handle, 3, taskId), Ok);
                Check(Native.sqlite3_step(statement.Handle), Done);
            }
        }

        internal IReadOnlyList<AiAutomaticRegistration> ListAiAutomaticRegistrations()
        {
            var history = new List<AiAutomaticRegistration>();
            using (var statement = Prepare("SELECT p.request_id,p.applied_utc,p.undone_utc,COUNT(a.position) " +
                "FROM ai_registration_policy p JOIN ai_registration_auto_tasks a ON a.request_id=p.request_id " +
                "GROUP BY p.request_id,p.applied_utc,p.undone_utc ORDER BY p.applied_utc DESC,p.request_id DESC"))
            {
                int result;
                while ((result = Native.sqlite3_step(statement.Handle)) == Row)
                {
                    history.Add(new AiAutomaticRegistration(Native.sqlite3_column_int64(statement.Handle, 0),
                        ParseDate(ReadText(statement.Handle, 1)).Value, ParseDate(ReadText(statement.Handle, 2)),
                        checked((int)Native.sqlite3_column_int64(statement.Handle, 3))));
                }
                Check(result, Done);
            }
            return history;
        }

        internal int UndoAiAutomaticRegistration(long requestId)
        {
            int undone = 0;
            WriteTransaction(delegate
            {
                var tasks = new List<KeyValuePair<int, long>>();
                using (var statement = Prepare("SELECT a.position,a.task_id, " +
                    "t.id IS NOT NULL AND t.title=i.title AND t.created_at=a.created_utc AND t.completed_at IS NULL " +
                    "AND t.reminder_at IS NULL AND t.scheduled_utc IS NULL AND d.due_date IS i.due_date " +
                    "AND NOT EXISTS (SELECT 1 FROM missed_reminders m WHERE m.task_id=a.task_id) " +
                    "AND NOT EXISTS (SELECT 1 FROM recurrence_occurrences o WHERE o.task_id=a.task_id) " +
                    "AND NOT EXISTS (SELECT 1 FROM task_board b WHERE b.task_id=a.task_id) " +
                    "AND NOT EXISTS (SELECT 1 FROM task_archive archived WHERE archived.task_id=a.task_id) " +
                    "AND NOT EXISTS (SELECT 1 FROM ai_deleted_sources d2 WHERE d2.request_id=a.request_id) " +
                    "FROM ai_registration_auto_tasks a " +
                    "JOIN ai_registration_items i ON i.request_id=a.request_id AND i.position=a.position " +
                    "LEFT JOIN tasks t ON t.id=a.task_id LEFT JOIN task_deadlines d ON d.task_id=t.id " +
                    "WHERE a.request_id=? AND a.task_id IS NOT NULL"))
                {
                    Check(Native.sqlite3_bind_int64(statement.Handle, 1, requestId), Ok);
                    int result;
                    while ((result = Native.sqlite3_step(statement.Handle)) == Row)
                    {
                        if (Native.sqlite3_column_int64(statement.Handle, 2) != 1)
                            throw new InvalidOperationException("등록 후 수정되거나 완료된 업무가 있어 자동 등록을 취소할 수 없습니다.");
                        tasks.Add(new KeyValuePair<int, long>(checked((int)Native.sqlite3_column_int64(statement.Handle, 0)),
                            Native.sqlite3_column_int64(statement.Handle, 1)));
                    }
                    Check(result, Done);
                }

                if (tasks.Count == 0)
                    return;
                foreach (var task in tasks)
                {
                    using (var statement = Prepare("UPDATE ai_registration_auto_tasks SET task_id=NULL " +
                        "WHERE request_id=? AND position=?"))
                    {
                        Check(Native.sqlite3_bind_int64(statement.Handle, 1, requestId), Ok);
                        Check(Native.sqlite3_bind_int64(statement.Handle, 2, task.Key), Ok);
                        Check(Native.sqlite3_step(statement.Handle), Done);
                    }
                    SetAiProposalApproval(requestId, task.Key, false);
                    RemoveAiAutoTask(task.Value);
                }
                undone = tasks.Count;
                SetAiState(requestId, "ready");
                UpdateAiPolicyTimestamp(requestId, true);
            });
            return undone;
        }

        private void UpdateAiPolicyTimestamp(long id, bool undo)
        {
            string column = undo ? "undone_utc" : "applied_utc";
            using (var statement = Prepare("UPDATE ai_registration_policy SET " + column + "=? WHERE request_id=?"))
            {
                BindText(statement.Handle, 1, FormatDate(DateTime.UtcNow));
                Check(Native.sqlite3_bind_int64(statement.Handle, 2, id), Ok);
                Check(Native.sqlite3_step(statement.Handle), Done);
            }
        }

        private void RemoveAiAutoTask(long id)
        {
            WorkspaceChange("DELETE FROM ai_task_sources WHERE task_id=?", id.ToString(CultureInfo.InvariantCulture));
            WorkspaceChange("INSERT INTO task_history(task_id,title,event,at_utc) SELECT id,title,?,? FROM tasks WHERE id=?",
                "AI 자동 등록 취소", FormatDate(DateTime.UtcNow), id.ToString(CultureInfo.InvariantCulture));
            using (var deadline = Prepare("DELETE FROM task_deadlines WHERE task_id=?"))
            {
                Check(Native.sqlite3_bind_int64(deadline.Handle, 1, id), Ok);
                Check(Native.sqlite3_step(deadline.Handle), Done);
            }
            using (var task = Prepare("DELETE FROM tasks WHERE id=?"))
            {
                Check(Native.sqlite3_bind_int64(task.Handle, 1, id), Ok);
                Check(Native.sqlite3_step(task.Handle), Done);
            }
        }
    }
}
