using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;
using ScheduleHelperSample;

internal static class OverlaySmoke
{
    private const int Transparent = 0x20;
    private const int NoActivate = 0x08000000;

    [STAThread]
    private static int Main(string[] args)
    {
        string root = args.Length == 0 ? Path.GetTempPath() : args[0];
        string directory = Path.Combine(root, "overlay-" + Guid.NewGuid().ToString("N"));
        Point pointer = Cursor.Position;
        Directory.CreateDirectory(directory);
        Application.EnableVisualStyles();
        try
        {
            VerifyPreferences(Path.Combine(directory, "calendar.sqlite3"));
            using (var host = new Form { Text = "Synthetic background app", FormBorderStyle = FormBorderStyle.None, StartPosition = FormStartPosition.Manual })
            using (var store = new TaskStore(Path.Combine(directory, "tasks.sqlite3")))
            using (var overlay = new NativeTaskOverlay(delegate { host.Activate(); }, delegate { }, delegate { }, delegate { }))
            using (var notifications = new NativeTaskNotifications(store, delegate { host.Activate(); }, delegate { }, overlay.SetEmphasized))
            {
                Rectangle work = Screen.FromPoint(pointer).WorkingArea;
                host.Bounds = work;
                int backgroundClicks = 0;
                host.MouseDown += delegate { backgroundClicks++; };
                host.Show();
                host.Activate();
                WaitFor(delegate { return GetForegroundWindow() == host.Handle; }, "foreground fixture did not activate");

                DateTime baseline = DateTime.UtcNow;
                DateTime reminder = baseline.AddSeconds(1);
                store.Add("합성 즉시 확인 업무", reminder);
                store.Add("합성 중요 업무", null);
                var tasks = store.List();
                var dates = new Dictionary<long, DateTime> { { tasks[0].Id, ScheduleClock.Today.AddDays(-1) } };
                var board = new Dictionary<long, string> { { tasks[0].Id, "기다리는 중" } };
                var plans = new Dictionary<long, TaskPlanDetail>
                {
                    { tasks[0].Id, new TaskPlanDetail { Id = tasks[0].Id, CompletionCheck = "모의 제출 접수 여부를 확인합니다." } },
                    { tasks[1].Id, new TaskPlanDetail { Id = tasks[1].Id, Priority = 1 } }
                };
                overlay.Update(tasks, dates, board, TimeSpan.FromHours(18), baseline, 2, 3, null, plans);
                IntPtr beforeShow = GetForegroundWindow();
                overlay.Show();
                Application.DoEvents();
                Form header = FindWindow("업무 비서 · 오버레이 헤더");
                Form body = FindWindow("업무 비서 · 오버레이 본문");
                IntPtr afterShow = GetForegroundWindow();
                Console.WriteLine("Overlay foreground before=0x{0:x} after=0x{1:x} host=0x{2:x} header=0x{3:x} body=0x{4:x}",
                    beforeShow.ToInt64(), afterShow.ToInt64(), host.Handle.ToInt64(), header.Handle.ToInt64(), body.Handle.ToInt64());
                Require(header.Handle != body.Handle, "overlay must use distinct top-level windows");
                Require(beforeShow == host.Handle && afterShow == beforeShow, "showing the overlay stole focus");
                Require((GetWindowLong(body.Handle, -20) & (Transparent | NoActivate)) == (Transparent | NoActivate), "passive body is not click-through");

                var list = body.Controls.OfType<ListView>().Single();
                Require(list.Groups.Cast<ListViewGroup>().Any(group => group.Header.StartsWith("마감 초과")), "overdue task grouping missing");
                overlay.SetContent(NativeOverlayContent.Deadlines);
                Require(list.Items.Count == 1 && list.Items[0].Text == tasks[0].Title, "deadline filter did not isolate tasks with deadlines");
                overlay.SetContent(NativeOverlayContent.Priority);
                Require(list.Items.Count == 1 && list.Items[0].Text == tasks[1].Title, "priority filter did not isolate important tasks");
                overlay.SetContent(NativeOverlayContent.All);
                Require(list.Items.Count == 2, "all-work filter hid qualifying open tasks");
                SaveOverlayScreenshot(root, work, overlay, header, body, list);
                overlay.Update(tasks, dates, board, TimeSpan.FromHours(18), baseline, 2, 3, null, plans);
                Cursor.Position = new Point(body.Left + body.Width / 2, body.Top + 30);
                WaitFor(delegate { return body.Opacity < 0.2; }, "hover did not lower opacity");
                Click();
                WaitFor(delegate { return backgroundClicks == 1; }, "hover click did not reach the window behind the overlay");

                Cursor.Position = new Point(header.Left + 16, header.Top + 12);
                Click();
                WaitFor(delegate { return GetForegroundWindow() == body.Handle; }, "header did not activate the body");
                Require((GetWindowLong(body.Handle, -20) & (Transparent | NoActivate)) == 0, "editing body retained passive styles");
                SendKeys.SendWait("{ESC}");
                WaitFor(delegate { return GetForegroundWindow() == host.Handle; }, "Escape did not restore the previous window");

                Cursor.Position = new Point(work.Left + 12, work.Bottom - 12);
                Require(overlay.SetPlacement(NativeOverlayPlacement.Edge), "edge mode rejected");
                WaitFor(delegate { return !body.Visible; }, "edge body remained visible away from edge");
                Cursor.Position = new Point(header.Left + 16, header.Top + 12);
                WaitFor(delegate { return body.Visible; }, "edge hover did not reveal body");
                Require(overlay.SetPlacement(NativeOverlayPlacement.Overlay), "overlay mode rejected");
                SendMessage(header.Handle, 0x0312, new IntPtr(0x246), IntPtr.Zero);
                Require(!overlay.IsVisible, "hide-shortcut handler did not hide both panes");
                SendMessage(header.Handle, 0x0312, new IntPtr(0x246), IntPtr.Zero);
                Require(overlay.IsVisible, "hide-shortcut handler did not restore panes");

                notifications.Mode = NativeNotificationMode.Quiet;
                notifications.Update(tasks, new Dictionary<long, DateTime>(), null, baseline, true);
                notifications.Mode = NativeNotificationMode.Persistent;
                IntPtr beforeAlert = GetForegroundWindow();
                notifications.Update(tasks, new Dictionary<long, DateTime>(), null, reminder, false, plans: plans);
                Form card = null;
                WaitFor(delegate
                {
                    card = Application.OpenForms.Cast<Form>().FirstOrDefault(item => item.Text == "알림 시각 도달");
                    return card != null && card.Visible;
                }, "persistent alert was not shown");
                IntPtr afterAlert = GetForegroundWindow();
                Console.WriteLine("Persistent alert foreground before=0x{0:x} after=0x{1:x} host=0x{2:x} card=0x{3:x}",
                    beforeAlert.ToInt64(), afterAlert.ToInt64(), host.Handle.ToInt64(), card.Handle.ToInt64());
                Require(beforeAlert == host.Handle && afterAlert == beforeAlert, "persistent alert stole focus");
                Require(card.Controls.OfType<TableLayoutPanel>().Single().Controls.OfType<TextBox>().Single().Text.Contains(plans[tasks[0].Id].CompletionCheck),
                    "persistent alert did not show the saved completion check");
                store.RecoverPendingNotificationDispatches();
                Require(!store.BeginNotificationDispatch(tasks[0].Id, reminder).HasValue && store.CountUnknownNotificationDispatches() == 0,
                    "displayed notification was not durably recorded");
                card.Close();

                long interrupted = store.BeginNotificationDispatch(tasks[0].Id, reminder.AddMinutes(1)).Value;
                store.RecoverPendingNotificationDispatches();
                IReadOnlyList<long> unknown = store.ListUnknownNotificationDispatches();
                Require(unknown.SequenceEqual(new[] { interrupted }), "interrupted notification was not classified as unknown");
                store.AcknowledgeUnknownNotificationDispatches(unknown);
                Require(store.CountUnknownNotificationDispatches() == 0 && !store.List().Single(task => task.Id == tasks[0].Id).CompletedUtc.HasValue,
                    "acknowledging a notification changed task completion");
            }
            Console.WriteLine("PASS overlay windows, hover click-through, focus restoration, edge visibility, hide handler and durable notification outcomes");
            return 0;
        }
        finally
        {
            Cursor.Position = pointer;
            Directory.Delete(directory, true);
        }
    }

