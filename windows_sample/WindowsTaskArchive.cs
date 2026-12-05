using System;
using System.Drawing;
using System.Globalization;
using System.Windows.Forms;

namespace ScheduleHelperSample
{
    internal sealed class WindowsTaskArchive : Form
    {
        private readonly TaskStore store;
        private readonly Action refresh;
        private readonly ListView tasks = new ListView
        {
            Dock = DockStyle.Fill, View = View.Details, MultiSelect = false, FullRowSelect = true,
            AccessibleName = "보관 업무"
        };
        private readonly Label status = new Label { Dock = DockStyle.Fill, AutoSize = true };
        private readonly Button restore = new Button { Text = "보관 해제", AutoSize = true };
        private readonly Button delete = new Button { Text = "원본 영구 삭제…", AutoSize = true };

        internal WindowsTaskArchive(TaskStore store, Font font, Action refresh)
        {
            this.store = store;
            this.refresh = refresh;
            Text = "업무 보관함";
            Font = font;
            ClientSize = new Size(655, 400);
            MinimumSize = new Size(480, 320);
            StartPosition = FormStartPosition.CenterParent;
            ShowInTaskbar = false;
            AutoScaleMode = AutoScaleMode.Dpi;
            tasks.Columns.Add("업무", 310);
            tasks.Columns.Add("보관 시각", 155);
            tasks.Columns.Add("처리", 140);

            var layout = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 3, Padding = new Padding(12) };
            layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100F));
            layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100F));
            layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            layout.Controls.Add(tasks, 0, 0);
            layout.Controls.Add(status, 0, 1);
            var buttons = new FlowLayoutPanel { Dock = DockStyle.Fill, AutoSize = true };
            var close = new Button { Text = "닫기", AutoSize = true, DialogResult = DialogResult.Cancel };
            buttons.Controls.AddRange(new Control[] { restore, delete, close });
            layout.Controls.Add(buttons, 0, 2);
            Controls.Add(layout);
            CancelButton = close;
            tasks.SelectedIndexChanged += delegate { UpdateButtons(); };
            restore.Click += RestoreSelected;
            delete.Click += DeleteSelectedSources;
            Reload(null);
        }

        private ArchivedTask Selected
        {
            get { return tasks.SelectedItems.Count == 1 ? (ArchivedTask)tasks.SelectedItems[0].Tag : null; }
        }

        private void Reload(long? select)
        {
            tasks.Items.Clear();
            foreach (ArchivedTask archived in store.ListArchivedTasks())
            {
                var row = new ListViewItem(archived.Title) { Tag = archived };
                row.SubItems.Add(archived.ArchivedUtc.ToKoreanTime().ToString("yyyy-MM-dd HH:mm", CultureInfo.InvariantCulture));
                row.SubItems.Add(archived.AnnualCancellation ? "연간 전환 취소" : "보관");
                tasks.Items.Add(row);
                if (archived.Id == select)
                    row.Selected = true;
            }
            ShowStatus(tasks.Items.Count == 0 ? "보관한 업무가 없습니다." : "보관 업무 " + tasks.Items.Count + "건");
            UpdateButtons();
        }

        private void UpdateButtons()
        {
            ArchivedTask item = Selected;
            restore.Enabled = item != null && !item.AnnualCancellation;
            delete.Enabled = false;
            if (item != null)
            {
                try
                {
                    ArchivedSourceCounts counts = store.ReadArchivedSourceCounts(item.Id);
                    delete.Enabled = counts.Removable + counts.Shared > 0;
                }
                catch (Exception error)
                {
                    ShowStatus(error.Message, true);
                }
            }
        }

        private void RestoreSelected(object sender, EventArgs args)
        {
            ArchivedTask item = Selected;
            if (item == null)
                return;
            try
            {
                bool changed = store.RestoreArchivedTask(item.Id);
                Reload(null);
                if (changed)
                    refresh();
                ShowStatus(changed ? "업무를 활성 목록으로 돌렸습니다." : "이 업무는 이미 변경되었습니다.");
            }
            catch (Exception error)
            {
                ShowStatus(error.Message, true);
            }
        }

        private void DeleteSelectedSources(object sender, EventArgs args)
        {
            ArchivedTask item = Selected;
            if (item == null)
                return;
            try
            {
                ArchivedSourceCounts counts = store.ReadArchivedSourceCounts(item.Id);
                if (counts.Removable + counts.Shared == 0)
                    return;
                string prompt = "「" + item.Title + "」과 연결된 원본을 정리할까요?";
                if (counts.Removable > 0)
                    prompt += "\n\n원본 " + counts.Removable + "건을 이 PC의 업무 자료에서 영구 삭제합니다.";
                if (counts.Shared > 0)
                    prompt += "\n\n공유 원본 " + counts.Shared + "건은 이 업무와의 연결만 해제합니다.";
                if (counts.Removable > 0)
                    prompt += "\n\n자동 백업에는 최대 30일 동안 원본이 남을 수 있습니다. 직접 만든 백업은 파일을 삭제할 때까지 원본을 포함할 수 있습니다.";
                if (MessageBox.Show(this, prompt, "원본 영구 삭제 확인", MessageBoxButtons.YesNo,
                    MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2) != DialogResult.Yes)
                    return;

                ArchivedSourceCounts removed = store.DeleteArchivedTaskSources(item.Id, counts);
                Reload(item.Id);
                refresh();
                ShowStatus("원본 " + removed.Removable + "건을 삭제하고 공유 원본 " + removed.Shared + "건의 연결을 해제했습니다.");
            }
            catch (Exception error)
            {
                ShowStatus(error.Message, true);
            }
        }

        private void ShowStatus(string message, bool error = false)
        {
            status.Text = message;
            status.ForeColor = error ? Color.Maroon : SystemColors.ControlText;
        }
    }
}
