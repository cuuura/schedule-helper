using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;

namespace ScheduleHelperSample
{
    internal enum WaitingReviewAction { ContinueWaiting, ReturnToPrevious, Complete }

    internal sealed class WaitingReviewItem
    {
        internal readonly long TaskId;
        internal readonly string Title, PreviousState, Revision, Instance;
        internal readonly DateTime RecheckDate;

        internal WaitingReviewItem(string[] row)
        {
            TaskId = Int64.Parse(row[0], CultureInfo.InvariantCulture);
            Title = row[1];
            RecheckDate = TaskStore.ParseCalendar(row[2]);
            PreviousState = row[3];
            Revision = row[4];
            Instance = row[5];
        }
    }

    internal sealed partial class TaskStore
    {
        private const string WaitingReviewSelect =
            "SELECT t.id,t.title,b.recheck_date,b.waiting_prior_state,b.waiting_revision,i.instance " +
            "FROM task_board b JOIN tasks t ON t.id=b.task_id JOIN task_instances i ON i.task_id=t.id " +
            "WHERE t.completed_at IS NULL AND b.state=? AND b.recheck_date<=? " +
            "AND NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=t.id) ";

        private void EnsureWaitingSchema()
        {
            var columns = ReadSnapshotColumns(database, "task_board");
            if (!columns.Contains("waiting_prior_state"))
                Execute("ALTER TABLE task_board ADD COLUMN waiting_prior_state TEXT " +
                    "CHECK (waiting_prior_state IN ('할 일','하는 중'))");
            if (!columns.Contains("waiting_revision"))
                Execute("ALTER TABLE task_board ADD COLUMN waiting_revision TEXT " +
                    "CHECK (length(waiting_revision)=32 AND waiting_revision NOT GLOB '*[^0-9A-F]*')");

            // Older databases have no recorded state to return to.
            Execute("UPDATE task_board SET waiting_prior_state=COALESCE(waiting_prior_state,'할 일'), " +
                "waiting_revision=COALESCE(waiting_revision,hex(randomblob(16))) " +
                "WHERE state='기다리는 중' AND (waiting_prior_state IS NULL OR waiting_revision IS NULL)");
            const string invalidate = "UPDATE task_board SET waiting_revision=hex(randomblob(16)) " +
                "WHERE state='기다리는 중' AND task_id=";
            Execute("CREATE TRIGGER IF NOT EXISTS waiting_completed_revision AFTER UPDATE OF completed_at ON tasks " +
                "WHEN OLD.completed_at IS NOT NEW.completed_at BEGIN " + invalidate + "NEW.id; END");
            Execute("CREATE TRIGGER IF NOT EXISTS waiting_archive_revision AFTER INSERT ON task_archive BEGIN " +
                invalidate + "NEW.task_id; END");
            Execute("CREATE TRIGGER IF NOT EXISTS waiting_restore_revision AFTER DELETE ON task_archive BEGIN " +
                invalidate + "OLD.task_id; END");
        }

        private void UpdateWaitingAwareBoard(string key, string state, string category, DateTime? recheck)
        {
            WorkspaceChange("UPDATE task_board SET waiting_prior_state=CASE " +
                    "WHEN ?1<>'기다리는 중' THEN NULL WHEN state='기다리는 중' THEN waiting_prior_state ELSE state END, " +
                    "waiting_revision=CASE WHEN ?1='기다리는 중' THEN hex(randomblob(16)) ELSE NULL END, " +
                    "state=?1,category=COALESCE(?2,category),recheck_date=?3 WHERE task_id=?4",
                state, category, state == WaitingState && recheck.HasValue ? CalendarDate(recheck.Value) : null, key);
        }

        internal IReadOnlyList<WaitingReviewItem> ListWaitingReviews(DateTime today)
        {
            return WorkspaceRows(WaitingReviewSelect + "ORDER BY b.recheck_date,t.id", 6, WaitingState, CalendarDate(today))
                .Select(row => new WaitingReviewItem(row)).ToList();
        }

        internal bool ResolveWaitingReview(WaitingReviewItem expected, WaitingReviewAction action, DateTime today, DateTime? nextDate = null)
        {
            if (expected == null)
                throw new ArgumentNullException("expected");
            if (!Enum.IsDefined(typeof(WaitingReviewAction), action))
                throw new ArgumentOutOfRangeException("action");
            if (action == WaitingReviewAction.ContinueWaiting && (!nextDate.HasValue || nextDate.Value.Date <= today.Date))
                throw new ArgumentException("다음 재확인 날짜는 오늘보다 뒤여야 합니다.");
            if (action != WaitingReviewAction.ContinueWaiting && nextDate.HasValue)
                throw new ArgumentException("계속 대기할 때만 새 날짜를 사용합니다.");

            string key = expected.TaskId.ToString(CultureInfo.InvariantCulture);
            bool updated = false;
            WriteTransaction(delegate
            {
                string[] current = WorkspaceRows(WaitingReviewSelect + "AND t.id=?", 6, WaitingState, CalendarDate(today), key).SingleOrDefault();
                if (current == null || current[1] != expected.Title || current[2] != CalendarDate(expected.RecheckDate)
                    || current[3] != expected.PreviousState || current[4] != expected.Revision || current[5] != expected.Instance)
                    return;

                if (action == WaitingReviewAction.Complete && !Complete(expected.TaskId))
                    return;
                bool keepWaiting = action == WaitingReviewAction.ContinueWaiting;
                UpdateWaitingAwareBoard(key, keepWaiting ? WaitingState : expected.PreviousState, null, nextDate);
                if (action != WaitingReviewAction.Complete)
                    WorkspaceChange("INSERT INTO task_history(task_id,title,event,at_utc) SELECT id,title,?,? FROM tasks WHERE id=?",
                        keepWaiting ? "대기 재확인 연기 · " + CalendarDate(nextDate.Value) : "대기에서 복귀 · " + expected.PreviousState,
                        FormatDate(DateTime.UtcNow), key);
                updated = true;
            });
            return updated;
        }

        private static void ValidateWaitingBackup(TaskStore store)
        {
            var columns = ReadSnapshotColumns(store.database, "task_board");
            bool prior = columns.Contains("waiting_prior_state"), revision = columns.Contains("waiting_revision");
            if (prior != revision)
                throw new IOException("백업에 대기 복귀 정보가 일부 빠졌습니다.");
            if (!prior)
                return;

            RejectBackupRows(store, "SELECT 1 FROM task_board WHERE " +
                "(state='기다리는 중' AND (waiting_prior_state IS NULL OR waiting_prior_state NOT IN ('할 일','하는 중') " +
                "OR waiting_revision IS NULL OR typeof(waiting_revision)<>'text' OR length(waiting_revision)<>32 " +
                "OR waiting_revision GLOB '*[^0-9A-F]*')) " +
                "OR (state<>'기다리는 중' AND (waiting_prior_state IS NOT NULL OR waiting_revision IS NOT NULL)) LIMIT 1",
                "백업에 올바르지 않은 대기 복귀 정보가 있습니다.");
        }
    }
}
