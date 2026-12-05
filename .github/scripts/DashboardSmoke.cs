using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Linq;
using System.Windows.Forms;
using ScheduleHelperSample;

internal class DashboardSmoke
{
    private static void Require(bool ok, string why)
    {
        if (!ok)
            throw new Exception(why);
    }
    [STAThread]
    private static int Main(string[] args)
    {
        string dir = Path.Combine(args[0], "workspace-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(dir);
        try
        {
            VerifyWaitingReviews(dir);
            string db = Path.Combine(dir, "tasks.sqlite3");
            long id;
            using (var store = new TaskStore(db))
            {
                store.SetWorkEnd(TimeSpan.FromHours(18));
                store.Add("합성 점검표 제출", null);
                id = store.List().Single().Id;
                store.SetBoardDetails(id, TaskStore.WaitingState, "교무", ScheduleClock.Today);
                store.SetOpenTaskDeadline(id, null, ScheduleClock.Today);
                store.ImportCalendarRows(new[] { new[] { "점검 계획", "2024-12-11", "시설", "종강" } }, false);
                store.ImportCalendarRows(new[] { new[] { "종강", "2024-12-15" }, new[] { "종강", "2025-12-18" } },
                                         true);
                var candidate = store.AnnualCandidates(2025).Single();
                Require(candidate.Preparation == new DateTime(2025, 12, 14), "academic anchor date");
                store.DecideAnnual(2025, candidate, "올해도 진행");
                Require(!store.ListDeadlineDates().ContainsKey(store.AnnualCandidates(2025).Single().TaskId.Value),
                        "projection became a deadline");
                try
                {
                    store.DecideAnnual(2025, candidate, "올해도 진행");
                    throw new Exception("duplicate conversion");
                }
                catch (InvalidOperationException)
                {
                }
                try
                {
                    store.ImportCalendarRows(new[] { new[] { "정상", "2025-01-01" }, new[] { "잘못", "2025-02-31" } },
                                             true);
                    throw new Exception("invalid import");
                }
                catch (FormatException)
                {
                }
                Require(store.AcademicEvents().Count == 2, "partial import");
                // Exercise each board column and calendar label in the release screenshot.
                string[] titles = { "기자재 수리 견적 회신", "참여 교수 확인서 취합", "수강 정정 공지" };
                for (int i = 0; i < titles.Length; i++)
                {
                    store.Add(titles[i], null);
                    long taskId = store.List().Single(t => t.Title == titles[i]).Id;
                    store.SetOpenTaskDeadline(taskId, null, ScheduleClock.Today.AddDays(i - 1));
                    if (i == 1) store.SetBoardDetails(taskId, "하는 중", "교무", null);
                    if (i == 2) store.Complete(taskId);
                }
            }
            using (var store = new TaskStore(db)) using (
                var form =
                    new Form {
                        Text = "업무 비서 · 통합 현황", ClientSize = new Size(1380, 800), Font = SystemFonts.MessageBoxFont
                    }) using (var dashboard = new WorkspaceDashboard(store, new Panel(), delegate {}, delegate {},
                                                                     delegate {}, delegate {}))
            {
                Require(store.ListBoardStates()[id] == TaskStore.WaitingState &&
                            store.ListWaitingChecks(ScheduleClock.Today).Count == 1,
                        "waiting state after restart");
                Require(store.ListHistory().Count >= 3, "task history");
                form.Controls.Add(dashboard);
                form.Show();
                Application.DoEvents();
                foreach (TabPage page in dashboard.TabPages)
                {
                    dashboard.SelectedTab = page;
                    dashboard.RefreshViews();
                    Application.DoEvents();
                }
                dashboard.SelectedIndex = 0;
                dashboard.RefreshViews();
                Require(dashboard.TabPages.Cast<TabPage>().Any(tab => tab.Text == "검색·습관·보고"), "missing insights tab");
                var toolbar = dashboard.SelectedTab.Controls.Find("workspaceToolbar", true).Single();
                var layout = (TableLayoutPanel)toolbar.Parent;
                Require(toolbar.Visible && toolbar.Height >= 24 &&
                        toolbar.Bottom <= layout.GetControlFromPosition(0, 1).Top,
                        "month and search toolbar covered by content after navigation");
                using (var bitmap = new Bitmap(form.Width, form.Height))
                {
                    form.DrawToBitmap(bitmap, new Rectangle(Point.Empty, bitmap.Size));
                    bitmap.Save(Path.Combine(args[0], "dashboard.png"), ImageFormat.Png);
                }
                store.BackupTo(Path.Combine(args[0], "screenshot-fixture.sqlite3"));
                VerifyWaitingDialog(store, dashboard);
            }
            DailyBackup.Run(db, ScheduleClock.Today);
            DailyBackup.Run(db, ScheduleClock.Today);
            Require(Directory.GetFiles(db + ".backups", "*.sqlite3").Length == 1, "duplicate daily backup");
            string restored = Path.Combine(dir, "restored.sqlite3");
            TaskStore.RestoreTo(Directory.GetFiles(db + ".backups", "*.sqlite3").Single(), restored);
            using (var store = new TaskStore(restored))
                Require(store.ListWaitingChecks(ScheduleClock.Today).Count == 1 &&
                            store.AnnualCandidates(2025).Single().TaskId.HasValue,
                        "workspace state not restored");
        }
        finally
        {
            Directory.Delete(dir, true);
        }
        Console.WriteLine("PASS dashboard tabs, waiting checks, annual conversion, anchor dates, transactional " +
                          "import, daily backup and restore");
        return 0;
    }

    private static void VerifyWaitingDialog(TaskStore store, WorkspaceDashboard dashboard)
    {
        const string title = "합성 대기 대화상자 시험";
        store.Add(title, null);
        long id = store.List().Single(task => task.Title == title).Id;
        store.SetBoardState(id, "하는 중");
        store.SetBoardDetails(id, TaskStore.WaitingState, null, ScheduleClock.Today);
        TabPage page = dashboard.TabPages.Cast<TabPage>().Single(tab => tab.Text == "확인함");
        dashboard.SelectedTab = page;
        dashboard.RefreshViews();
        ListView queue = page.Controls.OfType<ListView>().Single();
        queue.Items.Cast<ListViewItem>().Single(row => row.SubItems[1].Text == title).Selected = true;
        Button open = page.Controls.OfType<FlowLayoutPanel>().SelectMany(panel => panel.Controls.OfType<Button>())
            .Single(button => button.Text == "선택 열기");
        bool showedActions = false;
        using (var timer = new Timer { Interval = 50 })
        {
            timer.Tick += delegate
            {
                Form dialog = Application.OpenForms.Cast<Form>().FirstOrDefault(window => window.Text == "대기 재확인");
                if (dialog == null)
                    return;
                timer.Stop();
                Button[] actions = dialog.Controls.OfType<TableLayoutPanel>().Single().Controls
                    .OfType<FlowLayoutPanel>().SelectMany(panel => panel.Controls.OfType<Button>()).ToArray();
                Button resume = actions.SingleOrDefault(button => button.Text == "다시 내 차례");
                showedActions = resume != null && actions.Any(button => button.Text == "계속 대기")
                    && actions.Any(button => button.Text == "완료…");
                if (showedActions)
                    resume.PerformClick();
                if (!dialog.IsDisposed && dialog.Visible)
                    dialog.Close();
            };
            timer.Start();
            open.PerformClick();
        }
        Require(showedActions && store.ListBoardStates()[id] == "하는 중" && !store.ListScheduledRechecks().ContainsKey(id),
                "opening the native queue item did not expose and execute the waiting review controls");
    }

    private static void VerifyWaitingReviews(string directory)
    {
        string path = Path.Combine(directory, "waiting.sqlite3");
        string backup = Path.Combine(directory, "waiting-backup.sqlite3");
        string restored = Path.Combine(directory, "waiting-restored.sqlite3");
        DateTime today = new DateTime(2026, 12, 7);
        DateTime later = today.AddDays(2);
        long id;
        using (var store = new TaskStore(path))
        {
            store.Add("합성 대기 재확인", null);
            id = store.List().Single().Id;
            store.SetBoardDetails(id, "하는 중", "교무", null);
            store.SetBoardDetails(id, TaskStore.WaitingState, null, today);
            WaitingReviewItem old = store.ListWaitingReviews(today).Single();
            store.SetBoardDetails(id, TaskStore.WaitingState, "행정", today);
            Require(!store.ResolveWaitingReview(old, WaitingReviewAction.Complete, today),
                    "a stale waiting edit could complete the task");
            WaitingReviewItem current = store.ListWaitingReviews(today).Single();
            Require(current.PreviousState == "하는 중", "entering waiting again replaced the prior state");
            bool rejected = false;
            try { store.ResolveWaitingReview(current, WaitingReviewAction.ContinueWaiting, today, today); }
            catch (ArgumentException) { rejected = true; }
            Require(rejected, "continue waiting accepted an already due date");
            Require(store.ResolveWaitingReview(current, WaitingReviewAction.ContinueWaiting, today, later) &&
                        !store.ListWaitingReviews(today).Any(), "continued waiting stayed in the due queue");
            Require(!store.ResolveWaitingReview(current, WaitingReviewAction.ReturnToPrevious, later),
                    "the old queue revision remained valid at the next recheck date");
            store.BackupTo(backup);
        }

        TaskStore.RestoreTo(backup, restored);
        using (var store = new TaskStore(restored))
        {
            WaitingReviewItem due = store.ListWaitingReviews(later).Single();
            Require(due.PreviousState == "하는 중" && due.RecheckDate == later, "backup lost the waiting state snapshot");
            Require(store.ArchiveTask(id) && store.RestoreArchivedTask(id) &&
                        !store.ResolveWaitingReview(due, WaitingReviewAction.ReturnToPrevious, later),
                    "archiving and restoring did not invalidate an old queue snapshot");
            Require(store.ResolveWaitingReview(store.ListWaitingReviews(later).Single(), WaitingReviewAction.ReturnToPrevious, later)
                        && store.ListBoardStates()[id] == "하는 중" && !store.ListScheduledRechecks().ContainsKey(id),
                    "returning to my turn did not recover the previous board state");

            store.SetBoardDetails(id, TaskStore.WaitingState, null, later);
            WaitingReviewItem next = store.ListWaitingReviews(later).Single();
            Require(store.ResolveWaitingReview(next, WaitingReviewAction.Complete, later) &&
                        store.List().Single().CompletedUtc.HasValue && !store.ListWaitingReviews(later).Any() &&
                        !store.ResolveWaitingReview(next, WaitingReviewAction.Complete, later),
                    "explicit completion from the queue did not complete exactly once");
            store.ReopenCompleted(store.List().Single());
            Require(store.ListBoardStates()[id] == "하는 중" && !store.ListScheduledRechecks().ContainsKey(id),
                    "reopening explicitly completed work restored an obsolete waiting date");
        }

        string legacy = Path.Combine(directory, "waiting-legacy.sqlite3");
        string legacyBackup = Path.Combine(directory, "waiting-legacy-backup.sqlite3");
        string legacyRestored = Path.Combine(directory, "waiting-legacy-restored.sqlite3");
        using (var store = new TaskStore(legacy))
        {
            store.Add("합성 예전 대기 업무", null);
            id = store.List().Single().Id;
            store.SetBoardDetails(id, TaskStore.WaitingState, null, today);
            foreach (string sql in new[]
            {
                "DROP TRIGGER waiting_completed_revision", "DROP TRIGGER waiting_archive_revision", "DROP TRIGGER waiting_restore_revision",
                "ALTER TABLE task_board RENAME TO board_new",
                "CREATE TABLE task_board(task_id INTEGER PRIMARY KEY,state TEXT NOT NULL,category TEXT NOT NULL,recheck_date TEXT)",
                "INSERT INTO task_board SELECT task_id,state,category,recheck_date FROM board_new", "DROP TABLE board_new"
            })
                store.WorkspaceRows(sql, 0);
            store.BackupTo(legacyBackup);
            store.WorkspaceRows("ALTER TABLE task_board ADD COLUMN waiting_prior_state TEXT", 0);
            bool rejected = false;
            try { store.BackupTo(Path.Combine(directory, "waiting-partial-backup.sqlite3")); }
            catch (IOException) { rejected = true; }
            Require(rejected, "backup accepted a partial waiting schema");
        }
        TaskStore.RestoreTo(legacyBackup, legacyRestored);
        using (var store = new TaskStore(legacyRestored))
        {
            WaitingReviewItem old = store.ListWaitingReviews(today).Single();
            Require(old.PreviousState == "할 일" && store.ResolveWaitingReview(old, WaitingReviewAction.ReturnToPrevious, today)
                        && store.ListBoardStates()[id] == "할 일", "legacy waiting data did not receive the deterministic fallback");
        }
        Console.WriteLine("PASS waiting review · previous state, stale guard, reschedule, completion and optional backup migration");
    }
}
