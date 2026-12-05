using System;
using System.ComponentModel;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Windows.Forms;

// Independent WinForms harness for the overlay portion of PoC-5.
public static class ScheduleHelperOverlayProbe
{
    public static void Run()
    {
        IntPtr previousDpiContext = Native.TryEnablePerMonitorDpi();
        try
        {
            Application.EnableVisualStyles();
            using (var overlay = new Overlay())
            {
                Application.Run(overlay);
            }
        }
        finally
        {
            if (previousDpiContext != IntPtr.Zero)
                Native.SetThreadDpiAwarenessContext(previousDpiContext);
        }
    }

    private static void Log(string message, params object[] values)
    {
        Console.WriteLine("{0:HH:mm:ss.fff} {1}", DateTime.Now, string.Format(message, values));
    }

    private sealed class Overlay : ApplicationContext
    {
        private readonly HeaderWindow header = new HeaderWindow();
        private readonly BodyWindow body = new BodyWindow();
        private readonly Timer alert = new Timer { Interval = 5000 };
        private readonly Timer observation = new Timer { Interval = 180 };
        private readonly Timer drag = new Timer { Interval = 25 };
        private readonly Timer hover = new Timer { Interval = 100 };
        private Action observe;
        private IntPtr previousForeground;
        private uint previousThread;
        private uint previousProcess;
        private Point dragOffset;
        private Point dragStart;
        private bool dragMoved;
        private bool cursorOverBody;

        public Overlay()
        {
            MainForm = header;
            header.Toggle += ToggleMode;
            header.ArmAlert += ArmAlert;
            header.DragRequested += StartDrag;
            alert.Tick += DisplayAlert;
            drag.Tick += MoveDrag;
            hover.Tick += ObserveHover;
            observation.Tick += delegate
            {
                observation.Stop();
                observe();
            };

            Screen screen = Screen.FromPoint(Cursor.Position);
            Rectangle work = screen.WorkingArea;
            Point provisional = new Point(work.Right - 380, work.Top + 24);
            header.Location = provisional;
            body.Location = provisional;
            int margin = Scale(24, Native.WindowDpi(header.Handle));
            ApplyMonitorLayout(screen, new Point(work.Right, work.Top + margin));

            IntPtr before = Native.GetForegroundWindow();
            body.Show();
            header.Show();
            Log("startup screen={0} dpi={1} header={2} body={3} foreground_before={4} foreground_after={5}",
                screen.DeviceName, Native.WindowDpi(header.Handle), header.Handle, body.Handle, before, Native.GetForegroundWindow());
            Log("styles header=0x{0:X8} body=0x{1:X8}", Native.ReadStyle(header.Handle), Native.ReadStyle(body.Handle));
            hover.Start();
        }

        private static int Scale(int pixels, uint dpi)
        {
            return (int)Math.Round(pixels * dpi / 96.0);
        }

        private static Point ClampOrigin(Rectangle work, Point location, int width, int height)
        {
            return new Point(
                Math.Max(work.Left, Math.Min(location.X, work.Right - width)),
                Math.Max(work.Top, Math.Min(location.Y, work.Bottom - height)));
        }

        private void ApplyMonitorLayout(Screen screen, Point location)
        {
            Rectangle work = screen.WorkingArea;
            // Move the header inside the monitor before reading its window DPI.
            Size provisionalSize = new Size(Math.Min(header.Width, work.Width), Math.Min(header.Height, work.Height));
            Point provisionalOrigin = ClampOrigin(work, location, provisionalSize.Width, provisionalSize.Height);
            Native.PlaceWindow(header.Handle, new Rectangle(provisionalOrigin, provisionalSize));
            uint dpi = Native.WindowDpi(header.Handle);
            int margin = Scale(24, dpi);
            Rectangle inset = Rectangle.Inflate(work, -margin, -margin);
            if (inset.Width <= 0 || inset.Height < 2)
                inset = work;
            int width = Math.Min(Scale(360, dpi), inset.Width);
            int headerHeight = Math.Min(Scale(44, dpi), inset.Height - 1);
            int bodyHeight = Math.Min(Scale(116, dpi), inset.Height - headerHeight);
            Point origin = ClampOrigin(inset, location, width, headerHeight + bodyHeight);
            Native.PlaceWindow(header.Handle, new Rectangle(origin, new Size(width, headerHeight)));
            Native.PlaceWindow(body.Handle, new Rectangle(origin.X, origin.Y + headerHeight, width, bodyHeight));
        }

