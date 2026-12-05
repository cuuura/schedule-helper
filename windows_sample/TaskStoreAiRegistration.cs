using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;

namespace ScheduleHelperSample
{
    internal enum AiDateStatus
    {
        None, Explicit, Inferred, Unreadable
    }

    internal sealed class AiTaskProposal
    {
        internal readonly string Title;
        internal readonly DateTime? DueDate;
        internal readonly AiDateStatus DateStatus;
        internal readonly string DateEvidence;
        internal readonly bool IsApproved;

        internal AiTaskProposal(string title, DateTime? dueDate, AiDateStatus dateStatus, string dateEvidence,
            bool isApproved = false)
        {
            Title = title;
            DueDate = dueDate;
            DateStatus = dateStatus;
            DateEvidence = dateEvidence;
            IsApproved = isApproved;
        }
    }

    internal sealed class AiAnalysisImage
    {
        internal readonly string MediaType;
        internal readonly byte[] Data;

        internal AiAnalysisImage(string mediaType, byte[] data)
        {
            MediaType = mediaType;
            Data = data;
        }
    }

    internal sealed class AiRegistrationRequest
    {
        internal readonly long Id;
        internal readonly string Input;
        internal readonly string Memo;
        internal readonly DateTime? CreatedUtc;
        internal readonly long Revision;
        internal readonly bool IsReady;
        internal readonly bool AnalysisFailed;
        internal readonly int ImageCount;
        internal readonly int DocumentCount;
        internal readonly IReadOnlyList<AiTaskProposal> Proposals;

        internal AiRegistrationRequest(long id, string input, string memo, DateTime? createdUtc, long revision,
            bool ready, bool failed, int imageCount, int documentCount, IReadOnlyList<AiTaskProposal> proposals)
        {
            Id = id;
            Input = input;
            Memo = memo;
            CreatedUtc = createdUtc;
            Revision = revision;
            IsReady = ready;
            AnalysisFailed = failed;
            ImageCount = imageCount;
            DocumentCount = documentCount;
            Proposals = proposals;
        }
    }

    internal sealed partial class TaskStore
    {
        internal const int MaxAiInputLength = 8000;
        internal const int MaxAiMemoLength = 2000;
        internal const int MaxAiTitles = 20;
        internal const int MaxAiTitleLength = 200;
        internal const int MaxAiDateEvidenceLength = 300;
        internal const int MaxAiImages = 5;
        internal const int MaxAiImageBytes = 5 * 1024 * 1024;

        private const string AiRequestColumns = "input, memo, created_utc, revision, state, failed";
        private const string AiImageCount = "(SELECT COUNT(*) FROM ai_registration_images WHERE request_id = r.id)";
        private static readonly string[] AiRequestExtensions = { "memo", "created_utc", "revision", "failed" };
        private static readonly string[] AiItemExtensions = { "due_date", "date_status", "date_evidence", "approved" };

        private void EnsureAiRegistrationSchema()
        {
            Execute("CREATE TABLE IF NOT EXISTS ai_registration_requests (" +
                "id INTEGER PRIMARY KEY, input TEXT NOT NULL, state TEXT NOT NULL " +
                "CHECK(state IN ('pending','ready','approved','dismissed')))");
            Execute("CREATE TABLE IF NOT EXISTS ai_registration_items (" +
                "request_id INTEGER NOT NULL REFERENCES ai_registration_requests(id), " +
                "position INTEGER NOT NULL, title TEXT NOT NULL, " +
                "PRIMARY KEY(request_id, position))");

            EnsureAiColumns("ai_registration_requests", AiRequestExtensions, new[]
            {
                "TEXT NOT NULL DEFAULT ''", "TEXT", "INTEGER NOT NULL DEFAULT 0 CHECK(revision >= 0)",
                "INTEGER NOT NULL DEFAULT 0 CHECK(failed IN (0, 1))"
            });
            EnsureAiColumns("ai_registration_items", AiItemExtensions, new[]
            {
                "TEXT", "INTEGER NOT NULL DEFAULT 0 CHECK(date_status IN (0, 1, 2, 3))", "TEXT",
                "INTEGER NOT NULL DEFAULT 0 CHECK(approved IN (0, 1))"
            });
            Execute("CREATE TABLE IF NOT EXISTS ai_registration_images (" +
                "request_id INTEGER NOT NULL REFERENCES ai_registration_requests(id), " +
                "position INTEGER NOT NULL, media_type TEXT NOT NULL, data BLOB NOT NULL, " +
                "PRIMARY KEY(request_id, position))");
            EnsureAiReviewSchema();
            EnsureAiDocumentSchema();
            EnsureAiReceiptSchema();
        }

