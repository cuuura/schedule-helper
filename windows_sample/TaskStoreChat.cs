using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;

namespace ScheduleHelperSample
{
    internal sealed class ChatProposal
    {
        internal string Action,Answer,Date;
        internal static ChatProposal Parse(IDictionary<string,object> data)
        {
            if(data.Count!=3 || !data.ContainsKey("action") || !data.ContainsKey("date") || !data.ContainsKey("answer"))throw new FormatException("대화 응답 형식 오류");
            string action=data["action"] as string,date=data["date"] as string,answer=data["answer"] as string;
            if((action!="NONE" && action!="COMPLETE" && action!="DEADLINE") || String.IsNullOrWhiteSpace(answer) || answer.Length>1000 ||
                (action=="DEADLINE" ? date==null : data["date"]!=null))throw new FormatException("지원하지 않는 업무 변경 제안입니다.");
            if(date!=null)TaskStore.ParseCalendar(date);
            return new ChatProposal{Action=action,Date=date,Answer=answer};
        }
    }

    internal sealed partial class TaskStore
    {
        private void EnsureChatSchema()
        {Execute("CREATE TABLE IF NOT EXISTS workspace_chat(id INTEGER PRIMARY KEY,task_id INTEGER NOT NULL,title TEXT NOT NULL,original_due TEXT,question TEXT NOT NULL,answer TEXT,action TEXT,new_due TEXT,state TEXT NOT NULL,applied_at TEXT)");}
        internal long StartChat(SampleTask task,string question)
        {
            if(String.IsNullOrWhiteSpace(question) || question.Length>4000 || question.IndexOf('\0')>=0)throw new ArgumentException("요청을 4,000자 이내로 입력하세요.");
            long id=0;
            WriteTransaction(delegate{
                var current=List().Single(x=>x.Id==task.Id);
                if(current.CompletedUtc.HasValue || current.Title!=task.Title)throw new InvalidOperationException("대상 업무가 변경됐습니다.");
                DateTime due;
                WorkspaceChange("INSERT INTO workspace_chat(task_id,title,original_due,question,state) VALUES(?,?,?,?,'pending')",
                    task.Id.ToString(),task.Title,ListDeadlineDates().TryGetValue(task.Id,out due)?CalendarDate(due):null,question);id=ReadLastInsertedRowId();});
            return id;
        }
        internal List<string[]> ChatRows()
        {return WorkspaceRows("SELECT id,task_id,title,original_due,question,answer,action,new_due,state,applied_at FROM workspace_chat ORDER BY id DESC",10);}
        internal void SaveChat(long id,ChatProposal p)
        { WorkspaceChange("UPDATE workspace_chat SET answer=?,action=?,new_due=?,state=? WHERE id=? AND state='pending'",p.Answer,p.Action,p.Date,p.Action=="NONE"?"answered":"review",id.ToString()); }
        internal void ReviewChat(long id,bool apply)
        {
            WriteTransaction(delegate{
                var r=ChatRows().Single(x=>x[0]==id.ToString());
                if(r[8]!="review")return;
                if(!apply){WorkspaceChange("UPDATE workspace_chat SET state='dismissed' WHERE id=?",r[0]);return;}
                long taskId=Int64.Parse(r[1]);var task=List().SingleOrDefault(t=>t.Id==taskId);
                DateTime deadline;string due=ListDeadlineDates().TryGetValue(taskId,out deadline)?CalendarDate(deadline):null;
                if(task==null || task.Title!=r[2] || task.CompletedUtc.HasValue || due!=r[3])throw new InvalidOperationException("업무가 바뀌었습니다. 제안을 취소하고 다시 요청하세요.");
                string at=FormatDate(DateTime.UtcNow);
                if(r[6]=="COMPLETE")WorkspaceChange("UPDATE tasks SET completed_at=? WHERE id=?",at,r[1]);
                else if(r[6]=="DEADLINE"){ParseCalendar(r[7]);WorkspaceChange("INSERT OR REPLACE INTO task_deadlines(task_id,due_date) VALUES(?,?)",r[1],r[7]);}
                else throw new InvalidOperationException("지원하지 않는 작업입니다.");
                WorkspaceChange("UPDATE workspace_chat SET state='applied',applied_at=? WHERE id=?",at,r[0]);
            });
        }
        internal void UndoChat(long id)
        {
            WriteTransaction(delegate{
                var r=ChatRows().Single(x=>x[0]==id.ToString());if(r[8]!="applied")return;
                var task=List().SingleOrDefault(t=>t.Id==Int64.Parse(r[1]));
                if(task==null || task.Title!=r[2])throw new InvalidOperationException("변경된 업무입니다.");
                if(r[6]=="COMPLETE")WorkspaceChange("UPDATE tasks SET completed_at=NULL WHERE id=? AND completed_at=?",r[1],r[9]);
                else
                {
                    if(task.CompletedUtc.HasValue)throw new InvalidOperationException("완료된 업무입니다.");
                    if(r[3]==null)WorkspaceChange("DELETE FROM task_deadlines WHERE task_id=? AND due_date=?",r[1],r[7]);
                    else WorkspaceChange("UPDATE task_deadlines SET due_date=? WHERE task_id=? AND due_date=?",r[3],r[1],r[7]);
                }
                if(Native.sqlite3_changes(database)!=1)throw new InvalidOperationException("적용 후 업무가 바뀌어서 되돌릴 수 없습니다.");
                WorkspaceChange("UPDATE workspace_chat SET state='undone' WHERE id=?",r[0]);
            });
        }
    }
}