        private void StartDrag()
        {
            Point pointer = Cursor.Position;
            dragOffset = new Point(pointer.X - header.Left, pointer.Y - header.Top);
            dragStart = pointer;
            dragMoved = false;
            drag.Start();
        }

        private void MoveDrag(object sender, EventArgs args)
        {
            Point pointer = Cursor.Position;
            dragMoved |= pointer != dragStart;
            Point location = new Point(pointer.X - dragOffset.X, pointer.Y - dragOffset.Y);
            if (Native.RightMouseButtonDown())
            {
                if (dragMoved && header.Location != location)
                {
                    Native.PlaceWindow(header.Handle, new Rectangle(location, header.Size));
                    Native.PlaceWindow(body.Handle, new Rectangle(header.Left, header.Bottom, body.Width, body.Height));
                }
                return;
            }

            drag.Stop();
            if (!dragMoved)
                return;
            Screen screen = Screen.FromPoint(pointer);
            IntPtr before = Native.GetForegroundWindow();
            ApplyMonitorLayout(screen, location);
            Log("drag done screen={0} header_dpi={1} body_dpi={2} header_bounds={3} body_bounds={4} foreground_before={5} foreground_after={6}",
                screen.DeviceName, Native.WindowDpi(header.Handle), Native.WindowDpi(body.Handle),
                header.Bounds, body.Bounds, before, Native.GetForegroundWindow());
        }

        private void ObserveHover(object sender, EventArgs args)
        {
            bool inside = body.RectangleToScreen(body.ClientRectangle).Contains(Cursor.Position);
            if (cursorOverBody == inside)
                return;
            cursorOverBody = inside;
            Log("body hover {0} editing={1}", inside ? "entered" : "left", body.Editing);
        }

        private bool IsExternal(IntPtr window)
        {
            return window != IntPtr.Zero && window != header.Handle && window != body.Handle;
        }

        private void ObserveSoon(Action callback)
        {
            observation.Stop();
            observe = callback;
            observation.Start();
        }

        private void ToggleMode()
        {
            IntPtr before = Native.GetForegroundWindow();
            if (!body.Editing)
            {
                previousForeground = IsExternal(before) ? before : IntPtr.Zero;
                previousThread = 0;
                previousProcess = 0;
                if (previousForeground != IntPtr.Zero)
                    previousThread = Native.GetWindowThreadProcessId(previousForeground, out previousProcess);

                alert.Stop();
                body.SetEditing(true);
                header.SetEditing(true);
                bool requested = Native.SetForegroundWindow(body.Handle);
                if (Native.GetForegroundWindow() == body.Handle)
                    body.FocusEditor();
                Log("enter edit foreground_before={0} requested={1} body_style=0x{2:X8}",
                    before, requested, Native.ReadStyle(body.Handle));
                ObserveSoon(delegate
                {
                    IntPtr actual = Native.GetForegroundWindow();
                    if (actual == body.Handle && !body.EditorFocused)
                        body.FocusEditor();
                    Log("edit foreground_observed={0} body_foreground={1} textbox_focused={2}",
                        actual, actual == body.Handle, body.EditorFocused);
                });
                return;
            }

            IntPtr target = previousForeground;
            uint targetProcess = 0;
            uint targetThread = target == IntPtr.Zero ? 0 : Native.GetWindowThreadProcessId(target, out targetProcess);
            bool validTarget = targetThread != 0 && targetThread == previousThread && targetProcess == previousProcess;
            int enteredCharacters = body.EnteredCharacters;
            body.SetEditing(false);
            header.SetEditing(false);
            string restore = "skipped no valid prior foreground";
            IntPtr afterStyleChange = Native.GetForegroundWindow();
            if (IsExternal(before))
                restore = "skipped external window already foreground";
            else if (validTarget)
            {
                if (afterStyleChange == target)
                    restore = "prior window already foreground";
                else if (afterStyleChange == body.Handle)
                    restore = Native.SetForegroundWindow(target) ? "requested" : "request rejected";
                else
                    restore = "skipped foreground already moved away from the overlay";
            }

            Log("return passive foreground_before={0} prior={1} restore={2} input_length={3} body_style=0x{4:X8}",
                before, target, restore, enteredCharacters, Native.ReadStyle(body.Handle));
            ObserveSoon(delegate
            {
                IntPtr actual = Native.GetForegroundWindow();
                Log("passive foreground_observed={0} prior_restored={1} external_foreground={2}",
                    actual, validTarget && actual == target, IsExternal(actual));
            });
        }

