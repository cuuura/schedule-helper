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
            string db = Path.Combine(dir, "tasks.sqlite3");
            long id;
            using (var store = new TaskStore(db))
            {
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
                using (var bitmap = new Bitmap(form.Width, form.Height))
                {
                    form.DrawToBitmap(bitmap, new Rectangle(Point.Empty, bitmap.Size));
                    bitmap.Save(Path.Combine(args[0], "dashboard.png"), ImageFormat.Png);
                }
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
}
