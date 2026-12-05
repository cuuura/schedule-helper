using System;
using System.Linq;
using System.Globalization;
using System.Windows.Forms;

namespace ScheduleHelperSample
{
internal sealed partial class WindowsQuickInput
{
    private readonly Button linkOriginal = new Button { Text = "공문 연결…", AutoSize = true };
    private readonly Button linkResult = new Button { Text = "기존 업무에 연결…", AutoSize = true };
    private void ReviewDocumentLinks()
    {
        if (request == null || analysis != null || importingFiles)
            return;
        long id = request.Id;
        using (var dialog = new Form { Text = "공문 식별 및 기존 업무 연결", Width = 570, Height = 340,
                                       StartPosition = FormStartPosition.CenterParent })
        {
            var form = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(10), ColumnCount = 2, AutoScroll = true };
            form.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 42F));
            form.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 58F));
            string[] source = store.SourceKey(id);
            AiDocumentSuggestion suggested = source[0].Length == 0 ? store.ReadAiDocumentSuggestion(id) : null;
            if (suggested != null)
            {
                source = new[]
                {
                    suggested.Number ?? "", suggested.Sender ?? "",
                    suggested.Issued.HasValue ? suggested.Issued.Value.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture) : ""
                };
            }
            var fields = source.Select(v => new TextBox { Text = v, Dock = DockStyle.Top }).ToArray();
            for (int i = 0; i < fields.Length; i++)
            {
                form.Controls.Add(
                    new Label { Text = new[] { "문서 번호", "발신처", "시행일 (yyyy-MM-dd)" }[i], AutoSize = true },
                    0, i);
                fields[i].MaxLength = i == 2 ? 10 : 160;
                form.Controls.Add(fields[i], 1, i);
            }
            int nextRow = 3;
            if (suggested != null)
            {
                var evidence = new Label
                {
                    Text = "AI 제안 · 원본과 대조한 뒤 저장하세요.\n근거: " + suggested.Evidence,
                    UseMnemonic = false, AutoSize = true, MaximumSize = new System.Drawing.Size(490, 0)
                };
                form.Controls.Add(evidence, 0, nextRow++);
                form.SetColumnSpan(evidence, 2);
            }
            var list = new ComboBox { Dock = DockStyle.Top, DropDownStyle = ComboBoxStyle.DropDownList };
            var candidates = store.SimilarDocumentTasks(id);
            var tasks = store.List().OrderByDescending(t => candidates.Any(c => c[0] == t.Id.ToString())).ToList();
            foreach (var task in tasks)
                list.Items.Add((candidates.Any(c => c[0] == task.Id.ToString()) ? "동일 공문 · " : "") + task.Title +
                               " (#" + task.Id + ")");
            form.Controls.Add(new Label { Text = "기존 업무", AutoSize = true }, 0, nextRow);
            form.Controls.Add(list, 1, nextRow++);
            var save = new Button { Text = "확인한 공문 정보 저장", DialogResult = DialogResult.Retry, AutoSize = true };
            var link =
                new Button { Text = "선택 업무에 근거로 연결", DialogResult = DialogResult.OK, AutoSize = true };
            form.Controls.Add(save, 0, nextRow);
            form.Controls.Add(link, 1, nextRow);
            dialog.Controls.Add(form);
            var answer = dialog.ShowDialog(this);
            if (answer != DialogResult.Retry && answer != DialogResult.OK)
                return;
            if (answer == DialogResult.Retry)
            {
                store.SetDocumentKey(id, fields[0].Text, fields[1].Text, fields[2].Text.Trim());
                ShowNotice("공문 정보를 저장했습니다. 동일 공문 업무 " + store.SimilarDocumentTasks(id).Count + "건");
                return;
            }
            if (list.SelectedIndex < 0)
                throw new ArgumentException("연결할 업무를 선택하세요.");
            int? index = proposals.SelectedItems.Count == 1 ? (int ?) proposals.SelectedItems[0].Tag: null;
            store.LinkRequestToTask(id, tasks[list.SelectedIndex].Id, index);
            bool remains = store.ListPendingAiRequests().Any(r => r.Id == id);
            LoadRequest(remains ? (long?)id : null);
            RefreshInbox();
            ShowNotice("기존 업무에 공문을 연결했습니다.");
        }
    }
}
}
