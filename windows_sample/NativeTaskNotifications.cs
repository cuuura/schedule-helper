using System;
using System.Collections.Generic;
using System.Drawing;
using System.Linq;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace ScheduleHelperSample
{
    internal enum NativeNotificationMode
    {
        Quiet,
        Normal,
        Aggressive,
        Persistent
    }

    internal sealed class NativeTaskNotifications : IDisposable
    {
        private readonly TaskStore store;
        private readonly Timer balloonExpiry = new Timer { Interval = 30000 };
        private readonly Action openDashboard;
        private readonly Action<SampleTask> requestComplete;
        private readonly Action<bool> setOverlayEmphasis;
        private readonly List<Signal> batch = new List<Signal>();
        private readonly Queue<Signal> persistent = new Queue<Signal>();
        private readonly Queue<Signal[]> balloons = new Queue<Signal[]>();
        private Dictionary<long, SampleTask> openTasks = new Dictionary<long, SampleTask>();
        private IReadOnlyDictionary<long, TaskPlanDetail> taskPlans;
        private DateTime? observedThrough;
        private DateTime? batchUntil;
        private NotifyIcon balloonIcon;
        private long[] balloonDispatches = new long[0];
        private bool balloonDisplayed;
        private NotificationCard card;
        private long? cardTaskId;
        private NativeNotificationMode mode = NativeNotificationMode.Normal;
        private bool disposed;
        private bool quiet;

        internal NativeTaskNotifications(TaskStore store, Action openDashboard, Action<SampleTask> requestComplete, Action<bool> setOverlayEmphasis)
        {
            this.store = store;
            this.openDashboard = openDashboard;
            this.requestComplete = requestComplete;
            this.setOverlayEmphasis = setOverlayEmphasis;
            store.RecoverPendingNotificationDispatches();
            balloonExpiry.Tick += delegate
            {
                ReleaseBalloon();
                ShowNextBalloon();
            };
        }

        internal NativeNotificationMode Mode
        {
            get { return mode; }
            set
            {
                if (mode == value)
                    return;
                mode = value;
                ClearVisibleAlerts();
                setOverlayEmphasis(false);
            }
        }

        internal void Update(IReadOnlyList<SampleTask> tasks, IReadOnlyDictionary<long, DateTime> deadlines,
            TimeSpan? workEnd, DateTime nowUtc, bool recovering, WorkdayCalendar calendar = null,
            NotificationPreferences preferences = null, IReadOnlyDictionary<long, DateTime> rechecks = null,
            IReadOnlyDictionary<long, TaskPlanDetail> plans = null)
        {
            openTasks = tasks.Where(task => !task.CompletedUtc.HasValue).ToDictionary(task => task.Id);
            taskPlans = plans;
            quiet = preferences != null && preferences.IsQuiet(nowUtc.ToKoreanTime());
            if (recovering || !observedThrough.HasValue)
            {
                if (!observedThrough.HasValue || nowUtc > observedThrough.Value)
                    observedThrough = nowUtc;
                ClearVisibleAlerts();
                setOverlayEmphasis(false);
                return;
            }
            if (nowUtc <= observedThrough.Value)
                return;

            DateTime previous = observedThrough.Value;
            observedThrough = nowUtc;
            if (quiet)
            {
                ClearVisibleAlerts();
                setOverlayEmphasis(false);
                return;
            }
            if (card != null && cardTaskId.HasValue && !openTasks.ContainsKey(cardTaskId.Value))
                card.Close();

            var due = new List<Signal>();
            IReadOnlyDictionary<long, DateTime> snoozes = store.ListNotificationSnoozes();
            bool emphasize = false;
            foreach (SampleTask task in openTasks.Values)
            {
                NativeNotificationMode taskMode = preferences == null ? mode : preferences.ModeFor(task.Id, mode);
                if (taskMode == NativeNotificationMode.Quiet)
                    continue;
                DateTime snoozedUntil;
                if (snoozes.TryGetValue(task.Id, out snoozedUntil))
                {
                    if (snoozedUntil <= nowUtc && !HasQueuedSnooze(task.Id, snoozedUntil))
                        due.Add(new Signal(task.Id, snoozedUntil, "다시 확인할 업무", false, taskMode, snoozed: true));
                    continue;
                }
                DateTime recheck;
                if (rechecks != null && rechecks.TryGetValue(task.Id, out recheck))
                    Collect(due, task.Id, ToUtc(recheck.Date), previous, nowUtc, "대기 재확인", false, taskMode);
                Collect(due, task.Id, task.ReminderUtc, previous, nowUtc, "알림 시각 도달", false, taskMode);
                if (taskMode == NativeNotificationMode.Normal && task.ReminderUtc.HasValue)
                    continue;
                DateTime date;
                if (!deadlines.TryGetValue(task.Id, out date))
                    continue;
                TaskPlanDetail plan = PlanFor(task.Id);
                TimeSpan? explicitTime = plan == null ? null : plan.DueTime;
                TimeSpan? end = explicitTime ?? (calendar == null ? workEnd : calendar.EndOn(date));
                if (!end.HasValue)
                    continue;

                DateTime localDeadline = date.Date.Add(end.Value);
                DateTime? deadline = ToUtc(localDeadline);
                if (!deadline.HasValue)
                    continue;
                if (taskMode == NativeNotificationMode.Normal)
                {
                    DateTime warning = date.Date.AddHours(17);
                    bool advance = !explicitTime.HasValue && warning < localDeadline;
                    DateTime? point = advance ? ToUtc(warning) : deadline;
                    Collect(due, task.Id, point, previous, nowUtc, advance ? "오늘 마감 · 사전 경고" : "마감 시각 도달",
                        !advance || (plan != null && plan.Priority == 2), taskMode);
                }
                else
                {
                    if (taskMode == NativeNotificationMode.Aggressive)
                    {
                        Collect(due, task.Id, ShiftBack(deadline.Value, TimeSpan.FromHours(3)), previous, nowUtc, "마감 3시간 전", false, taskMode);
                        Collect(due, task.Id, ShiftBack(deadline.Value, TimeSpan.FromHours(1)), previous, nowUtc, "마감 1시간 전", false, taskMode);
                        emphasize |= deadline.Value >= nowUtc && deadline.Value - nowUtc <= TimeSpan.FromHours(1);
                    }
                    Collect(due, task.Id, ShiftBack(deadline.Value, TimeSpan.FromMinutes(10)), previous, nowUtc, "마감 10분 전", true, taskMode);
                }
            }
            setOverlayEmphasis(emphasize);
            if (preferences != null)
                due.RemoveAll(item => !item.Snoozed && preferences.IsQuiet(item.At.ToKoreanTime()));

            var latest = due.GroupBy(item => item.TaskId).Select(group => group.OrderByDescending(item => item.At)
                .ThenByDescending(item => item.Urgent).First()).OrderByDescending(item => item.Urgent).ThenBy(item => item.At);
            foreach (Signal item in latest)
            {
                if (item.Mode == NativeNotificationMode.Persistent)
                    persistent.Enqueue(item);
                else if (item.Urgent || item.Snoozed)
                    ShowBalloon(new[] { item });
                else
                {
                    batchUntil = batchUntil ?? nowUtc.AddMinutes(5);
                    batch.RemoveAll(queued => queued.TaskId == item.TaskId);
                    batch.Add(item);
                }
            }
            if (batchUntil.HasValue && batchUntil.Value <= nowUtc)
            {
                var deliver = batch.Where(item => openTasks.ContainsKey(item.TaskId)).ToArray();
                batchUntil = null;
                batch.Clear();
                if (deliver.Length > 0)
                    ShowBalloon(deliver);
            }
            ShowNextPersistent();
        }

        private TaskPlanDetail PlanFor(long taskId)
        {
            TaskPlanDetail plan;
            return taskPlans != null && taskPlans.TryGetValue(taskId, out plan) ? plan : null;
        }

        private bool HasQueuedSnooze(long taskId, DateTime dueUtc)
        {
            return persistent.Concat(balloons.SelectMany(items => items))
                .Any(item => item.Snoozed && item.TaskId == taskId && item.At == dueUtc);
        }

        private void RemoveQueuedSignals(long taskId)
        {
            batch.RemoveAll(item => item.TaskId == taskId);
            var retained = persistent.Where(item => item.TaskId != taskId).ToArray();
            persistent.Clear();
            foreach (Signal item in retained)
                persistent.Enqueue(item);
            var groups = balloons.Select(group => group.Where(item => item.TaskId != taskId).ToArray()).ToArray();
            balloons.Clear();
            foreach (Signal[] group in groups.Where(group => group.Length > 0))
                balloons.Enqueue(group);
        }

        private static DateTime? ToUtc(DateTime local)
        {
            DateTime neutral = DateTime.SpecifyKind(local, DateTimeKind.Unspecified);
            TimeZoneInfo zone = ScheduleClock.Zone;
            return zone.IsInvalidTime(neutral) ? (DateTime?)null : TimeZoneInfo.ConvertTimeToUtc(neutral, zone);
        }

        private static DateTime? ShiftBack(DateTime dateTime, TimeSpan offset)
        {
            return dateTime.Ticks < offset.Ticks ? (DateTime?)null : dateTime - offset;
        }

        private static void Collect(List<Signal> signals, long id, DateTime? at, DateTime previous, DateTime now, string label, bool urgent,
            NativeNotificationMode mode)
        {
            if (at.HasValue && at.Value > previous && at.Value <= now)
                signals.Add(new Signal(id, at.Value, label, urgent, mode));
        }

        private void ShowBalloon(Signal[] signals)
        {
            balloons.Enqueue(signals);
            ShowNextBalloon();
        }

        private void ShowNextBalloon()
        {
            if (disposed || quiet || balloonIcon != null)
                return;
            while (balloons.Count > 0)
            {
                Signal[] queued = balloons.Dequeue();
                var accepted = new List<Signal>();
                var ids = new List<long>();
                try
                {
                    foreach (Signal item in queued.Where(item => openTasks.ContainsKey(item.TaskId)))
                    {
                        long? dispatch = store.BeginNotificationDispatch(item.TaskId, item.At, item.Snoozed);
                        if (dispatch.HasValue)
                        {
                            accepted.Add(item);
                            ids.Add(dispatch.Value);
                        }
                    }
                    if (accepted.Count == 0)
                        continue;

                    var icon = new NotifyIcon { Icon = SystemIcons.Information, Text = "스케쥴 헬퍼" };
                    balloonIcon = icon;
                    balloonDispatches = ids.ToArray();
                    balloonDisplayed = false;
                    icon.BalloonTipShown += delegate
                    {
                        if (balloonIcon != icon)
                            return;
                        balloonDisplayed = true;
                        FinishDispatches(balloonDispatches, true);
                    };
                    icon.BalloonTipClosed += delegate
                    {
                        if (balloonIcon != icon)
                            return;
                        ReleaseBalloon();
                        ShowNextBalloon();
                    };
                    icon.BalloonTipClicked += delegate
                    {
                        if (balloonIcon != icon)
                            return;
                        balloonDisplayed = true;
                        FinishDispatches(balloonDispatches, true);
                        ReleaseBalloon();
                        if (accepted.Count == 1 && openTasks.ContainsKey(accepted[0].TaskId))
                            ShowCard(accepted[0], false, null);
                        else
                            openDashboard();
                        ShowNextBalloon();
                    };
                    icon.Visible = true;
                    string title = accepted.Count == 1 ? accepted[0].Label : "챙길 업무 " + accepted.Count + "건";
                    string body = string.Join("\n", accepted.Take(3).Select(item => openTasks[item.TaskId].Title));
                    TaskPlanDetail plan = accepted.Count == 1 ? PlanFor(accepted[0].TaskId) : null;
                    if (plan != null && !string.IsNullOrWhiteSpace(plan.CompletionCheck))
                        body += "\n" + plan.CompletionCheck;
                    if (body.Length > 220)
                        body = body.Substring(0, Char.IsHighSurrogate(body[218]) ? 218 : 219) + "…";
                    icon.ShowBalloonTip(5000, title, body, ToolTipIcon.Info);
                    balloonExpiry.Start();
                    return;
                }
                catch (Exception error)
                {
                    FinishDispatches(ids, false);
                    ReleaseBalloon();
                    System.Diagnostics.Trace.WriteLine("Cannot show Windows notification: " + error.Message);
                }
            }
        }

        private void ReleaseBalloon()
        {
            balloonExpiry.Stop();
            NotifyIcon icon = balloonIcon;
            balloonIcon = null;
            if (icon == null)
                return;
            if (!balloonDisplayed)
                FinishDispatches(balloonDispatches, false);
            balloonDispatches = new long[0];
            icon.Visible = false;
            icon.Dispose();
        }

        private void FinishDispatches(IEnumerable<long> ids, bool displayed)
        {
            try { store.FinishNotificationDispatch(ids, displayed); }
            catch (Exception error) { System.Diagnostics.Trace.WriteLine("Cannot record Windows notification: " + error.Message); }
        }

        private void ShowNextPersistent()
        {
            if (disposed || quiet || card != null)
                return;
            while (persistent.Count > 0)
            {
                Signal item = persistent.Dequeue();
                if (openTasks.ContainsKey(item.TaskId))
                {
                    long? dispatch = store.BeginNotificationDispatch(item.TaskId, item.At, item.Snoozed);
                    if (dispatch.HasValue)
                    {
                        ShowCard(item, true, dispatch);
                        return;
                    }
                }
            }
        }

        private void ShowCard(Signal item, bool keepOpen, long? dispatch)
        {
            SampleTask task;
            if (card != null || !openTasks.TryGetValue(item.TaskId, out task))
                return;
            TaskPlanDetail plan = PlanFor(task.Id);
            var next = new NotificationCard(item.Label, task.Title, plan == null ? "" : plan.CompletionCheck,
                keepOpen, item.Mode == NativeNotificationMode.Normal ? 60 : 10);
            card = next;
            cardTaskId = item.TaskId;
            bool displayed = false;
            next.Shown += delegate
            {
                displayed = true;
                if (dispatch.HasValue)
                    FinishDispatches(new[] { dispatch.Value }, true);
            };
            next.FormClosed += delegate
            {
                if (dispatch.HasValue && !displayed)
                    FinishDispatches(new[] { dispatch.Value }, false);
                card = null;
                cardTaskId = null;
                ShowNextPersistent();
            };
            next.OpenDashboard.Click += delegate { next.Close(); openDashboard(); };
            next.Acknowledge.Click += delegate { next.Close(); };
            next.Complete.Click += delegate { next.Close(); requestComplete(task); };
            next.Snooze.Click += delegate
            {
                try
                {
                    if (store.SnoozeNotification(item.TaskId, DateTime.UtcNow.AddMinutes(next.SnoozeMinutes)))
                    {
                        RemoveQueuedSignals(item.TaskId);
                        next.Close();
                    }
                    else
                        MessageBox.Show(next, "이미 처리된 업무입니다.", "알림 연기", MessageBoxButtons.OK, MessageBoxIcon.Information);
                }
                catch (Exception error)
                {
                    MessageBox.Show(next, "알림 연기를 저장하지 못했습니다. " + error.Message, "알림 연기",
                        MessageBoxButtons.OK, MessageBoxIcon.Warning);
                }
            };
            try { next.ShowPassive(); }
            catch
            {
                if (dispatch.HasValue && !displayed)
                    FinishDispatches(new[] { dispatch.Value }, false);
                card = null;
                cardTaskId = null;
                next.Dispose();
                throw;
            }
        }

        private void ClearVisibleAlerts()
        {
            batch.Clear();
            persistent.Clear();
            balloons.Clear();
            ReleaseBalloon();
            batchUntil = null;
            if (card != null)
                card.Close();
        }

        public void Dispose()
        {
            disposed = true;
            ClearVisibleAlerts();
            balloonExpiry.Dispose();
        }

        private sealed class Signal
        {
            internal readonly long TaskId;
            internal readonly DateTime At;
            internal readonly string Label;
            internal readonly bool Urgent;
            internal readonly NativeNotificationMode Mode;
            internal readonly bool Snoozed;

            internal Signal(long taskId, DateTime at, string label, bool urgent, NativeNotificationMode mode, bool snoozed = false)
            {
                TaskId = taskId;
                At = at;
                Label = label;
                Urgent = urgent;
                Mode = mode;
                Snoozed = snoozed;
            }
        }

        private sealed class NotificationCard : Form
        {
            internal readonly Button OpenDashboard = new Button { AutoSize = true, Text = "상세" };
            internal readonly Button Acknowledge = new Button { AutoSize = true, Text = "확인" };
            internal readonly Button Complete = new Button { AutoSize = true, Text = "완료…" };
            internal readonly Button Snooze = new Button { AutoSize = true };
            internal readonly int SnoozeMinutes;
            private IntPtr showingFrom;

            internal NotificationCard(string label, string title, string completionCheck, bool persistent, int snoozeMinutes)
            {
                SnoozeMinutes = snoozeMinutes;
                Snooze.Text = snoozeMinutes == 60 ? "1시간 뒤" : "10분 뒤";
                Text = label;
                FormBorderStyle = persistent ? FormBorderStyle.None : FormBorderStyle.FixedToolWindow;
                TopMost = true;
                ShowInTaskbar = false;
                StartPosition = FormStartPosition.Manual;
                AutoScaleMode = AutoScaleMode.Dpi;
                bool hasCheck = !string.IsNullOrWhiteSpace(completionCheck);
                ClientSize = new Size(395, hasCheck ? 205 : 155);
                Rectangle area = Screen.FromPoint(Cursor.Position).WorkingArea;
                Location = new Point(Math.Max(area.Left, area.Right - Width - 14), Math.Max(area.Top, area.Bottom - Height - 14));
                var layout = new TableLayoutPanel { ColumnCount = 1, RowCount = 3, Dock = DockStyle.Fill, Padding = new Padding(12) };
                layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
                layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100F));
                layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
                layout.Controls.Add(new Label { Text = label, ForeColor = Color.Maroon, AutoSize = true }, 0, 0);
                layout.Controls.Add(new TextBox
                {
                    Text = hasCheck ? title + Environment.NewLine + Environment.NewLine + completionCheck : title,
                    Dock = DockStyle.Fill, Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Vertical,
                    AccessibleName = "업무와 완료 조건", TabStop = false
                }, 0, 1);
                var buttons = new FlowLayoutPanel { AutoSize = true, Dock = DockStyle.Fill };
                buttons.Controls.Add(Complete);
                buttons.Controls.Add(Snooze);
                buttons.Controls.Add(OpenDashboard);
                buttons.Controls.Add(Acknowledge);
                layout.Controls.Add(buttons, 0, 2);
                Controls.Add(layout);
            }

            internal void ShowPassive()
            {
                IntPtr before = GetForegroundWindow();
                showingFrom = before;
                try
                {
                    int style = GetWindowLong(Handle, -20);
                    SetWindowLong(Handle, -20, (style | 0x08000080) & ~0x40000);
                    SetWindowPos(Handle, IntPtr.Zero, 0, 0, 0, 0, 0x0037);
                    Show();
                    PreserveForeground(before);
                }
                finally
                {
                    showingFrom = IntPtr.Zero;
                }
            }

            private void PreserveForeground(IntPtr previous)
            {
                if (previous != IntPtr.Zero && previous != Handle && GetForegroundWindow() == Handle && IsWindowVisible(previous))
                    SetForegroundWindow(previous);
            }

            protected override void WndProc(ref Message message)
            {
                if (message.Msg == 0x0021)
                {
                    message.Result = new IntPtr(3);
                    return;
                }
                base.WndProc(ref message);
                if (message.Msg == 0x0006 && (message.WParam.ToInt32() & 0xffff) != 0)
                    PreserveForeground(message.LParam == IntPtr.Zero ? showingFrom : message.LParam);
            }

            [DllImport("user32.dll")] private static extern IntPtr GetForegroundWindow();
            [DllImport("user32.dll")] private static extern bool SetForegroundWindow(IntPtr window);
            [DllImport("user32.dll")] private static extern bool IsWindowVisible(IntPtr window);
            [DllImport("user32.dll", EntryPoint = "GetWindowLongW")] private static extern int GetWindowLong(IntPtr window, int index);
            [DllImport("user32.dll", EntryPoint = "SetWindowLongW")] private static extern int SetWindowLong(IntPtr window, int index, int value);
            [DllImport("user32.dll")] private static extern bool SetWindowPos(IntPtr window, IntPtr order,
                int x, int y, int width, int height, uint flags);

            protected override bool ShowWithoutActivation { get { return true; } }

            protected override CreateParams CreateParams
            {
                get
                {
                    CreateParams value = base.CreateParams;
                    value.ExStyle = (value.ExStyle | 0x08000080) & ~0x40000;
                    return value;
                }
            }
        }
    }
}
