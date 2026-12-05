using System.Drawing;
using System.Windows.Forms;

namespace ScheduleHelperSample
{
    internal static class NativeVisuals
    {
        internal static readonly Color Ink = Color.FromArgb(31, 48, 48);
        internal static readonly Color Muted = Color.FromArgb(81, 103, 100);
        internal static readonly Color Accent = Color.FromArgb(20, 104, 93);
        internal static readonly Color Tint = Color.FromArgb(225, 241, 236);
        internal static readonly Color Canvas = Color.FromArgb(244, 247, 245);
        internal static readonly Color Line = Color.FromArgb(213, 224, 220);
        internal static readonly Font Body = new Font("Malgun Gothic", 9.5f);
        internal static readonly Font Strong = new Font("Malgun Gothic", 10, FontStyle.Bold);
        internal static readonly Font Heading = new Font("Malgun Gothic", 15, FontStyle.Bold);

        internal static void Apply(Control root)
        {
            root.Font = Body;
            root.ForeColor = Ink;
            ApplySurface(root);
        }

        private static void ApplySurface(Control control)
        {
            var button = control as Button;
            if (button != null)
            {
                button.FlatStyle = FlatStyle.Flat;
                button.UseVisualStyleBackColor = false;
                button.BackColor = Color.White;
                button.ForeColor = Ink;
                button.FlatAppearance.BorderColor = Line;
                button.FlatAppearance.MouseOverBackColor = Tint;
                if (button.AutoSize) button.Padding = new Padding(4, 1, 4, 1);
            }
            var tabPage = control as TabPage;
            if (tabPage != null) { tabPage.UseVisualStyleBackColor = false; tabPage.BackColor = Color.White; }
            var list = control as ListView;
            if (list != null) { list.BackColor = Color.White; list.ForeColor = Ink; list.BorderStyle = BorderStyle.FixedSingle; }
            var text = control as TextBox;
            if (text != null) { text.BorderStyle = BorderStyle.FixedSingle; text.ForeColor = Ink; }
            foreach (Control child in control.Controls) ApplySurface(child);
        }

        internal static void Primary(Button button)
        {
            button.FlatStyle = FlatStyle.Flat;
            button.UseVisualStyleBackColor = false;
            button.FlatAppearance.BorderSize = 0;
            button.FlatAppearance.MouseOverBackColor = Color.FromArgb(15, 84, 76);
            button.FlatAppearance.MouseDownBackColor = Color.FromArgb(11, 69, 62);
            button.BackColor = Accent;
            button.ForeColor = Color.White;
        }
    }
}
