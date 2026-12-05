using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Globalization;
using System.Linq;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace ScheduleHelperSample
{
    internal enum NativeOverlayPlacement
    {
        Overlay,
        Edge,
        AppBar
    }

    internal enum NativeOverlayContent { Deadlines, All, Priority, Mixed }

    internal sealed class NativeTaskOverlay : IDisposable
    {
        private static readonly Color Ink = Color.FromArgb(31, 47, 43);
        private static readonly Color Teal = Color.FromArgb(20, 104, 93);
        private static readonly Color TealTint = Color.FromArgb(226, 243, 238);
        private static readonly Color Surface = Color.FromArgb(249, 251, 250);
        private static readonly Color Muted = Color.FromArgb(76, 97, 91);
        private static readonly Color Alert = Color.FromArgb(161, 54, 43);
        private static readonly Color AlertTint = Color.FromArgb(252, 237, 232);
        private static readonly Color Soon = Color.FromArgb(145, 83, 23);
        private static readonly Color SoonTint = Color.FromArgb(253, 245, 224);
        private readonly HeaderWindow header = new HeaderWindow();
        private readonly BodyWindow body = new BodyWindow();
        private readonly Timer hover = new Timer { Interval = 90 };
        private readonly Action openDashboard;
        private readonly Action openInbox;
        private readonly Action openQuickInput;
        private readonly Action<SampleTask> requestComplete;
        private readonly OverlayAppBar appBar;
        private IntPtr previousForeground;
        private uint previousThread;
        private uint previousProcess;
        private Rectangle workArea;
        private Point dragOffset;
        private bool dragging;
        private bool editing;
        private bool pointerOverBody;
        private bool visible;
        private bool emphasized;
        private int openCount;
        private bool hotkeyRegistered;
        private bool appBarLayoutQueued;
        private NativeOverlayPlacement placement;
        private Keys hideShortcut = Keys.Control | Keys.Alt | Keys.H;
        private NativeOverlayContent content = NativeOverlayContent.Mixed;
        private List<OverlayTask> currentEntries = new List<OverlayTask>();
        private int waitingCount, confirmCount, pendingCount;

        internal NativeOverlayPlacement Placement { get { return placement; } }
        internal bool IsVisible { get { return visible; } }

        internal NativeTaskOverlay(Action openDashboard, Action openInbox, Action openQuickInput, Action<SampleTask> requestComplete)
            : this(openDashboard, openInbox, openQuickInput, requestComplete, null)
        {
        }

        internal NativeTaskOverlay(Action openDashboard, Action openInbox, Action openQuickInput, Action<SampleTask> requestComplete,
            Action openConfirmations, Action<SampleTask> openDetails = null, Action<SampleTask> waitTask = null)
        {
            this.openDashboard = openDashboard;
            this.openInbox = openInbox;
            this.openQuickInput = openQuickInput;
            this.requestComplete = requestComplete;
            appBar = new OverlayAppBar(header);
            header.PassiveActivation += RestorePassiveFocus;
            body.PassiveActivation += RestorePassiveFocus;
            header.ToggleRequested += ToggleEdit;
            header.HideRequested += delegate { if (visible) Hide(); else Show(); };
            header.ShellPositionChanged += QueueAppBarLayout;
            header.TaskbarCreated += RestoreAppBarRegistration;
            header.DashboardRequested += delegate { EndEditing(false); this.openDashboard(); };
            header.DragRequested += delegate
            {
                Point cursor = Cursor.Position;
                dragOffset = new Point(cursor.X - header.Left, cursor.Y - header.Top);
                dragging = true;
            };
            body.EscapeRequested += delegate { EndEditing(true); };
            body.Waiting.Click += delegate { EndEditing(false); this.openDashboard(); };
            body.Confirmations.Click += delegate { EndEditing(false); (openConfirmations ?? this.openDashboard)(); };
            body.Inbox.Click += delegate { EndEditing(false); this.openInbox(); };
            body.QuickInput.Click += delegate { EndEditing(false); this.openQuickInput(); };
            body.Complete.Click += delegate
            {
                SampleTask selected = body.SelectedTask;
                if (selected != null)
                    this.requestComplete(selected);
            };
            body.Details.Visible = openDetails != null;
            body.Defer.Visible = waitTask != null;
            body.Details.Click += delegate {
                var selected = body.SelectedTask;
                if (selected != null && openDetails != null) { EndEditing(false); openDetails(selected); }
            };
            body.Defer.Click += delegate {
                var selected = body.SelectedTask;
                if (selected != null && waitTask != null) { EndEditing(false); waitTask(selected); }
            };
            hover.Tick += ObservePointer;
        }

        internal void Show()
        {
            if (visible)
                return;
            visible = true;
            Rectangle area = Screen.FromPoint(Cursor.Position).WorkingArea;
            header.Location = new Point(area.Right - Math.Min(352, area.Width), area.Top);
            body.Location = header.Location;
            if (!hotkeyRegistered)
                hotkeyRegistered = RegisterShortcut(hideShortcut);
            if (placement == NativeOverlayPlacement.AppBar && !ApplyAppBar())
                placement = NativeOverlayPlacement.Overlay;
            if (placement != NativeOverlayPlacement.AppBar)
                Place(area, null);
            body.SetEditing(false);
            IntPtr foreground = Native.GetForegroundWindow();
            if (placement != NativeOverlayPlacement.Edge)
                ShowPassive(body, foreground);
            ShowPassive(header, foreground);
            hover.Start();
        }

        internal void Hide()
        {
            if (!visible)
                return;
            EndEditing(true);
            hover.Stop();
            appBar.Remove();
            header.Hide();
            body.Hide();
            visible = false;
        }

        internal bool SetPlacement(NativeOverlayPlacement value)
        {
            if (value == placement)
                return true;
            appBar.Remove();
            placement = value;
            if (!visible)
                return true;

            if (placement == NativeOverlayPlacement.AppBar && !ApplyAppBar())
            {
                placement = NativeOverlayPlacement.Overlay;
                Place(Screen.FromRectangle(header.Bounds).WorkingArea, null);
                if (!body.Visible)
                    ShowPassive(body, Native.GetForegroundWindow());
                return false;
            }
            if (placement != NativeOverlayPlacement.AppBar)
                Place(Screen.FromRectangle(header.Bounds).WorkingArea, null);
            if (placement == NativeOverlayPlacement.Edge && !editing)
                body.Hide();
            else if (!body.Visible)
                ShowPassive(body, Native.GetForegroundWindow());
            return true;
        }

        internal bool SetHideHotkey(Keys shortcut)
        {
            if ((shortcut & Keys.Modifiers) == Keys.None || (shortcut & Keys.KeyCode) == Keys.None)
                return false;
            if (hotkeyRegistered)
                Native.UnregisterHotKey(header.Handle, Native.HideHotkey);
            hotkeyRegistered = RegisterShortcut(shortcut);
            if (hotkeyRegistered)
                hideShortcut = shortcut;
            else
                hotkeyRegistered = RegisterShortcut(hideShortcut);
            return hideShortcut == shortcut && hotkeyRegistered;
        }

        private bool RegisterShortcut(Keys shortcut)
        {
            uint modifiers = 0x4000;
            if ((shortcut & Keys.Alt) != 0)
                modifiers |= 1;
            if ((shortcut & Keys.Control) != 0)
                modifiers |= 2;
            if ((shortcut & Keys.Shift) != 0)
                modifiers |= 4;
            return Native.RegisterHotKey(header.Handle, Native.HideHotkey, modifiers, (uint)(shortcut & Keys.KeyCode));
        }

        private bool ApplyAppBar()
        {
            Rectangle area = Screen.FromRectangle(header.Bounds).Bounds;
            float dpi = Native.GetScale(header.Handle);
            Rectangle reserved;
            if (!appBar.Reserve(area, Math.Min((int)Math.Round(350 * dpi), area.Width), out reserved))
            {
                appBar.Remove();
                return false;
            }
            int headerHeight = Math.Min((int)Math.Round(42 * dpi), Math.Max(1, reserved.Height - 1));
            Native.Place(header.Handle, new Rectangle(reserved.X, reserved.Y, reserved.Width, headerHeight));
            Native.Place(body.Handle, new Rectangle(reserved.X, reserved.Y + headerHeight, reserved.Width,
                Math.Max(1, reserved.Height - headerHeight)));
            return true;
        }

        private void QueueAppBarLayout()
        {
            if (!visible || placement != NativeOverlayPlacement.AppBar || appBarLayoutQueued)
                return;
            appBarLayoutQueued = true;
            header.BeginInvoke((Action)delegate
            {
                try
                {
                    if (visible && placement == NativeOverlayPlacement.AppBar && !ApplyAppBar())
                        SetPlacement(NativeOverlayPlacement.Overlay);
                }
                finally
                {
                    appBarLayoutQueued = false;
                }
            });
        }

        private void RestoreAppBarRegistration()
        {
            appBar.Forget();
            QueueAppBarLayout();
        }

        private void ShowPassive(OverlayWindow window, IntPtr previous)
        {
            window.ShowPassive(previous);
            RestorePassiveFocus(previous);
        }

        private void RestorePassiveFocus(IntPtr previous)
        {
            if (editing || previous == IntPtr.Zero || previous == header.Handle || previous == body.Handle)
                return;
            IntPtr active = Native.GetForegroundWindow();
            if ((active == header.Handle || active == body.Handle) && Native.IsWindowVisible(previous))
                Native.SetForegroundWindow(previous);
        }

        internal void SetEmphasized(bool value)
        {
            emphasized = value;
            UpdateHeader();
        }

        internal void SetContent(NativeOverlayContent value)
        {
            content = value;
            RenderContent();
        }

        internal void Update(IReadOnlyList<SampleTask> tasks, IReadOnlyDictionary<long, DateTime> deadlines,
            IReadOnlyDictionary<long, string> boardStates, TimeSpan? workEnd, DateTime nowUtc, int confirmationCount, int inboxCount,
            WorkdayCalendar calendar = null, IReadOnlyDictionary<long, TaskPlanDetail> plans = null)
        {
            DateTime localNow = nowUtc.ToKoreanTime();
            var entries = new List<OverlayTask>();
            int waiting = 0;
            foreach (SampleTask task in tasks)
            {
                if (task.CompletedUtc.HasValue)
                    continue;

                string boardState;
                bool isWaiting = boardStates.TryGetValue(task.Id, out boardState) && boardState == "기다리는 중";
                if (isWaiting)
                    waiting++;
                DateTime deadline;
                bool hasDate = deadlines.TryGetValue(task.Id, out deadline);
                TaskPlanDetail plan = null;
                if (plans != null)
                    plans.TryGetValue(task.Id, out plan);
                TimeSpan? explicitTime = plan == null ? null : plan.DueTime;
                TimeSpan? deadlineEnd = explicitTime ?? (hasDate && calendar != null ? calendar.EndOn(deadline) : workEnd);
                DeadlineStatus status = DeadlineStatus.Pending;
                if (hasDate)
                    status = explicitTime.HasValue
                        ? (localNow >= deadline.Date.Add(explicitTime.Value) ? DeadlineStatus.Overdue : DeadlineStatus.Pending)
                        : TaskStore.ClassifyDeadline(localNow, deadline, deadlineEnd);
                int group = 4;
                string detail = hasDate ? FormatDate(deadline) : "";
                if (hasDate && explicitTime.HasValue)
                    detail += " " + explicitTime.Value.ToString(@"hh\:mm", CultureInfo.InvariantCulture);
                if (status == DeadlineStatus.Overdue)
                {
                    group = 0;
                    detail += " · 초과";
                }
                else if (task.ReminderUtc.HasValue && task.ReminderUtc.Value <= nowUtc)
                {
                    group = 1;
                    detail = hasDate ? detail + " · 알림 도달" : "알림 도달";
                }
                else if (status == DeadlineStatus.AdvanceWarning || (hasDate && deadlineEnd.HasValue
                    && deadline.Date.Add(deadlineEnd.Value) - localNow <= TimeSpan.FromHours(24)))
                {
                    group = 2;
                    detail += status == DeadlineStatus.AdvanceWarning ? " · 사전 경고" : " · 마감";
                }
                else if (isWaiting)
                {
                    group = 5;
                }
                else if (hasDate || task.ReminderUtc.HasValue || (plan != null && (plan.SuggestedStart.HasValue || plan.InternalDue.HasValue)))
                {
                    group = 3;
                    if (!hasDate && task.ReminderUtc.HasValue)
                        detail = FormatDate(task.ReminderUtc.Value.ToKoreanTime()) + " · 알림";
                    else if (!hasDate && plan.SuggestedStart.HasValue)
                        detail = FormatDate(plan.SuggestedStart.Value) + " · 권장 착수";
                    else if (!hasDate && plan.InternalDue.HasValue)
                        detail = FormatDate(plan.InternalDue.Value) + " · 내부 마감";
                }
                DateTime sortDate = hasDate ? deadline.Date.Add(deadlineEnd ?? TimeSpan.Zero)
                    : (plan == null ? null : plan.SuggestedStart ?? plan.InternalDue) ?? DateTime.MaxValue;
                entries.Add(new OverlayTask(task, group, sortDate, detail, hasDate, plan == null ? 0 : plan.Priority));
            }
            openCount = entries.Count;
            currentEntries = entries;
            waitingCount = waiting;
            confirmCount = confirmationCount;
            pendingCount = inboxCount;
            UpdateHeader();
            RenderContent();
        }

        private void RenderContent()
        {
            IEnumerable<OverlayTask> ordered = currentEntries.OrderBy(item => item.Group)
                .ThenByDescending(item => item.Priority).ThenBy(item => item.SortDate).ThenBy(item => item.Task.Id);
            IEnumerable<OverlayTask> shown;
            switch (content)
            {
                case NativeOverlayContent.Deadlines:
                    shown = ordered.Where(item => item.HasDeadline);
                    break;
                case NativeOverlayContent.Priority:
                    shown = ordered.Where(item => item.Priority > 0);
                    break;
                case NativeOverlayContent.All:
                    shown = ordered;
                    break;
                default:
                    shown = ordered.Where(item => item.Group <= 2 || item.Priority > 0)
                        .Concat(ordered.Where(item => item.Group > 2 && item.Priority == 0).Take(5));
                    break;
            }
            body.UpdateTasks(shown.ToList(), waitingCount, confirmCount, pendingCount, openCount > 0);
        }

        private static string FormatDate(DateTime date)
        {
            return date.ToString("M/d", CultureInfo.InvariantCulture);
        }

        private void UpdateHeader()
        {
            header.UpdateCaption(editing ? "조작 중 · Esc로 닫기" : "업무 비서", "미완료 " + openCount.ToString(CultureInfo.CurrentCulture));
            header.BackColor = emphasized ? Color.FromArgb(122, 61, 29) : Teal;
        }

        private void ToggleEdit()
        {
            if (editing)
            {
                EndEditing(true);
                return;
            }

            IntPtr foreground = Native.GetForegroundWindow();
            previousForeground = foreground != body.Handle && foreground != header.Handle ? foreground : IntPtr.Zero;
            previousThread = previousForeground != IntPtr.Zero ? Native.GetWindowThreadProcessId(previousForeground, out previousProcess) : 0;
            editing = true;
            pointerOverBody = false;
            body.Opacity = 0.99;
            body.SetEditing(true);
            if (!body.Visible)
                body.Show();
            UpdateHeader();
            Native.SetForegroundWindow(body.Handle);
            body.Activate();
            body.FocusTaskList();
        }

        private void EndEditing(bool restoreFocus)
        {
            if (!editing)
                return;
            bool wasForeground = Native.GetForegroundWindow() == body.Handle;
            editing = false;
            pointerOverBody = body.Bounds.Contains(Cursor.Position);
            body.SetEditing(false);
            body.Opacity = pointerOverBody ? 0.15 : 0.99;
            UpdateHeader();

            uint process;
            if (restoreFocus && wasForeground && previousForeground != IntPtr.Zero && Native.IsWindowVisible(previousForeground)
                && Native.GetWindowThreadProcessId(previousForeground, out process) == previousThread && previousProcess == process)
                Native.SetForegroundWindow(previousForeground);
            previousForeground = IntPtr.Zero;
            if (placement == NativeOverlayPlacement.Edge && !pointerOverBody && !header.Bounds.Contains(Cursor.Position))
                body.Hide();
        }

        private void ObservePointer(object sender, EventArgs args)
        {
            Point cursor = Cursor.Position;
            if (dragging)
            {
                if (placement == NativeOverlayPlacement.AppBar)
                {
                    dragging = false;
                    return;
                }
                Point position = new Point(cursor.X - dragOffset.X, cursor.Y - dragOffset.Y);
                Rectangle newArea = Screen.FromPoint(cursor).WorkingArea;
                if (newArea != workArea)
                    header.Location = position;
                Place(newArea, position);
                dragging = (Native.GetAsyncKeyState(2) & 0x8000) != 0;
            }
            else if (placement != NativeOverlayPlacement.AppBar)
            {
                Rectangle currentArea = Screen.FromRectangle(header.Bounds).WorkingArea;
                if (currentArea != workArea)
                    Place(currentArea, null);
            }
            if (editing)
                return;

            if (placement == NativeOverlayPlacement.Edge)
            {
                bool peek = header.Bounds.Contains(cursor) || (body.Visible && body.Bounds.Contains(cursor));
                if (peek && !body.Visible)
                    ShowPassive(body, Native.GetForegroundWindow());
                else if (!peek && body.Visible)
                    body.Hide();
            }
            bool inside = body.Bounds.Contains(cursor);
            if (inside != pointerOverBody)
            {
                pointerOverBody = inside;
                body.Opacity = inside ? 0.15 : 0.99;
            }
        }

        private void Place(Rectangle area, Point? requested)
        {
            workArea = area;
            float dpiScale = Native.GetScale(header.Handle);
            int width = Math.Min((int)Math.Round(350 * dpiScale), area.Width);
            int headerHeight = Math.Min((int)Math.Round(42 * dpiScale), Math.Max(1, area.Height - 1));
            int bodyHeight = Math.Min((int)Math.Round(423 * dpiScale), Math.Max(1, area.Height - headerHeight));
            int margin = (int)Math.Round(15 * dpiScale);
            Point position = requested ?? new Point(area.Right - width - (placement == NativeOverlayPlacement.Edge ? 0 : margin), area.Top + margin);
            if (placement == NativeOverlayPlacement.Edge)
                position.X = area.Right - width;
            int x = Math.Max(area.Left, Math.Min(position.X, area.Right - width));
            int y = Math.Max(area.Top, Math.Min(position.Y, area.Bottom - headerHeight - bodyHeight));
            Native.Place(header.Handle, new Rectangle(x, y, width, headerHeight));
            Native.Place(body.Handle, new Rectangle(x, y + headerHeight, width, bodyHeight));
        }

        public void Dispose()
        {
            Hide();
            if (hotkeyRegistered)
                Native.UnregisterHotKey(header.Handle, Native.HideHotkey);
            hover.Dispose();
            body.Dispose();
            header.Dispose();
        }

        private sealed class OverlayTask
        {
            internal readonly SampleTask Task;
            internal readonly int Group;
            internal readonly DateTime SortDate;
            internal readonly string Detail;
            internal readonly bool HasDeadline;
            internal readonly int Priority;

            internal OverlayTask(SampleTask task, int group, DateTime sortDate, string detail, bool hasDeadline, int priority)
            {
                Task = task;
                Group = group;
                SortDate = sortDate;
                Detail = detail;
                HasDeadline = hasDeadline;
                Priority = priority;
            }
        }

        private abstract class OverlayWindow : Form
        {
            protected readonly Font UiFont = new Font("Malgun Gothic", 10F);
            protected bool IsEditing;
            internal event Action<IntPtr> PassiveActivation;
            private IntPtr showingFrom;

            protected OverlayWindow(string name)
            {
                Text = name;
                AccessibleName = name;
                Font = UiFont;
                AutoScaleMode = AutoScaleMode.Dpi;
                FormBorderStyle = FormBorderStyle.None;
                StartPosition = FormStartPosition.Manual;
                ShowInTaskbar = false;
                TopMost = true;
            }

            internal void ShowPassive(IntPtr foreground)
            {
                showingFrom = foreground;
                try
                {
                    Native.EnsureNoActivation(Handle);
                    Show();
                }
                finally
                {
                    showingFrom = IntPtr.Zero;
                }
            }

            protected override bool ShowWithoutActivation { get { return !IsEditing; } }

            protected override CreateParams CreateParams
            {
                get
                {
                    CreateParams result = base.CreateParams;
                    result.ExStyle = (result.ExStyle | Native.ToolWindow) & ~Native.AppWindow;
                    if (!IsEditing)
                        result.ExStyle |= Native.NoActivate;
                    return result;
                }
            }

            protected override void WndProc(ref Message message)
            {
                if (message.Msg == Native.MouseActivate && !IsEditing)
                {
                    message.Result = new IntPtr(3);
                    return;
                }
                base.WndProc(ref message);
                if (message.Msg == 0x0006 && !IsEditing && (message.WParam.ToInt32() & 0xffff) != 0 && PassiveActivation != null)
                    PassiveActivation(message.LParam != IntPtr.Zero ? message.LParam : showingFrom);
            }

            protected override void Dispose(bool disposing)
            {
                base.Dispose(disposing);
                if (disposing)
                    UiFont.Dispose();
            }
        }

        private sealed class HeaderWindow : OverlayWindow
        {
            private readonly Font heading = new Font("Malgun Gothic", 11F, FontStyle.Bold);
            private readonly Button menu = new Button
            {
                Text = "≡", AccessibleName = "대시보드 열기", TabStop = false, FlatStyle = FlatStyle.Flat,
                ForeColor = Color.White, UseVisualStyleBackColor = false, Cursor = Cursors.Hand
            };
            private string caption = "업무 비서";
            private string count = "미완료 0";
            internal event Action ToggleRequested;
            internal event Action DashboardRequested;
            internal event Action DragRequested;
            internal event Action HideRequested;
            internal event Action ShellPositionChanged;
            internal event Action TaskbarCreated;

            internal HeaderWindow() : base("업무 비서 · 오버레이 헤더")
            {
                ForeColor = Color.White;
                BackColor = Teal;
                Cursor = Cursors.Hand;
                DoubleBuffered = true;
                menu.FlatAppearance.BorderSize = 0;
                menu.Font = heading;
                menu.Click += delegate { if (DashboardRequested != null) DashboardRequested(); };
                Controls.Add(menu);
            }

            internal void UpdateCaption(string title, string countLabel)
            {
                if (caption == title && count == countLabel)
                    return;
                caption = title;
                count = countLabel;
                AccessibleDescription = title + " · " + countLabel;
                Invalidate();
            }

            protected override void OnLayout(LayoutEventArgs args)
            {
                base.OnLayout(args);
                if (menu == null)
                    return;
                int edge = Math.Max(5, ClientSize.Height / 6);
                int size = Math.Max(1, ClientSize.Height - edge * 2);
                menu.Bounds = new Rectangle(Math.Max(0, ClientSize.Width - size - edge), edge, size, size);
            }

            protected override void OnBackColorChanged(EventArgs args)
            {
                base.OnBackColorChanged(args);
                if (menu == null)
                    return;
                menu.BackColor = Blend(BackColor, Color.White, 20);
                menu.FlatAppearance.MouseOverBackColor = Blend(BackColor, Color.White, 38);
                menu.FlatAppearance.MouseDownBackColor = Blend(BackColor, Color.Black, 25);
            }

            private static Color Blend(Color from, Color to, int amount)
            {
                int keep = 255 - amount;
                return Color.FromArgb((from.R * keep + to.R * amount) / 255,
                    (from.G * keep + to.G * amount) / 255, (from.B * keep + to.B * amount) / 255);
            }

            protected override void OnPaint(PaintEventArgs args)
            {
                base.OnPaint(args);
                int pad = Math.Max(12, ClientSize.Height / 3);
                int available = Math.Max(1, menu.Left - pad * 2);
                int badgeWidth = Math.Min(available / 2, TextRenderer.MeasureText(count, Font).Width + 16);
                int height = Math.Max(1, ClientSize.Height - pad);
                var badge = new Rectangle(Math.Max(pad, menu.Left - badgeWidth - 10), (ClientSize.Height - height) / 2, badgeWidth, height);
                if (badge.Width >= 45)
                {
                    args.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
                    using (var path = new GraphicsPath())
                    using (var fill = new SolidBrush(Blend(BackColor, Color.White, 42)))
                    {
                        int radius = Math.Min(badge.Height, badge.Width);
                        path.AddArc(badge.Left, badge.Top, radius, radius, 90, 180);
                        path.AddArc(badge.Right - radius, badge.Top, radius, radius, 270, 180);
                        path.CloseFigure();
                        args.Graphics.FillPath(fill, path);
                    }
                    TextRenderer.DrawText(args.Graphics, count, Font, badge, Color.White,
                        TextFormatFlags.VerticalCenter | TextFormatFlags.HorizontalCenter | TextFormatFlags.EndEllipsis);
                }
                int end = badge.Width >= 45 ? badge.Left - 8 : menu.Left - 8;
                var title = new Rectangle(pad, 0, Math.Max(1, end - pad), ClientSize.Height);
                TextRenderer.DrawText(args.Graphics, caption, heading, title, ForeColor,
                    TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix);
            }

            protected override void OnMouseDown(MouseEventArgs args)
            {
                base.OnMouseDown(args);
                if (args.Button == MouseButtons.Right && DragRequested != null)
                    DragRequested();
            }

            protected override void OnMouseUp(MouseEventArgs args)
            {
                base.OnMouseUp(args);
                if (args.Button != MouseButtons.Left || !ClientRectangle.Contains(args.Location))
                    return;
                if (menu.Bounds.Contains(args.Location))
                {
                    if (DashboardRequested != null)
                        DashboardRequested();
                }
                else if (ToggleRequested != null)
                {
                    ToggleRequested();
                }
            }

            protected override void Dispose(bool disposing)
            {
                base.Dispose(disposing);
                if (disposing)
                    heading.Dispose();
            }

            protected override void WndProc(ref Message message)
            {
                if (message.Msg == 0x0312 && message.WParam.ToInt32() == Native.HideHotkey && HideRequested != null)
                    HideRequested();
                else if (message.Msg == OverlayAppBar.CallbackMessage && message.WParam.ToInt32() == 1 && ShellPositionChanged != null)
                    ShellPositionChanged();
                else if (message.Msg == OverlayAppBar.TaskbarCreatedMessage && TaskbarCreated != null)
                    TaskbarCreated();
                base.WndProc(ref message);
            }
        }

        private sealed class BodyWindow : OverlayWindow
        {
            private static readonly string[] Names = { "마감 초과", "알림 도달", "24시간 이내", "예정 업무", "마감일 없음", "기다리는 중" };
            private readonly ListView tasks = new ListView
            {
                Dock = DockStyle.Fill, View = View.Details, HeaderStyle = ColumnHeaderStyle.None,
                FullRowSelect = true, MultiSelect = false, BorderStyle = BorderStyle.None, HideSelection = true,
                OwnerDraw = true, AccessibleName = "오버레이 업무"
            };
            private readonly ImageList rowSpacing = new ImageList { ImageSize = new Size(1, 28), ColorDepth = ColorDepth.Depth32Bit };
            private readonly Bitmap rowSpacer = new Bitmap(1, 28);
            private readonly Font strongTask = new Font("Malgun Gothic", 10F, FontStyle.Bold);
            private readonly FlowLayoutPanel commands = new FlowLayoutPanel { AutoSize = true, Dock = DockStyle.Bottom, Padding = new Padding(7, 1, 7, 3), Visible = false };
            private readonly Label empty = new Label { Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter, Text = "미완료 업무가 없습니다.", ForeColor = Muted };
            internal readonly Button Waiting = new Button { AutoSize = true, FlatStyle = FlatStyle.Flat };
            internal readonly Button Confirmations = new Button { AutoSize = true, FlatStyle = FlatStyle.Flat };
            internal readonly Button Inbox = new Button { AutoSize = true, FlatStyle = FlatStyle.Flat };
            internal readonly Button QuickInput = new Button { AutoSize = true, Text = "빠른 입력…" };
            internal readonly Button Complete = new Button { AutoSize = true, Text = "완료…", Enabled = false };
            internal readonly Button Details = new Button { AutoSize = true, Text = "상세", Enabled = false };
            internal readonly Button Defer = new Button { AutoSize = true, Text = "기다리는 중…", Enabled = false };
            internal event Action EscapeRequested;

            internal BodyWindow() : base("업무 비서 · 오버레이 본문")
            {
                AllowTransparency = true;
                Opacity = 0.99;
                KeyPreview = true;
                Padding = new Padding(8, 7, 8, 8);
                BackColor = Surface;
                tasks.BackColor = Surface;
                tasks.ForeColor = Ink;
                rowSpacing.Images.Add(rowSpacer);
                tasks.SmallImageList = rowSpacing;
                tasks.Columns.Add("");
                tasks.Columns.Add("");
                tasks.DrawSubItem += PaintTaskCell;
                tasks.Resize += delegate { SetColumnWidths(); };
                tasks.SelectedIndexChanged += delegate { Complete.Enabled = Defer.Enabled = Details.Enabled = IsEditing && SelectedTask != null; };
                var counters = new FlowLayoutPanel
                {
                    AutoSize = true, Dock = DockStyle.Bottom, Padding = new Padding(4, 5, 4, 2), BackColor = TealTint,
                    WrapContents = false
                };
                foreach (Button button in new[] { Waiting, Confirmations, Inbox })
                {
                    button.ForeColor = Teal;
                    button.BackColor = TealTint;
                    button.FlatAppearance.BorderSize = 0;
                    button.FlatAppearance.MouseOverBackColor = Color.White;
                    counters.Controls.Add(button);
                }
                foreach (Button button in new[] { QuickInput, Complete, Defer, Details })
                {
                    button.ForeColor = Teal;
                    button.FlatStyle = FlatStyle.Flat;
                    button.FlatAppearance.BorderColor = Color.FromArgb(169, 196, 186);
                    button.FlatAppearance.MouseOverBackColor = TealTint;
                }
                commands.Controls.Add(QuickInput);
                commands.Controls.Add(Complete);
                commands.Controls.Add(Defer);
                commands.Controls.Add(Details);
                Controls.Add(tasks);
                Controls.Add(empty);
                Controls.Add(commands);
                Controls.Add(counters);
            }

            protected override CreateParams CreateParams
            {
                get
                {
                    CreateParams result = base.CreateParams;
                    if (!IsEditing)
                        result.ExStyle |= Native.Transparent;
                    return result;
                }
            }

            internal SampleTask SelectedTask
            {
                get { return tasks.SelectedItems.Count == 1 ? (SampleTask)tasks.SelectedItems[0].Tag : null; }
            }

            internal void SetEditing(bool value)
            {
                IsEditing = value;
                Native.ChangePassiveStyle(Handle, !value);
                commands.Visible = value;
                Complete.Enabled = Defer.Enabled = Details.Enabled = value && SelectedTask != null;
            }

            internal void FocusTaskList()
            {
                if (tasks.Items.Count > 0)
                    tasks.Focus();
                else
                    QuickInput.Focus();
            }

            protected override bool ProcessCmdKey(ref Message message, Keys keyData)
            {
                if (IsEditing && keyData == Keys.Escape && EscapeRequested != null)
                {
                    EscapeRequested();
                    return true;
                }
                return base.ProcessCmdKey(ref message, keyData);
            }

            private void SetColumnWidths()
            {
                float scale = Native.GetScale(Handle);
                int hintWidth = (int)(115 * scale);
                var spacing = new Size(1, Math.Max(20, (int)(28 * scale)));
                if (rowSpacing.ImageSize != spacing)
                    rowSpacing.ImageSize = spacing;
                tasks.Columns[0].Width = Math.Max(30, tasks.ClientSize.Width - hintWidth - SystemInformation.VerticalScrollBarWidth);
                tasks.Columns[1].Width = hintWidth;
            }

            private void PaintTaskCell(object sender, DrawListViewSubItemEventArgs args)
            {
                Rectangle cell = args.Bounds;
                cell.Width = Math.Min(cell.Width, tasks.Columns[args.ColumnIndex].Width);
                if (cell.Width <= 0 || cell.Height <= 0)
                    return;
                bool selected = IsEditing && args.Item.Selected;
                Color accent = args.Item.ForeColor;
                Color background = selected ? TealTint : args.Item.BackColor;
                using (var fill = new SolidBrush(background))
                    args.Graphics.FillRectangle(fill, cell);

                if (args.ColumnIndex == 0 && (accent == Alert || accent == Soon || selected))
                    using (var strip = new SolidBrush(selected ? Teal : accent))
                        args.Graphics.FillRectangle(strip, cell.Left, cell.Top, 3, cell.Height);
                Color textColor = args.ColumnIndex == 0 ? Ink : accent;
                Font font = args.ColumnIndex == 0 && (accent == Alert || accent == Soon || selected) ? strongTask : tasks.Font;
                var text = new Rectangle(cell.Left + (args.ColumnIndex == 0 ? 9 : 4), cell.Top + 1,
                    Math.Max(1, cell.Width - (args.ColumnIndex == 0 ? 12 : 9)), Math.Max(1, cell.Height - 2));
                TextFormatFlags flags = TextFormatFlags.VerticalCenter | TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix;
                if (args.ColumnIndex > 0)
                    flags |= TextFormatFlags.Right;
                TextRenderer.DrawText(args.Graphics, args.SubItem.Text, font, text, textColor, flags);
            }

            internal void UpdateTasks(List<OverlayTask> entries, int waiting, int confirmations, int inbox, bool anyOpen)
            {
                Waiting.Text = "대기 " + waiting;
                Confirmations.Text = "확인함 " + confirmations;
                Inbox.Text = "미처리 " + inbox;
                SampleTask selected = SelectedTask;
                tasks.BeginUpdate();
                try
                {
                    tasks.Items.Clear();
                    tasks.Groups.Clear();
                    foreach (IGrouping<int, OverlayTask> group in entries.OrderBy(item => item.Group)
                        .ThenByDescending(item => item.Priority).ThenBy(item => item.SortDate).ThenBy(item => item.Task.Id).GroupBy(item => item.Group))
                    {
                        var section = new ListViewGroup(Names[group.Key] + " " + group.Count());
                        tasks.Groups.Add(section);
                        foreach (OverlayTask entry in group)
                        {
                            var row = new ListViewItem(entry.Task.Title, section) { Tag = entry.Task };
                            row.SubItems.Add(entry.Detail);
                            row.ForeColor = group.Key == 0 ? Alert : group.Key <= 2 ? Soon : Muted;
                            row.BackColor = group.Key == 0 ? AlertTint : group.Key <= 2 ? SoonTint : Surface;
                            row.ImageIndex = 0;
                            tasks.Items.Add(row);
                            if (selected != null && entry.Task.Id == selected.Id)
                                row.Selected = true;
                        }
                    }
                    tasks.Visible = entries.Count > 0;
                    empty.Text = anyOpen ? "표시 조건에 맞는 업무가 없습니다." : "미완료 업무가 없습니다.";
                    empty.Visible = entries.Count == 0;
                    SetColumnWidths();
                }
                finally
                {
                    tasks.EndUpdate();
                }
            }

            protected override void Dispose(bool disposing)
            {
                base.Dispose(disposing);
                if (disposing)
                {
                    rowSpacing.Dispose();
                    rowSpacer.Dispose();
                    strongTask.Dispose();
                }
            }
        }

        private sealed class OverlayAppBar
        {
            internal static readonly uint CallbackMessage = RegisterWindowMessage("ScheduleHelperSample.AppBar.Position");
            internal static readonly uint TaskbarCreatedMessage = RegisterWindowMessage("TaskbarCreated");
            private readonly Form window;
            private bool registered;

            internal OverlayAppBar(Form window)
            {
                this.window = window;
            }

            internal bool Reserve(Rectangle monitor, int width, out Rectangle result)
            {
                result = Rectangle.Empty;
                Data data = BuildData();
                if (!registered)
                {
                    registered = CallbackMessage != 0 && SHAppBarMessage(0, ref data) != UIntPtr.Zero;
                    if (!registered)
                        return false;
                }
                data.Area = new WinRect { Left = monitor.Left, Top = monitor.Top, Right = monitor.Right, Bottom = monitor.Bottom };
                if (SHAppBarMessage(2, ref data) == UIntPtr.Zero)
                    return false;
                data.Area.Left = data.Area.Right - width;
                if (SHAppBarMessage(3, ref data) == UIntPtr.Zero)
                    return false;
                result = Rectangle.FromLTRB(data.Area.Left, data.Area.Top, data.Area.Right, data.Area.Bottom);
                return result.Width > 0 && result.Height > 0;
            }

            internal void Remove()
            {
                if (!registered)
                    return;
                Data data = BuildData();
                SHAppBarMessage(1, ref data);
                registered = false;
            }

            internal void Forget()
            {
                registered = false;
            }

            private Data BuildData()
            {
                return new Data { Size = (uint)Marshal.SizeOf(typeof(Data)), Window = window.Handle, Callback = CallbackMessage, Edge = 2 };
            }

            [StructLayout(LayoutKind.Sequential)]
            private struct WinRect
            {
                internal int Left, Top, Right, Bottom;
            }

            [StructLayout(LayoutKind.Sequential)]
            private struct Data
            {
                internal uint Size;
                internal IntPtr Window;
                internal uint Callback, Edge;
                internal WinRect Area;
                internal IntPtr Parameter;
            }

            [DllImport("user32.dll", CharSet = CharSet.Unicode)]
            private static extern uint RegisterWindowMessage(string name);

            [DllImport("shell32.dll")]
            private static extern UIntPtr SHAppBarMessage(uint message, ref Data data);
        }

        private static class Native
        {
            internal const int MouseActivate = 0x0021;
            internal const int HideHotkey = 0x246;
            internal const int Transparent = 0x20;
            internal const int ToolWindow = 0x80;
            internal const int AppWindow = 0x40000;
            internal const int NoActivate = 0x08000000;
            private const int StyleIndex = -20;

            [DllImport("user32.dll")] internal static extern IntPtr GetForegroundWindow();
            [DllImport("user32.dll")] internal static extern bool SetForegroundWindow(IntPtr window);
            [DllImport("user32.dll")] internal static extern bool IsWindowVisible(IntPtr window);
            [DllImport("user32.dll")] internal static extern uint GetWindowThreadProcessId(IntPtr window, out uint process);
            [DllImport("user32.dll")] internal static extern short GetAsyncKeyState(int key);
            [DllImport("user32.dll")] internal static extern bool RegisterHotKey(IntPtr window, int id, uint modifiers, uint key);
            [DllImport("user32.dll")] internal static extern bool UnregisterHotKey(IntPtr window, int id);
            [DllImport("user32.dll")] private static extern uint GetDpiForWindow(IntPtr window);
            [DllImport("user32.dll", EntryPoint = "GetWindowLongW")] private static extern int GetWindowLong(IntPtr window, int index);
            [DllImport("user32.dll", EntryPoint = "SetWindowLongW")] private static extern int SetWindowLong(IntPtr window, int index, int value);
            [DllImport("user32.dll")] private static extern bool SetWindowPos(IntPtr window, IntPtr order,
                int x, int y, int width, int height, uint flags);

            internal static float GetScale(IntPtr window)
            {
                try
                {
                    uint dpi = GetDpiForWindow(window);
                    return dpi > 0 ? dpi / 96F : 1F;
                }
                catch (EntryPointNotFoundException)
                {
                    return 1F;
                }
            }

            internal static void Place(IntPtr window, Rectangle bounds)
            {
                SetWindowPos(window, new IntPtr(-1), bounds.X, bounds.Y, bounds.Width, bounds.Height, 0x0010);
            }

            internal static void ChangePassiveStyle(IntPtr window, bool passive)
            {
                int original = GetWindowLong(window, StyleIndex);
                int passiveFlags = Transparent | NoActivate;
                SetWindowLong(window, StyleIndex, passive ? original | passiveFlags : original & ~passiveFlags);
                SetWindowPos(window, IntPtr.Zero, 0, 0, 0, 0, 0x0037);
            }

            internal static void EnsureNoActivation(IntPtr window)
            {
                int style = GetWindowLong(window, StyleIndex);
                SetWindowLong(window, StyleIndex, (style | NoActivate | ToolWindow) & ~AppWindow);
                SetWindowPos(window, IntPtr.Zero, 0, 0, 0, 0, 0x0037);
            }
        }
    }
}
