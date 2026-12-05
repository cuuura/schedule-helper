using System;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Windows.Forms;

namespace ScheduleHelperSample
{
    internal sealed class WorkspaceInsights : TabControl
    {
        private readonly TaskStore store;
        private readonly Action refresh;
        private readonly ListView habits = List("업무", "분류", "완료 근거", "상태");
        private readonly ListView search = List("구분", "내용", "항목", "시각");
        private readonly ListView report = List("분류", "등록", "완료", "보관");
        private readonly TextBox term = new TextBox { Width = 240, MaxLength = 200, AccessibleName = "업무와 원본 검색어" };
        private readonly DateTimePicker from = DayPicker("보고 시작일");
        private readonly DateTimePicker through = DayPicker("보고 종료일");
        private readonly Label notice = new Label { Dock = DockStyle.Bottom, AutoSize = true };

        internal WorkspaceInsights(TaskStore store, Font font, Action refresh)
        {
            this.store = store;
            this.refresh = refresh;
            Font = font;
            Dock = DockStyle.Fill;
            var habitTools = Tools(new Button { Text = "학습 제안 갱신", AutoSize = true },
                new Button { Text = "선택 제안 확인…", AutoSize = true }, new Button { Text = "알림 중단", AutoSize = true });
            habitTools.Controls[0].Click += delegate { Run(delegate { store.RefreshHabitProposals(); RefreshHabits(); refresh(); }); };
            habitTools.Controls[1].Click += delegate { ReviewSelected(); };
            habitTools.Controls[2].Click += delegate { StopSelected(); };
            habits.DoubleClick += delegate { ReviewSelected(); };
            var habitPage = Page("학습 제안", habits, habitTools);

            var searchTools = Tools(new Label { Text = "제목 · 분류 · 업무 기록 · 원본", AutoSize = true, Padding = new Padding(0, 6, 0, 0) },
                term, new Button { Text = "검색", AutoSize = true }, new Button { Text = "원본 보기…", AutoSize = true });
            searchTools.Controls[2].Click += delegate { Run(Search); };
            searchTools.Controls[3].Click += delegate { ShowSource(); };
            term.KeyDown += delegate(object sender, KeyEventArgs args)
            {
                if (args.KeyCode == Keys.Enter) { args.SuppressKeyPress = true; Run(Search); }
            };
            search.DoubleClick += delegate { ShowSource(); };

            var reportTools = Tools(new Label { Text = "기간", AutoSize = true, Padding = new Padding(0, 6, 0, 0) },
                from, through, new Button { Text = "기간 보고", AutoSize = true },
                new Button { Text = "업무 내보내기…", AutoSize = true });
            from.Value = ScheduleClock.Today.AddDays(-29);
            through.Value = ScheduleClock.Today;
            reportTools.Controls[3].Click += delegate { Run(ReloadReport); };
            reportTools.Controls[4].Click += delegate { Run(ExportTasks); };

            habitPage.Controls.Add(notice);
            TabPages.Add(habitPage);
            TabPages.Add(Page("검색", search, searchTools));
            TabPages.Add(Page("기간 보고", report, reportTools));
            SelectedIndexChanged += delegate
            {
                if (SelectedIndex == 0) Run(RefreshHabits);
                if (SelectedIndex == 2) Run(ReloadReport);
            };
            RefreshHabits();
        }

        private static ListView List(params string[] columns)
        {
            var list = new ListView { Dock = DockStyle.Fill, View = View.Details, MultiSelect = false, FullRowSelect = true };
            foreach (string column in columns)
                list.Columns.Add(column, 150);
            list.Columns[0].Width = 190;
            return list;
        }

        private static TabPage Page(string title, ListView list, FlowLayoutPanel tools)
        {
            var page = new TabPage(title) { Padding = new Padding(9) };
            page.Controls.Add(list);
            page.Controls.Add(tools);
            return page;
        }

        private static FlowLayoutPanel Tools(params Control[] controls)
        {
            var result = new FlowLayoutPanel { Dock = DockStyle.Top, AutoSize = true };
            result.Controls.AddRange(controls);
            return result;
        }

        private static DateTimePicker DayPicker(string name)
        {
            return new DateTimePicker { Format = DateTimePickerFormat.Short, Width = 140, AccessibleName = name };
        }

        private static void Row(ListView list, object tag, params string[] values)
        {
            list.Items.Add(new ListViewItem(values) { Tag = tag });
        }

