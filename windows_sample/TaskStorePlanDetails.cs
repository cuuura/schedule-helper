using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;

namespace ScheduleHelperSample
{
internal sealed class TaskPlanDetail
{
    internal long Id;
    internal string Category = "", Condition = "", CompletionCheck = "", AnchorEvent = "";
    internal int Priority, LeadDays;
    internal long? AnchorTask;
    internal DateTime? InternalDue, SuggestedStart;
    internal TimeSpan? DueTime;
}

internal sealed partial class TaskStore
{
    private void EnsureTaskPlanSchema()
    {
        Execute("CREATE TABLE IF NOT EXISTS task_plan(task_id INTEGER PRIMARY KEY REFERENCES tasks(id)," +
                "internal_due TEXT,due_time TEXT,condition TEXT NOT NULL,completion_check TEXT NOT NULL," +
                "priority INTEGER NOT NULL CHECK(priority BETWEEN 0 AND 2),lead_days INTEGER NOT NULL " +
                "CHECK(lead_days BETWEEN 0 AND 366)," +
                "anchor_task INTEGER REFERENCES tasks(id),anchor_event TEXT,CHECK(anchor_task IS NULL OR " +
                "anchor_event IS NULL))");
        Execute(
            "CREATE TRIGGER IF NOT EXISTS task_plan_cleanup AFTER DELETE ON tasks BEGIN DELETE FROM task_plan " +
            "WHERE task_id=OLD.id; UPDATE task_plan SET anchor_task=NULL,lead_days=0 WHERE anchor_task=OLD.id; END");
        Execute("CREATE TABLE IF NOT EXISTS workspace_cancelled(task_id INTEGER PRIMARY KEY REFERENCES " +
                "tasks(id),at_utc TEXT NOT NULL)");
    }

    internal IReadOnlyDictionary<long, TaskPlanDetail> ReadTaskPlans()
    {
        var result = new Dictionary<long, TaskPlanDetail>();
        var calendar = ReadWorkdayCalendar();
        var deadlines = ListDeadlineDates();
        var events = AcademicEvents().ToLookup(r => r[0], r => ParseCalendar(r[1]));
        foreach (var r in WorkspaceRows("SELECT " +
                                        "t.id,COALESCE(b.category,''),p.internal_due,p.due_time,p.condition,p." +
                                        "completion_check,p.priority,p.lead_days,p.anchor_task,p.anchor_event " +
                                            "FROM tasks t LEFT JOIN task_board b ON b.task_id=t.id LEFT JOIN " +
                                            "task_plan p ON p.task_id=t.id",
                                        10))
        {
            long id = Int64.Parse(r[0]);
            var plan = new TaskPlanDetail {
                Id = id, Category = r[1],
                InternalDue = r[2] == null
                ? (DateTime ?) null: ParseCalendar(r[2]),
                   DueTime = r[3] == null
                   ? (TimeSpan ?) null: TimeSpan.ParseExact(r[3], @"hh\:mm", CultureInfo.InvariantCulture),
                      Condition = r[4] ?? "", CompletionCheck = r[5] ?? "", Priority = Int32.Parse(r[6] ?? "0"),
                      LeadDays = Int32.Parse(r[7] ?? "0"),
                      AnchorTask = r[8] == null ? (long ?) null: Int64.Parse(r[8]), AnchorEvent = r[9] ?? "" };
            DateTime date;
                DateTime? anchor=deadlines.TryGetValue(plan.AnchorTask??id,out date)?date:(DateTime?)null;
                if (plan.AnchorEvent != "")
                {
                    // Prefer the next occurrence on or after the task's own planning year.
                    var basis = anchor ?? ScheduleClock.Today;
                    anchor=events[plan.AnchorEvent].OrderBy(day=>Math.Abs((day-basis).Days)).Select(day=>(DateTime?)day).FirstOrDefault();
                }
                if (anchor.HasValue && (plan.LeadDays > 0 || plan.AnchorEvent != "" || plan.AnchorTask.HasValue))
                    plan.SuggestedStart = calendar.SubtractWorkdays(anchor.Value, plan.LeadDays);
                result[id] = plan;
        }
        return result;
    }

