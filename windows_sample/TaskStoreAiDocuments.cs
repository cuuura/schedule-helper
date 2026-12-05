using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;

namespace ScheduleHelperSample
{
    internal sealed partial class TaskStore
    {
        internal const int MaxAiDocuments = 4;
        internal const int MaxAiDocumentBytes = 20 * 1024 * 1024;
        internal const int MaxAiExtractedDocumentLength = 32000;
        private const string AiDocumentCount = "(SELECT COUNT(*) FROM ai_registration_documents WHERE request_id=r.id)";

        private void EnsureAiDocumentSchema()
        {
            Execute("CREATE TABLE IF NOT EXISTS ai_registration_documents (" +
                "request_id INTEGER NOT NULL REFERENCES ai_registration_requests(id), position INTEGER NOT NULL, " +
                "file_name TEXT NOT NULL, data BLOB NOT NULL, extracted_text TEXT NOT NULL, status TEXT NOT NULL " +
                "CHECK(status IN ('extracted','partial','unprocessed')), detail TEXT NOT NULL, " +
                "PRIMARY KEY(request_id,position))");
        }

        internal long CreateAiRequestWithDocuments(IReadOnlyList<ImportedDocument> documents, string memo,
            IEnumerable<AiAnalysisImage> images = null)
        {
            ValidateAiDocuments(documents);
            return CreateAiRequestCore("", NormalizeAiImages(images), memo, documents);
        }

        internal bool AppendAiRequestDocuments(long id, IReadOnlyList<ImportedDocument> documents,
            IEnumerable<AiAnalysisImage> images = null)
        {
            ValidateAiDocuments(documents);
            var attachments = NormalizeAiImages(images);
            bool updated = false;
            WriteTransaction(delegate
            {
                using (var current = Prepare("SELECT r.input," + AiImageCount + "," + AiDocumentCount +
                    " FROM ai_registration_requests r WHERE r.id=? AND r.state='pending'"))
                {
                    Check(Native.sqlite3_bind_int64(current.Handle, 1, id), Ok);
                    int result = Native.sqlite3_step(current.Handle);
                    if (result == Done)
                        return;
                    Check(result, Row);
                    int imageCount = checked((int)Native.sqlite3_column_int64(current.Handle, 1));
                    int documentCount = checked((int)Native.sqlite3_column_int64(current.Handle, 2));
                    ValidateAiInput(ReadText(current.Handle, 0), imageCount + attachments.Count, documentCount + documents.Count);
                    InsertAiImages(id, imageCount, attachments);
                    InsertAiDocuments(id, documentCount, documents);
                }
                WorkspaceChange("UPDATE ai_registration_requests SET revision=revision+1,failed=0 WHERE id=?", ArchiveKey(id));
                updated = true;
            });
            return updated;
        }

        internal IReadOnlyList<ImportedDocument> ReadAiRequestDocuments(long id, long? expectedRevision = null,
            bool includeData = true)
        {
            using (var original = Prepare("SELECT revision FROM ai_registration_requests WHERE id=? AND state IN ('pending','ready')"))
            {
                VerifyAiSourceRevision(original, id, expectedRevision);
                return ReadAiDocuments(id, includeData);
            }
        }

