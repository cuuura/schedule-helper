using System;
using System.Drawing;
using System.Globalization;
using System.Linq;
using System.Windows.Forms;

namespace ScheduleHelperSample
{
    internal static class SchedulePreferenceDialogs
    {
        internal static void ShowWorkdays(Form owner, TaskStore store)
        {
            using (var window = Create(owner, "근무일 달력", 570, 355))
            {
                var rows = new ListView { View = View.Details, FullRowSelect = true, MultiSelect = false, Dock = DockStyle.Fill, AccessibleName = "근무일 예외 목록" };
                rows.Columns.Add("날짜", 136);
                rows.Columns.Add("근무 유형", 150);
                rows.Columns.Add("종료 시각", 120);
                var date = new DateTimePicker { Format = DateTimePickerFormat.Custom, CustomFormat = "yyyy-MM-dd", Width = 136, AccessibleName = "예외 날짜" };
                var kind = Choice("근무 유형", new[] { "기본 달력", "휴일", "근무일", "단축 근무" });
                var end = new TextBox { Width = 64, MaxLength = 5, AccessibleName = "단축 근무 종료 시각 HH:mm", Enabled = false };
                var status = new Label { AutoSize = true, Dock = DockStyle.Fill };
                var coverage = new Label { AutoSize = true };
                var save = new Button { Text = "저장", AutoSize = true };
                var close = CloseButton();
                var layout = Layout(4);
                layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
                layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100F));
                layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
                layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
                layout.Controls.Add(coverage, 0, 0);
                layout.Controls.Add(rows, 0, 1);
                layout.Controls.Add(Flow(date, kind, end, save, close), 0, 2);
                layout.Controls.Add(status, 0, 3);
                window.Controls.Add(layout);
                window.CancelButton = close;

