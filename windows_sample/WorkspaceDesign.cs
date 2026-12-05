using System;
using System.Drawing;
using System.Linq;
using System.Windows.Forms;

namespace ScheduleHelperSample
{
    internal sealed partial class WorkspaceDashboard
    {
        private readonly Color[] laneColors = { Color.FromArgb(77,102,125), NativeVisuals.Accent,
            Color.FromArgb(150,99,31), Color.FromArgb(103,113,110) };
        private readonly Label[] laneLabels = new Label[4];
        private readonly ImageList laneSpacing = new ImageList { ImageSize = new Size(1, 42) };
        private readonly ToolTip dayTip = new ToolTip();

        private void StyleNavigation()
        {
            Font = NativeVisuals.Body;
            DrawMode = TabDrawMode.OwnerDrawFixed;
            Padding = new Point(9, 7);
            DrawItem += delegate(object sender, DrawItemEventArgs e)
            {
                Rectangle r = GetTabRect(e.Index);
                bool active = e.Index == SelectedIndex;
                using (var fill = new SolidBrush(active ? Color.White : NativeVisuals.Canvas))
                    e.Graphics.FillRectangle(fill, r);
                TextRenderer.DrawText(e.Graphics, TabPages[e.Index].Text, active ? NativeVisuals.Strong : Font,
                    r, active ? NativeVisuals.Accent : NativeVisuals.Muted,
                    TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix);
                if (active)
                    using (var accent = new SolidBrush(NativeVisuals.Accent))
                        e.Graphics.FillRectangle(accent, r.Left + 6, r.Bottom - 3, r.Width - 12, 3);
                if (Focused && active) e.DrawFocusRectangle();
            };
            Disposed += delegate { laneSpacing.Dispose(); dayTip.Dispose(); };
        }

        private Control CreateLane(int index, ListView list)
        {
            var pane = new Panel { Dock = DockStyle.Fill, Margin = new Padding(3), Padding = new Padding(5),
                BackColor = NativeVisuals.Canvas };
            var label = new Label { Dock = DockStyle.Top, Height = 31, ForeColor = laneColors[index],
                Font = NativeVisuals.Strong, Padding = new Padding(4, 2, 0, 2), Text = states[index] };
            laneLabels[index] = label;
            list.HeaderStyle = ColumnHeaderStyle.None;
            list.BorderStyle = BorderStyle.None;
            list.BackColor = NativeVisuals.Canvas;
            list.SmallImageList = laneSpacing;
            list.OwnerDraw = true;
            list.Resize += delegate { list.Columns[0].Width = Math.Max(10, list.ClientSize.Width - SystemInformation.VerticalScrollBarWidth); };
            list.DrawColumnHeader += delegate(object sender, DrawListViewColumnHeaderEventArgs e) { e.DrawDefault = true; };
            list.DrawSubItem += delegate(object sender, DrawListViewSubItemEventArgs e)
            {
                Rectangle r = e.Bounds;
                r.Inflate(-1,-2);
                if (r.Width <= 4 || r.Height <= 4) return;
                using (var fill = new SolidBrush(e.Item.Selected ? NativeVisuals.Tint : Color.White))
                    e.Graphics.FillRectangle(fill,r);
                bool late = e.Item.Text.StartsWith("초과 · ", StringComparison.Ordinal);
                using (var stripe = new SolidBrush(late ? Color.FromArgb(173,72,57) : laneColors[index]))
                    e.Graphics.FillRectangle(stripe,r.Left,r.Top,3,r.Height);
                var task = (SampleTask)e.Item.Tag;
                Rectangle title = new Rectangle(r.X+7,r.Y+1,Math.Max(1,r.Width-9),r.Height/2);
                Rectangle detail = new Rectangle(title.X,title.Bottom,title.Width,r.Bottom-title.Bottom);
                var flags = TextFormatFlags.EndEllipsis | TextFormatFlags.NoPrefix | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine;
                TextRenderer.DrawText(e.Graphics,task.Title,Font,title,NativeVisuals.Ink,flags);
                string metadata = e.Item.Text.Replace(task.Title, "").Trim(' ', '·');
                if (metadata.Length == 0) metadata = task.CompletedUtc.HasValue ? "완료" : "마감 미정";
                TextRenderer.DrawText(e.Graphics,metadata,Font,detail,late ? Color.FromArgb(152,60,47) : NativeVisuals.Muted,flags);
                if (e.Item.Focused && list.Focused) ControlPaint.DrawFocusRectangle(e.Graphics,r);
            };
            pane.Controls.Add(list);
            pane.Controls.Add(label);
            return pane;
        }

        private sealed class CalendarCell : Button
        {
            private readonly DateTime day;
            private readonly string[] entries;
            private readonly bool inMonth;
            internal CalendarCell(DateTime date, int month, string[] items)
            {
                day = date; entries = items; inMonth = day.Month == month;
                Text = day.Day + " " + String.Join(" · ", items);
                AccessibleName = day.ToString("M월 d일") + " " + String.Join(" · ", items);
                Dock = DockStyle.Fill; Margin = new Padding(0); FlatStyle = FlatStyle.Flat;
                SetStyle(ControlStyles.UserPaint | ControlStyles.OptimizedDoubleBuffer, true);
            }
            protected override void OnPaint(PaintEventArgs e)
            {
                var g = e.Graphics;
                bool today = day == ScheduleClock.Today;
                var bg = today ? NativeVisuals.Tint : inMonth ? Color.White : NativeVisuals.Canvas;
                g.Clear(bg);
                using (var line = new Pen(NativeVisuals.Line)) {
                    g.DrawLine(line, Width-1, 0, Width-1, Height); g.DrawLine(line, 0, Height-1, Width, Height-1);
                }
                var flags = TextFormatFlags.NoPadding | TextFormatFlags.SingleLine | TextFormatFlags.EndEllipsis;
                int h = Font.Height + 1;
                string holiday = KoreanHolidayTable.GetName(day);
                Color ink = !inMonth ? NativeVisuals.Muted : day.DayOfWeek == DayOfWeek.Sunday || holiday != null ?
                    Color.FromArgb(150,66,57) : NativeVisuals.Ink;
                TextRenderer.DrawText(g, day.Day + (today ? "  오늘" : "") + (holiday == null ? "" : "  "+holiday),
                    today ? NativeVisuals.Strong : Font,new Rectangle(5,2,Math.Max(1, Width-8),h),today ? NativeVisuals.Accent : ink,flags);
                int y = h+3;
                foreach(string item in entries)
                {
                    if(y+h > Height) break;
                    bool deadline = item.StartsWith("마감 ·");
                    var band = deadline ? Color.FromArgb(252,238,224) : Color.FromArgb(228,239,237);
                    var badge = new Rectangle(3,y,Math.Max(1,Width-7),h);
                    using(var fill = new SolidBrush(band)) g.FillRectangle(fill,badge);
                    badge.X+=3; badge.Width=Math.Max(1,badge.Width-5);
                    TextRenderer.DrawText(g,item,Font,badge,deadline ? Color.FromArgb(126,68,30) : NativeVisuals.Accent,flags);
                    y += h+2;
                }
                if (Focused && ShowFocusCues) ControlPaint.DrawFocusRectangle(g,ClientRectangle);
            }
        }
    }
}
