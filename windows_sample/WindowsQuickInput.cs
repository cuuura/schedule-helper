using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Imaging;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Threading;
using System.Windows.Forms;
using FormsTimer = System.Windows.Forms.Timer;

namespace ScheduleHelperSample
{
    internal sealed partial class WindowsQuickInput : Form
    {
        private readonly TaskStore store;
        private readonly Action<int> onRegistered;
        private readonly VoiceInputController voice;
        private readonly TabControl tabs = new TabControl { Dock = DockStyle.Fill };
        private readonly TabPage quick = new TabPage("빠른 입력");
        private readonly TabPage inbox = new TabPage("미처리 자료함");
        private readonly TabPage confirmation = new TabPage("확인함");
        private readonly TabPage automaticHistory = new TabPage("자동 등록 기록");
        private readonly FlowLayoutPanel sources = new FlowLayoutPanel
        {
            Dock = DockStyle.Fill, AccessibleName = "저장된 원본", AutoScroll = true, WrapContents = false, Padding = new Padding(5)
        };
        private readonly TableLayoutPanel compose = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(12) };
        private readonly TableLayoutPanel results = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(12), Visible = false };
        private readonly TextBox memo = new TextBox { Dock = DockStyle.Fill, Multiline = true, ScrollBars = ScrollBars.Vertical, MaxLength = TaskStore.MaxAiMemoLength, AccessibleName = "추가 메모" };
        private readonly ListView proposals = new ListView { Dock = DockStyle.Fill, View = View.Details, CheckBoxes = true, FullRowSelect = true, MultiSelect = false, AccessibleName = "업무 제안" };
        private readonly ListView pending = new ListView { Dock = DockStyle.Fill, View = View.Details, FullRowSelect = true, MultiSelect = false, AccessibleName = "미처리 자료 목록" };
        private readonly ListView confirmations = new ListView { Dock = DockStyle.Fill, View = View.Details, FullRowSelect = true, MultiSelect = false, AccessibleName = "확인 대기 목록" };
        private readonly ListView registrations = new ListView { Dock = DockStyle.Fill, View = View.Details, FullRowSelect = true, MultiSelect = false, AccessibleName = "자동 등록 기록" };
        private readonly Label notice = new Label { AutoSize = true, Dock = DockStyle.Fill };
        private readonly Label engineNotice = new Label { AutoSize = true, Margin = new Padding(8, 6, 3, 3) };
        private readonly Label referenceNotice = new Label { AutoSize = true, Dock = DockStyle.Fill, UseMnemonic = false, Visible = false };
        private readonly Label resultNotice = new Label { AutoSize = true, Dock = DockStyle.Fill };
        private readonly Label inboxNotice = new Label { AutoSize = true, Dock = DockStyle.Fill };
        private readonly Label confirmationNotice = new Label { AutoSize = true, Dock = DockStyle.Fill };
        private readonly Label historyNotice = new Label { AutoSize = true, Dock = DockStyle.Fill };
        private readonly Button paste = new Button { Text = "붙여넣기", AutoSize = true };
        private readonly Button files = new Button { Text = "+ 파일", AutoSize = true };
        private readonly Button fresh = new Button { Text = "새 자료", AutoSize = true };
        private readonly Button resultFresh = new Button { Text = "새 자료", AutoSize = true };
        private readonly Button analyze = new Button { Text = "분석", AutoSize = true };
        private readonly Button cancel = new Button { Text = "분석 취소", AutoSize = true };
        private readonly Button dateReview = new Button { Text = "날짜 확인…", AutoSize = true };
        private readonly Button approve = new Button { Text = "선택 업무 등록…", AutoSize = true };
        private readonly Button manual = new Button { Text = "직접 업무 등록…", AutoSize = true };
        private readonly Button resultManual = new Button { Text = "직접 업무 등록…", AutoSize = true };
        private readonly Button defer = new Button { Text = "나중에 처리", AutoSize = true };
        private readonly Button resultDefer = new Button { Text = "나중에 처리", AutoSize = true };
        private readonly Button originals = new Button { Text = "원본 보기", AutoSize = true };
        private readonly Button showResults = new Button { Text = "제안 보기", AutoSize = true };
        private readonly Button reopen = new Button { Text = "열기", AutoSize = true };
        private readonly Button dismissReference = new Button { Text = "확인 후 제외…", AutoSize = true, Visible = false };
        private readonly Button dismiss = new Button { Text = "제외…", AutoSize = true };
        private readonly Button openConfirmation = new Button { Text = "선택한 제안 확인", AutoSize = true };
        private readonly Button showConfirmation = new Button { Text = "확인함", AutoSize = true };
        private readonly Button undo = new Button { Text = "실행 취소…", AutoSize = true };
        private readonly Button microphone = new Button { Text = "음성 입력", AutoSize = true, Visible = false };
        private readonly Button reviewSettings = new Button { Text = "등록 확인 방식…", AutoSize = true };
        private readonly FormsTimer memoTimer = new FormsTimer { Interval = 500 };
        private readonly Dictionary<int, DateTime?> dateDecisions = new Dictionary<int, DateTime?>();
        private AiRegistrationRequest request;
        private IReadOnlyList<AiAnalysisImage> images = new AiAnalysisImage[0];
        private CancellationTokenSource analysis;
        private bool restoring;
        private bool closed;
        private bool showingOriginals;

        internal WindowsQuickInput(TaskStore store, Font font, Action<int> onRegistered, VoiceInputController voice = null, Action openConversation = null)
        {
            this.store = store;
            this.onRegistered = onRegistered;
            this.voice = voice;
            Text = "빠른 입력 · 스케쥴 헬퍼";
            Font = font;
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(715, 565);
            MinimumSize = new Size(620, 465);
            StartPosition = FormStartPosition.CenterParent;
            ShowInTaskbar = false;
            tabs.TabPages.Add(quick);
            tabs.TabPages.Add(inbox);
            tabs.TabPages.Add(confirmation);
            tabs.TabPages.Add(automaticHistory);
            Controls.Add(tabs);
            BuildQuickPage();
            BuildInbox();
            BuildReviewPages();

            paste.Click += delegate { PasteSource(); };
            if(openConversation!=null)
            {
                var shared=new Button{Text="AI 대화",AutoSize=true};
                shared.Click+=delegate { openConversation(); };
                ((FlowLayoutPanel)showResults.Parent).Controls.Add(shared);
            }
            files.Click += AddFiles;
            linkOriginal.Click+=delegate{ RunUi(ReviewDocumentLinks); };
            linkResult.Click+=delegate{ RunUi(ReviewDocumentLinks); };
            fresh.Click += delegate { StartFresh(); };
            resultFresh.Click += delegate { StartFresh(); };
            analyze.Click += Analyze;
            cancel.Click += delegate
            {
                if (analysis != null)
                    analysis.Cancel();
                UpdateButtons();
            };
            dateReview.Click += ReviewDate;
            approve.Click += Approve;
            manual.Click += RegisterManually;
            resultManual.Click += RegisterManually;
            defer.Click += delegate { OpenInbox(); };
            resultDefer.Click += delegate { OpenInbox(); };
            originals.Click += delegate { showingOriginals = true; UpdateButtons(); };
            showResults.Click += delegate { showingOriginals = false; UpdateButtons(); };
            reopen.Click += Reopen;
            pending.DoubleClick += Reopen;
            dismiss.Click += Dismiss;
            dismissReference.Click += delegate { if (request != null) DismissSavedRequest(request.Id); };
            openConfirmation.Click += OpenSelectedConfirmation;
            confirmations.DoubleClick += OpenSelectedConfirmation;
            showConfirmation.Click += delegate { ShowConfirmationInbox(); };
            undo.Click += UndoAutomaticRegistration;
            reviewSettings.Click += ChangeReviewMode;
            microphone.Click += delegate { if (voice != null) voice.ToggleButton(); };
            if (voice != null)
                voice.StateChanged += VoiceStateChanged;
            proposals.SelectedIndexChanged += delegate { UpdateButtons(); };
            proposals.ItemChecked += delegate { UpdateButtons(); };
            pending.SelectedIndexChanged += delegate { UpdateButtons(); };
            confirmations.SelectedIndexChanged += delegate { UpdateButtons(); };
            registrations.SelectedIndexChanged += delegate { UpdateButtons(); };
            tabs.SelectedIndexChanged += delegate
            {
                if (tabs.SelectedTab != quick)
                    RunUi(delegate { SaveMemo(); RefreshInbox(); });
            };
            memo.TextChanged += delegate
            {
                if (!restoring && request != null && !request.IsReady)
                {
                    memoTimer.Stop();
                    memoTimer.Start();
                }
            };
            memoTimer.Tick += delegate { RunUi(SaveMemo); };
            RefreshSourceCards();
            RefreshInbox();
            UpdateButtons();
            Shown += delegate { ActivateCapture(); };
            Activated += delegate { UpdateButtons(); };
        }

        private void BuildQuickPage()
        {
            var heading = new Label { Text = "Ctrl+V로 붙여넣기", AutoSize = true, Margin = new Padding(3, 6, 3, 7) };
            compose.ColumnCount = 1;
            compose.RowCount = 8;
            compose.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100F));
            compose.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            compose.RowStyles.Add(new RowStyle(SizeType.Absolute, 145F));
            compose.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            compose.RowStyles.Add(new RowStyle(SizeType.Absolute, 70F));
            compose.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            compose.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            compose.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            compose.RowStyles.Add(new RowStyle(SizeType.Percent, 100F));
            compose.Controls.Add(heading, 0, 0);
            sources.BackColor = Color.FromArgb(243, 246, 251);
            compose.Controls.Add(sources, 0, 1);
            compose.Controls.Add(new Label { Text = "추가 메모 (선택)", AutoSize = true }, 0, 2);
            compose.Controls.Add(memo, 0, 3);
            var transmission = Buttons(microphone, analyze, cancel);
            transmission.Controls.Add(engineNotice);
            compose.Controls.Add(transmission, 0, 4);
            compose.Controls.Add(notice, 0, 5);
            compose.Controls.Add(Buttons(paste, fresh, defer, manual, linkOriginal, showResults, reviewSettings), 0, 6);

            results.ColumnCount = 1;
            results.RowCount = 5;
            results.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100F));
            results.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            results.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            results.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            results.RowStyles.Add(new RowStyle(SizeType.Percent, 100F));
            results.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            results.Controls.Add(new Label { Text = "분석 결과", AutoSize = true, Margin = new Padding(3, 6, 3, 7) }, 0, 0);
            results.Controls.Add(resultNotice, 0, 1);
            results.Controls.Add(referenceNotice, 0, 2);
            results.SizeChanged += delegate
            {
                referenceNotice.MaximumSize = new Size(Math.Max(1, results.ClientSize.Width - results.Padding.Horizontal), 0);
            };
            proposals.Columns.Add("업무 제안", 310);
            proposals.Columns.Add("날짜", 120);
            proposals.Columns.Add("근거", 235);
            results.Controls.Add(proposals, 0, 3);
            results.Controls.Add(Buttons(approve, linkResult, dateReview, originals, dismissReference, resultManual, resultDefer, resultFresh, showConfirmation), 0, 4);
            quick.Controls.Add(compose);
            quick.Controls.Add(results);
        }

        private void BuildInbox()
        {
            var layout = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(10), ColumnCount = 1, RowCount = 3 };
            layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100F));
            layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100F));
            layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            pending.Columns.Add("자료", 300);
            pending.Columns.Add("첨부", 100);
            pending.Columns.Add("저장 시각", 150);
            pending.Columns.Add("상태", 100);
            layout.Controls.Add(inboxNotice, 0, 0);
            layout.Controls.Add(pending, 0, 1);
            layout.Controls.Add(Buttons(reopen, dismiss), 0, 2);
            inbox.Controls.Add(layout);
        }

        private void BuildReviewPages()
        {
            confirmations.Columns.Add("확인할 업무", 270);
            confirmations.Columns.Add("날짜", 155);
            confirmations.Columns.Add("근거", 240);
            AddListPage(confirmation, confirmationNotice, confirmations, openConfirmation);
            registrations.Columns.Add("자료", 135);
            registrations.Columns.Add("등록 시각", 170);
            registrations.Columns.Add("업무", 85);
            registrations.Columns.Add("상태", 140);
            AddListPage(automaticHistory, historyNotice, registrations, undo);
        }

        private static void AddListPage(TabPage page, Label message, ListView list, Button action)
        {
            var layout = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(10), ColumnCount = 1, RowCount = 3 };
            layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100F));
            layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100F));
            layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            layout.Controls.Add(message, 0, 0);
            layout.Controls.Add(list, 0, 1);
            layout.Controls.Add(Buttons(action), 0, 2);
            page.Controls.Add(layout);
        }

        private void ChangeReviewMode(object sender, EventArgs args)
        {
            RunUi(delegate
            {
                using (var dialog = CreateDialog("AI 등록 확인 방식", 550, 195))
                {
                    var choices = new ComboBox { Dock = DockStyle.Top, DropDownStyle = ComboBoxStyle.DropDownList,
                        AccessibleName = "AI 등록 확인 방식" };
                    choices.Items.AddRange(new object[] { "항상 확인", "중요한 것만 확인", "자동 처리" });
                    choices.SelectedIndex = (int)store.ReadAiReviewMode();
                    var details = new Label { Dock = DockStyle.Fill, AutoSize = false, Padding = new Padding(0, 8, 0, 0) };
                    Action explain = delegate
                    {
                        if (choices.SelectedIndex == 0)
                            details.Text = "모든 제안을 확인한 뒤 직접 등록합니다.";
                        else if (choices.SelectedIndex == 1)
                            details.Text = "저장된 원문에서 업무명과 같은 줄에 명시된 날짜를 확인한 경우 자동 등록합니다. 나머지 제안은 확인함에 남습니다.";
                        else
                            details.Text = "원문으로 업무명과 마감일을 확인할 수 있는 제안과, 명시된 날짜 없이 이름만 확인되는 제안을 자동 등록합니다. 추정하거나 읽기 어려운 기한과 이미지에서만 읽은 제안은 확인함에 남습니다.";
                    };
                    choices.SelectedIndexChanged += delegate { explain(); };
                    explain();
                    var save = new Button { Text = "저장", AutoSize = true, DialogResult = DialogResult.OK };
                    var cancelChoice = new Button { Text = "취소", AutoSize = true, DialogResult = DialogResult.Cancel };
                    var buttons = Buttons(save, cancelChoice);
                    buttons.Dock = DockStyle.Bottom;
                    var area = new Panel { Dock = DockStyle.Fill, Padding = new Padding(12) };
                    area.Controls.Add(details);
                    area.Controls.Add(choices);
                    area.Controls.Add(buttons);
                    dialog.Controls.Add(area);
                    dialog.AcceptButton = save;
                    dialog.CancelButton = cancelChoice;
                    if (dialog.ShowDialog(this) == DialogResult.OK)
                    {
                        store.SetAiReviewMode((AiReviewMode)choices.SelectedIndex);
                        ShowNotice("다음 분석부터 " + choices.SelectedItem + " 방식이 적용됩니다.");
                    }
                }
            });
        }

        private static FlowLayoutPanel Buttons(params Control[] controls)
        {
            var panel = new FlowLayoutPanel { AutoSize = true, Dock = DockStyle.Fill, WrapContents = true };
            panel.Controls.AddRange(controls);
            return panel;
        }

        internal void ActivateCapture()
        {
            tabs.SelectedTab = quick;
            Activate();
            if (paste.Enabled && compose.Visible)
                paste.Focus();
        }

        internal void OpenSavedRequest(long id)
        {
            RunUi(delegate
            {
                if (analysis != null)
                    throw new InvalidOperationException("진행 중인 분석이 끝난 뒤 다른 자료를 여세요.");
                SaveMemo();
                LoadRequest(id);
                tabs.SelectedTab = quick;
                Activate();
            });
        }

        internal void ShowConfirmationInbox()
        {
            RunUi(delegate
            {
                SaveMemo();
                RefreshInbox();
                tabs.SelectedTab = confirmation;
                Activate();
            });
        }

        internal void ShowPendingInbox()
        {
            OpenInbox();
            Activate();
        }

        internal void AppendVoiceText(string text)
        {
            if (String.IsNullOrWhiteSpace(text))
                return;
            RunUi(delegate
            {
                if (analysis != null)
                {
                    store.CreateAiRequest(text);
                    RefreshInbox();
                    ShowNotice("음성 내용을 새 자료로 저장했습니다.");
                    return;
                }
                if (request == null || request.IsReady)
                {
                    SaveMemo();
                    LoadRequest(store.CreateAiRequest(text));
                }
                else
                {
                    string combined = memo.Text.Length == 0 ? text : memo.Text + Environment.NewLine + text;
                    if (combined.Length > TaskStore.MaxAiMemoLength)
                        throw new InvalidOperationException("메모가 2,000자를 넘습니다. 음성 내용을 나눠 입력하세요.");
                    memo.Text = combined;
                    SaveMemo();
                }
                tabs.SelectedTab = quick;
                RefreshInbox();
                ShowNotice("음성 내용을 저장했습니다.");
            });
        }

        private void VoiceStateChanged()
        {
            if (IsDisposed || closed)
                return;
            if (InvokeRequired)
            {
                BeginInvoke(new Action(VoiceStateChanged));
                return;
            }
            UpdateButtons();
            if (voice != null && !String.IsNullOrWhiteSpace(voice.StatusText))
                ShowNotice(voice.StatusText);
        }

        private void StartFresh()
        {
            RunUi(delegate { SaveMemo(); LoadRequest(null); });
        }

        protected override bool ProcessCmdKey(ref Message message, Keys keys)
        {
            if (keys == (Keys.Control | Keys.V) && tabs.SelectedTab == quick && !memo.Focused)
            {
                PasteSource();
                return true;
            }
            return base.ProcessCmdKey(ref message, keys);
        }

        private async void PasteSource()
        {
            if (!CanEditSource())
                return;
            try
            {
                if (Clipboard.ContainsImage())
                {
                    using (Image picture = Clipboard.GetImage())
                    using (var encoded = new MemoryStream())
                    {
                        if (picture == null || (long)picture.Width * picture.Height > 25000000)
                            throw new InvalidOperationException("캡처 크기를 줄여 다시 붙여넣으세요.");
                        picture.Save(encoded, ImageFormat.Png);
                        AppendSource("", new[] { new AiAnalysisImage("image/png", encoded.ToArray()) });
                    }
                }
                else if (Clipboard.ContainsFileDropList())
                {
                    await AddSourceFilesAsync(Clipboard.GetFileDropList().Cast<string>().ToArray());
                }
                else if (Clipboard.ContainsText())
                {
                    string text = Clipboard.GetText();
                    if (string.IsNullOrWhiteSpace(text))
                        throw new InvalidOperationException("붙여넣을 텍스트가 없습니다.");
                    AppendSource(text, new AiAnalysisImage[0]);
                }
                else
                {
                    ShowNotice("붙여넣을 이미지, 문서 또는 텍스트가 없습니다.", true);
                }
            }
            catch (Exception error) { if (!closed) ShowNotice(error.Message, true); }
        }

        private async void AddFiles(object sender, EventArgs args)
        {
            using (var dialog = new OpenFileDialog
            {
                Title = "원본 문서 또는 캡처 추가",
                Filter = "지원 파일 (*.hwpx;*.docx;*.xlsx;*.pdf;*.hwp;*.txt;*.tsv;*.png;*.jpg;*.jpeg)|*.hwpx;*.docx;*.xlsx;*.pdf;*.hwp;*.txt;*.tsv;*.png;*.jpg;*.jpeg",
                CheckFileExists = true, Multiselect = true, RestoreDirectory = true
            })
            {
                if (dialog.ShowDialog(this) == DialogResult.OK)
                {
                    try { await AddSourceFilesAsync(dialog.FileNames); }
                    catch (Exception error) { if (!closed) ShowNotice(error.Message, true); }
                }
            }
        }

        private static AiAnalysisImage[] ReadImages(string[] paths)
        {
            var result = new List<AiAnalysisImage>();
            foreach (string path in paths)
            {
                using (var file = File.Open(path, FileMode.Open, FileAccess.Read, FileShare.Read))
                {
                    if (file.Length == 0 || file.Length > TaskStore.MaxAiImageBytes)
                        throw new InvalidOperationException("이미지는 장당 5MB 이하여야 합니다.");
                    var bytes = new byte[(int)file.Length];
                    int offset = 0;
                    while (offset < bytes.Length)
                    {
                        int read = file.Read(bytes, offset, bytes.Length - offset);
                        if (read == 0)
                            throw new IOException("이미지를 끝까지 읽지 못했습니다.");
                        offset += read;
                    }
                    string type = ImageType(bytes);
                    using (var encoded = new MemoryStream(bytes, false))
                    using (Image picture = Image.FromStream(encoded, false, true))
                    {
                        if ((long)picture.Width * picture.Height > 25000000)
                            throw new InvalidOperationException("이미지 크기를 줄여 다시 추가하세요.");
                    }
                    result.Add(new AiAnalysisImage(type, bytes));
                }
            }
            return result.ToArray();
        }

        private static string ImageType(byte[] data)
        {
            if (data.Length >= 8 && data[0] == 0x89 && data[1] == 0x50 && data[2] == 0x4e && data[3] == 0x47)
                return "image/png";
            if (data.Length >= 3 && data[0] == 0xff && data[1] == 0xd8 && data[2] == 0xff)
                return "image/jpeg";
            throw new InvalidOperationException("PNG 또는 JPEG 이미지를 선택하세요.");
        }

        private void AppendSource(string text, IEnumerable<AiAnalysisImage> attachments)
        {
            if (!CanEditSource())
                return;
            SaveMemo();
            long id;
            if (request == null)
            {
                id = store.CreateAiRequest(text, attachments, memo: memo.Text);
            }
            else
            {
                id = request.Id;
                if (!store.AppendAiRequestInput(id, text, attachments))
                    throw new InvalidOperationException("자료 상태가 변경되었습니다. 자료함에서 다시 여세요.");
            }
            LoadRequest(id);
            RefreshInbox();
            ShowNotice("원본을 자료함에 저장했습니다.");
        }

        private void SaveMemo()
        {
            memoTimer.Stop();
            if (request == null || request.IsReady || memo.Text == request.Memo)
                return;
            if (!store.SaveAiRequestMemo(request.Id, memo.Text))
                throw new InvalidOperationException("메모를 저장하지 못했습니다. 자료함에서 원본을 다시 여세요.");
            request = ReadRequest(request.Id);
        }

        private AiRegistrationRequest ReadRequest(long id)
        {
            AiRegistrationRequest saved = store.ListPendingAiRequests().FirstOrDefault(item => item.Id == id);
            if (saved == null)
                throw new InvalidOperationException("이 자료는 이미 처리되었습니다.");
            return saved;
        }

        private void LoadRequest(long? id)
        {
            request = id.HasValue ? ReadRequest(id.Value) : null;
            images = request == null ? new AiAnalysisImage[0] : store.ReadAiRequestImages(request.Id, request.Revision);
            documents = request == null || request.DocumentCount == 0 ? new ImportedDocument[0] :
                store.ReadAiRequestDocuments(request.Id, request.Revision, includeData: false);
            restoring = true;
            try { memo.Text = request == null ? "" : request.Memo; }
            finally { restoring = false; }
            showingOriginals = false;
            RefreshSourceCards();
            dateDecisions.Clear();
            proposals.Items.Clear();
            string referenceReason = request != null && request.IsReady ? store.ReadAiReferenceReason(request.Id) : null;
            referenceNotice.Text = referenceReason == null ? "" : "참고용 · 처리할 업무 없음 — " + referenceReason;
            referenceNotice.Visible = dismissReference.Visible = referenceReason != null;
            if (request != null && request.IsReady)
            {
                for (int index = 0; index < request.Proposals.Count; index++)
                {
                    AiTaskProposal proposal = request.Proposals[index];
                    if (proposal.IsApproved)
                        continue;
                    var row = new ListViewItem(proposal.Title) { Tag = index };
                    row.SubItems.Add(DateText(proposal, index));
                    row.SubItems.Add(proposal.DateEvidence ?? "");
                    proposals.Items.Add(row);
                }
            }
            UpdateButtons();
            ShowNotice("");
        }

        private void RefreshSourceCards()
        {
            ClearSourceCards();
            if (request != null && request.Input.Length > 0)
            {
                var textCard = SourceCard("본문 텍스트");
                textCard.Click += delegate { PreviewOriginal(null); };
                sources.Controls.Add(textCard);
            }
            AddDocumentCards();
            for (int index = 0; index < images.Count; index++)
            {
                AiAnalysisImage image = images[index];
                var card = SourceCard("캡처 " + (index + 1).ToString(CultureInfo.InvariantCulture));
                card.Image = ReadThumbnail(image, 108, 71);
                card.Click += delegate { PreviewOriginal(image); };
                sources.Controls.Add(card);
            }
            files.Size = new Size(108, 101);
            files.AutoSize = false;
            files.FlatStyle = FlatStyle.Flat;
            files.BackColor = Color.White;
            sources.Controls.Add(files);
            sources.Controls.SetChildIndex(files, sources.Controls.Count - 1);
        }

        private static Button SourceCard(string label)
        {
            return new Button
            {
                Text = label, Size = new Size(120, 101), BackColor = Color.White, FlatStyle = FlatStyle.Flat,
                TextImageRelation = TextImageRelation.ImageAboveText, AccessibleName = label
            };
        }

        private void ClearSourceCards()
        {
            foreach (Button card in sources.Controls.OfType<Button>().Where(item => item != files).ToArray())
            {
                Image thumbnail = card.Image;
                card.Image = null;
                card.Dispose();
                if (thumbnail != null)
                    thumbnail.Dispose();
            }
        }

        private static Bitmap ReadThumbnail(AiAnalysisImage source, int maxWidth, int maxHeight)
        {
            using (var buffer = new MemoryStream(source.Data, false))
            using (Image image = Image.FromStream(buffer))
            {
                double scale = Math.Min(1.0, Math.Min((double)maxWidth / image.Width, (double)maxHeight / image.Height));
                return new Bitmap(image, Math.Max(1, (int)(image.Width * scale)), Math.Max(1, (int)(image.Height * scale)));
            }
        }

        private void PreviewOriginal(AiAnalysisImage image)
        {
            RunUi(delegate
            {
                using (var dialog = CreateDialog("저장된 원본", 640, 490))
                {
                    if (image == null)
                    {
                        dialog.Controls.Add(new TextBox
                        {
                            Text = request.Input, Dock = DockStyle.Fill, ReadOnly = true, Multiline = true,
                            ScrollBars = ScrollBars.Vertical, AccessibleName = "원본 텍스트"
                        });
                        dialog.ShowDialog(this);
                    }
                    else
                    {
                        using (Bitmap thumbnail = ReadThumbnail(image, 1200, 1000))
                        {
                            dialog.Controls.Add(new PictureBox
                            {
                                Image = thumbnail, Dock = DockStyle.Fill, SizeMode = PictureBoxSizeMode.Zoom,
                                AccessibleName = "원본 이미지 미리보기"
                            });
                            dialog.ShowDialog(this);
                        }
                    }
                }
            });
        }

        private async void Analyze(object sender, EventArgs args)
        {
            if (!CanEditSource() || request == null)
                return;
            AiRegistrationRequest submitted;
            try
            {
                SaveMemo();
                submitted = ReadRequest(request.Id);
            }
            catch (Exception error)
            {
                ShowNotice(error.Message, true);
                return;
            }

            var attempt = new CancellationTokenSource();
            analysis = attempt;
            UpdateButtons();
            RunUi(RefreshInbox);
            string errorText = null;
            bool markFailed = false;
            bool savedReceipt = false;
            int automaticallyRegistered = 0;
            try
            {
                AiReceiptReplay replay = store.ReplayAiReceipt(submitted.Id, submitted.Revision);
                if (replay == AiReceiptReplay.Missing)
                {
                    EngineRouting.RequireClaude(store);
                    var submittedImages = store.ReadAiRequestImages(submitted.Id, submitted.Revision);
                    string input = BuildAnalysisInput(submitted, submittedImages.Count);
                    if (input.Length > AiTaskClient.MaxInputLength)
                        throw new InvalidOperationException("본문과 메모가 분석 한도를 초과합니다. 메모를 줄이거나 원본을 나눠 주세요.");
                    AiReviewMode mode = store.ReadAiReviewMode();
                    ShowNotice("Claude Code 분석 중…");
                    string response = await EngineRouting.AnalyzeReceiptAsync(store, input, submittedImages, attempt.Token);
                    attempt.Token.ThrowIfCancellationRequested();
                    if (closed || IsDisposed) return;
                    savedReceipt = store.SaveAiReceipt(submitted.Id, submitted.Revision, response, mode);
                    if (!savedReceipt)
                        throw new InvalidOperationException("자료가 바뀌어서 응답을 저장하지 못했습니다. 원본을 확인하세요.");
                    replay = store.ReplayAiReceipt(submitted.Id, submitted.Revision);
                }
                if (replay == AiReceiptReplay.Applied)
                {
                    try { automaticallyRegistered = store.ApplyAiReviewPolicy(submitted.Id); }
                    catch (Exception)
                    {
                        errorText = "제안은 저장됐습니다. 자동 등록을 완료하지 못했습니다.";
                    }
                }
                else if (replay == AiReceiptReplay.Rejected)
                {
                    errorText = "Claude Code 응답 형식이 올바르지 않습니다. 원본은 자료함에 남아 있습니다.";
                }
                else
                {
                    errorText = "자료가 바뀌어서 응답을 반영하지 못했습니다. 원본을 확인하세요.";
                }
            }
            catch (OperationCanceledException)
            {
                errorText = "분석을 취소했습니다. 원본은 자료함에 남아 있습니다.";
            }
            catch (TimeoutException)
            {
                markFailed = true;
                errorText = "Claude Code 응답 시간이 초과되었습니다. 자료함에서 다시 분석할 수 있습니다.";
            }
            catch (FormatException)
            {
                markFailed = true;
                errorText = "Claude Code 응답 형식이 올바르지 않습니다. 원본은 자료함에 남아 있습니다.";
            }
            catch (InvalidOperationException error)
            {
                markFailed = true;
                errorText = error.Message;
            }
            catch (Exception)
            {
                markFailed = !savedReceipt;
                errorText = savedReceipt ? "응답은 저장됐습니다. 다시 분석을 누르면 저장된 응답부터 확인합니다." :
                    "Claude Code 분석에 실패했습니다. 원본은 자료함에 남아 있습니다.";
            }
            finally
            {
                analysis = null;
                attempt.Dispose();
            }

            if (closed || IsDisposed)
                return;
            RunUi(delegate
            {
                if (markFailed)
                    store.MarkAiAnalysisFailed(submitted.Id, submitted.Revision);
                bool remains = store.ListPendingAiRequests().Any(item => item.Id == submitted.Id);
                LoadRequest(remains ? submitted.Id : (long?)null);
                RefreshInbox();
                if (errorText != null)
                    ShowNotice(errorText, true);
                else if (automaticallyRegistered > 0)
                {
                    onRegistered(automaticallyRegistered);
                    ShowNotice("업무 " + automaticallyRegistered + "건을 자동 등록했습니다. " +
                        (remains ? "남은 제안은 확인함에서 검토하세요. " : "") + "자동 등록 기록에서 실행 취소할 수 있습니다.");
                    if (!remains)
                        tabs.SelectedTab = automaticHistory;
                    SelectAutomaticHistory(submitted.Id);
                }
                else
                    ShowNotice(store.ReadAiReferenceReason(submitted.Id) != null ? "" : proposals.Items.Count == 0
                        ? "읽어 낸 업무 제안이 없습니다." : "제안을 검토하고 등록할 업무를 선택하세요.");
            });
            UpdateButtons();
        }

        private string DateText(AiTaskProposal proposal, int index)
        {
            DateTime? confirmed;
            if (dateDecisions.TryGetValue(index, out confirmed))
                return confirmed.HasValue ? DateString(confirmed.Value) + " · 확인" : "기한 없음 · 확인";
            if (proposal.DateStatus == AiDateStatus.Unreadable)
                return "판독 불가";
            if (proposal.DateStatus == AiDateStatus.Inferred)
                return (proposal.DueDate.HasValue ? DateString(proposal.DueDate.Value) + " · " : "") + "추정";
            if (proposal.DateStatus == AiDateStatus.Explicit && proposal.DueDate.HasValue)
                return DateString(proposal.DueDate.Value) + " · 원문";
            return "기한 없음";
        }

        private void ReviewDate(object sender, EventArgs args)
        {
            if (request == null || proposals.SelectedItems.Count != 1)
                return;
            var row = proposals.SelectedItems[0];
            int index = (int)row.Tag;
            AiTaskProposal proposal = request.Proposals[index];
            DateTime? previous;
            if (!dateDecisions.TryGetValue(index, out previous))
                previous = proposal.DueDate;
            string title = proposal.Title;
            DateTime? date;
            string note = "날짜 · " + DateText(proposal, index) + "\n" + (proposal.DateEvidence ?? "");
            if (!ReviewSingleTask("날짜 확인", note, ref title, previous, false, out date))
                return;
            dateDecisions[index] = date;
            row.SubItems[1].Text = DateText(proposal, index);
        }

        private void Approve(object sender, EventArgs args)
        {
            if (request == null || !request.IsReady || analysis != null)
                return;
            int[] selected = proposals.CheckedItems.Cast<ListViewItem>().Select(item => (int)item.Tag).ToArray();
            if (selected.Length == 0)
                return;
            foreach (int index in selected)
            {
                AiDateStatus dateStatus = request.Proposals[index].DateStatus;
                if ((dateStatus == AiDateStatus.Inferred || dateStatus == AiDateStatus.Unreadable) && !dateDecisions.ContainsKey(index))
                {
                    ListViewItem row = proposals.Items.Cast<ListViewItem>().First(item => (int)item.Tag == index);
                    row.Selected = true;
                    row.EnsureVisible();
                    ShowNotice("강조된 제안에서 날짜를 확인하거나 기한 없음을 선택하세요.", true);
                    return;
                }
            }

            string summary = string.Join(Environment.NewLine, selected.Select(index => request.Proposals[index].Title
                + " · " + DateText(request.Proposals[index], index)));
            if (!ConfirmSelected(summary))
                return;
            RunUi(delegate
            {
                var confirmed = selected.Where(index => dateDecisions.ContainsKey(index)).ToDictionary(index => index, index => dateDecisions[index]);
                int count = store.ApproveAiRequest(request.Id, selected, confirmed);
                OnRegistrationCompleted(count);
            });
        }

        private void RegisterManually(object sender, EventArgs args)
        {
            if (!CanRegisterManually())
                return;
            long requestId = request.Id;
            int? selected = proposals.SelectedItems.Count == 1 ? (int)proposals.SelectedItems[0].Tag : (int?)null;
            AiTaskProposal proposal = selected.HasValue ? request.Proposals[selected.Value] : null;
            string title = proposal == null ? "" : proposal.Title;
            DateTime? date;
            DateTime? proposedDate = proposal != null && proposal.DateStatus == AiDateStatus.Explicit ? proposal.DueDate : null;
            DateTime? confirmed;
            if (selected.HasValue && dateDecisions.TryGetValue(selected.Value, out confirmed))
                proposedDate = confirmed;
            if (!ReviewSingleTask("직접 업무 등록", "업무 제목과 마감일을 확인하세요.", ref title, proposedDate, true, out date))
                return;
            RunUi(delegate { OnRegistrationCompleted(store.RegisterAiRequestManually(requestId, title, date, selected) ? 1 : 0); });
        }

        private void OnRegistrationCompleted(int count)
        {
            long current = request.Id;
            if (count > 0)
                onRegistered(count);
            bool remains = store.ListPendingAiRequests().Any(item => item.Id == current);
            LoadRequest(remains ? current : (long?)null);
            RefreshInbox();
            if (count > 0)
                ShowNotice("업무 " + count + "건을 등록했습니다." + (remains ? " 남은 제안은 자료함에 보관했습니다." : ""));
            else
                ShowNotice("이 자료는 이미 처리되었습니다.");
        }

        private bool ReviewSingleTask(string caption, string note, ref string title, DateTime? existing, bool manualEntry, out DateTime? date)
        {
            date = null;
            using (var dialog = CreateDialog(caption, 475, 210))
            {
                var layout = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(10), ColumnCount = 1, RowCount = 5 };
                var info = new Label { Text = note, AutoSize = true, MaximumSize = new Size(445, 55) };
                var name = new TextBox { Text = title, ReadOnly = !manualEntry, Dock = DockStyle.Fill, AccessibleName = "업무 제목" };
                var hasDate = new CheckBox { Text = "마감일 사용", Checked = existing.HasValue, AutoSize = true };
                var picker = new DateTimePicker
                {
                    Format = DateTimePickerFormat.Custom, CustomFormat = "yyyy-MM-dd", Enabled = hasDate.Checked,
                    Value = existing.HasValue && existing.Value >= DateTimePicker.MinimumDateTime && existing.Value <= DateTimePicker.MaximumDateTime
                        ? existing.Value : ScheduleClock.Today, AccessibleName = "마감일"
                };
                bool dateChanged = false;
                picker.ValueChanged += delegate { dateChanged = true; };
                hasDate.CheckedChanged += delegate { picker.Enabled = hasDate.Checked; };
                var hint = new Label { AutoSize = true, ForeColor = Color.Maroon };
                var cancelEdit = new Button { Text = "취소", AutoSize = true, DialogResult = DialogResult.Cancel };
                var confirm = new Button { Text = manualEntry ? "등록" : "확인", AutoSize = true };
                confirm.Click += delegate
                {
                    if (manualEntry && string.IsNullOrWhiteSpace(name.Text))
                    {
                        hint.Text = "업무 제목을 입력하세요.";
                        return;
                    }
                    dialog.DialogResult = DialogResult.OK;
                };
                layout.Controls.Add(info, 0, 0);
                layout.Controls.Add(name, 0, 1);
                layout.Controls.Add(Buttons(hasDate, picker), 0, 2);
                layout.Controls.Add(hint, 0, 3);
                layout.Controls.Add(Buttons(confirm, cancelEdit), 0, 4);
                dialog.Controls.Add(layout);
                dialog.CancelButton = cancelEdit;
                if (dialog.ShowDialog(this) != DialogResult.OK)
                    return false;
                title = name.Text.Trim();
                date = hasDate.Checked ? (!dateChanged && existing.HasValue ? existing.Value : picker.Value.Date) : (DateTime?)null;
                return true;
            }
        }

        private bool ConfirmSelected(string titles)
        {
            using (var dialog = CreateDialog("선택 업무 등록 확인", 525, 285))
            {
                var list = new TextBox
                {
                    Text = titles, Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Vertical,
                    Dock = DockStyle.Fill, AccessibleName = "등록할 업무와 마감일"
                };
                var cancelApprove = new Button { Text = "취소", AutoSize = true, DialogResult = DialogResult.Cancel };
                var confirm = new Button { Text = "등록", AutoSize = true, DialogResult = DialogResult.Yes };
                FlowLayoutPanel actions = Buttons(confirm, cancelApprove);
                actions.Dock = DockStyle.Bottom;
                dialog.Controls.Add(list);
                dialog.Controls.Add(actions);
                dialog.CancelButton = cancelApprove;
                dialog.Shown += delegate { cancelApprove.Focus(); };
                return dialog.ShowDialog(this) == DialogResult.Yes;
            }
        }

        private Form CreateDialog(string title, int width, int height)
        {
            return new Form
            {
                Text = title, Font = Font, ClientSize = new Size(width, height), StartPosition = FormStartPosition.CenterParent,
                ShowInTaskbar = false, AutoScaleMode = AutoScaleMode.Dpi
            };
        }

        private void OpenInbox()
        {
            RunUi(delegate
            {
                SaveMemo();
                RefreshInbox();
                tabs.SelectedTab = inbox;
            });
        }

        private void RefreshInbox()
        {
            long? selected = pending.SelectedItems.Count == 1 ? (long?)pending.SelectedItems[0].Tag : null;
            IReadOnlyList<AiRegistrationRequest> records = store.ListPendingAiRequests();
            pending.BeginUpdate();
            try
            {
                pending.Items.Clear();
                foreach (AiRegistrationRequest item in records)
                {
                    string firstLine = item.Input.Replace('\n', ' ').Replace('\r', ' ').Trim();
                    if (firstLine.Length > 54)
                        firstLine = firstLine.Substring(0, 54) + "…";
                    string kind = item.DocumentCount == 0 ? "캡처 자료" : "첨부 문서";
                    var row = new ListViewItem("#" + item.Id + " · " + (firstLine.Length == 0 ? kind : firstLine)) { Tag = item.Id };
                    row.SubItems.Add(item.ImageCount + "장" + (item.DocumentCount > 0 ? " · 문서 " + item.DocumentCount + "개" : ""));
                    row.SubItems.Add(item.CreatedUtc.HasValue ? item.CreatedUtc.Value.ToKoreanTime().ToString("yyyy-MM-dd HH:mm", CultureInfo.InvariantCulture) : "—");
                    row.SubItems.Add(analysis != null && request != null && request.Id == item.Id ? "분석 중"
                        : item.IsReady ? (store.ReadAiReferenceReason(item.Id) != null ? "참고용" : "검토 대기")
                        : item.AnalysisFailed ? "재시도 대기" : "미분석");
                    pending.Items.Add(row);
                    if (item.Id == selected)
                        row.Selected = true;
                }
            }
            finally
            {
                pending.EndUpdate();
            }
            inboxNotice.Text = records.Count == 0 ? "미처리 자료가 없습니다." : "미처리 자료 " + records.Count + "건";
            RefreshConfirmations(records);
            RefreshAutomaticHistory();
            UpdateButtons();
        }

        private void RefreshConfirmations(IEnumerable<AiRegistrationRequest> records)
        {
            var selected = confirmations.SelectedItems.Count == 1
                ? (Tuple<long, int>)confirmations.SelectedItems[0].Tag : null;
            confirmations.Items.Clear();
            foreach (AiRegistrationRequest item in records.Where(item => item.IsReady))
            {
                for (int i = 0; i < item.Proposals.Count; i++)
                {
                    AiTaskProposal proposal = item.Proposals[i];
                    if (proposal.IsApproved)
                        continue;
                    var target = Tuple.Create(item.Id, i);
                    var row = new ListViewItem(proposal.Title) { Tag = target };
                    row.SubItems.Add(DateText(proposal, -1));
                    row.SubItems.Add(proposal.DateEvidence ?? "");
                    confirmations.Items.Add(row);
                    if (target.Equals(selected))
                        row.Selected = true;
                }
            }
            confirmationNotice.Text = confirmations.Items.Count == 0
                ? "확인할 제안이 없습니다." : "확인할 제안 " + confirmations.Items.Count + "건";
        }

        private void OpenSelectedConfirmation(object sender, EventArgs args)
        {
            if (confirmations.SelectedItems.Count != 1 || analysis != null)
                return;
            var target = (Tuple<long, int>)confirmations.SelectedItems[0].Tag;
            OpenSavedRequest(target.Item1);
            if (request == null || request.Id != target.Item1)
                return;
            ListViewItem row = proposals.Items.Cast<ListViewItem>().FirstOrDefault(item => (int)item.Tag == target.Item2);
            if (row != null)
            {
                row.Selected = true;
                row.EnsureVisible();
                proposals.Focus();
            }
        }

        private void RefreshAutomaticHistory()
        {
            var selected = registrations.SelectedItems.Count == 1
                ? (AiAutomaticRegistration)registrations.SelectedItems[0].Tag : null;
            registrations.Items.Clear();
            foreach (AiAutomaticRegistration item in store.ListAiAutomaticRegistrations())
            {
                var row = new ListViewItem("자료 #" + item.RequestId) { Tag = item };
                row.SubItems.Add(item.AppliedUtc.ToKoreanTime().ToString("yyyy-MM-dd HH:mm", CultureInfo.InvariantCulture));
                row.SubItems.Add(item.Count + "건");
                row.SubItems.Add(item.UndoneUtc.HasValue ? "실행 취소됨" : "등록됨");
                registrations.Items.Add(row);
                if (selected != null && selected.RequestId == item.RequestId)
                    row.Selected = true;
            }
            historyNotice.Text = registrations.Items.Count == 0 ? "자동 등록 기록이 없습니다." : "자동 등록 기록";
        }

        private void SelectAutomaticHistory(long id)
        {
            ListViewItem row = registrations.Items.Cast<ListViewItem>()
                .FirstOrDefault(item => ((AiAutomaticRegistration)item.Tag).RequestId == id);
            if (row != null)
            {
                row.Selected = true;
                row.EnsureVisible();
            }
        }

        private void UndoAutomaticRegistration(object sender, EventArgs args)
        {
            if (analysis != null || registrations.SelectedItems.Count != 1)
                return;
            var item = (AiAutomaticRegistration)registrations.SelectedItems[0].Tag;
            if (item.UndoneUtc.HasValue)
                return;
            if (MessageBox.Show(this, "자동 등록된 업무 " + item.Count + "건을 취소하고 제안을 확인함으로 돌릴까요?",
                "자동 등록 실행 취소", MessageBoxButtons.YesNo, MessageBoxIcon.Question,
                MessageBoxDefaultButton.Button2) != DialogResult.Yes)
                return;
            RunUi(delegate
            {
                int undone = store.UndoAiAutomaticRegistration(item.RequestId);
                if (undone == 0)
                {
                    RefreshInbox();
                    ShowNotice("이 자동 등록 기록은 이미 실행 취소되었습니다.");
                    return;
                }
                onRegistered(0);
                OpenSavedRequest(item.RequestId);
                RefreshInbox();
                ShowNotice("자동 등록을 취소했습니다. 제안의 제목과 날짜를 다시 확인할 수 있습니다.");
            });
        }

        private void Reopen(object sender, EventArgs args)
        {
            if (analysis != null || pending.SelectedItems.Count != 1)
                return;
            long id = (long)pending.SelectedItems[0].Tag;
            RunUi(delegate
            {
                SaveMemo();
                LoadRequest(id);
                tabs.SelectedTab = quick;
                ShowNotice(request.IsReady ? "저장된 분석 결과입니다." : "원본을 다시 열었습니다.");
            });
        }

        private void Dismiss(object sender, EventArgs args)
        {
            if (analysis != null || pending.SelectedItems.Count != 1)
                return;
            DismissSavedRequest((long)pending.SelectedItems[0].Tag);
        }

        private void DismissSavedRequest(long id)
        {
            if (MessageBox.Show(this, "자료 #" + id + "을 미처리 목록에서 제외할까요?", "자료 제외", MessageBoxButtons.YesNo,
                MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) != DialogResult.Yes)
                return;
            RunUi(delegate
            {
                bool changed = store.DismissAiRequest(id);
                if (request != null && request.Id == id)
                    LoadRequest(null);
                RefreshInbox();
                string message = changed ? "자료를 제외했습니다." : "이 자료는 이미 처리되었습니다.";
                inboxNotice.Text = message;
                ShowNotice(message);
            });
        }

        private bool CanEditSource()
        {
            return !importingFiles && analysis == null && (request == null || !request.IsReady);
        }

        private bool CanRegisterManually()
        {
            return !importingFiles && analysis == null && request != null
                && (!request.IsReady || request.Proposals.Count == 0 || proposals.SelectedItems.Count == 1);
        }

        private void UpdateButtons()
        {
            bool busy = analysis != null || importingFiles;
            bool ready = request != null && request.IsReady;
            linkOriginal.Enabled=linkResult.Enabled=request!=null && !busy;
            paste.Enabled = files.Enabled = CanEditSource();
            memo.ReadOnly = !CanEditSource();
            fresh.Enabled = resultFresh.Enabled = !busy;
            bool canAnalyze = false;
            try
            {
                EngineRouting.RequireClaude(store);
                engineNotice.Text = "분석하면 로그인한 Claude Code를 통해 외부 서비스에 자료가 전송됩니다.";
                canAnalyze = request != null && HasAnalyzableSource(request, images.Count, documents);
                if (request != null && !canAnalyze)
                    engineNotice.Text = "분석할 본문이 없습니다. 필요한 부분을 캡처하거나 텍스트로 추가하세요.";
            }
            catch (InvalidOperationException error) { engineNotice.Text = error.Message; }
            analyze.Enabled = canAnalyze && CanEditSource() && request != null;
            analyze.Text = request != null && request.AnalysisFailed ? "다시 분석" : "분석";
            cancel.Enabled = analysis != null && !analysis.IsCancellationRequested;
            manual.Visible = request != null;
            manual.Enabled = resultManual.Enabled = CanRegisterManually();
            dateReview.Enabled = !busy && ready && proposals.SelectedItems.Count == 1;
            approve.Enabled = !busy && ready && proposals.CheckedItems.Count > 0;
            reopen.Enabled = dismiss.Enabled = !busy && pending.SelectedItems.Count == 1;
            openConfirmation.Enabled = !busy && confirmations.SelectedItems.Count == 1;
            showConfirmation.Enabled = !busy;
            undo.Enabled = !busy && registrations.SelectedItems.Count == 1 &&
                !((AiAutomaticRegistration)registrations.SelectedItems[0].Tag).UndoneUtc.HasValue;
            reviewSettings.Enabled = !busy;
            microphone.Visible = voice != null && voice.IsAvailable;
            microphone.Enabled = !busy && voice != null && (voice.IsRunning || CanEditSource());
            microphone.Text = voice != null && voice.IsRunning ? "음성 종료" : "음성 입력";
            showResults.Visible = ready && showingOriginals;
            bool showResult = ready && !showingOriginals;
            results.Visible = showResult;
            compose.Visible = !showResult;
        }

        private void RunUi(Action action)
        {
            try { action(); }
            catch (Exception error) { ShowNotice(error.Message, true); }
        }

        private void ShowNotice(string message, bool error = false)
        {
            notice.Text = message;
            notice.ForeColor = error ? Color.Maroon : SystemColors.ControlText;
            resultNotice.Text = message;
            resultNotice.ForeColor = notice.ForeColor;
            if (tabs.SelectedTab == inbox)
            {
                inboxNotice.Text = message;
                inboxNotice.ForeColor = notice.ForeColor;
            }
            if (tabs.SelectedTab == confirmation)
            {
                confirmationNotice.Text = message;
                confirmationNotice.ForeColor = notice.ForeColor;
            }
            if (tabs.SelectedTab == automaticHistory)
            {
                historyNotice.Text = message;
                historyNotice.ForeColor = notice.ForeColor;
            }
        }

        private static string DateString(DateTime date)
        {
            return date.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
        }

        protected override void OnFormClosing(FormClosingEventArgs args)
        {
            base.OnFormClosing(args);
            if (args.Cancel)
                return;
            if (importingFiles && args.CloseReason == CloseReason.UserClosing)
            {
                args.Cancel = true;
                ShowNotice("선택한 파일을 읽는 중입니다. 저장 안내가 나온 뒤 닫으세요.");
                return;
            }
            if (analysis == null)
            {
                try { SaveMemo(); }
                catch (Exception error)
                {
                    if (args.CloseReason == CloseReason.UserClosing)
                        args.Cancel = true;
                    ShowNotice(error.Message, true);
                }
            }
        }

        protected override void OnFormClosed(FormClosedEventArgs args)
        {
            closed = true;
            if (voice != null)
                voice.StateChanged -= VoiceStateChanged;
            memoTimer.Stop();
            if (analysis != null)
                analysis.Cancel();
            base.OnFormClosed(args);
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                if (voice != null)
                    voice.StateChanged -= VoiceStateChanged;
                memoTimer.Dispose();
                ClearSourceCards();
            }
            base.Dispose(disposing);
        }
    }
}
