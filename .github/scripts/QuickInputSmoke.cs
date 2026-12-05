using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Linq;
using System.Windows.Forms;
using ScheduleHelperSample;

internal static class QuickInputSmoke
{
    private const string ExplicitTitle = "학교 안전점검표 제출";
    private const string InferredTitle = "위험구역 개선사항 재점검";
    private const string UnreadableTitle = "시설 사진 정리";
    private static readonly DateTime ExplicitDate = new DateTime(2027, 4, 12);
    private static readonly DateTime InferredDate = new DateTime(2027, 4, 13);
    private static readonly DateTime ConfirmedDate = new DateTime(2027, 4, 14);
    private const string Receipt =
        "{\"tasks\":[" +
        "{\"title\":\"" + ExplicitTitle + "\",\"due_date\":\"2027-04-12\",\"date_status\":\"explicit\",\"date_evidence\":\"제출 기한 2027-04-12\"}," +
        "{\"title\":\"" + InferredTitle + "\",\"due_date\":\"2027-04-13\",\"date_status\":\"inferred\",\"date_evidence\":\"제출 다음 날 재점검\"}," +
        "{\"title\":\"" + UnreadableTitle + "\",\"due_date\":null,\"date_status\":\"unreadable\",\"date_evidence\":\"날짜 부분이 가려짐\"}]}";

    private static IEnumerable<Control> Descendants(Control root)
    {
        foreach (Control child in root.Controls)
        {
            yield return child;
            foreach (Control nested in Descendants(child))
                yield return nested;
        }
    }

    private static Button ButtonByText(Control root, string text)
    {
        return Descendants(root).OfType<Button>().Single(button => button.Visible && button.Text == text);
    }

    private static ListView ListByName(Control root, string name)
    {
        return Descendants(root).OfType<ListView>().Single(list => list.Visible && list.AccessibleName == name);
    }

    private static void Require(bool condition, string failure)
    {
        if (!condition) throw new InvalidOperationException(failure);
    }

    private static void SaveScreenshot(Form form, string folder, string file)
    {
        Application.DoEvents();
        form.PerformLayout();
        form.Refresh();
        using (var screenshot = new Bitmap(form.Width, form.Height))
        {
            form.DrawToBitmap(screenshot, new Rectangle(Point.Empty, screenshot.Size));
            var colors = new HashSet<int>();
            for (int y = 15; y < screenshot.Height - 15; y += 7)
                for (int x = 15; x < screenshot.Width - 15; x += 7)
                    colors.Add(screenshot.GetPixel(x, y).ToArgb());
            Require(colors.Count >= 8, "Screenshot captured a blank or incomplete window: " + file);
            screenshot.Save(Path.Combine(folder, file), ImageFormat.Png);
        }
    }

    private static void OperateDialog(Form owner, Button trigger, string caption, Action<Form> operation)
    {
        bool found = false;
        Exception failure = null;
        var watch = Stopwatch.StartNew();
        using (var timer = new Timer { Interval = 50 })
        {
            timer.Tick += delegate
            {
                var dialog = Application.OpenForms.Cast<Form>().LastOrDefault(candidate => candidate != owner && candidate.Visible);
                if (dialog == null) return;
                if (dialog.Text != caption && watch.Elapsed < TimeSpan.FromSeconds(5)) return;
                timer.Stop();
                try
                {
                    Require(dialog.Text == caption, "Expected dialog " + caption + " but found " + dialog.Text);
                    operation(dialog);
                    Require(dialog.DialogResult != DialogResult.None || !dialog.Visible, "The fixture did not close " + caption);
                    found = true;
                }
                catch (Exception error)
                {
                    failure = error;
                    dialog.Close();
                }
            };
            Require(trigger.Enabled, "Expected enabled button for " + caption);
            timer.Start();
            trigger.PerformClick();
        }
        if (failure != null) throw new InvalidOperationException("Dialog fixture failed: " + caption, failure);
        Require(found, "Expected dialog did not open: " + caption);
        Application.DoEvents();
    }