    private static void SaveOverlayScreenshot(string directory, Rectangle work, NativeTaskOverlay overlay,
        Form header, Form body, ListView list)
    {
        DateTime day = new DateTime(2026, 12, 9);
        DateTime now = day.AddHours(13).ToKoreanUtc();
        var tasks = new[]
        {
            new SampleTask { Id = 1, Title = "기자재 수리 견적 회신" },
            new SampleTask { Id = 2, Title = "참여 교수 7명 확인서 취합", ReminderUtc = now.AddMinutes(-20) },
            new SampleTask { Id = 3, Title = "성적 입력 안내 발송" },
            new SampleTask { Id = 4, Title = "교재 개발 결과보고서 제출" },
            new SampleTask { Id = 5, Title = "강의실 변경 결재" }
        };
        var dates = new Dictionary<long, DateTime> { { 1, day.AddDays(-1) }, { 3, day }, { 4, day.AddDays(6) } };
        var board = new Dictionary<long, string> { { 5, "기다리는 중" } };
        overlay.Update(tasks, dates, board, TimeSpan.FromHours(18), now, 3, 1);
        Cursor.Position = new Point(work.Left + 12, work.Bottom - 12);
        WaitFor(delegate { return header.Visible && body.Visible && body.Opacity >= 0.9 && list.Items.Count == tasks.Length; },
            "populated overlay did not become readable before capture");
        Require(tasks.All(task => list.Items.Cast<ListViewItem>().Any(item => item.Text == task.Title)),
            "the populated overlay did not contain all screenshot tasks");
        Require(list.Groups.Count >= 4, "the screenshot fixture did not render the intended task groups");

        Rectangle bounds = Rectangle.Union(header.Bounds, body.Bounds);
        Require(header.Left == body.Left && header.Bottom == body.Top && bounds.Width >= 300 && bounds.Height >= 380
            && work.Contains(bounds), "overlay screenshot has unexpected header/body bounds");
        header.Update();
        body.Update();
        list.Update();
        Application.DoEvents();
        DwmFlush();
        string path = Path.Combine(directory, "overlay.png");
        using (Bitmap screenshot = CaptureDesktop(bounds))
        {
            Rectangle title = new Rectangle(header.Left - bounds.Left, header.Top - bounds.Top, header.Width, header.Height);
            Rectangle content = list.RectangleToScreen(list.ClientRectangle);
            content.Offset(-bounds.Left, -bounds.Top);
            Require(CountPixels(screenshot, title, color => color.R < 85 && color.G < 115 && color.B > color.R + 12)
                    > title.Width * title.Height / 3, "the captured native overlay header was missing");
            Require(CountPixels(screenshot, title, color => color.R > 170 && color.G > 170 && color.B > 170) > 20,
                "the captured native overlay header text was missing");
            Require(CountPixels(screenshot, content, color => color.R >= 220 && color.G >= 220 && color.B >= 220)
                    > content.Width * content.Height / 3, "the captured native overlay body was missing");
            Require(CountPixels(screenshot, content, color => color.R > color.G + 25 && color.R > color.B + 25 && color.R < 220) > 24,
                "the captured native overlay did not show its colored task content");
            screenshot.Save(path, ImageFormat.Png);
        }
        using (var saved = new Bitmap(path))
            Require(saved.Size == bounds.Size && saved.RawFormat.Guid == ImageFormat.Png.Guid,
                "overlay screenshot dimensions or file format changed on save");
        Console.WriteLine("PASS captured populated native overlay {0}×{1} at {2}", bounds.Width, bounds.Height, path);
    }