        private void EnsureAiColumns(string table, string[] names, string[] definitions)
        {
            HashSet<string> columns = ReadSnapshotColumns(database, table);
            for (int i = 0; i < names.Length; i++)
                if (!columns.Contains(names[i]))
                    Execute("ALTER TABLE " + table + " ADD COLUMN " + names[i] + " " + definitions[i]);
        }

        internal long CreateAiRequest(string input, IEnumerable<AiAnalysisImage> images = null, string memo = "")
        {
            return CreateAiRequestCore(input ?? "", NormalizeAiImages(images), memo, new ImportedDocument[0]);
        }

        private long CreateAiRequestCore(string input, List<AiAnalysisImage> attachments, string memo,
            IReadOnlyList<ImportedDocument> documents)
        {
            ValidateAiMemo(memo);
            ValidateAiInput(input, attachments.Count, documents.Count);
            long id = 0;
            WriteTransaction(delegate
            {
                using (var statement = Prepare("INSERT INTO ai_registration_requests " +
                    "(input,memo,created_utc,state) VALUES (?,?,?,'pending')"))
                {
                    BindText(statement.Handle, 1, input);
                    BindText(statement.Handle, 2, memo);
                    BindText(statement.Handle, 3, FormatDate(DateTime.UtcNow));
                    Check(Native.sqlite3_step(statement.Handle), Done);
                }
                id = ReadLastInsertedRowId();
                DetectDocumentKey(id,input);
                InsertAiImages(id, 0, attachments);
                InsertAiDocuments(id, 0, documents);
            });
            return id;
        }

        internal bool AppendAiRequestInput(long id, string text, IEnumerable<AiAnalysisImage> images)
        {
            List<AiAnalysisImage> attachments = NormalizeAiImages(images);
            bool updated = false;
            WriteTransaction(delegate
            {
                using (var current = Prepare("SELECT r.input, " + AiImageCount + "," + AiDocumentCount + " FROM ai_registration_requests r " +
                    "WHERE r.id=? AND r.state='pending'"))
                {
                    Check(Native.sqlite3_bind_int64(current.Handle, 1, id), Ok);
                    int result = Native.sqlite3_step(current.Handle);
                    if (result == Done)
                        return;
                    Check(result, Row);
                    string input = ReadText(current.Handle, 0);
                    int oldCount = checked((int)Native.sqlite3_column_int64(current.Handle, 1));
                    if (!String.IsNullOrWhiteSpace(text))
                        input = String.IsNullOrEmpty(input) ? text : input + "\n\n" + text;
                    ValidateAiInput(input, oldCount + attachments.Count, checked((int)Native.sqlite3_column_int64(current.Handle, 2)));
                    using (var update = Prepare("UPDATE ai_registration_requests " +
                        "SET input=?, revision=revision+1, failed=0 WHERE id=?"))
                    {
                        BindText(update.Handle, 1, input);
                        Check(Native.sqlite3_bind_int64(update.Handle, 2, id), Ok);
                        Check(Native.sqlite3_step(update.Handle), Done);
                    }
                    DetectDocumentKey(id,input);
                    InsertAiImages(id, oldCount, attachments);
                    updated = true;
                }
            });
            return updated;
        }

        internal bool SaveAiRequestMemo(long id, string memo)
        {
            ValidateAiMemo(memo);
            using (var statement = Prepare("UPDATE ai_registration_requests SET memo=?, " +
                "revision=revision + CASE WHEN memo<>?1 THEN 1 ELSE 0 END, " +
                "failed=CASE WHEN memo<>?1 THEN 0 ELSE failed END WHERE id=? AND state='pending'"))
            {
                BindText(statement.Handle, 1, memo);
                Check(Native.sqlite3_bind_int64(statement.Handle, 2, id), Ok);
                Check(Native.sqlite3_step(statement.Handle), Done);
                return Native.sqlite3_changes(database) == 1;
            }
        }

