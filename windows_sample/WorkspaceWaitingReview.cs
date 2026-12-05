using System;
using System.Drawing;
using System.Windows.Forms;

namespace ScheduleHelperSample
{
    internal sealed partial class WorkspaceDashboard
    {
        private void ReviewWaitingTask(WaitingReviewItem pending)
        {
            using (var dialog = new Form
            {
                Text = "대기 재확인", ClientSize = new Size(505, 226), MinimumSize = new Size(480, 255),
                StartPosition = FormStartPosition.CenterParent, AutoScaleMode = AutoScaleMode.Dpi,
                Font = Font, ShowInTaskbar = false
            })
            {
                var layout = new TableLayoutPanel { ColumnCount = 1, RowCount = 5, Padding = new Padding(12), Dock = DockStyle.Fill };
                layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
                layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
                layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
                layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100F));
                layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
                var title = new Label { Text = pending.Title, Dock = DockStyle.Fill, AutoSize = true, MaximumSize = new Size(460, 45) };
                var detail = new Label
                {
                    Text = "재확인 " + TaskStore.CalendarDate(pending.RecheckDate) + "  ·  복귀하면 " + pending.PreviousState,
                    Dock = DockStyle.Fill, AutoSize = true
                };
                var next = new DateTimePicker
                {
                    Format = DateTimePickerFormat.Custom, CustomFormat = "yyyy-MM-dd", Width = 122,
                    Value = ScheduleClock.Today.AddDays(1), AccessibleName = "다음 재확인 날짜"
                };
                var schedule = new FlowLayoutPanel { AutoSize = true, Dock = DockStyle.Fill };
                schedule.Controls.Add(new Label { Text = "다음 재확인 날짜", AutoSize = true, Margin = new Padding(3, 8, 3, 3) });
                schedule.Controls.Add(next);
                var status = new Label { AutoSize = true, Dock = DockStyle.Fill, ForeColor = Color.Maroon };
                var actions = new FlowLayoutPanel { AutoSize = true, Dock = DockStyle.Fill };
                var completeWaiting = new Button { Text = "완료…", AutoSize = true };
                var keepWaiting = new Button { Text = "계속 대기", AutoSize = true };
                var returnToWork = new Button { Text = "다시 내 차례", AutoSize = true };
                var cancel = new Button { Text = "닫기", AutoSize = true, DialogResult = DialogResult.Cancel };
                actions.Controls.AddRange(new Control[] { completeWaiting, keepWaiting, returnToWork, cancel });
                layout.Controls.Add(title, 0, 0);
                layout.Controls.Add(detail, 0, 1);
                layout.Controls.Add(schedule, 0, 2);
                layout.Controls.Add(status, 0, 3);
                layout.Controls.Add(actions, 0, 4);
                dialog.Controls.Add(layout);
                dialog.CancelButton = cancel;

                Action<WaitingReviewAction, DateTime?> resolve = delegate(WaitingReviewAction action, DateTime? date)
                {
                    try
                    {
                        bool changed = store.ResolveWaitingReview(pending, action, ScheduleClock.Today, date);
                        if (!changed)
                        {
                            status.Text = "업무가 변경되었습니다. 닫은 뒤 확인함에서 다시 선택하세요.";
                            completeWaiting.Enabled = keepWaiting.Enabled = returnToWork.Enabled = false;
                            return;
                        }
                        dialog.DialogResult = DialogResult.OK;
                    }
                    catch (Exception error)
                    {
                        status.Text = error.Message;
                    }
                };
                keepWaiting.Click += delegate { resolve(WaitingReviewAction.ContinueWaiting, next.Value.Date); };
                returnToWork.Click += delegate { resolve(WaitingReviewAction.ReturnToPrevious, null); };
                completeWaiting.Click += delegate
                {
                    if (MessageBox.Show(dialog, "‘" + pending.Title + "’ 업무를 완료할까요?", "대기 업무 완료 확인",
                        MessageBoxButtons.YesNo, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) == DialogResult.Yes)
                        resolve(WaitingReviewAction.Complete, null);
                };
                dialog.ShowDialog(this);
            }
            RefreshViews();
        }
    }
}