    private static int CountPixels(Bitmap bitmap, Rectangle area, Func<Color, bool> match)
    {
        area = Rectangle.Intersect(area, new Rectangle(Point.Empty, bitmap.Size));
        int count = 0;
        for (int y = area.Top; y < area.Bottom; y++)
            for (int x = area.Left; x < area.Right; x++)
                if (match(bitmap.GetPixel(x, y)))
                    count++;
        return count;
    }

    private static Bitmap CaptureDesktop(Rectangle area)
    {
        const uint sourceCopyWithLayeredWindows = 0x40CC0020;
        var bitmap = new Bitmap(area.Width, area.Height, PixelFormat.Format24bppRgb);
        try
        {
            using (Graphics graphics = Graphics.FromImage(bitmap))
            {
                IntPtr destination = graphics.GetHdc();
                IntPtr screen = GetDC(IntPtr.Zero);
                try
                {
                    if (screen == IntPtr.Zero || !BitBlt(destination, 0, 0, area.Width, area.Height,
                        screen, area.Left, area.Top, sourceCopyWithLayeredWindows))
                        throw new Win32Exception(Marshal.GetLastWin32Error(), "Could not capture the native overlay desktop region.");
                }
                finally
                {
                    if (screen != IntPtr.Zero)
                        ReleaseDC(IntPtr.Zero, screen);
                    graphics.ReleaseHdc(destination);
                }
            }
            return bitmap;
        }
        catch
        {
            bitmap.Dispose();
            throw;
        }
    }

