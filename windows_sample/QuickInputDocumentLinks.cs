using System;
using System.Linq;
using System.Windows.Forms;

namespace ScheduleHelperSample
{
internal sealed partial class WindowsQuickInput
{
    private readonly Button linkOriginal = new Button { Text = "공문 연결…", AutoSize = true };
    private readonly Button linkResult = new Button { Text = "기존 업무에 연결…", AutoSize = true };
    private void ReviewDocumentLinks()
    {
        if (request == null || analysis != null)
            return;
        long id = request.Id;
        using (var dialog = new Form { Text = "공문 식별 및 기존 업무 연결", Width = 570, Height = 340,
                                       StartPosition = FormStartPosition.CenterParent })
        {
            var form = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(10), ColumnCount = 2 };
            string[] source = store.SourceKey(id);
            var fields = source.Select(v => new TextBox { Text = v, Dock = DockStyle.Top }).ToArray();
            for (int i = 0; i < fields.Length; i++)
            {
                form.Controls.Add(
                    new Label { Text = new[] { "문서 번호", "발신처", "시행일 (yyyy-MM-dd)" }[i], AutoSize = true },
                    0, i);
                form.Controls.Add(fields[i], 1, i);
            }
            var list = new ComboBox { Dock = DockStyle.Top, DropDownStyle = ComboBoxStyle.DropDownList };
            var candidates = store.SimilarDocumentTasks(id);
            var tasks = store.List().OrderByDescending(t => candidates.Any(c => c[0] == t.Id.ToString())).ToList();
            foreach (var task in tasks)
                list.Items.Add((candidates.Any(c => c[0] == task.Id.ToString()) ? "동일 공문 · " : "") + task.Title +
                               " (#" + task.Id + ")");
            form.Controls.Add(new Label { Text = "기존 업무", AutoSize = true }, 0, 3);
            form.Controls.Add(list, 1, 3);
            var save = new Button { Text = "공문 정보 저장", DialogResult = DialogResult.Retry, AutoSize = true };
            var link =
                new Button { Text = "선택 업무에 근거로 연결", DialogResult = DialogResult.OK, AutoSize = true };
            form.Controls.Add(save, 0, 4);
            form.Controls.Add(link, 1, 4);
            dialog.Controls.Add(form);
            var answer = dialog.ShowDialog(this);
            if (answer != DialogResult.Retry && answer != DialogResult.OK)
                return;
            if (fields.Any(f => f.Text.Trim() != ""))
                store.SetDocumentKey(id, fields[0].Text, fields[1].Text, fields[2].Text.Trim());
            if (answer == DialogResult.Retry)
            {
                ShowNotice("공문 정보를 저장했습니다. 동일 공문 업무 " + store.SimilarDocumentTasks(id).Count + "건");
                return;
            }
            if (list.SelectedIndex < 0)
                throw new ArgumentException("연결할 업무를 선택하세요.");
            int? index = proposals.SelectedItems.Count == 1 ? (int ?) proposals.SelectedItems[0].Tag: null;
            store.LinkRequestToTask(id, tasks[list.SelectedIndex].Id, index);
            bool remains = store.ListPendingAiRequests().Any(r => r.Id == id);LoadRequest(remains?(long?)id:null);
            RefreshInbox();
            ShowNotice("기존 업무에 공문을 연결했습니다.");
        }
    }
}
}
