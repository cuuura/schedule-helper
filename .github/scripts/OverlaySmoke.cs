using System;
using System.Collections.Generic;
using System.Drawing;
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
                var tasks = store.List();
                var dates = new Dictionary<long, DateTime> { { tasks[0].Id, DateTime.Today.AddDays(-1) } };
                var board = new Dictionary<long, string> { { tasks[0].Id, "기다리는 중" } };
                overlay.Update(tasks, dates, board, TimeSpan.FromHours(18), baseline, 2, 3);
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
                notifications.Update(tasks, new Dictionary<long, DateTime>(), null, reminder, false);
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
                store.RecoverPendingNotificationDispatches();
                Require(!store.BeginNotificationDispatch(tasks[0].Id, reminder).HasValue && store.CountUnknownNotificationDispatches() == 0,
                    "displayed notification was not durably recorded");
                card.Close();

                long interrupted = store.BeginNotificationDispatch(tasks[0].Id, reminder.AddMinutes(1)).Value;
                store.RecoverPendingNotificationDispatches();
                IReadOnlyList<long> unknown = store.ListUnknownNotificationDispatches();
                Require(unknown.SequenceEqual(new[] { interrupted }), "interrupted notification was not classified as unknown");
                store.AcknowledgeUnknownNotificationDispatches(unknown);
                Require(store.CountUnknownNotificationDispatches() == 0 && !store.List().Single().CompletedUtc.HasValue,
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
}
