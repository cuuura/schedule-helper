using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Windows.Forms;

namespace ScheduleHelperSample
{
internal sealed partial class SampleWindow
{
    private WorkspaceDashboard dashboard;
    private WorkspaceHeader workspaceHeader;
    private NativeTaskOverlay overlay;
    private NativeTaskNotifications notifications;
    private NotifyIcon tray;

    private string workspaceDb;
    private DateTime? backupDate;
    private DateTime retryBackupAfter;
    private string backupError;
    private bool backingUp;

    private void InitializeWorkspace(Control editor, string path)
    {
        workspaceDb = path;
        Action capture = delegate
        {
            ShowAiRegistration(this, EventArgs.Empty);
        };
        Action inbox = delegate
        {
            capture();
            if (aiWindow != null)
                aiWindow.ShowPendingInbox();
        };
        Action review = delegate
        {
            capture();
            if (aiWindow != null)
                aiWindow.ShowConfirmationInbox();
        };
        dashboard = new WorkspaceDashboard(store, editor, capture, review, inbox, delegate(long id) {
            capture();
            if (aiWindow != null)
                aiWindow.OpenSavedRequest(id);
        });
        workspaceHeader = new WorkspaceHeader();
        Controls.Add(dashboard);
        Controls.Add(workspaceHeader);
        overlay = new NativeTaskOverlay(OpenDashboard, inbox, capture, ConfirmOverlayTask, delegate {
            OpenDashboard();
            dashboard.ShowReviews();
        }, delegate(SampleTask task) { OpenDashboard(); TaskPlanEditor.Show(this, store, task); },
           delegate(SampleTask task) { OpenDashboard(); dashboard.EditTask(task, true); });
        notifications = new NativeTaskNotifications(store, OpenDashboard, ConfirmOverlayTask, overlay.SetEmphasized);
        int mode = 1;
        int saved;
        if (Int32.TryParse(store.WorkspaceSetting("notification_mode"), out saved) && saved >= 0 && saved <= 3)
            mode = saved;
        notifications.Mode = (NativeNotificationMode)mode;
        dashboard.AddChoice("알림 강도", new[] { "조용하게", "일반적으로", "적극적으로", "확실하게" }, mode,
                            delegate(int index) {
                                store.SetWorkspaceSetting("notification_mode", index.ToString());
                                notifications.Mode = (NativeNotificationMode)index;
                            });
        int placement;
        if (!Int32.TryParse(store.WorkspaceSetting("overlay_placement"), out placement) || placement < 0 ||
            placement > 2)
            placement = 0;
        overlay.SetPlacement((NativeOverlayPlacement)placement);
        dashboard.AddChoice("패널 표시", new[] { "오버레이", "가장자리 접힘", "자리 확보" }, placement,
                            delegate(int index) {
                                if (!overlay.SetPlacement((NativeOverlayPlacement)index))
                                    throw new InvalidOperationException("작업 영역을 확보하지 못했습니다.");
                                store.SetWorkspaceSetting("overlay_placement", index.ToString());
                            });
        int content;
        if (!Int32.TryParse(store.WorkspaceSetting("overlay_content"), out content) || content < 0 || content > 3)
            content = 3;
        overlay.SetContent((NativeOverlayContent)content);
        dashboard.AddChoice("패널에 보일 업무", new[] { "마감만", "전체", "우선순위", "혼합" }, content,
                            delegate(int index) {
                                store.SetWorkspaceSetting("overlay_content", index.ToString());
                                overlay.SetContent((NativeOverlayContent)index);
                            });
        dashboard.AddSetting("근무 종료 시각", delegate { EditWorkEnd(this, EventArgs.Empty); });
        dashboard.AddSetting("근무일 달력…", delegate {
            SchedulePreferenceDialogs.ShowWorkdays(this, store);
            UpdateReminders();
        });
        dashboard.AddSetting("알림 세부 설정…", delegate {
            SchedulePreferenceDialogs.ShowNotifications(this, store);
            UpdateReminders();
        });
        dashboard.AddSetting("복구 요약…", delegate { ShowMissedReminders(this, EventArgs.Empty); });
        dashboard.AddSetting("AI 엔진 선택…", delegate {
            using (var engineSettings = new AiEngineSettings(store, panelFont)) engineSettings.ShowDialog(this);
        });
        dashboard.AddChoice("처리 후 자료 보관", new[] { "원본과 추출 결과", "추출 결과만" },
                            store.WorkspaceSetting("source_retention") == "extracted" ? 1 : 0, delegate(int index) {
                                store.SetWorkspaceSetting("source_retention", index == 1 ? "extracted" : "all");
                            });
        int hotkey;
        if (Int32.TryParse(store.WorkspaceSetting("overlay_hotkey"), out hotkey))
            overlay.SetHideHotkey((Keys)hotkey);
        dashboard.AddSetting("패널 숨김 단축키…", EditOverlayShortcut);
        dashboard.AddSetting("상시 패널 표시 / 숨김", ToggleOverlay);
        dashboard.AddSetting("백업 저장", delegate { SaveBackup(this, EventArgs.Empty); });
        dashboard.AddSetting("백업 복원", delegate { RestoreBackup(this, EventArgs.Empty); });
        dashboard.AddSetting("진단", delegate {
            MessageBox.Show(
                this,
                "데이터베이스  " + workspaceDb + "\n자동 백업  " +
                    (backupError ?? (backupDate.HasValue ? TaskStore.CalendarDate(backupDate.Value) : "대기")) +
                    "\n음성·구독 AI의 현장 검증은 설치된 장치와 계정에서 수행합니다.",
                "실행 상태");
        });
        var menu = new ContextMenuStrip();
        menu.Items.Add("대시보드 열기", null, delegate { OpenDashboard(); });
        menu.Items.Add("빠른 입력", null, delegate { capture(); });
        menu.Items.Add("상시 패널 표시 / 숨김", null, delegate { ToggleOverlay(); });
        menu.Items.Add("종료", null, delegate {
            Show();
            Close();
        });
        tray = new NotifyIcon { Icon = SystemIcons.Application, Text = "업무 비서", Visible = true,
                                ContextMenuStrip = menu };
        tray.DoubleClick += delegate
        {
            OpenDashboard();
        };
    }
    private void EditOverlayShortcut()
    {
        using (var dialog = new Form { Text = "패널 숨김 단축키", Width = 420, Height = 150, KeyPreview = true,
                                       StartPosition = FormStartPosition.CenterParent })
        {
            var text = new Label { Text = "Ctrl 또는 Alt와 함께 사용할 키를 누르세요. Esc로 취소합니다.",
                                   Dock = DockStyle.Fill };
            dialog.Controls.Add(text);
            dialog.KeyDown += delegate(object sender, KeyEventArgs key)
            {
                key.SuppressKeyPress = true;
                if (key.KeyCode == Keys.Escape)
                {
                    dialog.Close();
                    return;
                }
                if ((key.Modifiers & (Keys.Alt | Keys.Control)) == Keys.None || key.KeyCode == Keys.Menu ||
                    key.KeyCode == Keys.ControlKey || key.KeyCode == Keys.ShiftKey)
                    return;
                if (!overlay.SetHideHotkey(key.KeyData))
                {
                    text.Text = "다른 앱이 사용하는 단축키입니다. 다른 조합을 누르세요.";
                    return;
                }
                store.SetWorkspaceSetting("overlay_hotkey", ((int)key.KeyData).ToString());
                dialog.Close();
            };
            dialog.ShowDialog(this);
        }
    }
    private void OpenDashboard()
    {
        Show();
        WindowState = FormWindowState.Normal;
        Activate();
        dashboard.RefreshViews();
    }
    private void ToggleOverlay()
    {
        if (overlay.IsVisible)
            overlay.Hide();
        else
            overlay.Show();
    }
    private void ConfirmOverlayTask(SampleTask task)
    {
        if (MessageBox.Show("‘" + task.Title + "’ 업무를 완료할까요?", "업무 완료", MessageBoxButtons.YesNo,
                            MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) != DialogResult.Yes)
            return;
        store.Complete(task.Id);
        UpdateReminders();
    }
    private void RefreshWorkspace(DateTime now, bool recovering, WorkdayCalendar calendar,
                                  IReadOnlyDictionary<long, TaskPlanDetail> plans)
    {
        store.MaterializeHabitReminders(now.ToKoreanTime());
        var tasks = store.List();
        int completed = tasks.Count(t => t.CompletedUtc.HasValue);
        if (completed != lastHabitCount)
        {
            store.RefreshHabitProposals();
            lastHabitCount = completed;
        }
        var dates = store.ListDeadlineDates();
        var pending = store.ListPendingAiRequests();
        int confirmations = TotalConfirmations(now.ToKoreanTime().Date);
        int unprocessed = pending.Count(p => !p.IsReady);
        workspaceHeader.UpdateCounts(tasks.Count - completed, confirmations);
        dashboard.ShowQueueCounts(confirmations, unprocessed);
        overlay.Update(tasks, dates, store.ListBoardStates(), null, now, confirmations, unprocessed, calendar, plans);
        notifications.Update(tasks, dates, null, now, recovering, calendar, store.ReadNotificationPreferences(),
                             store.ListScheduledRechecks(), plans);
        if (Visible)
            dashboard.RefreshViews(calendar, plans);
        if (workspaceDb != null && !backingUp && backupDate != ScheduleClock.Today && now >= retryBackupAfter)
            StartBackup();
    }
    private int lastHabitCount = -1;
    private int TotalConfirmations(DateTime today)
    {
        return store.CountHabitConfirmations() + store.CountAiConfirmations() + store.ListWaitingChecks(today).Count +
               store.ImportDrafts().Count + store.ListAnnualCancellationConfirmations().Count +
               store.ChatRows().Count(r => r[8] == "review" || r[8] == "pending") +
               store.AnnualCandidates(today.Year).Count(c => !c.TaskId.HasValue && c.State != "올해 해당 없음");
    }
    private async void StartBackup()
    {
        backingUp = true;
        DateTime today = ScheduleClock.Today;
        string path = workspaceDb;
        try
        {
            await System.Threading.Tasks.Task.Run(delegate { DailyBackup.Run(path, today); });
            backupError = null;
            backupDate = today;
        }
        catch (Exception e)
        {
            backupError = e.Message;
            retryBackupAfter = DateTime.UtcNow.AddMinutes(10);
            if (!IsDisposed)
                SetStatus("자동 백업 실패 · " + e.Message, true);
        }
        finally
        {
            backingUp = false;
        }
    }
    private void DisposeWorkspace()
    {
        if (tray != null)
        {
            tray.Visible = false;
            var menu = tray.ContextMenuStrip;
            tray.Dispose();
            menu.Dispose();
        }
        if (notifications != null)
            notifications.Dispose();
        if (overlay != null)
            overlay.Dispose();
    }
}

internal static class DailyBackup
{
    internal static void Run(string database, DateTime today)
    {
        string folder = Path.GetFullPath(database) + ".backups";
        Directory.CreateDirectory(folder);
        string target = Path.Combine(folder, TaskStore.CalendarDate(today) + ".sqlite3");
        foreach (string file in Directory.GetFiles(folder, "????-??-??.sqlite3"))
        {
            DateTime day;
            if (DateTime.TryParseExact(Path.GetFileNameWithoutExtension(file), "yyyy-MM-dd",
                                       System.Globalization.CultureInfo.InvariantCulture,
                                       System.Globalization.DateTimeStyles.None, out day) &&
                day <= today.AddDays(-30))
                File.Delete(file);
        }
        foreach (string snapshot in Directory.GetFiles(folder, "update-*.sqlite3"))
        {
            string name = Path.GetFileNameWithoutExtension(snapshot);
            DateTime stamp;
            Guid id;
            if (name.Length == 57 &&
                DateTime.TryParseExact(name.Substring(7, 17), "yyyyMMddHHmmssfff",
                                       System.Globalization.CultureInfo.InvariantCulture,
                                       System.Globalization.DateTimeStyles.AssumeUniversal |
                                           System.Globalization.DateTimeStyles.AdjustToUniversal,
                                       out stamp) &&
                Guid.TryParseExact(name.Substring(25), "N", out id) &&
                stamp.ToKoreanTime().Date <= today.AddDays(-30))
                File.Delete(snapshot);
        }
        if (!File.Exists(target))
        {
            using (var copy = new TaskStore(database)) copy.BackupTo(target);
        }
    }
}
}