    internal void SaveTaskPlan(TaskPlanDetail plan)
    {
        if (plan.Id <= 0 || plan.Priority < 0 || plan.Priority > 2 || plan.LeadDays < 0 || plan.LeadDays > 366 ||
            plan.Condition.Length > 500 || plan.CompletionCheck.Length > 500 || plan.Category.Length > 100 ||
            (plan.AnchorTask.HasValue &&
             (!String.IsNullOrEmpty(plan.AnchorEvent) || plan.AnchorTask.Value == plan.Id)))
            throw new ArgumentException("업무 상세 값을 확인하세요.");
        WriteTransaction(delegate {
            if (!List().Any(t => t.Id == plan.Id && !t.CompletedUtc.HasValue))
                throw new InvalidOperationException("미완료 업무를 선택하세요.");
            if (plan.AnchorTask.HasValue && !List().Any(t => t.Id == plan.AnchorTask.Value))
                throw new InvalidOperationException("기준 업무가 없습니다.");
            string id = plan.Id.ToString();
            WorkspaceChange("INSERT OR IGNORE INTO task_board(task_id,state) VALUES(?,'할 일')", id);
            WorkspaceChange("UPDATE task_board SET category=? WHERE task_id=?", plan.Category.Trim(), id);
            WorkspaceChange("INSERT OR REPLACE INTO " +
                            "task_plan(task_id,internal_due,due_time,condition,completion_check,priority,lead_days," +
                            "anchor_task,anchor_event) VALUES(?,?,?,?,?,?,?,?,?)",
                            id, plan.InternalDue.HasValue ? CalendarDate(plan.InternalDue.Value) : null,
                            plan.DueTime.HasValue ? plan.DueTime.Value.ToString(@"hh\:mm") : null, plan.Condition,
                            plan.CompletionCheck, plan.Priority.ToString(), plan.LeadDays.ToString(),
                            plan.AnchorTask.HasValue ? plan.AnchorTask.ToString() : null,
                            String.IsNullOrEmpty(plan.AnchorEvent) ? null : plan.AnchorEvent);
            WorkspaceChange("INSERT INTO task_history(task_id,title,event,at_utc) SELECT id,title,'업무 상세 " +
                            "변경',? FROM tasks WHERE id=?",
                            FormatDate(DateTime.UtcNow), id);
        });
    }
    internal void ReopenCompleted(SampleTask task)
    {
        if (!task.CompletedUtc.HasValue)
            return;
        WriteTransaction(delegate {
            var current = List().Single(t => t.Id == task.Id);
            if (current.CompletedUtc != task.CompletedUtc)
                throw new InvalidOperationException("완료 상태가 바뀌었습니다.");
            WorkspaceChange("INSERT INTO task_history(task_id,title,event,at_utc) SELECT id,title,'이전 " +
                            "완료',completed_at FROM tasks WHERE id=?",
                            task.Id.ToString());
            WorkspaceChange("UPDATE tasks SET completed_at=NULL WHERE id=?", task.Id.ToString());
        });
    }
    internal void CancelOrdinaryTask(long id)
    {
        if (CanCancelAnnualTask(id))
        {
            CancelAnnualTask(id);
            return;
        }
        WriteTransaction(delegate {
            if (!ArchiveTaskCore(id, false))
                return;
            WorkspaceChange("INSERT OR REPLACE INTO workspace_cancelled(task_id,at_utc) VALUES(?,?)", id.ToString(),
                            FormatDate(DateTime.UtcNow));
            WorkspaceChange("INSERT INTO task_history(task_id,title,event,at_utc) SELECT id,title,'업무 취소',? " +
                            "FROM tasks WHERE id=?",
                            FormatDate(DateTime.UtcNow), id.ToString());
        });
    }
}
}