    private static long SaveOriginal(string database, string folder)
    {
        using (var store = new TaskStore(database))
        using (var form = new WindowsQuickInput(store, SystemFonts.MessageBoxFont, delegate { }))
        {
            form.Show();
            Application.DoEvents();
            var paste = ButtonByText(form, "붙여넣기");
            Clipboard.SetText("교육활동 안전점검 안내\r\n" + ExplicitTitle + " · 제출 기한 2027-04-12\r\n" +
                InferredTitle + " · 제출 다음 날 재점검\r\n" + UnreadableTitle + " · 일정은 첨부 참고");
            paste.PerformClick();
            Application.DoEvents();
            Require(store.ListPendingAiRequests().Single().Input.Contains(ExplicitTitle), "Text paste did not persist");
            using (var image = new Bitmap(280, 145))
            using (var graphics = Graphics.FromImage(image))
            using (var heading = new Font(SystemFonts.MessageBoxFont.FontFamily, 13, FontStyle.Bold))
            {
                graphics.Clear(Color.AliceBlue);
                graphics.DrawString("시설 안전점검 · 공문 첨부", heading, Brushes.MidnightBlue, 12, 12);
                graphics.DrawLine(Pens.SteelBlue, 12, 40, 268, 40);
                graphics.DrawString("1. 안전점검표 제출   2027-04-12\n2. 위험구역 개선사항 재점검\n3. 시설 사진 정리",
                    SystemFonts.MessageBoxFont, Brushes.Black, 12, 54);
                Clipboard.SetImage(image);
                paste.PerformClick();
                Application.DoEvents();
            }
            var saved = store.ListPendingAiRequests().Single();
            Require(saved.ImageCount == 1, "Image paste did not persist");
            SaveScreenshot(form, folder, "quick-input.png");
            form.Close();
            return saved.Id;
        }
    }