        internal IReadOnlyList<AiRegistrationRequest> ListPendingAiRequests()
        {
            var pending = new List<AiRegistrationRequest>();
            using (var statement = Prepare("SELECT r.id," + AiRequestColumns + "," + AiImageCount + "," + AiDocumentCount +
                " FROM ai_registration_requests r WHERE r.state IN ('pending','ready') ORDER BY r.id DESC"))
            {
                int result;
                while ((result = Native.sqlite3_step(statement.Handle)) == Row)
                {
                    long id = Native.sqlite3_column_int64(statement.Handle, 0);
                    bool ready = ReadText(statement.Handle, 5) == "ready";
                    pending.Add(new AiRegistrationRequest(id, ReadText(statement.Handle, 1),
                        ReadText(statement.Handle, 2), ParseDate(ReadText(statement.Handle, 3)),
                        Native.sqlite3_column_int64(statement.Handle, 4), ready,
                        Native.sqlite3_column_int64(statement.Handle, 6) == 1,
                        checked((int)Native.sqlite3_column_int64(statement.Handle, 7)),
                        checked((int)Native.sqlite3_column_int64(statement.Handle, 8)),
                        ready ? ReadAiProposals(id) : new List<AiTaskProposal>()));
                }
                Check(result, Done);
            }
            return pending;
        }

        internal IReadOnlyList<AiAnalysisImage> ReadAiRequestImages(long id, long? expectedRevision = null)
        {
            // Keep the revision and attachments in the same SQLite read snapshot.
            using (var original = Prepare("SELECT revision FROM ai_registration_requests WHERE id=? AND state IN ('pending','ready')"))
            {
                VerifyAiSourceRevision(original, id, expectedRevision);
                return ReadAiImages(id);
            }
        }

        private void VerifyAiSourceRevision(Statement original, long id, long? expectedRevision)
        {
            Check(Native.sqlite3_bind_int64(original.Handle, 1, id), Ok);
            int result = Native.sqlite3_step(original.Handle);
            if (result == Done)
                throw new InvalidOperationException("미처리 자료함에 저장된 원본이 없습니다.");
            Check(result, Row);
            if (expectedRevision.HasValue && Native.sqlite3_column_int64(original.Handle, 0) != expectedRevision.Value)
                throw new InvalidOperationException("저장된 원본이 변경되었습니다. 다시 선택하세요.");
        }

        internal bool MarkAiAnalysisFailed(long id, long? expectedRevision = null)
        {
            using (var statement = Prepare("UPDATE ai_registration_requests SET failed=1 WHERE id=? AND state='pending'" +
                (expectedRevision.HasValue ? " AND revision=?" : "")))
            {
                Check(Native.sqlite3_bind_int64(statement.Handle, 1, id), Ok);
                if (expectedRevision.HasValue)
                    Check(Native.sqlite3_bind_int64(statement.Handle, 2, expectedRevision.Value), Ok);
                Check(Native.sqlite3_step(statement.Handle), Done);
                return Native.sqlite3_changes(database) == 1;
            }
        }

        internal bool SaveAiResponse(long id, AiTaskProposal[] proposals, long? expectedRevision = null,
            AiReviewMode reviewMode = AiReviewMode.AlwaysReview)
        {
            if (!Enum.IsDefined(typeof(AiReviewMode), reviewMode))
                throw new ArgumentException("AI 등록 확인 방식을 선택하세요.");
            List<AiTaskProposal> normalized = NormalizeAiProposals(proposals);
            bool saved = false;
            WriteTransaction(delegate
            {
                saved = SaveAiResponseCore(id, normalized, expectedRevision, reviewMode);
            });
            return saved;
        }