                Action<DateTime> refresh = delegate(DateTime selected)
                {
                    rows.Items.Clear();
                    foreach (WorkdayOverride day in store.ListWorkdayOverrides())
                    {
                        var row = new ListViewItem(TaskStore.CalendarDate(day.Date)) { Tag = day };
                        row.SubItems.Add((string)kind.Items[(int)day.Kind]);
                        row.SubItems.Add(TimeText(day.End));
                        rows.Items.Add(row);
                        if (day.Date == selected.Date)
                            row.Selected = true;
                    }
                };
                Action loadDate = delegate
                {
                    WorkdayOverride current = store.ListWorkdayOverrides().FirstOrDefault(item => item.Date == date.Value.Date);
                    kind.SelectedIndex = current == null ? 0 : (int)current.Kind;
                    end.Text = TimeText(current == null ? (TimeSpan?)null : current.End);
                    string holiday = KoreanHolidayTable.GetName(date.Value);
                    coverage.Text = string.Format("기본 휴무 · 토·일, 한국 공휴일({0}–{1})", KoreanHolidayTable.FirstYear, KoreanHolidayTable.LastYear)
                        + (holiday == null ? "" : "\n선택한 날짜의 기본 공휴일 · " + holiday);
                };
                date.ValueChanged += delegate { Run(status, loadDate); };
                rows.SelectedIndexChanged += delegate
                {
                    if (rows.SelectedItems.Count != 1)
                        return;
                    var selected = (WorkdayOverride)rows.SelectedItems[0].Tag;
                    if (selected.Date >= date.MinDate && selected.Date <= date.MaxDate)
                        date.Value = selected.Date;
                };
                kind.SelectedIndexChanged += delegate { end.Enabled = kind.SelectedIndex == (int)WorkdayOverrideKind.ShortDay; };
                save.Click += delegate
                {
                    Run(status, delegate
                    {
                        var change = (WorkdayOverrideKind)kind.SelectedIndex;
                        TimeSpan? at = change == WorkdayOverrideKind.ShortDay ? TaskStore.ParsePreferenceTime(end.Text) : (TimeSpan?)null;
                        store.SetWorkdayOverride(date.Value.Date, change, at);
                        refresh(date.Value);
                        status.Text = "근무일 달력을 저장했습니다.";
                    });
                };
                refresh(date.Value);
                loadDate();
                window.ShowDialog(owner);
            }
        }

        internal static void ShowNotifications(Form owner, TaskStore store)
        {
            using (var window = Create(owner, "알림 세부 설정", 620, 340))
            {
                string[] modes = { "기본 설정 따름", "조용하게", "일반적으로", "적극적으로", "확실하게" };
                NotificationPreferences current = store.ReadNotificationPreferences();
                var status = new Label { AutoSize = true, Dock = DockStyle.Fill };
                var quiet = new CheckBox { Text = "조용한 시간", AutoSize = true, Checked = current.QuietStart.HasValue };
                var begin = new TextBox { Text = TimeText(current.QuietStart), MaxLength = 5, Width = 62, AccessibleName = "조용한 시간 시작" };
                var end = new TextBox { Text = TimeText(current.QuietEnd), MaxLength = 5, Width = 62, AccessibleName = "조용한 시간 종료" };
                var saveQuiet = new Button { Text = "시간 저장", AutoSize = true };
                Action quietState = delegate { begin.Enabled = end.Enabled = quiet.Checked; };
                quiet.CheckedChanged += delegate { quietState(); };
                quietState();
                saveQuiet.Click += delegate
                {
                    Run(status, delegate
                    {
                        store.SetQuietHours(quiet.Checked ? TaskStore.ParsePreferenceTime(begin.Text) : (TimeSpan?)null,
                            quiet.Checked ? TaskStore.ParsePreferenceTime(end.Text) : (TimeSpan?)null);
                        status.Text = "조용한 시간을 저장했습니다.";
                    });
                };

                var categories = store.ListTaskCategories();
                string[] names = categories.Values.Concat(current.CategoryModes.Keys).Concat(new[] { "" })
                    .Distinct(StringComparer.Ordinal).OrderBy(name => name, StringComparer.CurrentCulture).ToArray();
                var category = Choice("분류", names.Select(name => name.Length == 0 ? "미분류" : name).ToArray(), 180);
                var categoryMode = Choice("분류 알림 강도", modes, 145);
                var saveCategory = new Button { Text = "분류 설정 저장", AutoSize = true };
                Action categorySelected = delegate
                {
                    NativeNotificationMode value;
                    current = store.ReadNotificationPreferences();
                    categoryMode.SelectedIndex = current.CategoryModes.TryGetValue(names[category.SelectedIndex], out value) ? (int)value + 1 : 0;
                };
                category.SelectedIndexChanged += delegate { Run(status, categorySelected); };
                saveCategory.Click += delegate
                {
                    Run(status, delegate
                    {
                        store.SetCategoryNotificationMode(names[category.SelectedIndex], Mode(categoryMode));
                        status.Text = "분류 알림을 저장했습니다.";
                    });
                };
                categorySelected();

                SampleTask[] available = store.List().Where(task => !task.CompletedUtc.HasValue).ToArray();
                var taskList = Choice("업무", available.Select(task => "#" + task.Id + " · " + task.Title).ToArray(), 180);
                var taskMode = Choice("업무 알림 강도", modes, 145);
                var saveTask = new Button { Text = "업무 설정 저장", AutoSize = true, Enabled = available.Length > 0 };
                Action taskSelected = delegate
                {
                    if (taskList.SelectedIndex < 0)
                        return;
                    NativeNotificationMode value;
                    current = store.ReadNotificationPreferences();
                    taskMode.SelectedIndex = current.TaskModes.TryGetValue(available[taskList.SelectedIndex].Id, out value) ? (int)value + 1 : 0;
                };
                taskList.SelectedIndexChanged += delegate { Run(status, taskSelected); };
                saveTask.Click += delegate
                {
                    Run(status, delegate
                    {
                        store.SetTaskNotificationMode(available[taskList.SelectedIndex].Id, Mode(taskMode));
                        status.Text = "업무 알림을 저장했습니다.";
                    });
                };
                taskList.Enabled = taskMode.Enabled = available.Length > 0;
                taskSelected();

                var layout = Layout(7);
                for (int row = 0; row < 6; row++)
                    layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
                layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100F));
                layout.Controls.Add(new Label { Text = "조용한 시간에는 알림을 화면에 표시하지 않습니다. HH:mm", AutoSize = true }, 0, 0);
                layout.Controls.Add(Flow(quiet, begin, end, saveQuiet), 0, 1);
                layout.Controls.Add(new Label { Text = "업무별 설정이 분류 설정보다 우선합니다.", AutoSize = true }, 0, 2);
                layout.Controls.Add(Flow(new Label { Text = "분류", AutoSize = true }, category, categoryMode, saveCategory), 0, 3);
                layout.Controls.Add(Flow(new Label { Text = "업무", AutoSize = true }, taskList, taskMode, saveTask), 0, 4);
                layout.Controls.Add(status, 0, 5);
                var close = CloseButton();
                layout.Controls.Add(Flow(close), 0, 6);
                window.Controls.Add(layout);
                window.CancelButton = close;
                window.ShowDialog(owner);
            }
        }

        private static NativeNotificationMode? Mode(ComboBox choice)
        {
            return choice.SelectedIndex == 0 ? (NativeNotificationMode?)null : (NativeNotificationMode)(choice.SelectedIndex - 1);
        }

        private static Form Create(Form owner, string title, int width, int height)
        {
            return new Form
            {
                Text = title, ClientSize = new Size(width, height), Font = owner.Font, AutoScaleMode = AutoScaleMode.Dpi,
                StartPosition = FormStartPosition.CenterParent, ShowInTaskbar = false
            };
        }

        private static TableLayoutPanel Layout(int rows)
        {
            return new TableLayoutPanel { ColumnCount = 1, RowCount = rows, Dock = DockStyle.Fill, Padding = new Padding(12) };
        }

        private static FlowLayoutPanel Flow(params Control[] controls)
        {
            var panel = new FlowLayoutPanel { Dock = DockStyle.Fill, AutoSize = true };
            panel.Controls.AddRange(controls);
            return panel;
        }

        private static ComboBox Choice(string name, string[] values, int width = 132)
        {
            var combo = new ComboBox { AccessibleName = name, DropDownStyle = ComboBoxStyle.DropDownList, Width = width };
            combo.Items.AddRange(values);
            if (values.Length > 0)
                combo.SelectedIndex = 0;
            return combo;
        }

        private static Button CloseButton()
        {
            return new Button { Text = "닫기", AutoSize = true, DialogResult = DialogResult.Cancel };
        }

        private static string TimeText(TimeSpan? value)
        {
            return value.HasValue ? value.Value.ToString(@"hh\:mm", CultureInfo.InvariantCulture) : "";
        }

        private static void Run(Label status, Action action)
        {
            try
            {
                status.ForeColor = SystemColors.ControlText;
                action();
            }
            catch (Exception error)
            {
                status.ForeColor = Color.Maroon;
                status.Text = error.Message;
            }
        }
    }
}
