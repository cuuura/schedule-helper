using System;
using System.Collections.Generic;
using System.Text;

namespace ScheduleHelperSample
{
    internal sealed class AiDocumentSuggestion
    {
        internal readonly string Number;
        internal readonly string Sender;
        internal readonly DateTime? Issued;
        internal readonly string Evidence;

        internal AiDocumentSuggestion(string number, string sender, DateTime? issued, string evidence)
        {
            Number = number;
            Sender = sender;
            Issued = issued;
            Evidence = evidence;
        }
    }

    internal enum AiReceiptReplay { Missing, Applied, Rejected }

    internal sealed partial class TaskStore
    {
        internal const int MaxAiReceiptBytes = 64 * 1024;
        private static readonly Encoding ReceiptEncoding = new UTF8Encoding(false, true);

        private void EnsureAiReceiptSchema()
        {
            Execute("CREATE TABLE IF NOT EXISTS ai_registration_receipts (" +
                "request_id INTEGER PRIMARY KEY REFERENCES ai_registration_requests(id), " +
                "revision INTEGER NOT NULL CHECK(revision >= 0), " +
                "review_mode INTEGER NOT NULL CHECK(review_mode IN (0,1,2)), " +
                "response TEXT NOT NULL CHECK(length(CAST(response AS BLOB)) <= 65536))");
            Execute("CREATE TABLE IF NOT EXISTS ai_document_suggestions (" +
                "request_id INTEGER PRIMARY KEY REFERENCES ai_registration_requests(id), " +
                "number TEXT, sender TEXT, issued TEXT, evidence TEXT NOT NULL, " +
                "CHECK(number IS NOT NULL OR sender IS NOT NULL OR issued IS NOT NULL))");
            Execute("CREATE TABLE IF NOT EXISTS ai_reference_notices (" +
                "request_id INTEGER PRIMARY KEY REFERENCES ai_registration_requests(id), " +
                "reason TEXT NOT NULL CHECK(length(reason) BETWEEN 1 AND 300))");
            Execute("CREATE TRIGGER IF NOT EXISTS discard_ai_reference_notice_after_source_change " +
                "AFTER UPDATE OF revision,state ON ai_registration_requests " +
                "WHEN OLD.revision <> NEW.revision OR (OLD.state='ready' AND NEW.state <> 'ready') " +
                "BEGIN DELETE FROM ai_reference_notices WHERE request_id=NEW.id; END");
            Execute("CREATE TRIGGER IF NOT EXISTS discard_ai_document_suggestion_after_source_change " +
                "AFTER UPDATE OF revision,state ON ai_registration_requests " +
                "WHEN OLD.revision <> NEW.revision OR (OLD.state='ready' AND NEW.state <> 'ready') " +
                "BEGIN DELETE FROM ai_document_suggestions WHERE request_id=NEW.id; END");
            Execute("CREATE TRIGGER IF NOT EXISTS discard_ai_receipt_after_source_change " +
                "AFTER UPDATE OF revision,state ON ai_registration_requests " +
                "WHEN OLD.revision <> NEW.revision OR OLD.state <> NEW.state " +
                "BEGIN DELETE FROM ai_registration_receipts WHERE request_id=NEW.id; END");
        }

        internal bool SaveAiReceipt(long id, long revision, string response, AiReviewMode mode)
        {
            if (response == null || response.Length > MaxAiReceiptBytes || response.IndexOf('\0') >= 0 ||
                ReceiptEncoding.GetByteCount(response) > MaxAiReceiptBytes)
                throw new FormatException("Claude Code 응답이 저장 한도를 벗어났습니다.");
            if (!Enum.IsDefined(typeof(AiReviewMode), mode))
                throw new ArgumentException("AI 등록 확인 방식을 선택하세요.");
            using (var row = Prepare("INSERT INTO ai_registration_receipts (request_id,revision,review_mode,response) " +
                "SELECT id,revision,?,? FROM ai_registration_requests WHERE id=? AND revision=? AND state='pending' " +
                "AND NOT EXISTS(SELECT 1 FROM ai_registration_receipts WHERE request_id=?)"))
            {
                Check(Native.sqlite3_bind_int64(row.Handle, 1, (int)mode), Ok);
                BindText(row.Handle, 2, response);
                Check(Native.sqlite3_bind_int64(row.Handle, 3, id), Ok);
                Check(Native.sqlite3_bind_int64(row.Handle, 4, revision), Ok);
                Check(Native.sqlite3_bind_int64(row.Handle, 5, id), Ok);
                Check(Native.sqlite3_step(row.Handle), Done);
                return Native.sqlite3_changes(database) == 1;
            }
        }

