using System;
using System.Collections.Generic;
using System.Drawing;
using System.Linq;
using System.Windows.Forms;

namespace ScheduleHelperSample
{
internal static class TaskPlanEditor
{
    internal static void Show(IWin32Window owner, TaskStore store, SampleTask task)
    {
        var plan = store.ReadTaskPlans()[task.Id];
        string sourceIdentity = store.ReadTaskSourceIdentity(task.Id);
        using (var form = new Form { Text = task.Title + " · 상세", ClientSize = new Size(500, 440),
                                     StartPosition = FormStartPosition.CenterParent })
        {
            var grid = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 2, AutoScroll = true,
                                              Padding = new Padding(10) };
            var category = new TextBox { Text = plan.Category, MaxLength = 100 };
            var priority = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList };
            priority.Items.AddRange(new[] { "일반", "중요", "긴급" });
            priority.SelectedIndex = plan.Priority;
            var internalDue = new DateTimePicker { Format = DateTimePickerFormat.Short, ShowCheckBox = true };
            if (plan.InternalDue.HasValue)
                internalDue.Value = plan.InternalDue.Value;
            internalDue.Checked = plan.InternalDue.HasValue;
            var time = new DateTimePicker { Format = DateTimePickerFormat.Custom, CustomFormat = "HH:mm",
                                            ShowUpDown = true, ShowCheckBox = true,
                                            Value = ScheduleClock.Today.Add(plan.DueTime ?? TimeSpan.FromHours(18)) };
            time.Checked = plan.DueTime.HasValue;
            var condition = new TextBox { Text = plan.Condition, MaxLength = 500 };
            var check = new TextBox { Text = plan.CompletionCheck, MaxLength = 500 };
            var lead = new NumericUpDown { Minimum = 0, Maximum = 366, Value = plan.LeadDays };
            var anchor = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList };
            var keys = new List<object> { null };
            anchor.Items.Add("이 업무의 실제 마감");
            foreach (var t in store.List().Where(t => t.Id != task.Id))
            {
                keys.Add(t.Id);
                anchor.Items.Add("업무 · " + t.Title + " (#" + t.Id + ")");
            }
            foreach (var e in store.AcademicEvents().Select(r => r[0]).Distinct())
            {
                keys.Add(e);
                anchor.Items.Add("학사일정 · " + e);
            }
            anchor.SelectedIndex = Math.Max(
                0, keys.IndexOf(plan.AnchorTask.HasValue ? (object)plan.AnchorTask.Value : plan.AnchorEvent));
            AddRow(grid, "업무 구분", category);
            AddRow(grid, "우선순위", priority);
            AddRow(grid, "내부 취합 마감", internalDue);
            AddRow(grid, "실제 마감 시각 (선택)", time);
            AddRow(grid, "마감 조건", condition);
            AddRow(grid, "완료 확인 문구", check);
            AddRow(grid, "권장 착수 기준", anchor);
            AddRow(grid, "기준 며칠 전 (근무일)", lead);
            var originals = new Button { Text = "연결 원본과 근거…", AutoSize = true, AccessibleName = "업무 원본 보기" };
            originals.Click += delegate
            {
                using (var viewer = new TaskSourceViewer(store, task, sourceIdentity, form.Font))
                    viewer.ShowDialog(form);
            };
            AddRow(grid, "업무 자료", originals);
            var ok =
                new Button { Text = "저장", DialogResult = DialogResult.OK, Enabled = !task.CompletedUtc.HasValue };
            grid.Controls.Add(ok);
            form.Controls.Add(grid);
            if (form.ShowDialog(owner) != DialogResult.OK)
                return;
            plan.Category = category.Text;
            plan.Priority = priority.SelectedIndex;
            plan.Condition = condition.Text;
            plan.CompletionCheck = check.Text;
                plan.InternalDue=internalDue.Checked?internalDue.Value.Date:(DateTime?)null;plan.DueTime=time.Checked?new TimeSpan(time.Value.Hour,time.Value.Minute,0):(TimeSpan?)null;
                object key = keys[anchor.SelectedIndex];
                plan.AnchorTask = key is long ? (long ?) key: null;
                plan.AnchorEvent = key as string ?? "";
                plan.LeadDays = (int)lead.Value;
                store.SaveTaskPlan(plan);
        }
    }
    private static void AddRow(TableLayoutPanel grid, string title, Control value)
    {
        int row = grid.RowCount++;
        grid.Controls.Add(new Label { Text = title, Dock = DockStyle.Fill, AutoSize = true }, 0, row);
        value.Dock = DockStyle.Fill;
        grid.Controls.Add(value, 1, row);
    }
}
}