        private bool SaveAiResponseCore(long id, List<AiTaskProposal> normalized, long? expectedRevision, AiReviewMode reviewMode)
        {
            long revision;
            if (ReadAiState(id, out revision) != "pending" ||
                (expectedRevision.HasValue && revision != expectedRevision.Value))
                return false;

            for (int i = 0; i < normalized.Count; i++)
            {
                AiTaskProposal proposal = normalized[i];
                using (var item = Prepare("INSERT INTO ai_registration_items " +
                    "(request_id,position,title,due_date,date_status,date_evidence) VALUES (?,?,?,?,?,?)"))
                {
                    Check(Native.sqlite3_bind_int64(item.Handle, 1, id), Ok);
                    Check(Native.sqlite3_bind_int64(item.Handle, 2, i), Ok);
                    BindText(item.Handle, 3, proposal.Title);
                    BindText(item.Handle, 4, FormatLocalDate(proposal.DueDate));
                    Check(Native.sqlite3_bind_int64(item.Handle, 5, (int)proposal.DateStatus), Ok);
                    BindText(item.Handle, 6, proposal.DateEvidence);
                    Check(Native.sqlite3_step(item.Handle), Done);
                }
            }
            SetAiState(id, "ready");
            SaveAiReviewPolicy(id, reviewMode);
            return true;
        }

        internal int ApproveAiRequest(long id, IEnumerable<int> indices, IReadOnlyDictionary<int, DateTime?> confirmedDates = null)
        {
            if (indices == null)
                throw new ArgumentNullException("indices");

            var selected = new SortedSet<int>(indices);
            if (selected.Count == 0)
                return 0;

            int added = 0;
            WriteTransaction(delegate
            {
                long revision;
                if (ReadAiState(id, out revision) != "ready")
                    return;
                List<AiTaskProposal> proposals = ReadAiProposals(id);
                if (selected.Min < 0 || selected.Max >= proposals.Count)
                    throw new ArgumentException("AI 제안의 선택 범위가 올바르지 않습니다.");
                int unapproved = proposals.Count(proposal => !proposal.IsApproved);
                foreach (int index in selected)
                {
                    AiTaskProposal proposal = proposals[index];
                    if (proposal.IsApproved)
                        continue;
                    DateTime? dueDate;
                    if (confirmedDates == null || !confirmedDates.TryGetValue(index, out dueDate))
                    {
                        if (proposal.DateStatus == AiDateStatus.Inferred || proposal.DateStatus == AiDateStatus.Unreadable)
                            throw new ArgumentException("추정하거나 읽을 수 없는 날짜는 직접 확인하세요.");
                        dueDate = proposal.DueDate;
                    }
                    AddAiTask(id, proposal.Title, dueDate);
                    MarkAiProposalApproved(id, index);
                    added++;
                }
                if (added == unapproved)
                    SetAiState(id, "approved");
            });
            return added;
        }

        internal bool RegisterAiRequestManually(long id, string title, DateTime? dueDate, int? proposalIndex = null)
        {
            string normalized = ValidateAiTitle(title);
            bool registered = false;
            WriteTransaction(delegate
            {
                long revision;
                string state = ReadAiState(id, out revision);
                if (state != "pending" && state != "ready")
                    return;
                List<AiTaskProposal> proposals = state == "ready" ? ReadAiProposals(id) : new List<AiTaskProposal>();
                if (proposalIndex.HasValue)
                {
                    int index = proposalIndex.Value;
                    if (index < 0 || index >= proposals.Count)
                        throw new ArgumentException("직접 등록할 AI 제안을 선택하세요.");
                    if (proposals[index].IsApproved)
                        return;
                    AddAiTask(id, normalized, dueDate);
                    MarkAiProposalApproved(id, index);
                    if (proposals.Count(proposal => !proposal.IsApproved) == 1)
                        SetAiState(id, "approved");
                }
                else
                {
                    if (proposals.Count != 0)
                        throw new ArgumentException("직접 등록할 AI 제안을 선택하세요.");
                    AddAiTask(id, normalized, dueDate);
                    SetAiState(id, "approved");
                }
                registered = true;
            });
            return registered;
        }

        internal bool DismissAiRequest(long id)
        {
            using (var statement = Prepare("UPDATE ai_registration_requests SET state='dismissed', failed=0 " +
                "WHERE id=? AND state IN ('pending','ready')"))
            {
                Check(Native.sqlite3_bind_int64(statement.Handle, 1, id), Ok);
                Check(Native.sqlite3_step(statement.Handle), Done);
                return Native.sqlite3_changes(database) == 1;
            }
        }

