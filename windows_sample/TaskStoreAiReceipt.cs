using System;
using System.Collections.Generic;
using System.Text;

namespace ScheduleHelperSample
{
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
                try { proposals = NormalizeAiProposals(AiTaskClient.ParseReceipt(response)); }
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
                    result = AiReceiptReplay.Applied;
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