        internal AiReceiptReplay ReplayAiReceipt(long id, long? expectedRevision = null)
        {
            AiReceiptReplay result = AiReceiptReplay.Missing;
            WriteTransaction(delegate
            {
                string response;
                AiReviewMode mode;
                long revision;
                using (var row = Prepare("SELECT a.response,a.review_mode,a.revision FROM ai_registration_receipts a " +
                    "JOIN ai_registration_requests r ON r.id=a.request_id AND r.revision=a.revision " +
                    "WHERE a.request_id=? AND r.state='pending'"))
                {
                    Check(Native.sqlite3_bind_int64(row.Handle, 1, id), Ok);
                    int step = Native.sqlite3_step(row.Handle);
                    if (step == Done) return;
                    Check(step, Row);
                    revision = Native.sqlite3_column_int64(row.Handle, 2);
                    if (expectedRevision.HasValue && revision != expectedRevision.Value) return;
                    response = ReadText(row.Handle, 0);
                    mode = (AiReviewMode)Native.sqlite3_column_int64(row.Handle, 1);
                }

                List<AiTaskProposal> proposals;
                AiDocumentSuggestion suggestion;
                string referenceReason;
                try { proposals = NormalizeAiProposals(AiTaskClient.ParseReceipt(response, out suggestion, out referenceReason)); }
                catch (FormatException)
                {
                    RejectAiReceipt(id, revision);
                    result = AiReceiptReplay.Rejected;
                    return;
                }
                catch (ArgumentException)
                {
                    RejectAiReceipt(id, revision);
                    result = AiReceiptReplay.Rejected;
                    return;
                }

                if (SaveAiResponseCore(id, proposals, revision, mode))
                {
                    if (suggestion != null) SaveAiDocumentSuggestion(id, suggestion);
                    if (referenceReason != null)
                    {
                        using (var notice = Prepare("INSERT INTO ai_reference_notices(request_id,reason) VALUES (?,?)"))
                        {
                            Check(Native.sqlite3_bind_int64(notice.Handle, 1, id), Ok);
                            BindText(notice.Handle, 2, referenceReason);
                            Check(Native.sqlite3_step(notice.Handle), Done);
                        }
                    }
                    result = AiReceiptReplay.Applied;
                }
            });
            return result;
        }

        internal void ReplayPendingAiReceipts()
        {
            var ids = new List<long>();
            using (var rows = Prepare("SELECT request_id FROM ai_registration_receipts ORDER BY request_id"))
            {
                int step;
                while ((step = Native.sqlite3_step(rows.Handle)) == Row)
                    ids.Add(Native.sqlite3_column_int64(rows.Handle, 0));
                Check(step, Done);
            }
            foreach (long id in ids)
                ReplayAiReceipt(id);
        }

        internal string ReadAiReferenceReason(long id)
        {
            using (var row = Prepare("SELECT reason FROM ai_reference_notices WHERE request_id=?"))
            {
                Check(Native.sqlite3_bind_int64(row.Handle, 1, id), Ok);
                int step = Native.sqlite3_step(row.Handle);
                if (step == Done) return null;
                Check(step, Row);
                return ReadText(row.Handle, 0);
            }
        }

        internal AiDocumentSuggestion ReadAiDocumentSuggestion(long id)
        {
            using (var row = Prepare("SELECT number,sender,issued,evidence FROM ai_document_suggestions WHERE request_id=?"))
            {
                Check(Native.sqlite3_bind_int64(row.Handle, 1, id), Ok);
                int step = Native.sqlite3_step(row.Handle);
                if (step == Done) return null;
                Check(step, Row);
                string issued = ReadText(row.Handle, 2);
                return new AiDocumentSuggestion(ReadText(row.Handle, 0), ReadText(row.Handle, 1),
                    issued == null ? (DateTime?)null : ParseCalendar(issued), ReadText(row.Handle, 3));
            }
        }

        private void SaveAiDocumentSuggestion(long id, AiDocumentSuggestion suggestion)
        {
            using (var row = Prepare("INSERT INTO ai_document_suggestions(request_id,number,sender,issued,evidence) VALUES (?,?,?,?,?)"))
            {
                Check(Native.sqlite3_bind_int64(row.Handle, 1, id), Ok);
                BindText(row.Handle, 2, suggestion.Number);
                BindText(row.Handle, 3, suggestion.Sender);
                BindText(row.Handle, 4, FormatLocalDate(suggestion.Issued));
                BindText(row.Handle, 5, suggestion.Evidence);
                Check(Native.sqlite3_step(row.Handle), Done);
            }
        }

        private void RejectAiReceipt(long id, long revision)
        {
            MarkAiAnalysisFailed(id, revision);
            using (var statement = Prepare("DELETE FROM ai_registration_receipts WHERE request_id=?"))
            {
                Check(Native.sqlite3_bind_int64(statement.Handle, 1, id), Ok);
                Check(Native.sqlite3_step(statement.Handle), Done);
            }
        }
    }
}
