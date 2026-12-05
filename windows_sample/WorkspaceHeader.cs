using System;
using System.Drawing;
using System.Globalization;
using System.Windows.Forms;

namespace ScheduleHelperSample
{
    internal sealed class WorkspaceHeader : Panel
    {
        private readonly Label context;
        internal WorkspaceHeader()
        {
            Dock = DockStyle.Top;
            Height = 60;
            BackColor = Color.FromArgb(21,62,61);
            var mark = new Panel {Dock = DockStyle.Left,Width = 50};
            mark.Paint += delegate(object sender, PaintEventArgs e) {
                int x = 17, y = (mark.Height - 22)/2;
                using(var pen = new Pen(Color.FromArgb(178,226,211),2)) {
                    e.Graphics.DrawRectangle(pen,x,y,20,20);
                    e.Graphics.DrawLine(pen,x,y+6,x+20,y+6);
                    e.Graphics.DrawLines(pen,new[] {new Point(x+4,y+12),new Point(x+8,y+16),new Point(x+15,y+9)});
                }
            };
            var name = new Label { Dock = DockStyle.Left, Width = 150, Font = NativeVisuals.Heading, Text = "업무 비서",
                ForeColor = Color.White, TextAlign = ContentAlignment.MiddleLeft };
            context = new Label {Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleRight, ForeColor = Color.White,
                Padding = new Padding(0,0,18,0), Font = NativeVisuals.Body};
            Controls.Add(context); Controls.Add(name); Controls.Add(mark);
        }

        internal void UpdateCounts(int open, int review)
        {
            context.Text = ScheduleClock.Today.ToString("M월 d일 dddd", CultureInfo.GetCultureInfo("ko-KR")) +
                "     ·     미완료 " + open + "     ·     확인 요청 " + review;
        }
    }
}
