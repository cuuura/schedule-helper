using System;
using System.Collections.Generic;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Windows.Forms;

namespace ScheduleHelperSample
{
    internal sealed class TaskSourceEntry
    {
        internal long Id;
        internal string Label;
        internal bool ExtractedOnly;

        public override string ToString() { return Label; }
    }

    internal sealed class TaskSourceSnapshot
    {
        internal string Input, Memo, Number, Sender, Issued;
        internal bool ExtractedOnly;
        internal IReadOnlyList<AiTaskProposal> Proposals;
        internal IReadOnlyList<AiAnalysisImage> Images;
        internal IReadOnlyList<ImportedDocument> Documents;
    }

    internal sealed partial class TaskStore
    {
        private const string ExtractedOnlySourceMarker = "[원본 미보관 · 추출 결과만 저장]";

        internal string ReadTaskSourceIdentity(long taskId)
        {
            return WorkspaceRows("SELECT instance FROM task_instances WHERE task_id=?", 1, ArchiveKey(taskId))
                .Select(row => row[0]).SingleOrDefault();
        }

        internal IReadOnlyList<TaskSourceEntry> ListTaskSources(long taskId, string instance)
        {
            return WorkspaceRows("SELECT r.id,k.number,k.sender,r.input=?3," +
                "(SELECT file_name FROM ai_registration_documents d WHERE d.request_id=r.id ORDER BY position LIMIT 1) " +
                "FROM ai_registration_requests r JOIN ai_task_sources s ON s.request_id=r.id " +
                "JOIN task_instances i ON i.task_id=s.task_id LEFT JOIN source_document_keys k ON k.request_id=r.id " +
                "WHERE s.task_id=?1 AND i.instance=?2 ORDER BY r.id DESC", 5, ArchiveKey(taskId), instance, ExtractedOnlySourceMarker)
                .Select(row => new TaskSourceEntry
                {
                    Id = Int64.Parse(row[0], CultureInfo.InvariantCulture),
                    Label = row[1] ?? row[4] ?? ("자료 #" + row[0]),
                    ExtractedOnly = row[3] == "1"
                }).ToList();
        }

        internal TaskSourceSnapshot ReadTaskSource(long taskId, string instance, long requestId)
        {
            using (var source = Prepare("SELECT r.input,r.memo,k.number,k.sender,k.issued FROM ai_registration_requests r " +
                "JOIN ai_task_sources s ON s.request_id=r.id JOIN task_instances i ON i.task_id=s.task_id " +
                "LEFT JOIN source_document_keys k ON k.request_id=r.id WHERE s.task_id=? AND i.instance=? AND r.id=?"))
            {
                Check(Native.sqlite3_bind_int64(source.Handle, 1, taskId), Ok);
                BindText(source.Handle, 2, instance);
                Check(Native.sqlite3_bind_int64(source.Handle, 3, requestId), Ok);
                int state = Native.sqlite3_step(source.Handle);
                if (state == Done)
                    return null;
                Check(state, Row);
                string input = ReadText(source.Handle, 0);
                bool extractedOnly = input == ExtractedOnlySourceMarker;
                return new TaskSourceSnapshot
                {
                    Input = extractedOnly ? "" : input,
                    Memo = ReadText(source.Handle, 1),
                    Number = ReadText(source.Handle, 2),
                    Sender = ReadText(source.Handle, 3),
                    Issued = ReadText(source.Handle, 4),
                    ExtractedOnly = extractedOnly,
                    Proposals = ReadAiProposals(requestId),
                    Images = ReadAiImages(requestId),
                    Documents = ReadAiDocuments(requestId, includeData: false)
                };
            }
        }

        internal ImportedDocument ReadLinkedTaskDocument(long taskId, string instance, long requestId, int position)
        {
            using (var permitted = Prepare("SELECT 1 FROM ai_task_sources s JOIN task_instances i ON i.task_id=s.task_id " +
                "WHERE s.task_id=? AND i.instance=? AND s.request_id=?"))
            {
                Check(Native.sqlite3_bind_int64(permitted.Handle, 1, taskId), Ok);
                BindText(permitted.Handle, 2, instance);
                Check(Native.sqlite3_bind_int64(permitted.Handle, 3, requestId), Ok);
                int state = Native.sqlite3_step(permitted.Handle);
                if (state == Done)
                    return null;
                Check(state, Row);
                return ReadAiDocuments(requestId).ElementAtOrDefault(position);
            }
        }
    }

    internal sealed class TaskSourceViewer : Form
    {
        private readonly TaskStore store;
        private readonly long taskId;
        private readonly string instance;
        private readonly ListBox sources = new ListBox { Dock = DockStyle.Fill, AccessibleName = "연결 자료 목록" };
        private readonly TabControl details = new TabControl { Dock = DockStyle.Fill, AccessibleName = "원본과 추출 근거" };
        private readonly Label message = new Label { Dock = DockStyle.Top, AutoSize = true, Padding = new Padding(3, 5, 3, 7) };