        private static void ValidateAiInput(string input, int imageCount, int documentCount = 0)
        {
            if (imageCount < 0 || imageCount > MaxAiImages)
                throw new ArgumentException("캡처는 자료마다 최대 5장까지 저장할 수 있습니다.");
            if (documentCount < 0 || documentCount > MaxAiDocuments)
                throw new ArgumentException("첨부 문서는 자료마다 최대 4개까지 저장할 수 있습니다.");
            if (input == null || input.Length > MaxAiInputLength || input.IndexOf('\0') >= 0 ||
                (String.IsNullOrWhiteSpace(input) && imageCount == 0 && documentCount == 0))
                throw new ArgumentException("첨부 문서나 캡처를 추가하거나 8,000자 이내의 원문을 입력하세요.");
        }

        private static void ValidateAiMemo(string memo)
        {
            if (memo == null || memo.Length > MaxAiMemoLength || memo.IndexOf('\0') >= 0)
                throw new ArgumentException("메모는 2,000자 이내로 입력하세요.");
        }

        private static string ValidateAiTitle(string title)
        {
            string value = title == null ? "" : title.Trim();
            if (value.Length == 0 || value.Length > MaxAiTitleLength)
                throw new ArgumentException("업무 제목은 1~200자로 입력하세요.");
            foreach (char character in value)
                if (Char.IsControl(character))
                    throw new ArgumentException("업무 제목에 올바르지 않은 문자가 있습니다.");
            return value;
        }

        private static List<AiTaskProposal> NormalizeAiProposals(IEnumerable<AiTaskProposal> proposals)
        {
            if (proposals == null)
                throw new ArgumentException("AI의 업무 제안을 저장할 수 없습니다.");

            var normalized = new List<AiTaskProposal>();
            var seen = new HashSet<string>(StringComparer.Ordinal);
            foreach (AiTaskProposal proposal in proposals)
            {
                if (normalized.Count == MaxAiTitles || proposal == null)
                    throw new ArgumentException("AI의 업무 제안을 저장할 수 없습니다.");

                string title = ValidateAiTitle(proposal.Title);
                string evidence = String.IsNullOrWhiteSpace(proposal.DateEvidence) ? null : proposal.DateEvidence.Trim();
                bool dated = proposal.DateStatus == AiDateStatus.Explicit || proposal.DateStatus == AiDateStatus.Inferred;
                if (!Enum.IsDefined(typeof(AiDateStatus), proposal.DateStatus) || dated != proposal.DueDate.HasValue ||
                    (dated && evidence == null) || (proposal.DateStatus == AiDateStatus.None && evidence != null))
                    throw new ArgumentException("AI 제안의 날짜, 날짜 유형 또는 근거가 올바르지 않습니다.");
                if (evidence != null)
                {
                    if (evidence.Length > MaxAiDateEvidenceLength)
                        throw new ArgumentException("AI 제안의 날짜 근거는 300자 이내여야 합니다.");
                    foreach (char character in evidence)
                        if (Char.IsControl(character))
                            throw new ArgumentException("AI 제안의 날짜 근거에 올바르지 않은 문자가 있습니다.");
                }

                DateTime? date = proposal.DueDate.HasValue
                    ? DateTime.SpecifyKind(proposal.DueDate.Value.Date, DateTimeKind.Unspecified)
                    : (DateTime?)null;
                if (!seen.Add(AiProposalKey(title, date)))
                    throw new ArgumentException("제목과 날짜가 같은 업무가 AI 제안에 반복되었습니다.");
                normalized.Add(new AiTaskProposal(title, date, proposal.DateStatus, evidence, proposal.IsApproved));
            }
            return normalized;
        }

        private static string AiProposalKey(string title, DateTime? date)
        {
            // Titles cannot contain NUL, so title and calendar date are distinct key components.
            return title + "\0" + FormatLocalDate(date);
        }