    private static void VerifyReview(string database, string folder, long id)
    {
        int registrationCount = 0;
        using (var store = new TaskStore(database))
        using (var form = new WindowsQuickInput(store, SystemFonts.MessageBoxFont, count => registrationCount += count))
        {
            form.ClientSize = new Size(860, 560);
            form.Show();
            var tabs = Descendants(form).OfType<TabControl>().Single();
            tabs.SelectedTab = tabs.TabPages.Cast<TabPage>().Single(page => page.Text == "미처리 자료함");
            Application.DoEvents();
            var inbox = ListByName(form, "미처리 자료 목록");
            Require(inbox.Items.Count == 1 && inbox.Items[0].SubItems[3].Text == "검토 대기" && store.List().Count == 0,
                "Reopening must show the locally replayed response and zero tasks");
            inbox.Items[0].Selected = true;
            ButtonByText(form, "열기").PerformClick();
            Application.DoEvents();
            var proposals = ListByName(form, "업무 제안");
            Require(proposals.Items.Count == 3 && proposals.Items[0].Text == ExplicitTitle &&
                proposals.Items[0].SubItems[1].Text.Contains("원문") && proposals.Items[0].SubItems[2].Text.Contains("2027-04-12") &&
                proposals.Items[1].Text == InferredTitle && proposals.Items[1].SubItems[1].Text.Contains("추정") &&
                proposals.Items[2].Text == UnreadableTitle && proposals.Items[2].SubItems[1].Text == "판독 불가",
                "Review must display each proposal, its date status and the evidence");
            Button approval = ButtonByText(form, "선택 업무 등록…");
            Require(!approval.Enabled, "Registration must be disabled before selecting any proposal");
            proposals.Items[0].Checked = true;
            proposals.Items[1].Checked = true;
            Application.DoEvents();
            SaveScreenshot(form, folder, "ai-review.png");

            approval.PerformClick();
            Require(store.List().Count == 0 && proposals.SelectedItems.Count == 1 && proposals.SelectedItems[0].Text == InferredTitle,
                "An inferred date must direct the reviewer to the unconfirmed proposal before registering");
            OperateDialog(form, ButtonByText(form, "날짜 확인…"), "날짜 확인", dialog =>
            {
                var picker = Descendants(dialog).OfType<DateTimePicker>().Single();
                Require(picker.Value.Date == InferredDate, "Date review must show the model's proposed date");
                picker.Value = ConfirmedDate;
                ButtonByText(dialog, "확인").PerformClick();
            });
            Require(proposals.Items[1].SubItems[1].Text.Contains("확인"), "The accepted correction must appear in the proposal");

            OperateDialog(form, approval, "선택 업무 등록 확인", dialog =>
            {
                var summary = Descendants(dialog).OfType<TextBox>().Single();
                Require(summary.Text.Contains(ExplicitTitle) && summary.Text.Contains(InferredTitle) &&
                    summary.Text.Contains("2027-04-14") && !summary.Text.Contains(UnreadableTitle),
                    "The dialog must preview exactly the selected tasks and corrected date");
                ButtonByText(dialog, "취소").PerformClick();
            });
            Require(store.List().Count == 0 && registrationCount == 0, "Cancelling must preserve the review queue without registration");
            OperateDialog(form, approval, "선택 업무 등록 확인", dialog => ButtonByText(dialog, "등록").PerformClick());
            Require(registrationCount == 2 && store.List().Count == 2 && proposals.Items.Count == 1 &&
                proposals.Items[0].Text == UnreadableTitle &&
                Descendants(form).OfType<Label>().Any(label => label.Visible && label.Text.Contains("업무 2건을 등록했습니다.")),
                "The registered result must confirm two tasks and retain the remaining proposal");
            SaveScreenshot(form, folder, "ai-registered.png");

            proposals.Items[0].Checked = true;
            proposals.Items[0].Selected = true;
            OperateDialog(form, ButtonByText(form, "날짜 확인…"), "날짜 확인", dialog =>
            {
                Require(!Descendants(dialog).OfType<CheckBox>().Single().Checked, "Unreadable dates must not default to a deadline");
                ButtonByText(dialog, "확인").PerformClick();
            });
            OperateDialog(form, approval, "선택 업무 등록 확인", dialog => ButtonByText(dialog, "등록").PerformClick());
            Require(registrationCount == 3 && !store.ListPendingAiRequests().Any(request => request.Id == id),
                "Registering the remaining proposal must close the review without duplicates");
            form.Close();
        }
    }

    [STAThread]
    private static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        string folder = Path.Combine(args[0], "quick-input-smoke-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(folder);
        string database = Path.Combine(folder, "ui.sqlite3");
        try
        {
            long id = SaveOriginal(database, args[0]);
            using (var store = new TaskStore(database))
            {
                var saved = store.ListPendingAiRequests().Single();
                Require(store.SaveAiReceipt(id, saved.Revision, Receipt, AiReviewMode.AlwaysReview), "Save deterministic CLI receipt");
            }
            using (var store = new TaskStore(database))
                store.ReplayPendingAiReceipts();

            VerifyReview(database, args[0], id);
            using (var store = new TaskStore(database))
            {
                var tasks = store.List();
                var deadlines = store.ListDeadlineDates();
                Require(tasks.Count == 3 && deadlines[tasks.Single(task => task.Title == ExplicitTitle).Id] == ExplicitDate &&
                    deadlines[tasks.Single(task => task.Title == InferredTitle).Id] == ConfirmedDate &&
                    !deadlines.ContainsKey(tasks.Single(task => task.Title == UnreadableTitle).Id),
                    "All approved tasks and only confirmed deadlines must survive reopening");
            }
            Console.WriteLine("PASS native quick input, saved receipt review, date correction and confirmed registration");
            return 0;
        }
        finally { Directory.Delete(folder, true); }
    }
}
