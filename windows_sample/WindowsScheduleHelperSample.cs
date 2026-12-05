using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Windows.Forms;

[assembly: System.Runtime.Versioning.TargetFramework(".NETFramework,Version=v4.8")]

namespace ScheduleHelperSample
{
    internal static class Program
    {
        [STAThread]
        private static int Main(string[] args)
        {
            if (args.Length == 1 && args[0] == "--backup-for-update")
            {
                try
                {
                    string path=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"ScheduleHelperSample","tasks.sqlite3");
                    if(File.Exists(path))
                    {
                        // Snapshot using a read-only database handle before applying this version's migrations.
                        string folder=path+".backups";Directory.CreateDirectory(folder);
                        TaskStore.RestoreTo(path,Path.Combine(folder,"update-"+DateTime.UtcNow.ToString("yyyyMMddHHmmssfff")+"-"+Guid.NewGuid().ToString("N")+".sqlite3"));
                    }
                    return 0;
                }
                catch(Exception ex){Console.Error.WriteLine(ex.Message);return 1;}
            }
            if (args.Length == 1 && args[0] == "--verify-ai-registration")
                return SyntheticRegistrationCheck.Run();
            string databasePath = null;
            bool selfTest = false;
            try
            {
                for (int index = 0; index < args.Length; index++)
                {
                    if (args[index] == "--self-test" && !selfTest)
                    {
                        selfTest = true;
                    }
                    else if (args[index] == "--db" && databasePath == null && index + 1 < args.Length
                        && !string.IsNullOrWhiteSpace(args[index + 1]) && !args[index + 1].StartsWith("--", StringComparison.Ordinal))
                    {
                        databasePath = Path.GetFullPath(args[++index]);
                    }
                    else
                    {
                        throw new ArgumentException("사용법: ScheduleHelperSample.exe [--db <경로>] [--self-test]");
                    }
                }

                if (selfTest)
                {
                    if (databasePath != null)
                        return SelfTest.Run(databasePath);

                    string testDirectory = Path.Combine(Path.GetTempPath(), "ScheduleHelperSample-" + Guid.NewGuid().ToString("N"));
                    Directory.CreateDirectory(testDirectory);
                    try
                    {
                        return SelfTest.Run(Path.Combine(testDirectory, "tasks.sqlite3"));
                    }
                    finally
                    {
                        Directory.Delete(testDirectory, true);
                    }
                }

                bool startupAvailable = databasePath == null;
                if (startupAvailable)
                {
                    databasePath = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                        "ScheduleHelperSample", "tasks.sqlite3");
                }
                Directory.CreateDirectory(Path.GetDirectoryName(databasePath));

                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                using (var launchLock = new FileStream(databasePath + ".lock", FileMode.OpenOrCreate,
                    FileAccess.ReadWrite, FileShare.None))
                using (TaskStore store = new TaskStore(databasePath))
                using (SampleWindow window = new SampleWindow(store, startupAvailable, databasePath))
                    Application.Run(window);