        private void Run(Action action)
        {
            try { action(); }
            catch (Exception error)
            {
                MessageBox.Show(this, error.Message, "업무 기록", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
        }

        internal void RefreshHabits()
        {
            habits.Items.Clear();
            foreach (HabitProposal item in store.ListHabitProposals())
                Row(habits, item, item.Title, item.Category,
                    String.Join(" · ", item.Evidence.Select(date => date.ToString("MM-dd", CultureInfo.InvariantCulture))),
                    HabitState(item));
            notice.Text = store.CountHabitConfirmations() + "건 확인 대기";
        }

        private static string HabitState(HabitProposal item)
        {
            switch (item.State)
            {
                case "pending": return "확인 대기";
                case "active": return "알림 사용 중";
                case "stopped": return "알림 중단";
                default: return "제외";
            }
        }

        private void ReviewSelected()
        {
            if (habits.SelectedItems.Count != 1)
                return;
            var item = (HabitProposal)habits.SelectedItems[0].Tag;
            if (item.State != "pending")
                return;
            Run(delegate
            {
                if (ReviewHabitProposal(this, store, item))
                {
                    RefreshHabits();
                    refresh();
                }
            });
        }

        private void StopSelected()
        {
            if (habits.SelectedItems.Count != 1)
                return;
            var item = (HabitProposal)habits.SelectedItems[0].Tag;
            if (item.State != "active" || MessageBox.Show(this, "「" + item.Title + "」 준비 알림을 중단할까요?",
                "준비 알림 중단", MessageBoxButtons.YesNo, MessageBoxIcon.Question,
                MessageBoxDefaultButton.Button2) != DialogResult.Yes)
                return;
            Run(delegate
            {
                if (store.StopHabitReminder(item.Id))
                {
                    RefreshHabits();
                    refresh();
                }
            });
        }

        internal static bool ReviewHabitProposal(IWin32Window owner, TaskStore store, HabitProposal proposal)
        {
            if (proposal.State != "pending")
                return false;
            using (var dialog = new Form { Text = "학습 제안 확인", ClientSize = new Size(470, 225),
                StartPosition = FormStartPosition.CenterParent, ShowInTaskbar = false, AutoScaleMode = AutoScaleMode.Dpi })
            {
                var panel = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 4, Padding = new Padding(12) };
                panel.RowStyles.Add(new RowStyle(SizeType.AutoSize));
                panel.RowStyles.Add(new RowStyle(SizeType.Percent, 100F));
                panel.RowStyles.Add(new RowStyle(SizeType.AutoSize));
                panel.RowStyles.Add(new RowStyle(SizeType.AutoSize));
                string period = proposal.IntervalDays == 1 ? "매일" : "매주";
                panel.Controls.Add(new Label { AutoSize = true, Text = proposal.Title + " · " + period + " 준비 알림" }, 0, 0);
                panel.Controls.Add(new Label { AutoSize = true, Text = "기록된 완료일\n" + String.Join(" · ",
                    proposal.Evidence.Select(date => date.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture))) }, 0, 1);
                var picker = new DateTimePicker { Format = DateTimePickerFormat.Custom, CustomFormat = "yyyy-MM-dd HH:mm",
                    Value = ScheduleClock.Today.AddDays(1).AddHours(9), Width = 180, AccessibleName = "첫 준비 알림 일시" };
                panel.Controls.Add(Tools(new Label { Text = "첫 준비 알림", AutoSize = true, Padding = new Padding(0, 6, 0, 0) },
                    picker), 0, 2);
                var accept = new Button { Text = "알림 시작", DialogResult = DialogResult.OK, AutoSize = true };
                var discard = new Button { Text = "제외", DialogResult = DialogResult.No, AutoSize = true };
                var cancel = new Button { Text = "나중에", DialogResult = DialogResult.Cancel, AutoSize = true };
                panel.Controls.Add(Tools(accept, discard, cancel), 0, 3);
                dialog.CancelButton = cancel;
                dialog.Controls.Add(panel);
                DialogResult result = dialog.ShowDialog(owner);
                if (result != DialogResult.OK && result != DialogResult.No)
                    return false;
                return store.ResolveHabitProposal(proposal.Id, result == DialogResult.OK ? picker.Value : (DateTime?)null);
            }
        }

        private void Search()
        {
            search.Items.Clear();
            foreach (WorkspaceSearchHit hit in store.SearchWorkspace(term.Text))
                Row(search, hit, hit.Kind, hit.Name, hit.Detail, DisplayDate(hit.Timestamp));
        }