        private void ArmAlert()
        {
            if (body.Editing)
            {
                Log("alert skipped while editing");
                return;
            }
            body.ShowAlert(false);
            alert.Stop();
            alert.Start();
            Log("alert armed for 5 seconds; foreground={0}", Native.GetForegroundWindow());
        }

        private void DisplayAlert(object sender, EventArgs args)
        {
            alert.Stop();
            IntPtr before = Native.GetForegroundWindow();
            body.ShowAlert(true);
            Log("alert shown foreground_before={0} foreground_after={1}", before, Native.GetForegroundWindow());
            ObserveSoon(delegate
            {
                IntPtr actual = Native.GetForegroundWindow();
                Log("alert foreground_observed={0} external_foreground_unchanged={1}",
                    actual, IsExternal(before) && actual == before);
            });
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                alert.Dispose();
                observation.Dispose();
                drag.Dispose();
                hover.Dispose();
                body.Dispose();
                header.Dispose();
            }
            base.Dispose(disposing);
        }
    }

    private abstract class OverlayWindow : Form
    {
        protected OverlayWindow()
        {
            FormBorderStyle = FormBorderStyle.None;
            TopMost = true;
            StartPosition = FormStartPosition.Manual;
            AutoScaleMode = AutoScaleMode.None;
        }

        protected override CreateParams CreateParams
        {
            get
            {
                CreateParams style = base.CreateParams;
                // Remove the taskbar entry without introducing a WinForms taskbar-owner HWND.
                style.ExStyle = (style.ExStyle | Native.WsExToolWindow) & ~Native.WsExAppWindow;
                return style;
            }
        }

        protected override void WndProc(ref Message message)
        {
            if (message.Msg == Native.WmDpiChanged || message.Msg == Native.WmPowerBroadcast)
                Log("window={0} message=0x{1:X} value={2}", Name, message.Msg, message.WParam);
            base.WndProc(ref message);
        }
    }

    private sealed class HeaderWindow : OverlayWindow
    {
        private bool editing;
        public event Action Toggle;
        public event Action ArmAlert;
        public event Action DragRequested;

        public HeaderWindow()
        {
            Name = "header";
            BackColor = Color.FromArgb(27, 45, 65);
            ForeColor = Color.White;
            Cursor = Cursors.Hand;
            DoubleBuffered = true;
        }

        protected override bool ShowWithoutActivation { get { return true; } }

        protected override CreateParams CreateParams
        {
            get
            {
                CreateParams style = base.CreateParams;
                style.ExStyle |= Native.WsExNoActivate;
                return style;
            }
        }

        public void SetEditing(bool value)
        {
            editing = value;
            Invalidate();
        }

        protected override void WndProc(ref Message message)
        {
            // MA_NOACTIVATE accepts the click while leaving the external foreground in place.
            if (message.Msg == Native.WmMouseActivate)
            {
                message.Result = new IntPtr(Native.MaNoActivate);
                return;
            }
            base.WndProc(ref message);
        }

        private Rectangle ButtonBounds(int index)
        {
            int left = index * ClientSize.Width / 3;
            int right = (index + 1) * ClientSize.Width / 3;
            return new Rectangle(left, 0, right - left, ClientSize.Height);
        }

        protected override void OnPaint(PaintEventArgs args)
        {
            base.OnPaint(args);
            string[] labels = { editing ? "수동 모드" : "조작 모드", "5초 뒤 알림", "종료" };
            for (int index = 0; index < labels.Length; index++)
            {
                Rectangle bounds = ButtonBounds(index);
                TextRenderer.DrawText(args.Graphics, labels[index], Font, bounds, ForeColor,
                    TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter);
                if (index > 0)
                    args.Graphics.DrawLine(Pens.SlateGray, bounds.Left, 8, bounds.Left, bounds.Bottom - 8);
            }
        }

        protected override void OnMouseUp(MouseEventArgs args)
        {
            base.OnMouseUp(args);
            if (args.Button != MouseButtons.Left || !ClientRectangle.Contains(args.Location))
                return;
            Log("header click foreground={0}", Native.GetForegroundWindow());
            if (ButtonBounds(0).Contains(args.Location))
                Toggle();
            else if (ButtonBounds(1).Contains(args.Location))
                ArmAlert();
            else
                Close();
        }

        protected override void OnMouseDown(MouseEventArgs args)
        {
            base.OnMouseDown(args);
            if (args.Button == MouseButtons.Right)
                DragRequested();
        }
    }

    private sealed class BodyWindow : OverlayWindow
    {
        private const int PassiveStyle = Native.WsExTransparent | Native.WsExNoActivate;
        private readonly Label message = new Label { AutoSize = true, Location = new Point(12, 12) };
        private readonly TextBox editor = new TextBox { Location = new Point(12, 43), ImeMode = ImeMode.On, Visible = false };
        public bool Editing { get; private set; }
        public int EnteredCharacters { get { return editor.TextLength; } }
        public bool EditorFocused { get { return editor.Focused; } }

        public BodyWindow()
        {
            Name = "body";
            BackColor = Color.FromArgb(247, 249, 252);
            Controls.Add(message);
            Controls.Add(editor);
            message.MouseDown += delegate { Log("body label mouse down editing={0}", Editing); };
            ShowAlert(false);
        }

        protected override bool ShowWithoutActivation { get { return !Editing; } }

        protected override CreateParams CreateParams
        {
            get
            {
                CreateParams style = base.CreateParams;
                style.ExStyle |= Native.WsExLayered;
                if (!Editing)
                    style.ExStyle |= PassiveStyle;
                return style;
            }
        }

        protected override void OnHandleCreated(EventArgs args)
        {
            base.OnHandleCreated(args);
            if (!Native.SetLayeredWindowAttributes(Handle, 0, 237, Native.LwaAlpha))
                throw new Win32Exception(Marshal.GetLastWin32Error());
        }

        protected override void OnResize(EventArgs args)
        {
            base.OnResize(args);
            if (editor != null)
                editor.Width = Math.Max(10, ClientSize.Width - 24);
        }

        protected override void OnMouseDown(MouseEventArgs args)
        {
            base.OnMouseDown(args);
            Log("body mouse down editing={0}", Editing);
        }

        public void SetEditing(bool value)
        {
            Editing = value;
            int current = Native.ReadStyle(Handle);
            int updated = value ? current & ~PassiveStyle : current | PassiveStyle;
            Native.WriteStyle(Handle, updated);
            editor.Visible = value;
            ShowAlert(false);
        }

        public void FocusEditor()
        {
            editor.Focus();
        }

        public void ShowAlert(bool visible)
        {
            message.ForeColor = visible ? Color.Firebrick : Color.FromArgb(27, 45, 65);
            message.Text = visible ? "모의 알림이 표시됐습니다." :
                Editing ? "한국어 IME를 선택한 뒤 한글을 입력하세요." : "수동 모드 · 본문 아래 앱을 클릭하세요.";
            message.Update();
        }
    }

    private static class Native
    {
        public const int WsExLayered = 0x00080000;
        public const int WsExTransparent = 0x00000020;
        public const int WsExNoActivate = 0x08000000;
        public const int WsExToolWindow = 0x00000080;
        public const int WsExAppWindow = 0x00040000;
        public const int WmMouseActivate = 0x0021;
        public const int MaNoActivate = 3;
        public const int WmDpiChanged = 0x02E0;
        public const int WmPowerBroadcast = 0x0218;
        public const uint LwaAlpha = 0x00000002;

        private const int GwlExStyle = -20;
        private const uint SwpFrameChanged = 0x0020;
        private const uint SwpNoActivate = 0x0010;
        private const uint SwpNoZOrder = 0x0004;
        private const uint SwpNoMove = 0x0002;
        private const uint SwpNoSize = 0x0001;
        private const int SmSwapButton = 23;
        private const int VkLeftButton = 0x01;
        private const int VkRightButton = 0x02;

        [DllImport("user32.dll")]
        public static extern IntPtr GetForegroundWindow();

        [DllImport("user32.dll")]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool SetForegroundWindow(IntPtr window);

        [DllImport("user32.dll")]
        public static extern uint GetWindowThreadProcessId(IntPtr window, out uint process);

        [DllImport("user32.dll", EntryPoint = "GetWindowLongW")]
        private static extern int GetWindowLong(IntPtr window, int index);

        [DllImport("user32.dll", EntryPoint = "SetWindowLongW", SetLastError = true)]
        private static extern int SetWindowLong(IntPtr window, int index, int value);

        [DllImport("user32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool SetWindowPos(IntPtr window, IntPtr insertAfter,
            int x, int y, int width, int height, uint flags);

        [DllImport("user32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool SetLayeredWindowAttributes(IntPtr window, uint colorKey, byte alpha, uint flags);

        [DllImport("user32.dll")]
        public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);

        [DllImport("user32.dll")]
        private static extern uint GetDpiForWindow(IntPtr window);

        [DllImport("user32.dll")]
        private static extern short GetAsyncKeyState(int key);

        [DllImport("user32.dll")]
        private static extern int GetSystemMetrics(int index);

        public static int ReadStyle(IntPtr window)
        {
            return GetWindowLong(window, GwlExStyle);
        }

        public static bool RightMouseButtonDown()
        {
            // A non-activating header cannot rely on foreground mouse capture.
            int physicalButton = GetSystemMetrics(SmSwapButton) == 0 ? VkRightButton : VkLeftButton;
            return (GetAsyncKeyState(physicalButton) & 0x8000) != 0;
        }

        public static void PlaceWindow(IntPtr window, Rectangle bounds)
        {
            if (!SetWindowPos(window, IntPtr.Zero, bounds.X, bounds.Y, bounds.Width, bounds.Height,
                    SwpNoActivate | SwpNoZOrder))
                throw new Win32Exception(Marshal.GetLastWin32Error());
        }

        public static void WriteStyle(IntPtr window, int style)
        {
            // The old body style is nonzero because WS_EX_LAYERED remains set in both modes.
            if (SetWindowLong(window, GwlExStyle, style) == 0 ||
                !SetWindowPos(window, IntPtr.Zero, 0, 0, 0, 0,
                    SwpFrameChanged | SwpNoActivate | SwpNoZOrder | SwpNoMove | SwpNoSize))
                throw new Win32Exception(Marshal.GetLastWin32Error());
        }

        public static IntPtr TryEnablePerMonitorDpi()
        {
            try
            {
                IntPtr previous = SetThreadDpiAwarenessContext(new IntPtr(-4));
                Log("per-monitor DPI context requested={0}", previous != IntPtr.Zero);
                return previous;
            }
            catch (EntryPointNotFoundException)
            {
                Log("per-monitor DPI context API unavailable");
                return IntPtr.Zero;
            }
        }

        public static uint WindowDpi(IntPtr window)
        {
            try
            {
                uint dpi = GetDpiForWindow(window);
                if (dpi != 0)
                    return dpi;
            }
            catch (EntryPointNotFoundException)
            {
                Log("GetDpiForWindow unavailable; layout uses 96 DPI");
            }
            return 96;
        }
    }
}
