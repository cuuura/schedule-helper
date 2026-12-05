using System;
using System.Collections.Generic;
using System.Drawing;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace ScheduleHelperSample
{
    internal enum AiEngine { ClaudeCode, Codex }

    internal sealed partial class TaskStore
    {
        internal AiEngine ReadAiEngine()
        {
            string value = WorkspaceSetting("ai_engine");
            if (value == null || value == "claude-code") return AiEngine.ClaudeCode;
            if (value == "codex") return AiEngine.Codex;
            throw new InvalidOperationException("저장된 AI 엔진 선택을 읽지 못했습니다. 설정에서 엔진을 다시 선택하세요.");
        }

        internal void SetAiEngine(AiEngine engine)
        {
            if (engine != AiEngine.ClaudeCode && engine != AiEngine.Codex) throw new ArgumentOutOfRangeException("engine");
            SetWorkspaceSetting("ai_engine", engine == AiEngine.ClaudeCode ? "claude-code" : "codex");
        }
    }

    internal static class EngineRouting
    {
        internal static void RequireClaude(TaskStore store)
        {
            if (store.ReadAiEngine() != AiEngine.ClaudeCode)
                throw new InvalidOperationException(CodexTaskClient.IsolationMessage);
        }

        internal static Task<string> AnalyzeReceiptAsync(TaskStore store, string input, IEnumerable<AiAnalysisImage> images,
            CancellationToken token)
        {
            RequireClaude(store);
            return AiTaskClient.AnalyzeReceiptAsync(input, images, token);
        }
    }

    internal sealed class AiEngineSettings : Form
    {
        private readonly TaskStore store;
        private readonly ComboBox choice = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList, Dock = DockStyle.Top,
            AccessibleName = "구독 CLI 엔진" };
        private readonly Label status = new Label { AutoSize = true, MaximumSize = new Size(450, 0), Dock = DockStyle.Top };
        private readonly Button check = new Button { Text = "Codex 상태 확인", AutoSize = true };
        private CancellationTokenSource checking;

        internal AiEngineSettings(TaskStore store, Font font)
        {
            this.store = store;
            Font = font;
            Text = "AI 엔진 선택";
            StartPosition = FormStartPosition.CenterParent;
            ClientSize = new Size(480, 250);
            MinimumSize = new Size(420, 230);
            ShowInTaskbar = false;
            MinimizeBox = false;
            MaximizeBox = false;
            choice.Items.AddRange(new object[] { "Claude Code 구독", "Codex CLI 구독" });
            try { choice.SelectedIndex = (int)store.ReadAiEngine(); }
            catch (InvalidOperationException) { choice.SelectedIndex = -1; }

            var close = new Button { Text = "취소", AutoSize = true, DialogResult = DialogResult.Cancel };
            var save = new Button { Text = "선택 저장", AutoSize = true };
            var buttons = new FlowLayoutPanel { Dock = DockStyle.Bottom, AutoSize = true, FlowDirection = FlowDirection.RightToLeft };
            buttons.Controls.Add(close);
            buttons.Controls.Add(save);
            buttons.Controls.Add(check);
            var layout = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 1, RowCount = 4, Padding = new Padding(14) };
            layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            layout.Controls.Add(new Label { Text = "분석에 사용할 구독 CLI", AutoSize = true }, 0, 0);
            layout.Controls.Add(choice, 0, 1);
            layout.Controls.Add(status, 0, 2);
            layout.Controls.Add(buttons, 0, 3);
            Controls.Add(layout);
            CancelButton = close;
            AcceptButton = save;

            choice.SelectedIndexChanged += delegate { ResetStatus(); };
            check.Click += CheckCodex;
            save.Click += delegate
            {
                if (choice.SelectedIndex < 0) { status.Text = "엔진을 선택하세요."; return; }
                try { store.SetAiEngine((AiEngine)choice.SelectedIndex); DialogResult = DialogResult.OK; Close(); }
                catch (InvalidOperationException) { status.Text = "엔진 선택을 저장하지 못했습니다."; }
            };
            ResetStatus();
        }

        private void ResetStatus()
        {
            if (checking != null) checking.Cancel();
            bool codex = choice.SelectedIndex == (int)AiEngine.Codex;
            check.Enabled = codex && checking == null;
            status.Text = codex ? CodexTaskClient.IsolationMessage : choice.SelectedIndex == (int)AiEngine.ClaudeCode
                ? "Claude Code의 개인 구독 로그인과 실행 격리를 분석할 때 확인합니다."
                : "저장된 엔진 선택을 확인할 수 없습니다. 엔진을 선택하세요.";
        }

        private async void CheckCodex(object sender, EventArgs args)
        {
            if (checking != null) return;
            var attempt = new CancellationTokenSource();
            checking = attempt;
            check.Enabled = false;
            status.Text = "공식 Codex CLI와 ChatGPT 로그인 상태를 확인하고 있습니다.";
            try
            {
                var result = await CodexTaskClient.CheckStatusAsync(attempt.Token);
                if (!IsDisposed && !attempt.IsCancellationRequested)
                    status.Text = (result.Version == null ? "" : "Codex " + result.Version + " · ") + result.Message;
            }
            catch (OperationCanceledException) { }
            catch (Exception)
            {
                if (!IsDisposed && !attempt.IsCancellationRequested) status.Text = "Codex CLI 상태를 확인하지 못했습니다.";
            }
            finally
            {
                checking = null;
                attempt.Dispose();
                if (!IsDisposed) check.Enabled = choice.SelectedIndex == (int)AiEngine.Codex;
            }
        }

        protected override void OnFormClosed(FormClosedEventArgs args)
        {
            if (checking != null) checking.Cancel();
            base.OnFormClosed(args);
        }
    }
}
