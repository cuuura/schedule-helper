using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Linq;
using System.Text;
using System.Windows.Forms;
using ScheduleHelperSample;

internal static class SourceViewerSmoke
{
    private const string Title = "시설 점검표 제출";
    private const string RawText = "시설 점검표 제출 · 2028년 2월 29일까지\n합성 공문 원문";
    private const string Evidence = "원문에 기재된 제출 기한은 2028년 2월 29일입니다.";
    private const string RetainedEvidence = "원본을 지운 뒤 보관한 문서의 날짜 근거입니다.";

    [STAThread]
    private static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        string database = Path.Combine(args[0], "task-sources.sqlite3");
        string screenshot = Path.Combine(args[0], "task-sources.png");
        using (var store = new TaskStore(database))
        {
            SampleTask task = Seed(store);
            string identity = store.ReadTaskSourceIdentity(task.Id);
            var material = store.ListTaskSources(task.Id, identity);
            Require(material.Count == 2 && material.Count(source => source.ExtractedOnly) == 1,
                "linked original and extraction-only evidence must both appear");
            store.Add(Title, null);
            SampleTask unrelated = store.List().Single(item => item.Id != task.Id && item.Title == task.Title);
            string unrelatedIdentity = store.ReadTaskSourceIdentity(unrelated.Id);
            Require(store.ListTaskSources(unrelated.Id, unrelatedIdentity).Count == 0 &&
                store.ReadTaskSource(unrelated.Id, unrelatedIdentity, material[0].Id) == null &&
                store.ReadTaskSource(task.Id, unrelatedIdentity, material[0].Id) == null,
                "same-title and wrong-instance lookups must not reveal a task's source");

            byte[] before = File.ReadAllBytes(database);
            using (var empty = new TaskSourceViewer(store, unrelated, unrelatedIdentity, SystemFonts.MessageBoxFont))
            {
                empty.Show();
                Application.DoEvents();
                Require(Descendants(empty).OfType<Label>().Any(label => label.Text.Contains("연결된 원본이 없습니다")),
                    "a task with no sources shows an empty state");
                empty.Close();
            }

            RunFromPlan(store, task, screenshot);
            Require(File.ReadAllBytes(database).SequenceEqual(before), "viewing task sources must not write to SQLite");
        }
        Console.WriteLine("PASS native task detail, retained and extraction-only sources, ordered capture pixels and no SQLite writes");
        return 0;
    }

    private static SampleTask Seed(TaskStore store)
    {
        byte[] attachment = Encoding.UTF8.GetBytes("첨부 문서 원문");
        long request = store.CreateAiRequestWithDocuments(new[]
        {
            new ImportedDocument("제출 안내.txt", attachment, "추출한 안내 문장", "partial", "잘린 표는 추가 확인")
        }, "검토 메모", new[] { Capture(Color.RoyalBlue), Capture(Color.IndianRed) });
        Require(store.AppendAiRequestInput(request, RawText, new AiAnalysisImage[0]), "capture original must be stored");
        store.SetDocumentKey(request, "시설-2028-1", "가상 행정실", "2028-02-20");
        Require(store.SaveAiResponse(request, new[] { Proposal(Evidence) }) &&
            store.ApproveAiRequest(request, new[] { 0 }) == 1, "task must be registered from the source");
        SampleTask task = store.List().Single();

        store.SetWorkspaceSetting("source_retention", "extracted");
        long retained = store.CreateAiRequest("이 텍스트는 보관하지 않습니다.", new[] { Capture(Color.Green) });
        Require(store.SaveAiResponse(retained, new[] { Proposal(RetainedEvidence) }), "the second source must have evidence");
        store.LinkRequestToTask(retained, task.Id, 0);
        Require(store.Complete(task.Id), "completed task must still expose source details");
        return store.List().Single();
    }

    private static AiTaskProposal Proposal(string evidence)
    {
        return new AiTaskProposal(Title, new DateTime(2028, 2, 29), AiDateStatus.Explicit, evidence);
    }

    private static AiAnalysisImage Capture(Color fill)
    {
        using (var image = new Bitmap(110, 70))
        using (var graphics = Graphics.FromImage(image))
        using (var buffer = new MemoryStream())
        {
            graphics.Clear(fill);
            image.Save(buffer, ImageFormat.Png);
            return new AiAnalysisImage("image/png", buffer.ToArray());
        }
    }

    private static void RunFromPlan(TaskStore store, SampleTask task, string output)
    {
        Exception failure = null;
        Form plan = null;
        bool done = false;
        using (var owner = new Form { Text = "스케쥴 헬퍼", Size = new Size(380, 280) })
        using (var dashboard = new WorkspaceDashboard(store, new Panel(), delegate { }, delegate { }, delegate { }, delegate { }))
        using (var timer = new Timer { Interval = 75 })
        {
            owner.Controls.Add(dashboard);
            owner.Show();
            timer.Tick += delegate
            {
                try
                {
                    var viewer = Application.OpenForms.OfType<TaskSourceViewer>().SingleOrDefault();
                    if (viewer != null)
                    {
                        timer.Stop();
                        CheckViewer(viewer, output);
                        done = true;
                        viewer.Close();
                        return;
                    }

                    plan = Application.OpenForms.Cast<Form>().SingleOrDefault(form => form.Text == Title + " · 상세");
                    if (plan == null)
                    {
                        var edit = Application.OpenForms.Cast<Form>().Single(form => form.Text == Title);
                        Descendants(edit).OfType<Button>().Single(button => button.Text == "업무 상세 · 내부 마감").PerformClick();
                        edit.Close();
                        return;
                    }
                    var open = Descendants(plan).OfType<Button>().Single(button => button.AccessibleName == "업무 원본 보기");
                    Require(open.Enabled, "completed task detail must retain the source button");
                    open.PerformClick();
                    plan.Close();
                }
                catch (Exception error)
                {
                    failure = error;
                    timer.Stop();
                    foreach (var viewer in Application.OpenForms.OfType<TaskSourceViewer>().ToArray())
                        viewer.Close();
                    foreach (Form form in Application.OpenForms.Cast<Form>().Where(form => form != owner).ToArray())
                        form.Close();
                }
            };
            timer.Start();
            dashboard.EditTask(task);
            Require(done && failure == null, "task detail failed to open the source viewer: " + failure);
            owner.Close();
        }
    }

    private static void CheckViewer(TaskSourceViewer viewer, string output)
    {
        var sources = Descendants(viewer).OfType<ListBox>().Single();
        var tabs = Descendants(viewer).OfType<TabControl>().Single();
        Require(sources.Items.Count == 2, "one task can have multiple linked originals");
        bool sawRaw = false, sawRetained = false;
        for (int i = 0; i < sources.Items.Count; i++)
        {
            sources.SelectedIndex = i;
            Application.DoEvents();
            var evidence = tabs.TabPages[0].Controls.OfType<TextBox>().Single();
            Require(evidence.ReadOnly, "evidence is read-only");
            if (((TaskSourceEntry)sources.Items[i]).ExtractedOnly)
            {
                sawRetained = evidence.Text.Contains(RetainedEvidence) && tabs.TabPages.Count == 1 &&
                    Descendants(viewer).OfType<Label>().Any(label => label.Text.Contains("원본은 저장되어 있지 않습니다"));
                continue;
            }
            sawRaw = true;
            Require(evidence.Text.Contains(Evidence) && evidence.Text.Contains("원문 명시"),
                "source evidence and date certainty appear in the detail");
            var pages = tabs.TabPages.Cast<TabPage>().ToArray();
            Require(pages.Select(page => page.Text).SequenceEqual(new[] { "추출 근거", "원문", "캡처 1", "캡처 2", "제출 안내.txt" }),
                "raw text, ordered captures and document extraction have distinct tabs");
            Require(pages[1].Controls.OfType<TextBox>().Single().Text.Contains("합성 공문 원문"), "raw source text is visible");
            var first = (Bitmap)pages[2].Controls.OfType<PictureBox>().Single().Image;
            var second = (Bitmap)pages[3].Controls.OfType<PictureBox>().Single().Image;
            Require(first.GetPixel(20, 20).ToArgb() == Color.RoyalBlue.ToArgb() &&
                second.GetPixel(20, 20).ToArgb() == Color.IndianRed.ToArgb(), "capture pages render the saved pixels in order");
            var document = pages[4].Controls.OfType<TextBox>().Single();
            Require(document.Text.Contains("일부 추출") && document.Text.Contains("추출한 안내 문장"),
                "partial extraction status and extracted document body appear");
            tabs.SelectedTab = pages[0];
            Application.DoEvents();
            using (var screenshot = new Bitmap(viewer.Width, viewer.Height))
            {
                viewer.DrawToBitmap(screenshot, new Rectangle(Point.Empty, screenshot.Size));
                screenshot.Save(output, ImageFormat.Png);
            }
        }
        Require(sawRaw && sawRetained && File.Exists(output), "both retained evidence states must be inspected and captured");
    }

    private static IEnumerable<Control> Descendants(Control parent)
    {
        foreach (Control child in parent.Controls)
        {
            yield return child;
            foreach (Control nested in Descendants(child))
                yield return nested;
        }
    }

    private static void Require(bool condition, string message)
    {
        if (!condition)
            throw new InvalidOperationException(message);
    }
}
