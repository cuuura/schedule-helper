using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace ScheduleHelperSample
{
    internal sealed partial class WindowsQuickInput
    {
        private IReadOnlyList<ImportedDocument> documents = new ImportedDocument[0];
        private bool importingFiles;

        internal async Task AddSourceFilesAsync(string[] paths)
        {
            if (!CanEditSource() || paths.Length == 0) return;
            string[] documentPaths = paths.Where(LocalDocumentImporter.IsDocument).ToArray();
            string[] imagePaths = paths.Where(path => !LocalDocumentImporter.IsDocument(path)).ToArray();
            if (documentPaths.Length + documents.Count > TaskStore.MaxAiDocuments)
                throw new InvalidOperationException("자료 하나에 문서를 최대 " + TaskStore.MaxAiDocuments + "개까지 추가할 수 있습니다.");
            if (imagePaths.Length + images.Count > TaskStore.MaxAiImages)
                throw new InvalidOperationException("자료 하나에 이미지를 최대 " + TaskStore.MaxAiImages + "장까지 추가할 수 있습니다.");
            if (imagePaths.Any(path => !IsImagePath(path)))
                throw new InvalidOperationException("지원하는 문서나 PNG·JPEG 이미지를 선택하세요.");

            SaveMemo();
            long? expectedId = request == null ? (long?)null : request.Id;
            importingFiles = true;
            UpdateButtons();
            ShowNotice("선택한 파일을 이 PC에서 읽고 있습니다.");
            try
            {
                var added = await Task.Run(() => new
                {
                    Images = ReadImages(imagePaths),
                    Documents = documentPaths.Select(LocalDocumentImporter.Read).ToArray()
                });
                OnInputWindow(delegate
                {
                    SaveImportedFiles(expectedId, added.Images, added.Documents);
                });
            }
            finally
            {
                OnInputWindow(delegate { importingFiles = false; UpdateButtons(); });
            }
        }

        private void OnInputWindow(Action action)
        {
            if (closed || IsDisposed || Disposing) return;
            if (InvokeRequired)
            {
                try { Invoke((Action)delegate { if (!closed && !IsDisposed && !Disposing) action(); }); }
                catch (InvalidOperationException) { if (!closed && !IsDisposed && !Disposing) throw; }
                return;
            }
            action();
        }

        private void SaveImportedFiles(long? expectedId, AiAnalysisImage[] addedImages, ImportedDocument[] addedDocuments)
        {
            if (expectedId != (request == null ? (long?)null : request.Id))
                throw new InvalidOperationException("자료가 변경되었습니다. 원본에 다시 파일을 추가하세요.");

            long id;
            if (addedDocuments.Length == 0)
            {
                if (request == null)
                    id = store.CreateAiRequest("", addedImages, memo: memo.Text);
                else
                {
                    id = request.Id;
                    if (!store.AppendAiRequestInput(id, "", addedImages))
                        throw new InvalidOperationException("자료 상태가 변경되었습니다. 자료함에서 다시 여세요.");
                }
            }
            else if (request == null)
                id = store.CreateAiRequestWithDocuments(addedDocuments, memo.Text, addedImages);
            else
            {
                id = request.Id;
                if (!store.AppendAiRequestDocuments(id, addedDocuments, addedImages))
                    throw new InvalidOperationException("자료 상태가 변경되었습니다. 자료함에서 다시 여세요.");
            }

            LoadRequest(id);
            RefreshInbox();
            ShowNotice(addedDocuments.Any(document => document.Status != "extracted")
                ? "원본을 저장했습니다. 읽지 못한 영역은 캡처하거나 텍스트로 추가할 수 있습니다."
                : "원본을 자료함에 저장했습니다.");
        }

        private static bool IsImagePath(string path)
        {
            string suffix = Path.GetExtension(path).ToLowerInvariant();
            return suffix == ".png" || suffix == ".jpg" || suffix == ".jpeg";
        }

        private void AddDocumentCards()
        {
            for (int index = 0; index < documents.Count; index++)
            {
                int position = index;
                ImportedDocument document = documents[index];
                string state = document.Status == "extracted" ? "본문 읽음" :
                    document.Status == "partial" ? "일부 읽음" : "캡처 필요";
                Button card = SourceCard(document.FileName + Environment.NewLine + state);
                if (document.Status == "unprocessed")
                {
                    card.ForeColor = InputWarning;
                    card.BackColor = InputWarningSurface;
                }
                card.Click += delegate { PreviewDocument(position, document); };
                sources.Controls.Add(card);
            }
        }

        private void PreviewDocument(int position, ImportedDocument metadata)
        {
            RunUi(delegate
            {
                long id = request.Id;
                long revision = request.Revision;
                using (var dialog = CreateDialog(metadata.FileName, 640, 490))
                {
                    var description = new Label { Text = metadata.Detail, Dock = DockStyle.Top, Height = 48,
                        Padding = new Padding(12, 9, 12, 8), UseMnemonic = false, BackColor = InputBand };
                    var export = new Button { Text = "원본 사본 저장…", AutoSize = true, Dock = DockStyle.Bottom };
                    var text = new TextBox
                    {
                        Text = metadata.ExtractedText.Replace("\r\n", "\n").Replace("\n", Environment.NewLine),
                        Dock = DockStyle.Fill, ReadOnly = true, Multiline = true, ScrollBars = ScrollBars.Vertical,
                        AccessibleName = "추출한 문서 본문"
                    };
                    export.Click += delegate
                    {
                        try
                        {
                            using (var picker = new SaveFileDialog { FileName = metadata.FileName, RestoreDirectory = true })
                            {
                                if (picker.ShowDialog(dialog) != DialogResult.OK) return;
                                byte[] bytes = store.ReadAiRequestDocuments(id, revision)[position].Data;
                                using (var output = new FileStream(picker.FileName, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                                    output.Write(bytes, 0, bytes.Length);
                            }
                        }
                        catch (Exception error)
                        {
                            MessageBox.Show(dialog, "새 파일 이름으로 사본을 저장하세요. " + error.Message, "원본 사본 저장");
                        }
                    };
                    dialog.Controls.Add(text);
                    dialog.Controls.Add(description);
                    dialog.Controls.Add(export);
                    NativeVisuals.Apply(dialog);
                    NativeVisuals.Primary(export);
                    dialog.ShowDialog(this);
                }
            });
        }

        private static bool HasAnalyzableSource(AiRegistrationRequest source, int imageCount, IReadOnlyList<ImportedDocument> attachments)
        {
            return !String.IsNullOrWhiteSpace(source.Input) || imageCount > 0 ||
                attachments.Any(document => !String.IsNullOrWhiteSpace(document.ExtractedText));
        }

        private string BuildAnalysisInput(AiRegistrationRequest submitted, int imageCount)
        {
            IReadOnlyList<ImportedDocument> attachments = submitted.DocumentCount == 0 ? new ImportedDocument[0] :
                store.ReadAiRequestDocuments(submitted.Id, submitted.Revision, includeData: false);
            if (!HasAnalyzableSource(submitted, imageCount, attachments))
                throw new InvalidOperationException("분석할 본문이 없습니다. 필요한 부분을 캡처하거나 텍스트로 추가하세요.");

            var input = new StringBuilder(submitted.Input);
            foreach (ImportedDocument document in attachments)
            {
                if (String.IsNullOrWhiteSpace(document.ExtractedText)) continue;
                if (input.Length > 0) input.Append("\n\n");
                input.Append("[첨부 문서 본문]\n").Append(document.ExtractedText);
            }
            if (input.Length == 0)
                input.Append("첨부한 이미지에서 업무를 추출해 주세요.");
            if (!String.IsNullOrWhiteSpace(submitted.Memo))
                input.Append("\n\n[추가 메모]\n").Append(submitted.Memo);
            return input.ToString();
        }
    }
}