        private List<ImportedDocument> ReadAiDocuments(long id, bool includeData = true)
        {
            var result = new List<ImportedDocument>();
            using (var statement = Prepare("SELECT position,file_name,extracted_text,status,detail,length(data),typeof(data)" +
                (includeData ? ",data" : "") + " FROM ai_registration_documents WHERE request_id=? ORDER BY position"))
            {
                Check(Native.sqlite3_bind_int64(statement.Handle, 1, id), Ok);
                int state;
                while ((state = Native.sqlite3_step(statement.Handle)) == Row)
                {
                    if (Native.sqlite3_column_int64(statement.Handle, 0) != result.Count || result.Count == MaxAiDocuments)
                        throw new IOException("저장된 첨부 문서의 순서가 올바르지 않습니다.");
                    long length = Native.sqlite3_column_int64(statement.Handle, 5);
                    if (length <= 0 || length > MaxAiDocumentBytes || ReadText(statement.Handle, 6) != "blob")
                        throw new IOException("저장된 첨부 문서 원본이 올바르지 않습니다.");
                    byte[] data = null;
                    if (includeData)
                    {
                        IntPtr pointer = AiNative.sqlite3_column_blob(statement.Handle, 7);
                        if (pointer == IntPtr.Zero)
                            throw new IOException("저장된 첨부 문서 원본을 읽지 못했습니다.");
                        data = new byte[(int)length];
                        Marshal.Copy(pointer, data, 0, data.Length);
                    }
                    var document = new ImportedDocument(ReadText(statement.Handle, 1), data, ReadText(statement.Handle, 2),
                        ReadText(statement.Handle, 3), ReadText(statement.Handle, 4));
                    ValidateAiDocument(document, includeData);
                    result.Add(document);
                }
                Check(state, Done);
            }
            return result;
        }

        private void InsertAiDocuments(long id, int start, IReadOnlyList<ImportedDocument> documents)
        {
            for (int i = 0; i < documents.Count; i++)
            {
                ImportedDocument document = documents[i];
                using (var statement = Prepare("INSERT INTO ai_registration_documents " +
                    "(request_id,position,file_name,data,extracted_text,status,detail) VALUES (?,?,?,?,?,?,?)"))
                {
                    Check(Native.sqlite3_bind_int64(statement.Handle, 1, id), Ok);
                    Check(Native.sqlite3_bind_int64(statement.Handle, 2, start + i), Ok);
                    BindText(statement.Handle, 3, document.FileName);
                    Check(AiNative.sqlite3_bind_blob(statement.Handle, 4, document.Data, document.Data.Length, new IntPtr(-1)), Ok);
                    BindText(statement.Handle, 5, document.ExtractedText);
                    BindText(statement.Handle, 6, document.Status);
                    BindText(statement.Handle, 7, document.Detail);
                    Check(Native.sqlite3_step(statement.Handle), Done);
                }
            }
        }

        private static void ValidateAiDocuments(IReadOnlyList<ImportedDocument> documents)
        {
            if (documents == null || documents.Count == 0 || documents.Count > MaxAiDocuments)
                throw new ArgumentException("자료마다 첨부 문서를 1~4개 선택하세요.");
            foreach (ImportedDocument document in documents)
                ValidateAiDocument(document, true);
        }

        private static void ValidateAiDocument(ImportedDocument document, bool requireData)
        {
            if (document == null || (requireData &&
                (document.Data == null || document.Data.Length == 0 || document.Data.Length > MaxAiDocumentBytes)))
                throw new ArgumentException("첨부 문서는 파일당 최대 20MB여야 합니다.");
            if (String.IsNullOrWhiteSpace(document.FileName) || document.FileName.Length > 255 ||
                document.FileName.IndexOfAny(new[] { '/', '\\' }) >= 0 ||
                !LocalDocumentImporter.IsDocument(document.FileName))
                throw new ArgumentException("첨부 문서의 파일 이름이 올바르지 않습니다.");
            foreach (char c in document.FileName)
                if (Char.IsControl(c))
                    throw new ArgumentException("첨부 문서의 파일 이름이 올바르지 않습니다.");
            if (document.ExtractedText == null || document.ExtractedText.Length > MaxAiExtractedDocumentLength ||
                document.ExtractedText.IndexOf('\0') >= 0 || document.Detail == null || document.Detail.Length > 1000 ||
                document.Detail.IndexOf('\0') >= 0 || (document.Status != "extracted" &&
                document.Status != "partial" && document.Status != "unprocessed") ||
                (document.Status == "unprocessed") != String.IsNullOrWhiteSpace(document.ExtractedText))
                throw new ArgumentException("첨부 문서의 추출 상태가 올바르지 않습니다.");
        }
    }
}