        internal TaskSourceViewer(TaskStore store, SampleTask task, string instance, Font font)
        {
            this.store = store;
            taskId = task.Id;
            this.instance = instance;
            Text = "원본과 추출 근거";
            ClientSize = new Size(800, 545);
            MinimumSize = new Size(625, 440);
            StartPosition = FormStartPosition.CenterParent;
            ShowInTaskbar = false;
            AutoScaleMode = AutoScaleMode.Dpi;
            BackColor = NativeVisuals.Canvas;
            sources.BorderStyle = BorderStyle.FixedSingle;
            sources.ItemHeight = 26;
            sources.DrawMode = DrawMode.OwnerDrawFixed;
            sources.DrawItem += DrawSource;
            message.ForeColor = NativeVisuals.Muted;

            var layout = new TableLayoutPanel { Dock = DockStyle.Fill, ColumnCount = 2, RowCount = 4, Padding = new Padding(14) };
            layout.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 176F));
            layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100F));
            layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100F));
            layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            var heading = new Label { Text = task.Title, Font = NativeVisuals.Heading, AutoSize = false,
                Dock = DockStyle.Fill, Height = 36, AutoEllipsis = true };
            layout.Controls.Add(heading, 0, 0);
            layout.SetColumnSpan(heading, 2);
            layout.Controls.Add(new Label { Text = "연결 자료", AutoSize = true, Padding = new Padding(3, 5, 3, 7),
                ForeColor = NativeVisuals.Accent, Font = NativeVisuals.Strong }, 0, 1);
            layout.Controls.Add(message, 1, 1);
            layout.Controls.Add(sources, 0, 2);
            layout.Controls.Add(details, 1, 2);
            var close = new Button { Text = "닫기", Anchor = AnchorStyles.Right, AutoSize = true,
                DialogResult = DialogResult.Cancel };
            layout.Controls.Add(close, 1, 3);
            CancelButton = close;
            Controls.Add(layout);
            NativeVisuals.Apply(this);
            Font = font ?? NativeVisuals.Body;
            NativeVisuals.Primary(close);
            close.Padding = new Padding(12, 2, 12, 2);
            sources.SelectedIndexChanged += delegate { LoadSelected(); };

            foreach (TaskSourceEntry item in store.ListTaskSources(taskId, instance))
                sources.Items.Add(item);
            if (sources.Items.Count > 0)
                sources.SelectedIndex = 0;
            else
                ShowEmpty("이 업무에 연결된 원본이 없습니다.");
        }

        private void DrawSource(object sender, DrawItemEventArgs args)
        {
            if (args.Index < 0)
                return;
            bool selected = (args.State & DrawItemState.Selected) != 0;
            using (var fill = new SolidBrush(selected ? NativeVisuals.Tint : Color.White))
                args.Graphics.FillRectangle(fill, args.Bounds);
            Rectangle bounds = Rectangle.Inflate(args.Bounds, -7, 0);
            TextRenderer.DrawText(args.Graphics, sources.Items[args.Index].ToString(), args.Font, bounds,
                selected ? NativeVisuals.Accent : NativeVisuals.Ink,
                TextFormatFlags.EndEllipsis | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPrefix);
            args.DrawFocusRectangle();
        }

        private void ShowEmpty(string reason)
        {
            message.Text = reason;
            details.Visible = false;
        }

        private void LoadSelected()
        {
            ClearPages();
            var entry = sources.SelectedItem as TaskSourceEntry;
            if (entry == null)
            {
                ShowEmpty("자료를 선택하세요.");
                return;
            }
            try
            {
                TaskSourceSnapshot snapshot = store.ReadTaskSource(taskId, instance, entry.Id);
                if (snapshot == null)
                {
                    ShowEmpty("연결된 자료를 찾을 수 없습니다.");
                    return;
                }
                message.Text = snapshot.ExtractedOnly
                    ? "추출 결과만 보관한 자료입니다. 원본은 저장되어 있지 않습니다."
                    : "저장된 원본과 자료에서 추출된 제안";
                details.Visible = true;
                AddEvidence(snapshot);
                if (!String.IsNullOrWhiteSpace(snapshot.Input) || !String.IsNullOrWhiteSpace(snapshot.Memo))
                {
                    string input = snapshot.Input;
                    if (!String.IsNullOrWhiteSpace(snapshot.Memo))
                        input += "\r\n\r\n추가 메모\r\n" + snapshot.Memo;
                    AddTextPage("원문", input, "저장된 원문");
                }
                for (int i = 0; i < snapshot.Images.Count; i++)
                    AddImagePage(snapshot.Images[i], i + 1);
                for (int i = 0; i < snapshot.Documents.Count; i++)
                    AddDocumentPage(entry.Id, snapshot.Documents[i], i);
            }
            catch (Exception error)
            {
                ShowEmpty("자료를 읽지 못했습니다. " + error.Message);
            }
        }

        private void AddEvidence(TaskSourceSnapshot snapshot)
        {
            var sections = new List<string>();
            if (!String.IsNullOrWhiteSpace(snapshot.Number))
                sections.Add("공문번호 " + snapshot.Number + " · " + snapshot.Sender + " · " + snapshot.Issued);
            foreach (AiTaskProposal proposal in snapshot.Proposals)
            {
                string status;
                switch (proposal.DateStatus)
                {
                    case AiDateStatus.Explicit: status = "원문 명시"; break;
                    case AiDateStatus.Inferred: status = "추정"; break;
                    case AiDateStatus.Unreadable: status = "판독 불가"; break;
                    default: status = "마감일 없음"; break;
                }
                string date = proposal.DueDate.HasValue ? "  " + TaskStore.CalendarDate(proposal.DueDate.Value) : "";
                string evidence = String.IsNullOrEmpty(proposal.DateEvidence) ? "" : "\r\n" + proposal.DateEvidence;
                sections.Add(proposal.Title + "\r\n" + status + date + evidence);
            }
            AddTextPage("추출 근거", sections.Count == 0 ? "보관된 추출 근거가 없습니다." :
                String.Join("\r\n\r\n", sections), "자료에서 추출한 날짜와 근거");
        }

        private TabPage AddTextPage(string caption, string text, string name)
        {
            var page = new TabPage(caption) { Padding = new Padding(6) };
            page.Controls.Add(new TextBox
            {
                Dock = DockStyle.Fill, Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Vertical,
                BorderStyle = BorderStyle.None, BackColor = Color.White, ForeColor = NativeVisuals.Ink,
                Text = text.Replace("\r\n", "\n").Replace("\n", "\r\n"), AccessibleName = name
            });
            page.UseVisualStyleBackColor = false;
            page.BackColor = Color.White;
            details.TabPages.Add(page);
            return page;
        }

        private void AddImagePage(AiAnalysisImage capture, int index)
        {
            string title = "캡처 " + index.ToString(CultureInfo.InvariantCulture);
            try
            {
                using (var data = new MemoryStream(capture.Data, false))
                using (Image image = Image.FromStream(data, false, true))
                {
                    if ((long)image.Width * image.Height > 25000000)
                        throw new ArgumentException("이미지 크기가 너무 큽니다.");
                    double scale = Math.Min(1, Math.Min(1500.0 / image.Width, 1300.0 / image.Height));
                    var bitmap = new Bitmap(image, Math.Max(1, (int)(image.Width * scale)), Math.Max(1, (int)(image.Height * scale)));
                    var page = new TabPage(title);
                    page.Controls.Add(new PictureBox { Dock = DockStyle.Fill, SizeMode = PictureBoxSizeMode.Zoom,
                        Image = bitmap, AccessibleName = title });
                    details.TabPages.Add(page);
                }
            }
            catch (ArgumentException)
            {
                AddTextPage(title, "이 캡처를 미리 볼 수 없습니다.", title);
            }
        }

        private void AddDocumentPage(long sourceId, ImportedDocument document, int index)
        {
            string status = document.Status == "extracted" ? "본문 추출" :
                document.Status == "partial" ? "일부 추출" : "미처리";
            TabPage page = AddTextPage(document.FileName, status + "\r\n" + document.Detail + "\r\n\r\n" +
                document.ExtractedText, "첨부 문서 추출 결과");
            var save = new Button { Text = "원본 파일 저장…", AutoSize = true, Dock = DockStyle.Bottom };
            page.Controls.Add(save);
            NativeVisuals.Apply(save);
            save.Click += delegate
            {
                try
                {
                    ImportedDocument original = store.ReadLinkedTaskDocument(taskId, instance, sourceId, index);
                    if (original == null)
                    {
                        MessageBox.Show(this, "연결된 원본 파일이 없습니다.", "원본 파일", MessageBoxButtons.OK, MessageBoxIcon.Information);
                        return;
                    }
                    using (var location = new SaveFileDialog { Title = "원본 파일의 새 사본 저장", FileName = original.FileName,
                        OverwritePrompt = false, AddExtension = false })
                        if (location.ShowDialog(this) == DialogResult.OK)
                            using (var copy = File.Open(location.FileName, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                                copy.Write(original.Data, 0, original.Data.Length);
                }
                catch (Exception error)
                {
                    MessageBox.Show(this, error.Message, "원본 파일", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                }
            };
        }

        private void ClearPages()
        {
            while (details.TabPages.Count > 0)
            {
                TabPage page = details.TabPages[0];
                details.TabPages.RemoveAt(0);
                foreach (PictureBox image in page.Controls.OfType<PictureBox>())
                {
                    if (image.Image != null)
                        image.Image.Dispose();
                    image.Image = null;
                }
                page.Dispose();
            }
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
                ClearPages();
            base.Dispose(disposing);
        }
    }
}