        private static List<AiAnalysisImage> NormalizeAiImages(IEnumerable<AiAnalysisImage> images)
        {
            var attachments = new List<AiAnalysisImage>();
            if (images == null)
                return attachments;
            foreach (AiAnalysisImage image in images)
            {
                if (attachments.Count == MaxAiImages)
                    throw new ArgumentException("캡처는 자료마다 최대 5장까지 저장할 수 있습니다.");
                ValidateAiImage(image);
                attachments.Add(image);
            }
            return attachments;
        }

        private static void ValidateAiImage(AiAnalysisImage image)
        {
            if (image == null || image.Data == null || image.Data.Length == 0 || image.Data.Length > MaxAiImageBytes)
                throw new ArgumentException("각 캡처는 최대 5MB여야 합니다.");
            byte[] data = image.Data;
            bool png = image.MediaType == "image/png" && data.Length >= 8 &&
                data[0] == 137 && data[1] == 80 && data[2] == 78 && data[3] == 71 &&
                data[4] == 13 && data[5] == 10 && data[6] == 26 && data[7] == 10;
            bool jpeg = image.MediaType == "image/jpeg" && data.Length >= 4 &&
                data[0] == 255 && data[1] == 216 && data[2] == 255 && data[data.Length - 2] == 255 &&
                data[data.Length - 1] == 217;
            if (!png && !jpeg)
                throw new ArgumentException("PNG 또는 JPEG 캡처를 붙여넣으세요.");
        }

        private void InsertAiImages(long id, int start, List<AiAnalysisImage> images)
        {
            for (int i = 0; i < images.Count; i++)
            {
                AiAnalysisImage image = images[i];
                using (var statement = Prepare("INSERT INTO ai_registration_images " +
                    "(request_id,position,media_type,data) VALUES (?,?,?,?)"))
                {
                    Check(Native.sqlite3_bind_int64(statement.Handle, 1, id), Ok);
                    Check(Native.sqlite3_bind_int64(statement.Handle, 2, start + i), Ok);
                    BindText(statement.Handle, 3, image.MediaType);
                    Check(AiNative.sqlite3_bind_blob(statement.Handle, 4, image.Data, image.Data.Length, new IntPtr(-1)), Ok);
                    Check(Native.sqlite3_step(statement.Handle), Done);
                }
            }
        }

        private List<AiAnalysisImage> ReadAiImages(long id)
        {
            var images = new List<AiAnalysisImage>();
            using (var statement = Prepare("SELECT position,media_type,data FROM ai_registration_images " +
                "WHERE request_id=? ORDER BY position"))
            {
                Check(Native.sqlite3_bind_int64(statement.Handle, 1, id), Ok);
                int result;
                while ((result = Native.sqlite3_step(statement.Handle)) == Row)
                {
                    if (Native.sqlite3_column_int64(statement.Handle, 0) != images.Count || images.Count == MaxAiImages)
                        throw new IOException("저장된 캡처 순서가 올바르지 않습니다.");
                    const int blobType = 4;
                    if (AiNative.sqlite3_column_type(statement.Handle, 2) != blobType)
                        throw new IOException("저장된 캡처의 파일 형식이 올바르지 않습니다.");
                    IntPtr pointer = AiNative.sqlite3_column_blob(statement.Handle, 2);
                    int length = Native.sqlite3_column_bytes(statement.Handle, 2);
                    if (pointer == IntPtr.Zero || length <= 0 || length > MaxAiImageBytes)
                        throw new IOException("저장된 캡처의 크기가 올바르지 않습니다.");
                    var data = new byte[length];
                    Marshal.Copy(pointer, data, 0, length);
                    var image = new AiAnalysisImage(ReadText(statement.Handle, 1), data);
                    ValidateAiImage(image);
                    images.Add(image);
                }
                Check(result, Done);
            }
            return images;
        }