        private void ShowSource()
        {
            if (search.SelectedItems.Count != 1)
                return;
            var item = (WorkspaceSearchHit)search.SelectedItems[0].Tag;
            if (item.Kind != "원본")
                return;
            Run(delegate
            {
                string[] original = store.ReadSearchSource(item.Id);
                if (original == null)
                {
                    Search();
                    return;
                }
                using (var dialog = new Form { Text = item.Name, ClientSize = new Size(690, 500), AutoScaleMode = AutoScaleMode.Dpi,
                    StartPosition = FormStartPosition.CenterParent, ShowInTaskbar = false })
                using (var pages = new TabControl { Dock = DockStyle.Fill })
                {
                    var text = new TabPage("본문");
                    text.Controls.Add(new TextBox { Dock = DockStyle.Fill, Text = original[0] + "\r\n\r\n" + original[1],
                        ReadOnly = true, Multiline = true, ScrollBars = ScrollBars.Vertical, AccessibleName = "저장된 원본 텍스트" });
                    pages.TabPages.Add(text);
                    int index = 0;
                    try
                    {
                        foreach (ImportedDocument document in store.ReadSearchSourceDocuments(item.Id))
                        {
                            var page = new TabPage(document.FileName);
                            page.Controls.Add(new TextBox { Dock = DockStyle.Fill, ReadOnly = true,
                                Multiline = true, ScrollBars = ScrollBars.Vertical, AccessibleName = "첨부 문서 추출 텍스트",
                                Text = document.Detail + Environment.NewLine + document.ExtractedText });
                            pages.TabPages.Add(page);
                        }
                        foreach (AiAnalysisImage source in store.ReadSearchSourceImages(item.Id))
                        {
                            var page = new TabPage("캡처 " + (++index));
                            using (var buffer = new MemoryStream(source.Data))
                            using (Image image = Image.FromStream(buffer))
                                page.Controls.Add(new PictureBox { Dock = DockStyle.Fill, SizeMode = PictureBoxSizeMode.Zoom,
                                    Image = new Bitmap(image), AccessibleName = page.Text });
                            pages.TabPages.Add(page);
                        }
                        dialog.Controls.Add(pages);
                        dialog.ShowDialog(this);
                    }
                    finally
                    {
                        foreach (PictureBox box in pages.TabPages.Cast<TabPage>().SelectMany(page => page.Controls.OfType<PictureBox>()))
                            box.Image.Dispose();
                    }
                }
            });
        }

        private void ReloadReport()
        {
            report.Items.Clear();
            foreach (WorkspaceReportGroup group in store.GetWorkspaceReport(from.Value, through.Value))
                Row(report, group, group.Category, group.Created.ToString(CultureInfo.CurrentCulture),
                    group.Completed.ToString(CultureInfo.CurrentCulture), group.Archived.ToString(CultureInfo.CurrentCulture));
        }

        private void ExportTasks()
        {
            using (var dialog = new SaveFileDialog
            {
                Title = "업무 CSV 또는 Excel로 내보내기",
                Filter = "Excel 통합 문서 (*.xlsx)|*.xlsx|CSV UTF-8 (*.csv)|*.csv",
                AddExtension = true,
                FileName = "ScheduleHelper-업무",
                OverwritePrompt = true
            })
            {
                DialogResult scope = MessageBox.Show(this, "보고 기간에 등록·완료·보관된 업무만 내보낼까요?\n'아니요'를 누르면 모든 업무를 내보냅니다.",
                    "내보낼 범위", MessageBoxButtons.YesNoCancel, MessageBoxIcon.Question);
                if (scope != DialogResult.Cancel && dialog.ShowDialog(this) == DialogResult.OK)
                {
                    var rows = scope == DialogResult.Yes ? store.ExportWorkspaceRows(from.Value, through.Value)
                        : store.ExportWorkspaceRows();
                    WorkspaceDataFiles.ExportTasks(dialog.FileName, rows);
                }
            }
        }

        private static string DisplayDate(string value)
        {
            DateTimeOffset utc;
            return DateTimeOffset.TryParse(value, CultureInfo.InvariantCulture, DateTimeStyles.None, out utc)
                ? utc.UtcDateTime.ToKoreanTime().ToString("g", CultureInfo.CurrentCulture) : "";
        }
    }
}
