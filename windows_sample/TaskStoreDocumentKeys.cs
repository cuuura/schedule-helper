using System;
using System.Globalization;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Collections.Generic;

namespace ScheduleHelperSample
{
    internal sealed partial class TaskStore
    {
        private void EnsureDocumentKeys()
        {
            Execute("CREATE TABLE IF NOT EXISTS source_document_keys(request_id INTEGER PRIMARY KEY REFERENCES ai_registration_requests(id),number TEXT NOT NULL,sender TEXT NOT NULL,issued TEXT NOT NULL)");
            Execute("CREATE TRIGGER IF NOT EXISTS keep_extracted_only AFTER UPDATE OF state ON ai_registration_requests "+
                "WHEN NEW.state IN ('approved','dismissed') AND OLD.state<>NEW.state AND (SELECT value FROM sample_settings WHERE key='source_retention')='extracted' BEGIN "+
                "DELETE FROM ai_registration_images WHERE request_id=NEW.id; DELETE FROM ai_registration_documents WHERE request_id=NEW.id; "+
                "UPDATE ai_registration_requests SET input='[원본 미보관 · 추출 결과만 저장]',memo='' WHERE id=NEW.id; END");
            Execute("CREATE INDEX IF NOT EXISTS idx_document_key ON source_document_keys(number,sender,issued)");
            Execute("CREATE TRIGGER IF NOT EXISTS clear_document_key AFTER INSERT ON ai_deleted_sources BEGIN DELETE FROM source_document_keys WHERE request_id=NEW.request_id; END");
        }

        internal string[] SourceKey(long id)
        {
            return WorkspaceRows("SELECT number,sender,issued FROM source_document_keys WHERE request_id=?",3,id.ToString()).FirstOrDefault() ?? new[]{"","",""};
        }

        private static string SourceLabel(string text,string label)
        {
            var match=Regex.Match(text,@"(?m)^\s*(?:"+label+@")[ \t]*[:：]?[ \t]+([^\r\n]{1,160})$");
            return match.Success?match.Groups[1].Value.Trim():"";
        }

        internal void DetectDocumentKey(long id,string text)
        {
            if(text==null || SourceKey(id)[0]!="")return;
            string number=SourceLabel(text,"공문[ ]?번호|문서[ ]?번호"),sender=SourceLabel(text,"발신처|발신"),issued=SourceLabel(text,"시행일|발행일");
            DateTime day;
            if(number!="" && sender!="" && DateTime.TryParseExact(issued,new[]{"yyyy-MM-dd","yyyy.M.d","yyyy.MM.dd"},CultureInfo.InvariantCulture,DateTimeStyles.None,out day))
                SetDocumentKey(id,number,sender,CalendarDate(day));
        }

        internal void SetDocumentKey(long id,string number,string sender,string issued)
        {
            number=Regex.Replace(number.Normalize(NormalizationForm.FormKC).Trim(),@"\s+","").ToUpperInvariant();
            sender=Regex.Replace(sender.Normalize(NormalizationForm.FormKC).Trim(),@"\s+","").ToUpperInvariant();
            if(number.Length==0 || sender.Length==0 || number.Length>160 || sender.Length>160)throw new ArgumentException("문서 번호와 발신처를 확인하세요.");
            WorkspaceChange("INSERT OR REPLACE INTO source_document_keys(request_id,number,sender,issued) SELECT id,?,?,? FROM ai_registration_requests WHERE id=? AND state IN ('pending','ready')",
                number,sender,CalendarDate(ParseCalendar(issued)),id.ToString());
        }

        internal List<string[]> SimilarDocumentTasks(long request)
        {
            return WorkspaceRows("SELECT DISTINCT t.id,t.title FROM source_document_keys a JOIN source_document_keys b ON a.number=b.number AND a.sender=b.sender AND a.issued=b.issued "+
                "JOIN ai_task_sources s ON s.request_id=b.request_id JOIN tasks t ON t.id=s.task_id "+
                "WHERE a.request_id=? AND b.request_id<>a.request_id AND NOT EXISTS(SELECT 1 FROM task_archive x WHERE x.task_id=t.id) ORDER BY t.id",2,request.ToString());
        }

        internal void LinkRequestToTask(long request,long task,int? position)
        {
            WriteTransaction(delegate{
                var pending=ListPendingAiRequests().SingleOrDefault(r=>r.Id==request);
                if(pending==null)return;
                if(!List().Any(t=>t.Id==task)) throw new InvalidOperationException("연결할 업무가 없습니다.");
                if(pending.IsReady && pending.Proposals.Any(p=>!p.IsApproved))
                {
                    if(!position.HasValue || position<0 || position>=pending.Proposals.Count || pending.Proposals[position.Value].IsApproved)
                        throw new ArgumentException("연결할 제안 하나를 선택하세요.");
                    MarkAiProposalApproved(request,position.Value);
                }
                if(!WorkspaceRows("SELECT 1 FROM ai_task_sources WHERE task_id=? AND request_id=?",1,task.ToString(),request.ToString()).Any())
                    LinkAiTaskSource(task,request);
                if(!ReadAiProposals(request).Any(p=>!p.IsApproved))SetAiState(request,"approved");
                WorkspaceChange("INSERT INTO task_history(task_id,title,event,at_utc) SELECT id,title,'관련 공문 연결',? FROM tasks WHERE id=?",FormatDate(DateTime.UtcNow),task.ToString());
            });
        }
    }
}
