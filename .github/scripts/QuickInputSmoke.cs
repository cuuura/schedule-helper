using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Linq;
using System.Windows.Forms;
using ScheduleHelperSample;

internal static class QuickInputSmoke
{
    private static IEnumerable<Control> Descendants(Control root)
    {
        foreach (Control child in root.Controls)
        {
            yield return child;
            foreach (Control nested in Descendants(child))
                yield return nested;
        }
    }

    [STAThread]
    private static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        string database = Path.Combine(args[0], "ui.sqlite3");
        using (var store = new TaskStore(database))
        using (var form = new WindowsQuickInput(store, SystemFonts.MessageBoxFont, delegate { }))
        {
            form.Show();
            Application.DoEvents();
            var paste = Descendants(form).OfType<Button>().Single(control => control.Text == "붙여넣기");
            Clipboard.SetText("합성 업무 점검표 제출");
            paste.PerformClick();
            Application.DoEvents();
            string original = store.ListPendingAiRequests().Single().Input;
            if (!original.Contains("점검표")) throw new Exception("Text paste did not persist");
            using (var image = new Bitmap(120, 80))
            {
                using (var graphics = Graphics.FromImage(image))
                    graphics.Clear(Color.RoyalBlue);
                Clipboard.SetImage(image);
                paste.PerformClick();
                Application.DoEvents();
            }
            if (store.ListPendingAiRequests().Single().ImageCount != 1) throw new Exception("Image paste did not persist");
            using (var screenshot = new Bitmap(form.Width, form.Height))
            {
                form.DrawToBitmap(screenshot, new Rectangle(Point.Empty, screenshot.Size));
                screenshot.Save(Path.Combine(args[0], "quick-input.png"), ImageFormat.Png);
            }
            form.Close();
        }
        using (var store = new TaskStore(database))
        using (var form = new WindowsQuickInput(store, SystemFonts.MessageBoxFont, delegate { }))
        {
            form.Show();
            var tabs = Descendants(form).OfType<TabControl>().Single();
            tabs.SelectedTab = tabs.TabPages.Cast<TabPage>().Single(page => page.Text == "미처리 자료함");
            Application.DoEvents();
            var inbox = Descendants(form).OfType<ListView>().Single(control => control.AccessibleName == "미처리 자료 목록");
            if (inbox.Items.Count != 1 || store.List().Count != 0) throw new Exception("Unexpected inbox after reopening");
            form.Close();
        }
        Console.WriteLine("PASS native quick input, clipboard text/image, inbox after reopening");
        return 0;
    }
}
