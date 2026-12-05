using System;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Windows.Forms;

namespace ScheduleHelperSample
{
    internal sealed partial class SampleWindow
    {
        private WorkspaceDashboard dashboard;
        private NativeTaskOverlay overlay;
        private NativeTaskNotifications notifications;
        private NotifyIcon tray;
        
        private string workspaceDb;
        private DateTime? backupDate;
        private string backupError;
        private bool backingUp;

        private void InitializeWorkspace(Control editor,string path)
        {
            workspaceDb=path;
            Action capture=delegate { ShowAiRegistration(this,EventArgs.Empty); };
            Action inbox=delegate { capture();if(aiWindow!=null)aiWindow.ShowPendingInbox(); };
            Action review=delegate { capture();if(aiWindow!=null)aiWindow.ShowConfirmationInbox(); };
            dashboard=new WorkspaceDashboard(store,editor,capture,review,inbox,
                delegate(long id){capture();if(aiWindow!=null)aiWindow.OpenSavedRequest(id);});
            Controls.Add(dashboard);
            overlay=new NativeTaskOverlay(OpenDashboard,inbox,capture,ConfirmOverlayTask);
            notifications=new NativeTaskNotifications(store,OpenDashboard,ConfirmOverlayTask,overlay.SetEmphasized);
            int mode=1;int saved;
            if(Int32.TryParse(store.WorkspaceSetting("notification_mode"),out saved) && saved>=0 && saved<=3)mode=saved;
            notifications.Mode=(NativeNotificationMode)mode;
            dashboard.AddChoice("알림 강도",new[]{"조용하게","일반적으로","적극적으로","확실하게"},mode,delegate(int index){
                store.SetWorkspaceSetting("notification_mode",index.ToString());notifications.Mode=(NativeNotificationMode)index;});
            int placement;
            if(!Int32.TryParse(store.WorkspaceSetting("overlay_placement"),out placement) || placement<0 || placement>2)placement=0;
            overlay.SetPlacement((NativeOverlayPlacement)placement);
            dashboard.AddChoice("패널 표시",new[]{"오버레이","가장자리 접힘","자리 확보"},placement,delegate(int index){
                if(!overlay.SetPlacement((NativeOverlayPlacement)index))throw new InvalidOperationException("작업 영역을 확보하지 못했습니다.");
                store.SetWorkspaceSetting("overlay_placement",index.ToString());});
            dashboard.AddSetting("근무 종료 시각",delegate { EditWorkEnd(this,EventArgs.Empty); });
            dashboard.AddSetting("상시 패널 표시 / 숨김",ToggleOverlay);
            dashboard.AddSetting("백업 저장",delegate {SaveBackup(this,EventArgs.Empty);});
            dashboard.AddSetting("백업 복원",delegate {RestoreBackup(this,EventArgs.Empty);});
            dashboard.AddSetting("진단",delegate{
                MessageBox.Show(this,"데이터베이스  "+workspaceDb+"\n자동 백업  "+(backupError??(backupDate.HasValue?TaskStore.CalendarDate(backupDate.Value):"대기"))+
                    "\n음성·구독 AI의 현장 검증은 설치된 장치와 계정에서 수행합니다.","실행 상태");});
            var menu=new ContextMenuStrip();
            menu.Items.Add("대시보드 열기",null,delegate { OpenDashboard(); });
            menu.Items.Add("빠른 입력",null,delegate { capture(); });
            menu.Items.Add("상시 패널 표시 / 숨김",null,delegate { ToggleOverlay(); });
            menu.Items.Add("종료",null,delegate { Show();Close(); });
            tray=new NotifyIcon{Icon=SystemIcons.Application,Text="업무 비서",Visible=true,ContextMenuStrip=menu};
            tray.DoubleClick+=delegate { OpenDashboard(); };
        }
        private void OpenDashboard()
        { Show();WindowState=FormWindowState.Normal;Activate();dashboard.RefreshViews(); }
        private void ToggleOverlay()
        { if(overlay.IsVisible)overlay.Hide();else overlay.Show(); }
        private void ConfirmOverlayTask(SampleTask task)
        {
            if(MessageBox.Show("‘"+task.Title+"’ 업무를 완료할까요?","업무 완료",MessageBoxButtons.YesNo,MessageBoxIcon.Question,
                    MessageBoxDefaultButton.Button2)!=DialogResult.Yes)return;
            store.Complete(task.Id);UpdateReminders();
        }
        private void RefreshWorkspace(DateTime now,bool recovering)
        {
            var tasks=store.List();var dates=store.ListDeadlineDates();var workEnd=store.ReadWorkEnd();
            var pending=store.ListPendingAiRequests();
            overlay.Update(tasks,dates,store.ListBoardStates(),workEnd,now,store.CountAiConfirmations()+store.ListWaitingChecks(now.ToLocalTime().Date).Count,pending.Count(p=>!p.IsReady));
            notifications.Update(tasks,dates,workEnd,now,recovering);
            if(Visible)dashboard.RefreshViews();
            if(workspaceDb!=null && !backingUp && backupDate!=DateTime.Today)StartBackup();
        }
        private async void StartBackup()
        {
            backingUp=true;DateTime today=DateTime.Today;string path=workspaceDb;
            try
            {
                await System.Threading.Tasks.Task.Run(delegate { DailyBackup.Run(path,today); });
                backupError=null;backupDate=today;
            }
            catch(Exception e){backupError=e.Message;backupDate=today;if(!IsDisposed)SetStatus("자동 백업 실패 · "+e.Message,true);}
            finally{backingUp=false;}
        }
        private void DisposeWorkspace()
        {
            if(tray!=null){tray.Visible=false;var menu=tray.ContextMenuStrip;tray.Dispose();menu.Dispose();}
            if(notifications!=null)notifications.Dispose();
            if(overlay!=null)overlay.Dispose();
        }
    }

    internal static class DailyBackup
    {
        internal static void Run(string database,DateTime today)
        {
            string folder=Path.GetFullPath(database)+".backups";Directory.CreateDirectory(folder);
            string target=Path.Combine(folder,TaskStore.CalendarDate(today)+".sqlite3");
            if(!File.Exists(target))
            {
                using(var copy=new TaskStore(database)) copy.BackupTo(target);
            }
            foreach(string file in Directory.GetFiles(folder,"????-??-??.sqlite3"))
            {
                DateTime day;
                if(DateTime.TryParseExact(Path.GetFileNameWithoutExtension(file),"yyyy-MM-dd",System.Globalization.CultureInfo.InvariantCulture,
                    System.Globalization.DateTimeStyles.None,out day) && day<=today.AddDays(-30))File.Delete(file);
            }
        }
    }
}