                return 0;
            }
            catch (Exception error)
            {
                Console.Error.WriteLine(error.Message);
                if (!selfTest && !args.Contains("--self-test"))
                    MessageBox.Show(error.Message, "스케쥴 헬퍼", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }
        }
    }

    internal sealed partial class SampleWindow : Form
    {
        private static readonly Color Ink = Color.FromArgb(31, 43, 60);
        private static readonly Color Muted = Color.FromArgb(72, 86, 105);
        private static readonly Color Accent = Color.FromArgb(33, 67, 136);
        private static readonly Color DueInk = Color.FromArgb(114, 46, 11);
        private static readonly Color DueBackground = Color.FromArgb(255, 238, 215);
        private const string InvalidReminder = "시간대 전환과 겹치는 시각입니다. 다른 알림 시각을 선택하세요.";

        private readonly TaskStore store;
        private readonly Font panelFont = new Font("Malgun Gothic", 10F);
        private readonly Font headingFont = new Font("Malgun Gothic", 19F, FontStyle.Bold);
        private readonly TextBox titleInput = new TextBox { Dock = DockStyle.Fill, AccessibleName = "업무 제목" };
        private readonly CheckBox reminderEnabled = new CheckBox { Text = "알림 사용", AutoSize = true, Anchor = AnchorStyles.Left };
        private readonly DateTimePicker reminderInput = CreateReminderPicker();
        private readonly DataGridView grid = new DataGridView
        {
            Dock = DockStyle.Fill,
            ReadOnly = true,
            AllowUserToAddRows = false,
            AllowUserToDeleteRows = false,
            AllowUserToResizeRows = false,
            AllowUserToOrderColumns = false,
            RowHeadersVisible = false,
            MultiSelect = false,
            SelectionMode = DataGridViewSelectionMode.FullRowSelect,
            BorderStyle = BorderStyle.None,
            CellBorderStyle = DataGridViewCellBorderStyle.SingleHorizontal,
            AutoSizeRowsMode = DataGridViewAutoSizeRowsMode.AllCellsExceptHeaders,
            ColumnHeadersHeightSizeMode = DataGridViewColumnHeadersHeightSizeMode.AutoSize,
            AccessibleName = "업무 목록"
        };
        private readonly Label summary = new Label { AutoSize = true, ForeColor = Ink, Anchor = AnchorStyles.Left };
        private readonly Label status = new Label { AutoSize = true, ForeColor = Muted, Dock = DockStyle.Fill };
        private readonly ComboBox filter = new ComboBox
        {
            DropDownStyle = ComboBoxStyle.DropDownList, AccessibleName = "업무 필터", Width = 112,
            Anchor = AnchorStyles.Right
        };
        private readonly Button complete = new Button { Text = "완료…", AutoSize = true, Enabled = false, Anchor = AnchorStyles.Right };
        private readonly Button edit = new Button { Text = "편집…", AutoSize = true, Enabled = false, Anchor = AnchorStyles.Right };
        private readonly Button deadline = new Button { Text = "마감일…", AutoSize = true, Enabled = false, Anchor = AnchorStyles.Right };
        private readonly Button workEnd = new Button { Text = "근무 종료…", AutoSize = true, Anchor = AnchorStyles.Right };
        private readonly Button recurrences = new Button { Text = "반복 업무…", AutoSize = true, Anchor = AnchorStyles.Left };
        private readonly Button aiRegistration = new Button { Text = "빠른 입력…", AutoSize = true, Anchor = AnchorStyles.Right };
        private readonly Button backup = new Button { Text = "백업 저장…", AutoSize = true, Anchor = AnchorStyles.Right };
        private readonly Button restore = new Button { Text = "복원…", AutoSize = true, Anchor = AnchorStyles.Right };
        private readonly CheckBox startup = new CheckBox { Text = "Windows 로그인 시 실행", AutoSize = true, Anchor = AnchorStyles.Right };
        private readonly Button recovery = new Button { AutoSize = true, Visible = false, Anchor = AnchorStyles.Left };
        private readonly Timer refreshTimer = new Timer { Interval = 15000 };
        private bool updatingGrid;
        private bool changingStartup;
        private bool recoveryPending = true;
        private bool running;
        private bool suspended;
        private TimeSpan? recoveryInterval;
        private int recoveredRechecks;
        private int recoveredRecurrences;
        private int pendingRecoveredRecurrences;
        private bool recurrenceRecoveryRetry;
        private int recoveryGeneration;
        private DateTime? materializedDate;
        private WindowsQuickInput aiWindow;
        private VoiceInputController voiceInput;
        private const int QuickInputHotkey = 0x245;
        private bool quickInputHotkeyRegistered;

        [DllImport("user32.dll")]
        private static extern bool RegisterHotKey(IntPtr window, int id, uint modifiers, uint key);

        [DllImport("user32.dll")]
        private static extern bool UnregisterHotKey(IntPtr window, int id);
        private IReadOnlyList<MissedReminder> missedReminders = Array.Empty<MissedReminder>();

        internal SampleWindow(TaskStore store, bool startupAvailable, string databasePath=null)
        {
            this.store = store;
            Text = "스케쥴 헬퍼 · Windows 샘플";
            TopMost = false;
            AutoScaleMode = AutoScaleMode.Dpi;
            Font = panelFont;
            StartPosition = FormStartPosition.CenterScreen;
            MinimumSize = new Size(530, 440);
            ClientSize = new Size(1120, 760);
            ForeColor = Ink;
            BackColor = Color.FromArgb(245, 248, 252);

            var root = new TableLayoutPanel
            {
                Dock = DockStyle.Fill,
                Padding = new Padding(18),
                ColumnCount = 1,
                RowCount = 5
            };
            root.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100F));
            root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            root.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            root.RowStyles.Add(new RowStyle(SizeType.Percent, 100F));
            root.RowStyles.Add(new RowStyle(SizeType.AutoSize));

            root.Controls.Add(new Label
            {
                Text = "스케쥴 헬퍼",
                Font = headingFont,
                ForeColor = Ink,
                AutoSize = true,
                Margin = new Padding(0, 0, 0, 12)
            }, 0, 0);
            root.Controls.Add(BuildInput(), 0, 1);

            var toolbar = new TableLayoutPanel
            {
                ColumnCount = 5, RowCount = 1, AutoSize = true, Dock = DockStyle.Fill,
                Margin = new Padding(0, 14, 0, 6)
            };
            toolbar.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100F));
            toolbar.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            toolbar.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            toolbar.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            toolbar.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            filter.Items.AddRange(new object[] { "전체", "미완료", "알림 도달", "완료" });
            filter.SelectedIndex = 0;
            toolbar.Controls.Add(summary, 0, 0);
            toolbar.Controls.Add(filter, 1, 0);
            toolbar.Controls.Add(edit, 2, 0);
            toolbar.Controls.Add(deadline, 3, 0);
            toolbar.Controls.Add(complete, 4, 0);
            root.Controls.Add(toolbar, 0, 2);

            grid.BackgroundColor = SystemColors.Window;
            grid.GridColor = Color.FromArgb(225, 231, 240);
            grid.DefaultCellStyle.Padding = new Padding(5, 4, 5, 4);
            grid.Columns.Add(new DataGridViewTextBoxColumn
            {
                HeaderText = "업무", AutoSizeMode = DataGridViewAutoSizeColumnMode.Fill,
                SortMode = DataGridViewColumnSortMode.NotSortable,
                DefaultCellStyle = new DataGridViewCellStyle { WrapMode = DataGridViewTriState.True }
            });
            grid.Columns.Add(new DataGridViewTextBoxColumn
            {
                HeaderText = "알림 시각 · 한국", AutoSizeMode = DataGridViewAutoSizeColumnMode.AllCells,
                SortMode = DataGridViewColumnSortMode.NotSortable
            });
            grid.Columns.Add(new DataGridViewTextBoxColumn
            {
                HeaderText = "마감일 · 상태", AutoSizeMode = DataGridViewAutoSizeColumnMode.AllCells,
                SortMode = DataGridViewColumnSortMode.NotSortable
            });
            grid.Columns.Add(new DataGridViewTextBoxColumn
            {
                HeaderText = "상태", AutoSizeMode = DataGridViewAutoSizeColumnMode.AllCells,
                SortMode = DataGridViewColumnSortMode.NotSortable
            });
            grid.SelectionChanged += delegate
            {
                if (!updatingGrid)
                    UpdateTaskButtons();
            };
            root.Controls.Add(grid, 0, 3);

            var footer = new TableLayoutPanel
            {
                ColumnCount = 4, RowCount = 3, AutoSize = true, Dock = DockStyle.Fill,
                Margin = new Padding(0, 8, 0, 0)
            };
            footer.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100F));
            footer.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            footer.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            footer.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            footer.Controls.Add(status, 0, 0);
            footer.SetColumnSpan(status, 4);
            footer.Controls.Add(recovery, 0, 1);
            footer.Controls.Add(backup, 1, 1);
            footer.Controls.Add(restore, 2, 1);
            footer.Controls.Add(workEnd, 3, 1);
            footer.Controls.Add(recurrences, 0, 2);
            footer.Controls.Add(aiRegistration, 1, 2);
            if (startupAvailable)
            {
                footer.Controls.Add(startup, 2, 2);
                footer.SetColumnSpan(startup, 2);
            }
            root.Controls.Add(footer, 0, 4);
            InitializeWorkspace(root, databasePath);

            filter.SelectedIndexChanged += delegate { UpdateReminders(); };
            edit.Click += EditTask;
            deadline.Click += EditDeadline;
            complete.Click += CompleteTask;
            workEnd.Click += EditWorkEnd;
            recurrences.Click += ManageRecurrences;
            aiRegistration.Click += ShowAiRegistration;
            backup.Click += SaveBackup;
            restore.Click += RestoreBackup;
            recovery.Click += ShowMissedReminders;
            refreshTimer.Tick += delegate { UpdateReminders(); };
            Shown += delegate
            {
                running = true;
                AttachVoiceInput();
                store.ReplayPendingAiReceipts();
                store.ApplyPendingAiReviewPolicies();
                overlay.Show();
                if(startupAvailable && store.WorkspaceSetting("first_run_notice")==null)
                {
                    MessageBox.Show(this,"업무와 캡처는 이 PC에 저장됩니다. 분석을 선택하면 선택한 자료가 구독 AI 서비스로 전송됩니다.\nCtrl+Space로 빠른 입력을 열고, 트레이에서 대시보드를 다시 열 수 있습니다.","업무 비서 시작",MessageBoxButtons.OK,MessageBoxIcon.Information);
                    store.SetWorkspaceSetting("first_run_notice","seen");
                }
                UpdateReminders();
                if (startupAvailable)
                    ReadStartupSetting();
                refreshTimer.Start();
                if (startupAvailable) Hide();
            };
        }

        private Control BuildInput()
        {
            var input = new TableLayoutPanel { Dock = DockStyle.Fill, AutoSize = true, ColumnCount = 3, RowCount = 3 };
            input.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            input.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100F));
            input.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            input.Controls.Add(new Label { Text = "업무 제목", AutoSize = true, Margin = new Padding(3, 0, 3, 5) }, 0, 0);
            input.Controls.Add(titleInput, 0, 1);
            input.SetColumnSpan(titleInput, 3);

            reminderInput.Value = ScheduleClock.Now.AddHours(1);
            reminderEnabled.CheckedChanged += delegate { reminderInput.Enabled = reminderEnabled.Checked; };
            input.Controls.Add(reminderEnabled, 0, 2);
            input.Controls.Add(reminderInput, 1, 2);

            var add = new Button
            {
                Text = "업무 등록", AutoSize = true, Padding = new Padding(10, 1, 10, 1),
                BackColor = Accent, ForeColor = Color.White, FlatStyle = FlatStyle.Flat,
                UseVisualStyleBackColor = false, Anchor = AnchorStyles.Right
            };
            add.Click += AddTask;
            input.Controls.Add(add, 2, 2);
            AcceptButton = add;
            return input;
        }

        private void AddTask(object sender, EventArgs args)
        {
            string title = titleInput.Text.Trim();
            if (title.Length == 0)
            {
                SetStatus("업무 제목을 입력하세요.", true);
                titleInput.Focus();
                return;
            }

            DateTime? reminderUtc;
            if (!TryReadReminder(reminderEnabled.Checked, reminderInput.Value, null, out reminderUtc))
            {
                SetStatus(InvalidReminder, true);
                reminderInput.Focus();
                return;
            }

            try
            {
                store.Add(title, reminderUtc);
                titleInput.Clear();
                reminderEnabled.Checked = false;
                UpdateReminders("업무를 등록했습니다.");
                titleInput.Focus();
            }
            catch (Exception error)
            {
                SetStatus("업무를 저장하지 못했습니다. " + error.Message, true);
            }
        }

        private SampleTask SelectedTask()
        {
            return grid.SelectedRows.Count == 1 ? grid.SelectedRows[0].Tag as SampleTask : null;
        }

        private static DateTimePicker CreateReminderPicker()
        {
            return new DateTimePicker
            {
                Format = DateTimePickerFormat.Custom, CustomFormat = "yyyy-MM-dd HH:mm", Enabled = false,
                Dock = DockStyle.Fill, AccessibleName = "알림 날짜와 시각"
            };
        }

        private static bool TryReadReminder(bool enabled, DateTime entered, DateTime? existingUtc, out DateTime? result)
        {
            result = null;
            if (!enabled)
                return true;

            var localTime = new DateTime(entered.Year, entered.Month, entered.Day, entered.Hour, entered.Minute, 0);
            if (existingUtc.HasValue)
            {
                DateTime existing = existingUtc.Value.ToKoreanTime();
                if (existing.Date == localTime.Date && existing.Hour == localTime.Hour && existing.Minute == localTime.Minute)
                {
                    result = existingUtc;
                    return true;
                }
            }

            TimeZoneInfo zone = ScheduleClock.Zone;
            if (zone.IsInvalidTime(localTime) || zone.IsAmbiguousTime(localTime))
                return false;

            result = TimeZoneInfo.ConvertTimeToUtc(localTime, zone);
            return true;
        }

        private void EditTask(object sender, EventArgs args)
        {
            SampleTask expected = SelectedTask();
            if (expected == null || expected.CompletedUtc.HasValue)
                return;

            string newTitle = expected.Title;
            DateTime? newReminderUtc = expected.ReminderUtc;
            using (var dialog = new Form
            {
                Text = "업무 편집", StartPosition = FormStartPosition.CenterParent, Font = panelFont,
                ClientSize = new Size(490, 190), MinimumSize = new Size(465, 220), ShowInTaskbar = false
            })
            {
                var inputs = new TableLayoutPanel { ColumnCount = 2, RowCount = 5, Dock = DockStyle.Fill, Padding = new Padding(12) };
                inputs.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
                inputs.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100F));
                var title = new TextBox { Text = expected.Title, Dock = DockStyle.Fill, AccessibleName = "업무 제목" };
                var enabled = new CheckBox { Text = "알림 사용", AutoSize = true, Checked = expected.ReminderUtc.HasValue };
                DateTimePicker picker = CreateReminderPicker();
                picker.Enabled = enabled.Checked;
                DateTime originalLocal = expected.ReminderUtc.HasValue ? expected.ReminderUtc.Value.ToKoreanTime() : ScheduleClock.Now.AddHours(1);
                bool inPickerRange = originalLocal >= picker.MinDate && originalLocal <= picker.MaxDate;
                picker.Value = inPickerRange ? originalLocal : ScheduleClock.Now.AddHours(1);
                bool pickerChanged = false;
                picker.ValueChanged += delegate { pickerChanged = true; };
                enabled.CheckedChanged += delegate { picker.Enabled = enabled.Checked; };
                var hint = new Label
                {
                    AutoSize = true, Dock = DockStyle.Fill, ForeColor = DueInk,
                    Text = inPickerRange ? "" : "기존 알림 시각 유지 중 · " + DescribeReminder(expected.ReminderUtc)
                };
                var buttons = new FlowLayoutPanel { AutoSize = true, Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft };
                var cancel = new Button { Text = "취소", AutoSize = true, DialogResult = DialogResult.Cancel };
                var review = new Button { Text = "변경 확인…", AutoSize = true };
                buttons.Controls.Add(cancel);
                buttons.Controls.Add(review);

                inputs.Controls.Add(new Label { Text = "업무 제목", AutoSize = true }, 0, 0);
                inputs.Controls.Add(title, 0, 1);
                inputs.SetColumnSpan(title, 2);
                inputs.Controls.Add(enabled, 0, 2);
                inputs.Controls.Add(picker, 1, 2);
                inputs.Controls.Add(hint, 0, 3);
                inputs.SetColumnSpan(hint, 2);
                inputs.Controls.Add(buttons, 0, 4);
                inputs.SetColumnSpan(buttons, 2);
                dialog.Controls.Add(inputs);
                dialog.AcceptButton = review;
                dialog.CancelButton = cancel;

                review.Click += delegate
                {
                    newTitle = title.Text.Trim();
                    if (newTitle.Length == 0)
                    {
                        hint.Text = "업무 제목을 입력하세요.";
                        title.Focus();
                        return;
                    }

                    if (enabled.Checked && expected.ReminderUtc.HasValue && !pickerChanged)
                        newReminderUtc = expected.ReminderUtc;
                    else if (!TryReadReminder(enabled.Checked, picker.Value, expected.ReminderUtc, out newReminderUtc))
                    {
                        hint.Text = InvalidReminder;
                        picker.Focus();
                        return;
                    }

                    if (newTitle == expected.Title && newReminderUtc == expected.ReminderUtc)
                    {
                        hint.Text = "변경된 항목이 없습니다.";
                        return;
                    }
                    hint.Text = "";
                    string prompt = string.Format("업무 #{0} 변경 내용을 저장할까요?\n\n업무 제목\n{1}\n→ {2}\n\n알림 시각 · 한국\n{3} → {4}",
                        expected.Id, expected.Title, newTitle, DescribeReminder(expected.ReminderUtc), DescribeReminder(newReminderUtc));
                    if (expected.ReminderUtc.HasValue && !newReminderUtc.HasValue)
                        prompt += "\n\n이 업무의 알림이 중단됩니다.";
                    if (MessageBox.Show(dialog, prompt, "업무 변경 확인", MessageBoxButtons.YesNo,
                        MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) == DialogResult.Yes)
                        dialog.DialogResult = DialogResult.OK;
                };

                if (dialog.ShowDialog(this) != DialogResult.OK)
                    return;
            }

            try
            {
                bool changed = store.UpdateOpenTask(expected, newTitle, newReminderUtc);
                UpdateReminders(changed ? "업무 변경을 저장했습니다." : "업무가 이미 변경되었거나 완료되었습니다. 목록에서 다시 선택하세요.");
            }
            catch (Exception error)
            {
                SetStatus("업무 변경을 저장하지 못했습니다. " + error.Message, true);
            }
        }

        private void SaveBackup(object sender, EventArgs args)
        {
            string destination = SelectNewDatabaseFile("SQLite 백업 저장", "ScheduleHelper-");
            if (destination == null) return;
            var syncRoots = new[] { "OneDrive", "OneDriveCommercial", "OneDriveConsumer" }
                .Select(Environment.GetEnvironmentVariable).Where(root => !String.IsNullOrWhiteSpace(root));
            if (syncRoots.Any(root => destination.StartsWith(root.TrimEnd(Path.DirectorySeparatorChar) +
                Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)) &&
                MessageBox.Show(this, "선택한 OneDrive 폴더는 업무와 원본이 담긴 백업을 동기화할 수 있습니다. 여기에 저장할까요?",
                    "백업 위치 확인", MessageBoxButtons.YesNo, MessageBoxIcon.Question,
                    MessageBoxDefaultButton.Button2) != DialogResult.Yes) return;
            SaveDatabaseFile("백업", destination, delegate { store.BackupTo(destination); });
        }

        private void ShowAiRegistration(object sender, EventArgs args)
        {
            if (aiWindow != null)
            {
                aiWindow.ActivateCapture();
                return;
            }
            try
            {
                aiWindow = new WindowsQuickInput(store, panelFont,
                    count => UpdateReminders(count > 0 ? string.Format("업무 {0}건을 등록했습니다.", count) : null), voiceInput,delegate{OpenDashboard();dashboard.OpenConversation();});
                aiWindow.FormClosed += delegate { aiWindow = null; };
                aiWindow.Show(this);
            }
            catch (Exception error)
            {
                if (aiWindow != null)
                    aiWindow.Dispose();
                aiWindow = null;
                Console.Error.WriteLine(error);
                SetStatus("AI 등록 화면을 열지 못했습니다. " + error.Message, true);
            }
        }

        private void AttachVoiceInput()
        {
            try
            {
                voiceInput = new VoiceInputController(ReceiveVoiceText);
                voiceInput.StateChanged += delegate { if (running) SetStatus(voiceInput.StatusText, false); };
            }
            catch (System.ComponentModel.Win32Exception)
            {
                SetStatus("음성 단축키를 준비하지 못했습니다. 텍스트로 입력할 수 있습니다.", true);
            }
        }

        private void ReceiveVoiceText(string text)
        {
            if (!running || suspended) return;
            ShowAiRegistration(this, EventArgs.Empty);
            if (aiWindow != null) aiWindow.AppendVoiceText(text);
        }

        private void ManageRecurrences(object sender, EventArgs args)
        {
            using (var dialog = new Form
            {
                Text = "반복 업무", StartPosition = FormStartPosition.CenterParent, Font = panelFont,
                ClientSize = new Size(620, 330), MinimumSize = new Size(520, 270), ShowInTaskbar = false
            })
            {
                var list = new ListView
                {
                    Dock = DockStyle.Fill, View = View.Details, FullRowSelect = true, MultiSelect = false,
                    AccessibleName = "반복 규칙 목록"
                };
                list.Columns.Add("규칙", 60);
                list.Columns.Add("업무 제목", 295);
                list.Columns.Add("시작 날짜", 110);
                list.Columns.Add("주기", 65);
                list.Columns.Add("상태", 65);
                var actions = new FlowLayoutPanel
                {
                    AutoSize = true, Dock = DockStyle.Bottom, FlowDirection = FlowDirection.RightToLeft, Padding = new Padding(8)
                };
                var close = new Button { Text = "닫기", AutoSize = true, DialogResult = DialogResult.Cancel };
                var stop = new Button { Text = "반복 중지…", AutoSize = true, Enabled = false };
                var add = new Button { Text = "새 규칙…", AutoSize = true };
                actions.Controls.Add(close);
                actions.Controls.Add(stop);
                actions.Controls.Add(add);
                dialog.Controls.Add(list);
                dialog.Controls.Add(actions);
                dialog.CancelButton = close;

                Action reload = delegate
                {
                    IReadOnlyList<SampleRecurrence> rules = store.ListRecurrences();
                    list.BeginUpdate();
                    try
                    {
                        list.Items.Clear();
                        foreach (SampleRecurrence rule in rules)
                        {
                            var item = new ListViewItem(rule.Id.ToString(CultureInfo.InvariantCulture)) { Tag = rule };
                            item.SubItems.Add(rule.Title);
                            item.SubItems.Add(FormatDate(rule.FirstDate));
                            item.SubItems.Add(rule.IntervalDays == 1 ? "매일" : "매주");
                            item.SubItems.Add(rule.IsActive ? "사용 중" : "중지됨");
                            list.Items.Add(item);
                        }
                    }
                    finally
                    {
                        list.EndUpdate();
                    }
                    stop.Enabled = false;
                };

                list.SelectedIndexChanged += delegate
                {
                    stop.Enabled = list.SelectedItems.Count == 1 && ((SampleRecurrence)list.SelectedItems[0].Tag).IsActive;
                };
                add.Click += delegate
                {
                    try
                    {
                        if (AddRecurrence(dialog))
                            reload();
                    }
                    catch (Exception error)
                    {
                        MessageBox.Show(dialog, error.Message, "반복 규칙을 저장하지 못했습니다", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    }
                };
                stop.Click += delegate
                {
                    if (list.SelectedItems.Count != 1)
                        return;
                    var rule = (SampleRecurrence)list.SelectedItems[0].Tag;
                    if (!rule.IsActive || !ConfirmSetting(dialog, "반복 중지 확인",
                        "규칙 #" + rule.Id + " · " + rule.Title + "\n\n오늘까지 예정된 회차는 남기고 이후 회차 생성을 중지합니다. 중지할까요?"))
                        return;

                    try
                    {
                        bool changed = store.StopRecurrence(rule.Id, ScheduleClock.Now.Date);
                        UpdateReminders(changed ? "반복을 중지했습니다." : "규칙이 이미 중지되었거나 찾을 수 없습니다.");
                        reload();
                    }
                    catch (Exception error)
                    {
                        MessageBox.Show(dialog, error.Message, "반복을 중지하지 못했습니다", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    }
                };

                try
                {
                    reload();
                    dialog.ShowDialog(this);
                }
                catch (Exception error)
                {
                    SetStatus("반복 규칙을 불러오지 못했습니다. " + error.Message, true);
                }
            }
        }

        private bool AddRecurrence(Form owner)
        {
            string title = null;
            DateTime firstDate = ScheduleClock.Today;
            int interval = 1;
            using (var dialog = new Form
            {
                Text = "새 반복 규칙", StartPosition = FormStartPosition.CenterParent, Font = panelFont,
                ClientSize = new Size(425, 180), MinimumSize = new Size(400, 225), ShowInTaskbar = false
            })
            {
                var input = new TableLayoutPanel { ColumnCount = 2, RowCount = 5, Dock = DockStyle.Fill, Padding = new Padding(12) };
                input.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
                input.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100F));
                var titleEntry = new TextBox { Dock = DockStyle.Fill, AccessibleName = "업무 제목" };
                var firstEntry = new DateTimePicker
                {
                    Dock = DockStyle.Fill, AccessibleName = "시작 날짜",
                    Format = DateTimePickerFormat.Custom, CustomFormat = "yyyy-MM-dd", Value = firstDate
                };
                var intervalEntry = new ComboBox
                {
                    Dock = DockStyle.Fill, AccessibleName = "반복 주기", DropDownStyle = ComboBoxStyle.DropDownList
                };
                intervalEntry.Items.AddRange(new object[] { "매일", "매주" });
                intervalEntry.SelectedIndex = 0;
                var hint = new Label { AutoSize = true, ForeColor = DueInk };
                var actions = new FlowLayoutPanel { AutoSize = true, Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft };
                var cancel = new Button { Text = "취소", AutoSize = true, DialogResult = DialogResult.Cancel };
                var save = new Button { Text = "규칙 등록", AutoSize = true };
                save.Click += delegate
                {
                    title = titleEntry.Text.Trim();
                    if (title.Length == 0)
                    {
                        hint.Text = "업무 제목을 입력하세요.";
                        titleEntry.Focus();
                        return;
                    }
                    firstDate = firstEntry.Value.Date;
                    interval = intervalEntry.SelectedIndex == 0 ? 1 : 7;
                    dialog.DialogResult = DialogResult.OK;
                };
                actions.Controls.Add(cancel);
                actions.Controls.Add(save);
                input.Controls.Add(new Label { Text = "업무 제목", AutoSize = true }, 0, 0);
                input.Controls.Add(titleEntry, 1, 0);
                input.Controls.Add(new Label { Text = "시작 날짜 · 현지", AutoSize = true }, 0, 1);
                input.Controls.Add(firstEntry, 1, 1);
                input.Controls.Add(new Label { Text = "반복 주기", AutoSize = true }, 0, 2);
                input.Controls.Add(intervalEntry, 1, 2);
                input.Controls.Add(hint, 0, 3);
                input.SetColumnSpan(hint, 2);
                input.Controls.Add(actions, 0, 4);
                input.SetColumnSpan(actions, 2);
                dialog.Controls.Add(input);
                dialog.AcceptButton = save;
                dialog.CancelButton = cancel;
                if (dialog.ShowDialog(owner) != DialogResult.OK)
                    return false;
            }

            store.AddRecurrence(title, firstDate, interval);
            materializedDate = null;
            UpdateReminders("반복 규칙을 등록했습니다.");
            return true;
        }

        private void EditDeadline(object sender, EventArgs args)
        {
            SampleTask selected = SelectedTask();
            if (selected == null || selected.CompletedUtc.HasValue)
                return;

            try
            {
                DateTime stored;
                DateTime? previous = store.ListDeadlineDates().TryGetValue(selected.Id, out stored) ? stored : (DateTime?)null;
                DateTime? next = previous;
                var enabled = new CheckBox { Text = "마감일 사용", AutoSize = true, Checked = previous.HasValue };
                var picker = new DateTimePicker
                {
                    Format = DateTimePickerFormat.Custom, CustomFormat = "yyyy-MM-dd", AccessibleName = "마감일"
                };
                if (previous.HasValue && previous.Value >= picker.MinDate && previous.Value <= picker.MaxDate)
                    picker.Value = previous.Value;
                bool dateChanged = false;
                picker.ValueChanged += delegate { dateChanged = true; };

                if (!ShowSettingDialog("마감일", "업무 #" + selected.Id + " · " + selected.Title + "\n현재 마감일 · " + FormatDate(previous),
                    enabled, picker, delegate(Form owner, Label hint)
                    {
                        next = enabled.Checked ? (dateChanged || !previous.HasValue ? picker.Value.Date : previous.Value) : (DateTime?)null;
                        if (next == previous)
                        {
                            hint.Text = "변경된 항목이 없습니다.";
                            return false;
                        }
                        return ConfirmSetting(owner, "마감일 변경", "업무 #" + selected.Id + " · " + selected.Title + "\n\n"
                            + FormatDate(previous) + " → " + FormatDate(next));
                    }))
                    return;

                bool changed = store.SetOpenTaskDeadline(selected.Id, previous, next);
                UpdateReminders(changed ? "마감일을 저장했습니다." : "업무가 이미 변경되었거나 완료되었습니다. 다시 선택하세요.");
            }
            catch (Exception error)
            {
                SetStatus("마감일을 처리하지 못했습니다. " + error.Message, true);
            }
        }

        private void EditWorkEnd(object sender, EventArgs args)
        {
            try
            {
                TimeSpan? previous = store.ReadWorkEnd();
                TimeSpan? next = previous;
                var enabled = new CheckBox { Text = "근무 종료 시각 사용", AutoSize = true, Checked = previous.HasValue };
                var time = new TextBox
                {
                    Text = previous.HasValue ? FormatTime(previous) : "", AccessibleName = "근무 종료 시각", MaxLength = 5
                };
                if (!ShowSettingDialog("근무 종료 시각", "현재 · " + FormatTime(previous) + "\n24시간 형식 HH:mm으로 입력하세요.",
                    enabled, time, delegate(Form owner, Label hint)
                    {
                        next = null;
                        if (enabled.Checked)
                        {
                            TimeSpan input;
                            if (!TimeSpan.TryParseExact(time.Text, @"hh\:mm", CultureInfo.InvariantCulture, out input)
                                || input >= TimeSpan.FromDays(1))
                            {
                                hint.Text = "24시간 형식 HH:mm으로 입력하세요.";
                                time.Focus();
                                return false;
                            }
                            next = input;
                        }
                        if (next == previous)
                        {
                            hint.Text = "변경된 항목이 없습니다.";
                            return false;
                        }
                        return ConfirmSetting(owner, "근무 종료 시각 변경", FormatTime(previous) + " → " + FormatTime(next));
                    }))
                    return;

                store.SetWorkEnd(next);
                UpdateReminders("근무 종료 시각을 저장했습니다.");
            }
            catch (Exception error)
            {
                SetStatus("근무 종료 시각을 처리하지 못했습니다. " + error.Message, true);
            }
        }

        private bool ShowSettingDialog(string title, string current, CheckBox enabled, Control value, Func<Form, Label, bool> confirm)
        {
            using (var dialog = new Form
            {
                Text = title, StartPosition = FormStartPosition.CenterParent, Font = panelFont,
                ClientSize = new Size(445, 175), MinimumSize = new Size(420, 220), ShowInTaskbar = false
            })
            {
                var input = new TableLayoutPanel { ColumnCount = 2, RowCount = 4, Dock = DockStyle.Fill, Padding = new Padding(12) };
                input.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
                input.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100F));
                var description = new Label { Text = current, AutoSize = true, MaximumSize = new Size(395, 50) };
                var hint = new Label { AutoSize = true, ForeColor = DueInk };
                value.Dock = DockStyle.Fill;
                value.Enabled = enabled.Checked;
                enabled.CheckedChanged += delegate { value.Enabled = enabled.Checked; };
                var actions = new FlowLayoutPanel { AutoSize = true, Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft };
                var cancel = new Button { Text = "취소", AutoSize = true, DialogResult = DialogResult.Cancel };
                var review = new Button { Text = "변경 확인…", AutoSize = true };
                review.Click += delegate
                {
                    if (confirm(dialog, hint))
                        dialog.DialogResult = DialogResult.OK;
                };
                actions.Controls.Add(cancel);
                actions.Controls.Add(review);
                input.Controls.Add(description, 0, 0);
                input.SetColumnSpan(description, 2);
                input.Controls.Add(enabled, 0, 1);
                input.Controls.Add(value, 1, 1);
                input.Controls.Add(hint, 0, 2);
                input.SetColumnSpan(hint, 2);
                input.Controls.Add(actions, 0, 3);
                input.SetColumnSpan(actions, 2);
                dialog.Controls.Add(input);
                dialog.AcceptButton = review;
                dialog.CancelButton = cancel;
                return dialog.ShowDialog(this) == DialogResult.OK;
            }
        }

        private static bool ConfirmSetting(Form owner, string title, string changes)
        {
            return MessageBox.Show(owner, changes, title, MessageBoxButtons.YesNo, MessageBoxIcon.Question,
                MessageBoxDefaultButton.Button2) == DialogResult.Yes;
        }

        private void RestoreBackup(object sender, EventArgs args)
        {
            string backupPath;
            using (var dialog = new OpenFileDialog
            {
                Title = "복원할 백업 선택", Filter = "SQLite 데이터베이스 (*.sqlite3;*.db)|*.sqlite3;*.db|모든 파일 (*.*)|*.*",
                CheckFileExists = true, RestoreDirectory = true
            })
            {
                if (dialog.ShowDialog(this) != DialogResult.OK)
                    return;
                backupPath = dialog.FileName;
            }

            string destination = SelectNewDatabaseFile("복원본을 새 파일로 저장", "ScheduleHelper-Restored-");
            if (destination == null || !SaveDatabaseFile("복원", destination, delegate { TaskStore.RestoreTo(backupPath, destination); }))
                return;

            if (MessageBox.Show(this, Path.GetFileName(destination) + " 복원 완료\n\n복원본을 새 창에서 열까요?", "복원 완료",
                MessageBoxButtons.YesNo, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) != DialogResult.Yes)
                return;

            try
            {
                var start = new ProcessStartInfo
                {
                    FileName = Application.ExecutablePath,
                    Arguments = "--db \"" + Path.GetFullPath(destination) + "\"",
                    UseShellExecute = false
                };
                using (Process child = Process.Start(start))
                {
                    if (child == null)
                        throw new InvalidOperationException("프로세스를 시작할 수 없습니다.");
                }
            }
            catch (Exception error)
            {
                SetStatus("복원은 완료했지만 새 창을 열지 못했습니다. " + error.Message, true);
            }
        }

        private string SelectNewDatabaseFile(string title, string prefix)
        {
            using (var dialog = new SaveFileDialog
            {
                Title = title, Filter = "SQLite 데이터베이스 (*.sqlite3)|*.sqlite3",
                DefaultExt = "sqlite3", AddExtension = true, CheckPathExists = true, RestoreDirectory = true,
                OverwritePrompt = false, FileName = prefix + ScheduleClock.Now.ToString("yyyyMMdd-HHmmss", CultureInfo.InvariantCulture) + ".sqlite3"
            })
            {
                dialog.FileOk += delegate(object source, System.ComponentModel.CancelEventArgs eventArgs)
                {
                    if (!File.Exists(dialog.FileName) && !Directory.Exists(dialog.FileName))
                        return;
                    eventArgs.Cancel = true;
                    MessageBox.Show(this, "이미 사용 중인 경로입니다. 새 파일 이름을 선택하세요.", title,
                        MessageBoxButtons.OK, MessageBoxIcon.Information);
                };
                return dialog.ShowDialog(this) == DialogResult.OK ? dialog.FileName : null;
            }
        }

        private bool SaveDatabaseFile(string operation, string destinationPath, Action save)
        {
            UseWaitCursor = true;
            SetStatus(operation + " 중…", false);
            status.Refresh();
            try
            {
                save();
                SetStatus(operation + " 완료 · " + Path.GetFileName(destinationPath), false);
                return true;
            }
            catch (Exception error)
            {
                SetStatus(operation + " 실패 · " + error.Message, true);
                return false;
            }
            finally
            {
                UseWaitCursor = false;
            }
        }

        private void CompleteTask(object sender, EventArgs args)
        {
            SampleTask task = SelectedTask();
            if (task == null || task.CompletedUtc.HasValue)
                return;

            string prompt = "이 업무를 완료 처리할까요?\n\n" + task.Title;
            if (MessageBox.Show(this, prompt, "업무 완료 확인", MessageBoxButtons.YesNo,
                MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) != DialogResult.Yes)
                return;

            try
            {
                bool changed = store.Complete(task.Id);
                UpdateReminders(changed ? "업무를 완료했습니다." : "이 업무를 찾을 수 없습니다.");
            }
            catch (Exception error)
            {
                SetStatus("완료 상태를 저장하지 못했습니다. " + error.Message, true);
            }
        }

        protected override void OnFormClosing(FormClosingEventArgs args)
        {
            base.OnFormClosing(args);
            if (args.Cancel)
                return;

            if (args.CloseReason == CloseReason.UserClosing)
            {
                var choice=MessageBox.Show(this,"프로그램을 종료하면 알림이 중단됩니다.\n예 · 종료   아니요 · 트레이로 숨기기","종료 확인",
                    MessageBoxButtons.YesNoCancel, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2);
                args.Cancel=choice!=DialogResult.Yes;
                if(choice==DialogResult.No) Hide();
            }
            if (!args.Cancel && running)
            {
                running = false;
                refreshTimer.Stop();
                if (voiceInput != null) voiceInput.Dispose();
            }
        }

        protected override void WndProc(ref Message message)
        {
            const int powerBroadcast = 0x0218;
            const int hotkeyMessage = 0x0312;
            const int powerSuspend = 0x0004;
            const int powerResumeAutomatic = 0x0012;
            if (running && Enabled && message.Msg == hotkeyMessage && message.WParam.ToInt32() == QuickInputHotkey)
                ShowAiRegistration(this, EventArgs.Empty);
            if (running && message.Msg == powerBroadcast)
            {
                if (message.WParam.ToInt32() == powerSuspend && !suspended)
                {
                    if (voiceInput != null) voiceInput.Cancel();
                    suspended = true;
                    recoveryPending = true;
                }
                else if (message.WParam.ToInt32() == powerResumeAutomatic)
                {
                    suspended = false;
                    recoveryPending = true;
                    materializedDate = null;
                    UpdateReminders();
                }
            }
            base.WndProc(ref message);
        }

        protected override void OnHandleCreated(EventArgs args)
        {
            base.OnHandleCreated(args);
            quickInputHotkeyRegistered = RegisterHotKey(Handle, QuickInputHotkey, 0x4002, 0x20);
            aiRegistration.AccessibleDescription = quickInputHotkeyRegistered
                ? "Ctrl+Space로도 빠른 입력을 열 수 있습니다." : "버튼으로 빠른 입력을 엽니다.";
        }

        protected override void OnHandleDestroyed(EventArgs args)
        {
            if (quickInputHotkeyRegistered)
                UnregisterHotKey(Handle, QuickInputHotkey);
            quickInputHotkeyRegistered = false;
            base.OnHandleDestroyed(args);
        }

        private void UpdateReminders(string message = null)
        {
            if (!running || suspended)
                return;

            DateTime now = DateTime.UtcNow;
            DateTime localNow = now.ToKoreanTime();
            int created;
            string recurrenceError = TryMaterializeRecurrences(localNow.Date, out created);
            if (recoveryPending)
                pendingRecoveredRecurrences += created;
            else if (recurrenceRecoveryRetry && recurrenceError == null)
            {
                recoveredRecurrences += created;
                recurrenceRecoveryRetry = false;
            }
            try
            {
                WorkdayCalendar calendar = store.ReadWorkdayCalendar();
                IReadOnlyDictionary<long, TaskPlanDetail> plans = store.ReadTaskPlans();
                RefreshWorkspace(now, recoveryPending, calendar, plans);
                if (recoveryPending)
                {
                    var scheduledRechecks = store.ListScheduledRechecks();
                    DateTime? previous;
                    missedReminders = store.RecoverMissedReminders(now, out previous);
                    recoveryPending = false;
                    recoveryGeneration++;
                    recoveryInterval = previous.HasValue && now > previous.Value
                        ? now - previous.Value : previous.HasValue ? TimeSpan.Zero : (TimeSpan?)null;
                    recoveredRechecks = NotificationPreferences.CountRechecksInRecovery(scheduledRechecks.Values, previous, now);
                    recoveredRecurrences = pendingRecoveredRecurrences;
                    pendingRecoveredRecurrences = 0;
                    recurrenceRecoveryRetry = recurrenceError != null;
                    RefreshTasks(message, now, calendar, plans);
                }
                else if (RefreshTasks(message, now, calendar, plans))
                {
                    store.AdvanceReminderCheckpoint(now);
                }
                UpdateRecoveryButton();
                if (recurrenceError != null)
                    SetStatus(recurrenceError, true);
            }
            catch (Exception error)
            {
                string reminderError = "알림 상태를 저장하지 못했습니다. " + error.Message;
                SetStatus(recurrenceError == null ? reminderError : recurrenceError + "\n" + reminderError, true);
            }
        }

        private string TryMaterializeRecurrences(DateTime localDate, out int created)
        {
            created = 0;
            if (materializedDate == localDate)
                return null;

            try
            {
                created = store.MaterializeRecurrences(localDate);
                materializedDate = localDate;
                return null;
            }
            catch (Exception error)
            {
                return "반복 업무 회차를 만들지 못했습니다. " + error.Message;
            }
        }

        private void UpdateRecoveryButton()
        {
            int unknown = store.CountUnknownNotificationDispatches();
            recovery.Text = missedReminders.Count == 0 ? "복구 요약…" : string.Format("놓친 알림 {0}건…", missedReminders.Count);
            recovery.Visible = recoveryInterval.HasValue || missedReminders.Count > 0 || unknown > 0 || recoveredRechecks > 0 || recoveredRecurrences > 0;
        }

        private void ShowMissedReminders(object sender, EventArgs args)
        {
            IReadOnlyList<MissedReminder> shownReports = missedReminders;
            IReadOnlyList<long> shownUnknown = store.ListUnknownNotificationDispatches();
            int shownRechecks = recoveredRechecks;
            int shownRecurrences = recoveredRecurrences;
            int shownGeneration = recoveryGeneration;
            string heading = string.Format("놓친 알림 {0}건 · 표시 여부 미상 {1}건\n대기 재확인 도래 {2}건 · 새 반복 회차 {3}건",
                shownReports.Count, shownUnknown.Count, shownRechecks, shownRecurrences);
            if (recoveryInterval.HasValue)
                heading += "\n마지막 확인 이후 " + recoveryInterval.Value.ToString(@"d\일\ hh\시\ mm\분\ ss\초", CultureInfo.InvariantCulture);

            using (var dialog = new Form
            {
                Text = "알림 복구 요약", StartPosition = FormStartPosition.CenterParent, Font = panelFont,
                ClientSize = new Size(550, 330), MinimumSize = new Size(460, 270), ShowInTaskbar = false
            })
            {
                var details = new ListView
                {
                    Dock = DockStyle.Fill, View = View.Details, FullRowSelect = true,
                    AccessibleName = "놓친 알림 목록"
                };
                details.Columns.Add("알림 시각 · 한국", 160);
                details.Columns.Add("업무", 345);
                foreach (MissedReminder report in shownReports)
                {
                    var item = new ListViewItem(FormatLocalTime(report.ReminderUtc));
                    item.SubItems.Add(report.Title);
                    details.Items.Add(item);
                }
                var actions = new FlowLayoutPanel
                {
                    AutoSize = true, Dock = DockStyle.Bottom, FlowDirection = FlowDirection.RightToLeft,
                    Padding = new Padding(8)
                };
                var close = new Button { Text = "닫기", AutoSize = true, DialogResult = DialogResult.Cancel };
                actions.Controls.Add(close);
                if (shownReports.Count > 0 || shownUnknown.Count > 0 || shownRechecks > 0 || shownRecurrences > 0)
                    actions.Controls.Add(new Button { Text = "요약 확인", AutoSize = true, DialogResult = DialogResult.Yes });
                dialog.CancelButton = close;
                dialog.Controls.Add(details);
                dialog.Controls.Add(new Label { Text = heading, Dock = DockStyle.Top, AutoSize = true, Padding = new Padding(8) });
                dialog.Controls.Add(actions);
                if (dialog.ShowDialog(this) != DialogResult.Yes)
                    return;
            }

            try
            {
                var acknowledgedIds = new HashSet<long>(shownReports.Select(report => report.Id));
                store.AcknowledgeMissedReminders(acknowledgedIds);
                store.AcknowledgeUnknownNotificationDispatches(shownUnknown);
                missedReminders = missedReminders.Where(report => !acknowledgedIds.Contains(report.Id)).ToList();
                if (shownGeneration == recoveryGeneration)
                {
                    recoveredRechecks = Math.Max(0, recoveredRechecks - shownRechecks);
                    recoveredRecurrences = Math.Max(0, recoveredRecurrences - shownRecurrences);
                }
                UpdateRecoveryButton();
            }
            catch (Exception error)
            {
                SetStatus("알림 확인을 저장하지 못했습니다. " + error.Message, true);
            }
        }

        private void ReadStartupSetting()
        {
            try
            {
                bool registeredElsewhere;
                startup.Checked = WindowsStartup.IsEnabled(out registeredElsewhere);
                startup.CheckedChanged += SetStartupSetting;
                if (registeredElsewhere)
                    SetStatus("다른 위치의 샘플이 시작프로그램에 등록돼 있습니다. 이 위치로 바꾸려면 자동 실행을 선택하세요.", false);
            }
            catch (Exception error)
            {
                startup.Enabled = false;
                SetStatus("시작프로그램 설정을 읽지 못했습니다. " + error.Message, true);
            }
        }

        private void SetStartupSetting(object sender, EventArgs args)
        {
            if (changingStartup)
                return;

            bool enabled = startup.Checked;
            try
            {
                WindowsStartup.SetEnabled(enabled);
                SetStatus(enabled ? "Windows 로그인 시 실행합니다." : "Windows 로그인 시 실행하지 않습니다.", false);
            }
            catch (Exception error)
            {
                changingStartup = true;
                startup.Checked = !enabled;
                changingStartup = false;
                SetStatus("시작프로그램 설정을 변경하지 못했습니다. " + error.Message, true);
            }
        }

        private bool MatchesFilter(bool done, bool due)
        {
            switch (filter.SelectedIndex)
            {
                case 1: return !done;
                case 2: return due;
                case 3: return done;
                default: return true;
            }
        }

        private bool RefreshTasks(string message, DateTime now, WorkdayCalendar calendar, IReadOnlyDictionary<long, TaskPlanDetail> plans)
        {
            IReadOnlyList<SampleTask> tasks;
            IReadOnlyDictionary<long, DateTime> dates;
            try
            {
                tasks = store.List();
                dates = store.ListDeadlineDates();
            }
            catch (Exception error)
            {
                SetStatus("목록을 불러오지 못했습니다. " + error.Message, true);
                return false;
            }

            DateTime localNow = now.ToKoreanTime();
            SampleTask selected = SelectedTask();
            long? selectedId = selected == null ? (long?)null : selected.Id;
            int firstVisible = grid.FirstDisplayedScrollingRowIndex;
            int selectedRow = -1;
            int dueCount = 0;
            int activeCount = 0;
            updatingGrid = true;
            grid.SuspendLayout();
            try
            {
                grid.Rows.Clear();
                foreach (SampleTask task in tasks.OrderBy(item => item.CompletedUtc.HasValue)
                    .ThenBy(item => item.ReminderUtc ?? DateTime.MaxValue).ThenBy(item => item.Id))
                {
                    bool done = task.CompletedUtc.HasValue;
                    bool due = SelfTest.IsDue(task, now);
                    if (due)
                        dueCount++;
                    if (!done)
                        activeCount++;
                    if (!MatchesFilter(done, due))
                        continue;

                    string reminder = task.ReminderUtc.HasValue
                        ? FormatLocalTime(task.ReminderUtc.Value)
                        : "—";
                    DateTime date;
                    string deadlineText = "—";
                    if (dates.TryGetValue(task.Id, out date))
                    {
                        TaskPlanDetail plan;
                        TimeSpan? explicitTime = plans.TryGetValue(task.Id, out plan) ? plan.DueTime : null;
                        deadlineText = FormatDate(date);
                        if (explicitTime.HasValue)
                            deadlineText += " " + FormatTime(explicitTime);
                        if (!done)
                        {
                            DeadlineStatus condition = calendar.Classify(localNow, date, explicitTime);
                            if (condition == DeadlineStatus.Overdue)
                                deadlineText += " · 초과";
                            else if (condition == DeadlineStatus.AdvanceWarning)
                                deadlineText += " · 사전 경고";
                            else
                                deadlineText += explicitTime.HasValue || calendar.EndOn(date).HasValue ? " · 예정"
                                    : calendar.IsWorkingDay(date) ? " · 기준 미설정" : " · 휴무일";
                        }
                    }
                    int rowIndex = grid.Rows.Add(task.Title, reminder, deadlineText, done ? "완료" : due ? "알림 도달" : "진행 중");
                    DataGridViewRow row = grid.Rows[rowIndex];
                    row.Tag = task;
                    if (due)
                    {
                        row.DefaultCellStyle.BackColor = DueBackground;
                        row.DefaultCellStyle.ForeColor = DueInk;
                    }
                    if (task.Id == selectedId)
                        selectedRow = rowIndex;
                }
                if (selectedRow >= 0)
                {
                    grid.CurrentCell = grid.Rows[selectedRow].Cells[0];
                    grid.Rows[selectedRow].Selected = true;
                }
                else
                {
                    grid.CurrentCell = null;
                    grid.ClearSelection();
                }
                if (firstVisible >= 0 && firstVisible < grid.Rows.Count)
                    grid.FirstDisplayedScrollingRowIndex = firstVisible;
            }
            finally
            {
                grid.ResumeLayout();
                updatingGrid = false;
            }

            UpdateTaskButtons();
            summary.Text = string.Format("미완료 {0}건  ·  알림 도달 {1}건", activeCount, dueCount);
            string emptyMessage = tasks.Count == 0 ? "아직 등록된 업무가 없습니다." : "이 조건에 해당하는 업무가 없습니다.";
            SetStatus(message ?? (grid.Rows.Count == 0 ? emptyMessage : ""), false);
            return true;
        }

        private static string FormatLocalTime(DateTime utc)
        {
            return utc.ToKoreanTime().ToString("yyyy-MM-dd HH:mm", CultureInfo.InvariantCulture);
        }

        private static string DescribeReminder(DateTime? utc)
        {
            return utc.HasValue ? FormatLocalTime(utc.Value) : "알림 없음";
        }

        private static string FormatDate(DateTime? date)
        {
            return date.HasValue ? date.Value.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture) : "미설정";
        }

        private static string FormatTime(TimeSpan? time)
        {
            return time.HasValue ? time.Value.ToString(@"hh\:mm", CultureInfo.InvariantCulture) : "미설정";
        }

        private void UpdateTaskButtons()
        {
            SampleTask task = SelectedTask();
            bool isOpen = task != null && !task.CompletedUtc.HasValue;
            edit.Enabled = isOpen;
            deadline.Enabled = isOpen;
            complete.Enabled = isOpen;
        }

        private void SetStatus(string message, bool error)
        {
            status.Text = message;
            status.ForeColor = error ? DueInk : Muted;
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                DisposeWorkspace();
                refreshTimer.Dispose();
            }
            base.Dispose(disposing);
            if (disposing)
            {
                panelFont.Dispose();
                headingFont.Dispose();
            }
        }
    }
}