        private List<AiTaskProposal> ReadAiProposals(long id, bool legacy = false)
        {
            var proposals = new List<AiTaskProposal>();
            string dateColumns = legacy ? "NULL,0,NULL,0" : "due_date,date_status,date_evidence,approved";
            using (var statement = Prepare("SELECT position,title," + dateColumns +
                " FROM ai_registration_items WHERE request_id=? ORDER BY position"))
            {
                Check(Native.sqlite3_bind_int64(statement.Handle, 1, id), Ok);
                int result;
                while ((result = Native.sqlite3_step(statement.Handle)) == Row)
                {
                    if (Native.sqlite3_column_int64(statement.Handle, 0) != proposals.Count || proposals.Count == MaxAiTitles)
                        throw new IOException("저장된 AI 제안 순서가 올바르지 않습니다.");
                    string dateText = ReadText(statement.Handle, 2);
                    DateTime? date = dateText == null ? (DateTime?)null :
                        DateTime.ParseExact(dateText, "yyyy-MM-dd", CultureInfo.InvariantCulture);
                    long dateStatus = Native.sqlite3_column_int64(statement.Handle, 3);
                    long approved = Native.sqlite3_column_int64(statement.Handle, 5);
                    if (dateStatus < 0 || dateStatus > (int)AiDateStatus.Unreadable || approved < 0 || approved > 1)
                        throw new IOException("저장된 AI 제안의 날짜 유형 또는 승인 상태가 올바르지 않습니다.");
                    proposals.Add(new AiTaskProposal(ReadText(statement.Handle, 1), date,
                        (AiDateStatus)dateStatus, ReadText(statement.Handle, 4), approved == 1));
                }
                Check(result, Done);
            }
            return NormalizeAiProposals(proposals);
        }

        private void MarkAiProposalApproved(long id, int position)
        {
            SetAiProposalApproval(id, position, true);
        }

        private void SetAiProposalApproval(long id, int position, bool approved)
        {
            using (var statement = Prepare("UPDATE ai_registration_items SET approved=? WHERE request_id=? AND position=?"))
            {
                Check(Native.sqlite3_bind_int64(statement.Handle, 1, approved ? 1 : 0), Ok);
                Check(Native.sqlite3_bind_int64(statement.Handle, 2, id), Ok);
                Check(Native.sqlite3_bind_int64(statement.Handle, 3, position), Ok);
                Check(Native.sqlite3_step(statement.Handle), Done);
            }
        }

        private string ReadAiState(long id, out long revision)
        {
            using (var statement = Prepare("SELECT state,revision FROM ai_registration_requests WHERE id=?"))
            {
                Check(Native.sqlite3_bind_int64(statement.Handle, 1, id), Ok);
                int result = Native.sqlite3_step(statement.Handle);
                revision = 0;
                if (result == Done)
                    return null;
                Check(result, Row);
                revision = Native.sqlite3_column_int64(statement.Handle, 1);
                return ReadText(statement.Handle, 0);
            }
        }

        private void SetAiState(long id, string state)
        {
            using (var statement = Prepare("UPDATE ai_registration_requests SET state=?, failed=0 WHERE id=?"))
            {
                BindText(statement.Handle, 1, state);
                Check(Native.sqlite3_bind_int64(statement.Handle, 2, id), Ok);
                Check(Native.sqlite3_step(statement.Handle), Done);
            }
        }

        private long AddAiTask(long requestId, string title, DateTime? date)
        {
            Add(title, null);
            long taskId = ReadLastInsertedRowId();
            LinkAiTaskSource(taskId, requestId);
            if (!date.HasValue)
                return taskId;
            using (var statement = Prepare("INSERT INTO task_deadlines (task_id,due_date) VALUES (?,?)"))
            {
                Check(Native.sqlite3_bind_int64(statement.Handle, 1, taskId), Ok);
                BindText(statement.Handle, 2, FormatLocalDate(date));
                Check(Native.sqlite3_step(statement.Handle), Done);
            }
            return taskId;
        }

        private static class AiNative
        {
            private const string Dll = "winsqlite3.dll";
            [DllImport(Dll, CallingConvention = CallingConvention.Cdecl)]
            internal static extern int sqlite3_bind_blob(IntPtr stmt, int index, byte[] value, int bytes, IntPtr destructor);
            [DllImport(Dll, CallingConvention = CallingConvention.Cdecl)]
            internal static extern IntPtr sqlite3_column_blob(IntPtr stmt, int column);
            [DllImport(Dll, CallingConvention = CallingConvention.Cdecl)]
            internal static extern int sqlite3_column_type(IntPtr stmt, int column);
        }
    }
}