    private static void VerifyPreferences(string path)
    {
        DateTime monday = new DateTime(2026, 12, 7);
        DateTime tuesday = monday.AddDays(1);
        DateTime wednesday = monday.AddDays(2);
        using (var store = new TaskStore(path))
        {
            store.SetWorkEnd(TimeSpan.FromHours(18));
            store.SetWorkdayOverride(monday, WorkdayOverrideKind.Holiday);
            store.SetWorkdayOverride(tuesday, WorkdayOverrideKind.ShortDay, TimeSpan.FromHours(16.5));
            store.SetWorkdayOverride(new DateTime(2026, 12, 25), WorkdayOverrideKind.Workday);
            store.Add("합성 알림 설정", null);
            long id = store.List().Single().Id;
            store.SetBoardDetails(id, TaskStore.WaitingState, "합성 분류", wednesday);
            store.SetQuietHours(TimeSpan.FromHours(22), TimeSpan.FromHours(7));
            store.SetCategoryNotificationMode("합성 분류", NativeNotificationMode.Aggressive);
            Require(store.ReadNotificationPreferences().ModeFor(id, NativeNotificationMode.Normal) == NativeNotificationMode.Aggressive,
                "category preference did not override the default");
            store.SetTaskNotificationMode(id, NativeNotificationMode.Persistent);
        }
        using (var store = new TaskStore(path))
        {
            WorkdayCalendar calendar = store.ReadWorkdayCalendar();
            Require(!calendar.IsWorkingDay(monday) && !calendar.EndOn(monday).HasValue, "holiday ignored after reading persisted calendar");
            Require(calendar.IsWorkingDay(new DateTime(2026, 12, 25)) && !calendar.IsWorkingDay(new DateTime(2026, 10, 9)),
                "bundled Korean holiday fallback did not respect the user's workday override");
            Require(calendar.SubtractWorkdays(tuesday, 1) == monday.AddDays(-3), "workday subtraction did not skip holiday and weekend");
            Require(calendar.Classify(tuesday.AddHours(16).AddMinutes(29), tuesday) == DeadlineStatus.Pending
                && calendar.Classify(tuesday.AddHours(16.5), tuesday) == DeadlineStatus.Overdue,
                "short workday used the wrong cutoff");
            Require(calendar.Classify(wednesday.AddHours(17), wednesday) == DeadlineStatus.AdvanceWarning,
                "normal workday lost the 17:00 warning");
            Require(calendar.Classify(monday.AddHours(17), monday, TimeSpan.FromHours(20)) == DeadlineStatus.Pending
                && calendar.Classify(monday.AddHours(20), monday, TimeSpan.FromHours(20)) == DeadlineStatus.Overdue,
                "explicit deadline time was shifted by the holiday or emitted a date-only warning");
            NotificationPreferences settings = store.ReadNotificationPreferences();
            Require(settings.IsQuiet(monday.AddHours(22)) && settings.IsQuiet(tuesday.AddHours(6)) && !settings.IsQuiet(tuesday.AddHours(7)),
                "quiet hours did not cross midnight with correct boundaries");
            long id = store.List().Single().Id;
            Require(settings.ModeFor(id, NativeNotificationMode.Normal) == NativeNotificationMode.Persistent
                && store.ListScheduledRechecks()[id] == wednesday, "task override or waiting recheck was lost after reopening");
            DateTime midnight = wednesday.ToKoreanUtc();
            Require(NotificationPreferences.CountRechecksInRecovery(store.ListScheduledRechecks().Values, midnight.AddSeconds(-1), midnight) == 1
                && NotificationPreferences.CountRechecksInRecovery(store.ListScheduledRechecks().Values, midnight, midnight.AddMinutes(1)) == 0
                && NotificationPreferences.CountRechecksInRecovery(store.ListScheduledRechecks().Values, midnight, midnight.AddSeconds(-1)) == 0,
                "recovery waiting-date boundaries or clock rollback were incorrect");
        }
    }

    private static Form FindWindow(string name)
    {
        return Application.OpenForms.Cast<Form>().Single(item => item.Text == name);
    }

    private static void WaitFor(Func<bool> predicate, string failure)
    {
        DateTime end = DateTime.UtcNow.AddSeconds(3);
        do
        {
            Application.DoEvents();
            if (predicate())
                return;
            Thread.Sleep(25);
        }
        while (DateTime.UtcNow < end);
        throw new InvalidOperationException(failure);
    }

    private static void Require(bool condition, string failure)
    {
        if (!condition)
            throw new InvalidOperationException(failure);
    }

    private static void Click()
    {
        mouse_event(0x0002, 0, 0, 0, UIntPtr.Zero);
        mouse_event(0x0004, 0, 0, 0, UIntPtr.Zero);
    }

    [DllImport("user32.dll", EntryPoint = "GetWindowLongW")] private static extern int GetWindowLong(IntPtr window, int index);
    [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] private static extern IntPtr SendMessage(IntPtr window, uint message, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")] private static extern void mouse_event(uint flags, uint dx, uint dy, uint buttons, UIntPtr extra);
    [DllImport("user32.dll", SetLastError = true)] private static extern IntPtr GetDC(IntPtr window);
    [DllImport("user32.dll")] private static extern int ReleaseDC(IntPtr window, IntPtr context);
    [DllImport("gdi32.dll", SetLastError = true)] private static extern bool BitBlt(IntPtr destination, int x, int y,
        int width, int height, IntPtr source, int sourceX, int sourceY, uint operation);
    [DllImport("dwmapi.dll")] private static extern int DwmFlush();
}
