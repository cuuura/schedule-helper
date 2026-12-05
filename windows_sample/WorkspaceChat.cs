using System;
using System.Drawing;
using System.Linq;
using System.Threading;
using System.Windows.Forms;
using System.Web.Script.Serialization;

namespace ScheduleHelperSample
{
internal sealed partial class WorkspaceDashboard
{
    private sealed class ChatRow
    {
        internal readonly string[] Value;
        internal ChatRow(string[] value)
        {
            Value = value;
        }
    }
    private SampleTask chatTask;
    private readonly Label chatTarget =
        new Label { Dock = DockStyle.Top, AutoSize = true, Text = "진행판에서 대상 업무를 선택하세요." };
    private CancellationTokenSource talking;
    private static string ChatState(string state)
    {
        switch (state)
        {
        case "pending":
            return "재시도 대기";
        case "review":
            return "변경 확인";
        case "applied":
            return "변경 적용";
        case "undone":
            return "실행 취소";
        case "dismissed":
            return "제외";
        default:
            return "답변";
        }
    }
    private void SetConversationVisible(bool visible)
    {
        sidebar.Visible = visible;
        chatPreference = visible ? "open" : "closed";
        store.SetWorkspaceSetting("chat_panel", chatPreference);
        if (visible) RefreshChatHistory();
    }

    internal void OpenConversation()
    {
        SelectedTab = overview;
        SetConversationVisible(true);
        chat.Focus();
    }

    private void RefreshChatHistory()
    {
        string session = store.WorkspaceSetting("chat_session") ?? "initial";
        var messages =
            store.ChatRows()
                .Where(r => r[11] == session)
                .Take(20)
                .Reverse()
                .Select(r => "나 · " + r[2] + "\r\n" + r[4] + "\r\n" + ChatState(r[8]) + " · " + (r[5] ?? ""));
        string text = String.Join("\r\n\r\n", messages);
        if (conversation.Text != text)
            conversation.Text = text;
    }
    private async void BeginChat(string[] retry)
    {
        if (talking != null)
            return;
        try
        {
            if (retry == null && (chatTask == null || String.IsNullOrWhiteSpace(chat.Text)))
                throw new ArgumentException("진행판에서 업무를 선택한 후 요청을 입력하세요.");
            if (MessageBox.Show(
                    this, "선택한 업무명과 마감일, 입력한 요청, 같은 업무의 최근 대화 2건을 구독 CLI로 보낼까요?",
                    "외부 AI 전송", MessageBoxButtons.YesNo, MessageBoxIcon.Question,
                    MessageBoxDefaultButton.Button2) != DialogResult.Yes)
                return;
            long id = retry == null ? store.StartChat(chatTask, chat.Text) : Int64.Parse(retry[0]);
            var rows = store.ChatRows();
            var r = rows.Single(x => x[0] == id.ToString());
            var previous = rows.Where(x => x[10] == r[10] && x[11] == r[11] && x[5] != null && Int64.Parse(x[0]) < id)
                               .Take(2)
                               .Reverse()
                               .Select(x => new { request = x[4].Substring(0, Math.Min(250, x[4].Length)),
                                                  answer = x[5].Substring(0, Math.Min(250, x[5].Length)) });
            var payload = new JavaScriptSerializer().Serialize(
                new { task = r[2], deadline = r[3], user_request = r[4],
                      today = TaskStore.CalendarDate(ScheduleClock.Today), recent = previous.ToArray() });
            talking = new CancellationTokenSource();
            chatTarget.Text = "분석 중 · " + r[2];
            chat.Clear();
            EngineRouting.RequireClaude(store);
            var proposal = await AiTaskClient.AnalyzeChatAsync(payload, talking.Token);
            if (IsDisposed || Disposing)
                return;
            store.SaveChat(id, proposal);
            OpenChatRow(store.ChatRows().Single(x => x[0] == r[0]));
        }
        catch (Exception error)
        {
            if (!IsDisposed && !Disposing)
                MessageBox.Show(this, error.Message, "AI 대화");
        }
        finally
        {
            if (talking != null)
            {
                talking.Dispose();
                talking = null;
            }
            if (!IsDisposed && !Disposing)
            {
                chatTarget.Text = chatTask == null ? "업무 선택" : chatTask.Title;
                RefreshViews();
            }
        }
    }
    private void OpenChatRow(string[] r)
    {
        if (r[8] == "pending")
        {
            BeginChat(r);
            return;
        }
        if (r[8] == "review")
        {
            string change = r[6] == "COMPLETE" ? "미완료 → 완료" : (r[3] ?? "기한 없음") + " → " + r[7];
            var answer = MessageBox.Show(this,
                                         r[2] + "\n" + change + "\n\n" + r[5] +
                                             "\n\n예 · 변경 적용   아니요 · 제안 제외   취소 · 나중에 확인",
                                         "업무 변경 확인", MessageBoxButtons.YesNoCancel, MessageBoxIcon.Question,
                                         MessageBoxDefaultButton.Button3);
            if (answer != DialogResult.Cancel)
                store.ReviewChat(Int64.Parse(r[0]), answer == DialogResult.Yes);
        }
        else
            MessageBox.Show(this, r[5], "AI 답변");
        RefreshViews();
    }
    private void UndoLastChat()
    {
        var last = store.ChatRows().FirstOrDefault(x => x[8] == "applied");
        if (last == null)
            return;
        if (MessageBox.Show(this, last[2] + " 변경을 되돌릴까요?", "실행 취소", MessageBoxButtons.YesNo) !=
            DialogResult.Yes)
            return;
        store.UndoChat(Int64.Parse(last[0]));
        RefreshViews();
    }
    private void DraftImport()
    {
        if (talking != null)
            return;
        using (var form = new Form { Text = "업무일지 이관 초안", Width = 660, Height = 390,
                                     StartPosition = FormStartPosition.CenterParent })
        {
            var input = new TextBox { Dock = DockStyle.Fill, Multiline = true, MaxLength = 8000,
                                      ScrollBars = ScrollBars.Vertical };
            var start = new Button { Dock = DockStyle.Bottom, Text = "붙여넣은 일지를 외부 AI로 전송",
                                     DialogResult = DialogResult.OK };
            form.Controls.Add(input);
            form.Controls.Add(start);
            if (form.ShowDialog(this) != DialogResult.OK || String.IsNullOrWhiteSpace(input.Text))
                return;
            long id = store.StartImportDraft(input.Text);
            ContinueImportDraft(store.ImportDrafts().Single(r => r[0] == id.ToString()));
        }
    }
    private async void ContinueImportDraft(string[] row)
    {
        if (talking != null)
            return;
        try
        {
            long id = Int64.Parse(row[0]);
            string draft = row[2];
            if (row[3] == "pending")
            {
                EngineRouting.RequireClaude(store);
                talking = new CancellationTokenSource();
                draft = await AiTaskClient.DraftHistoryAsync(row[1], talking.Token);
                if (IsDisposed || Disposing)
                    return;
                store.SaveImportDraft(id, draft);
            }
            Import(false, draft, id);
        }
        catch (Exception error)
        {
            if (!IsDisposed)
                MessageBox.Show(this, error.Message + "\n원문은 확인함에 저장했습니다.", "이관 초안");
        }
        finally
        {
            if (talking != null)
            {
                talking.Dispose();
                talking = null;
            }
            if (!IsDisposed && !Disposing)
                RefreshViews();
        }
    }
    protected override void Dispose(bool disposing)
    {
        if (disposing && talking != null)
            talking.Cancel();
        base.Dispose(disposing);
    }
}
}
