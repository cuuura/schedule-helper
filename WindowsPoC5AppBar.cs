using System;
using System.ComponentModel;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace ScheduleHelper.AppBarProbe
{
    [StructLayout(LayoutKind.Sequential)]
    public struct Rect
    {
        public int Left, Top, Right, Bottom;

        public override string ToString()
        {
            return String.Format("({0},{1},{2},{3})", Left, Top, Right, Bottom);
        }
    }

    [StructLayout(LayoutKind.Sequential)]
    internal struct AppBarData
    {
        public uint Size;
        public IntPtr Window;
        public uint Callback, Edge;
        public Rect Bounds;
        public IntPtr Parameter;
    }

    [StructLayout(LayoutKind.Sequential)]
    internal struct MonitorInfo
    {
        public uint Size;
        public Rect Bounds, Work;
        public uint Flags;
    }

    public static class Native
    {
        [DllImport("user32.dll")]
        private static extern bool SetProcessDPIAware();

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool GetCursorPos(out Point point);

        [DllImport("user32.dll")]
        private static extern IntPtr MonitorFromPoint(Point point, uint flags);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool GetMonitorInfo(IntPtr monitor, ref MonitorInfo info);

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        internal static extern uint RegisterWindowMessage(string name);

        [DllImport("shell32.dll")]
        internal static extern UIntPtr SHAppBarMessage(uint message, ref AppBarData data);

        [DllImport("user32.dll", SetLastError = true)]
        internal static extern bool SetWindowPos(IntPtr window, IntPtr order,
            int x, int y, int width, int height, uint flags);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool PostMessage(IntPtr window, uint message, IntPtr wParam, IntPtr lParam);

        public static void InitializeDpi()
        {
            SetProcessDPIAware();
        }

        public static Point Cursor()
        {
            Point point;
            if (!GetCursorPos(out point))
                throw new Win32Exception(Marshal.GetLastWin32Error());
            return point;
        }

        internal static MonitorInfo Monitor(Point point)
        {
            IntPtr monitor = MonitorFromPoint(point, 0);
            MonitorInfo info = new MonitorInfo();
            info.Size = (uint)Marshal.SizeOf(typeof(MonitorInfo));
            if (monitor == IntPtr.Zero || !GetMonitorInfo(monitor, ref info))
                throw new InvalidOperationException("Cannot read the selected monitor.");
            return info;
        }

        public static Rect WorkArea(Point point)
        {
            return Monitor(point).Work;
        }

        public static void RequestClose(IntPtr window)
        {
            const uint WmClose = 0x0010;
            if (!PostMessage(window, WmClose, IntPtr.Zero, IntPtr.Zero))
                throw new Win32Exception(Marshal.GetLastWin32Error());
        }
    }

    public sealed class ProbeBar : Form
    {
        private const uint AbmNew = 0, AbmRemove = 1, AbmQueryPos = 2, AbmSetPos = 3;
        private const int AbnPosChanged = 1;
        public const int WidthPx = 112;
        private readonly Point monitorPoint;
        private readonly bool observeShell;
        private readonly uint appBarCallback;
        private readonly uint taskbarCreated;
        private bool registered, positioning, shellRestartSeen, removed;

        public ProbeBar(Point monitorPoint, bool observeShell)
        {
            this.monitorPoint = monitorPoint;
            this.observeShell = observeShell;
            appBarCallback = Native.RegisterWindowMessage("ScheduleHelper.Poc5.AppBar");
            taskbarCreated = Native.RegisterWindowMessage("TaskbarCreated");
            if (appBarCallback == 0 || taskbarCreated == 0)
                throw new InvalidOperationException("Cannot register window messages.");

            Text = "ScheduleHelper AppBar PoC";
            StartPosition = FormStartPosition.Manual;
            Rect bounds = Native.Monitor(monitorPoint).Bounds;
            Bounds = new Rectangle(bounds.Right - WidthPx, bounds.Top, WidthPx, 240);
            FormBorderStyle = FormBorderStyle.None;
            BackColor = Color.FromArgb(33, 57, 81);
            Button close = new Button();
            close.Text = "Close PoC";
            close.Top = 8;
            close.Left = 6;
            close.Width = WidthPx - 12;
            close.Click += delegate { Close(); };
            Controls.Add(close);
        }

        private AppBarData Data()
        {
            return new AppBarData {
                Size = (uint)Marshal.SizeOf(typeof(AppBarData)), Window = Handle,
                Edge = 2, Callback = appBarCallback, Bounds = Native.Monitor(monitorPoint).Bounds
            };
        }

        private void RegisterBar()
        {
            AppBarData data = Data();
            if (Native.SHAppBarMessage(AbmNew, ref data) == UIntPtr.Zero)
                throw new InvalidOperationException("ABM_NEW failed.");
            registered = true;
            PositionBar();
        }

        private void PositionBar()
        {
            positioning = true;
            try
            {
                AppBarData data = Data();
                if (Native.SHAppBarMessage(AbmQueryPos, ref data) == UIntPtr.Zero)
                    throw new InvalidOperationException("ABM_QUERYPOS failed.");
                data.Bounds.Left = data.Bounds.Right - WidthPx;
                if (Native.SHAppBarMessage(AbmSetPos, ref data) == UIntPtr.Zero)
                    throw new InvalidOperationException("ABM_SETPOS failed.");
                Rect area = data.Bounds;
                const uint SwpNoActivate = 0x0010;
                if (!Native.SetWindowPos(Handle, new IntPtr(-1), area.Left, area.Top,
                    area.Right - area.Left, area.Bottom - area.Top, SwpNoActivate))
                    throw new Win32Exception(Marshal.GetLastWin32Error());
            }
            finally
            {
                positioning = false;
            }
        }

        protected override void OnShown(EventArgs args)
        {
            base.OnShown(args);
            RegisterBar();
            if (observeShell)
                Console.WriteLine("ABM_NEW and ABM_SETPOS completed. rcWork {0}", Native.WorkArea(monitorPoint));
        }

        protected override void OnFormClosing(FormClosingEventArgs args)
        {
            base.OnFormClosing(args);
            if (registered && !args.Cancel)
            {
                AppBarData data = Data();
                removed = Native.SHAppBarMessage(AbmRemove, ref data) != UIntPtr.Zero;
                registered = false;
            }
        }

        protected override void WndProc(ref Message message)
        {
            base.WndProc(ref message);
            if (message.Msg == taskbarCreated && observeShell)
            {
                registered = false;
                if (!shellRestartSeen)
                {
                    shellRestartSeen = true;
                    Console.WriteLine("TaskbarCreated received. rcWork before re-registering {0}",
                        Native.WorkArea(monitorPoint));
                    RegisterBar();
                    Console.WriteLine("Re-registered once. rcWork {0}", Native.WorkArea(monitorPoint));
                }
            }
            else if (message.Msg == appBarCallback && message.WParam.ToInt32() == AbnPosChanged
                && registered && !positioning)
            {
                PositionBar();
            }
        }

        public static void Run(Point monitorPoint, bool observeShell)
        {
            Application.SetUnhandledExceptionMode(UnhandledExceptionMode.ThrowException);
            using (ProbeBar bar = new ProbeBar(monitorPoint, observeShell))
            {
                Application.Run(bar);
                if (!bar.removed)
                    throw new InvalidOperationException("ABM_REMOVE did not complete.");
            }
        }
    }
}
