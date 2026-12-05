using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;

namespace ScheduleHelperSample
{
internal sealed class AnnualCandidate
{
    internal string Title, Category, Anchor, State;
    internal DateTime Observed, Preparation;
    internal int ObservationYears, Year;
    internal long? TaskId;
}

internal sealed partial class TaskStore
{
    private void EnsureWorkspaceSchema()
    {
        EnsureChatSchema();
        EnsureTaskPlanSchema();
        Execute("CREATE TABLE IF NOT EXISTS task_board(task_id INTEGER PRIMARY KEY REFERENCES tasks(id) ON DELETE " +
                "CASCADE,state TEXT NOT NULL,category TEXT NOT NULL DEFAULT '',recheck_date TEXT)");
        Execute("CREATE TABLE IF NOT EXISTS task_history(id INTEGER PRIMARY KEY,task_id INTEGER NOT NULL,title " +
                "TEXT NOT NULL,event TEXT NOT NULL,at_utc TEXT NOT NULL)");
        Execute("CREATE TRIGGER IF NOT EXISTS workspace_add AFTER INSERT ON tasks BEGIN INSERT INTO " +
                "task_history(task_id,title,event,at_utc) " +
                "VALUES(NEW.id,NEW.title,'등록',strftime('%Y-%m-%dT%H:%M:%fZ','now')); END");
        Execute(
            "CREATE TRIGGER IF NOT EXISTS workspace_edit AFTER UPDATE OF title,reminder_at,completed_at ON tasks " +
            "WHEN OLD.title IS NOT NEW.title OR OLD.reminder_at IS NOT NEW.reminder_at OR OLD.completed_at IS NOT " +
            "NEW.completed_at BEGIN INSERT INTO task_history(task_id,title,event,at_utc) " +
            "VALUES(NEW.id,NEW.title,CASE WHEN OLD.completed_at IS NULL AND NEW.completed_at IS NOT NULL THEN " +
            "'완료' ELSE '편집' END,strftime('%Y-%m-%dT%H:%M:%fZ','now')); END");
        Execute("CREATE TABLE IF NOT EXISTS annual_observations(title TEXT NOT NULL,category TEXT NOT " +
                "NULL,observed TEXT NOT NULL,anchor TEXT NOT NULL,PRIMARY KEY(title,category,observed))");
        Execute(
            "CREATE TABLE IF NOT EXISTS academic_events(name TEXT NOT NULL,day TEXT NOT NULL,PRIMARY KEY(name,day))");
        Execute("CREATE TABLE IF NOT EXISTS annual_decisions(title TEXT NOT NULL,category TEXT NOT NULL,year " +
                "INTEGER NOT NULL,state TEXT NOT NULL,task_id INTEGER,PRIMARY KEY(title,category,year))");
    }

    private void WorkspaceChange(string sql, params string[] values)
    {
        using (var stmt = Prepare(sql))
        {
            for (int i = 0; i < values.Length; i++)
                BindText(stmt.Handle, i + 1, values[i]);
            Check(Native.sqlite3_step(stmt.Handle), Done);
        }
    }

    internal List<string[]> WorkspaceRows(string sql, int columns, params string[] values)
    {
        var rows = new List<string[]>();
        using (var stmt = Prepare(sql))
        {
            for (int i = 0; i < values.Length; i++)
                BindText(stmt.Handle, i + 1, values[i]);
            int result;
            while ((result = Native.sqlite3_step(stmt.Handle)) == Row)
            {
                var row = new string[columns];
                for (int i = 0; i < columns; i++)
                    row[i] = ReadText(stmt.Handle, i);
                rows.Add(row);
            }
            Check(result, Done);
        }
        return rows;
    }

    internal IReadOnlyDictionary<long, string> ListBoardStates()
    {
        return WorkspaceRows("SELECT task_id,state FROM task_board", 2)
            .ToDictionary(r => Int64.Parse(r[0]), r => r[1]);
    }

    internal const string WaitingState = "기다리는 중";
    internal void SetBoardState(long id, string state)
    {
        SetBoardDetails(id, state, null, null);
    }

    internal void SetBoardDetails(long id, string state, string category, DateTime? recheck)
    {
        if (!new[] { "할 일", "하는 중", WaitingState }.Contains(state))
            throw new ArgumentException("진행 상태를 확인하세요.");
        string key = id.ToString(CultureInfo.InvariantCulture);
        WriteTransaction(delegate {
            if (WorkspaceRows("SELECT id FROM tasks WHERE id=? AND completed_at IS NULL AND " + ActiveTaskFilter, 1,
                              key)
                    .Count == 0)
                throw new InvalidOperationException("이미 완료되었거나 보관된 업무입니다.");
            WorkspaceChange("INSERT OR IGNORE INTO task_board(task_id,state) VALUES(?,'할 일')", key);
            WorkspaceChange(
                "UPDATE task_board SET state=?,category=COALESCE(?,category),recheck_date=? WHERE task_id=?", state,
                category, state == WaitingState && recheck.HasValue ? CalendarDate(recheck.Value) : null, key);
            WorkspaceChange(
                "INSERT INTO task_history(task_id,title,event,at_utc) SELECT id,title,?,? FROM tasks WHERE id=?",
                state, FormatDate(DateTime.UtcNow), key);
        });
    }

    internal List<string[]> ListWaitingChecks(DateTime today)
    {
        return WorkspaceRows("SELECT t.id,t.title,b.recheck_date FROM tasks t JOIN task_board b ON t.id=b.task_id " +
                             "WHERE b.state=? AND b.recheck_date<=? AND t.completed_at IS NULL AND NOT EXISTS " +
                             "(SELECT 1 FROM task_archive a WHERE a.task_id=t.id) ORDER BY b.recheck_date",
                             3, WaitingState, CalendarDate(today));
    }

    internal string WorkspaceSetting(string key)
    {
        var row = WorkspaceRows("SELECT value FROM sample_settings WHERE key=?", 1, key).FirstOrDefault();
        return row == null ? null : row[0];
    }
    internal void SetWorkspaceSetting(string key, string value)
    {
        WorkspaceChange("INSERT OR REPLACE INTO sample_settings(key,value) VALUES(?,?)", key, value);
    }
    internal List<string[]> ListHistory()
    {
        return WorkspaceRows("SELECT at_utc,title,event FROM task_history ORDER BY id DESC LIMIT 1000", 3);
    }

    internal static string CalendarDate(DateTime day)
    {
        return day.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
    }
    internal static DateTime ParseCalendar(string value)
    {
        return DateTime.ParseExact(value, "yyyy-MM-dd", CultureInfo.InvariantCulture);
    }

    internal void ImportCalendarRows(IEnumerable<string[]> records, bool academic, long? draftId = null)
    {
        WriteTransaction(delegate {
            if (draftId.HasValue &&
                !WorkspaceRows("SELECT id FROM history_import_drafts WHERE state='ready' AND id=?", 1,
                               draftId.Value.ToString())
                     .Any())
                throw new InvalidOperationException("이미 처리한 이관 자료입니다.");
            foreach (var row in records)
            {
                if (row.Length != (academic ? 2 : 4) || String.IsNullOrWhiteSpace(row[0]) ||
                    row.Any(s => s == null || s.Length > 300 || s.IndexOf('\0') >= 0))
                    throw new FormatException("제목과 표준 양식의 열 수를 확인하세요.");
                string day = CalendarDate(ParseCalendar(row[1].Trim()));
                if (academic)
                    WorkspaceChange("INSERT OR IGNORE INTO academic_events(name,day) VALUES(?,?)", row[0].Trim(),
                                    day);
                else
                    WorkspaceChange(
                        "INSERT OR REPLACE INTO annual_observations(title,observed,category,anchor) VALUES(?,?,?,?)",
                        row[0].Trim(), day, row[2].Trim(), row[3].Trim());
            }
            if (draftId.HasValue)
                WorkspaceChange("UPDATE history_import_drafts SET state='done' WHERE id=?", draftId.Value.ToString());
        });
    }

    internal List<string[]> AcademicEvents()
    {
        return WorkspaceRows("SELECT name,day FROM academic_events ORDER BY day", 2);
    }

    internal List<AnnualCandidate> AnnualCandidates(int year)
    {
        var events = AcademicEvents().Select(r => new { Name = r[0], Day = ParseCalendar(r[1]) }).ToList();
        var decisions = WorkspaceRows("SELECT title,category,state,task_id FROM annual_decisions WHERE year=?", 4,
                                      year.ToString(CultureInfo.InvariantCulture))
                            .ToDictionary(r => Tuple.Create(r[0], r[1]));
        var result = new List<AnnualCandidate>();
        var observations = WorkspaceRows(
            "SELECT title,category,observed,anchor FROM annual_observations WHERE observed<? ORDER BY observed DESC",
            4, CalendarDate(new DateTime(year, 1, 1)));
        foreach (var group in observations.GroupBy(r => Tuple.Create(r[0], r[1])))
        {
            var row = group.First();
            DateTime previous = ParseCalendar(row[2]);
            DateTime projected = previous.AddYears(year - previous.Year);
            var oldEvent = events.Where(e => e.Name == row[3] && e.Day.Year == previous.Year)
                               .OrderBy(e => Math.Abs((e.Day - previous).Days))
                               .FirstOrDefault();
            var nextEvent =
                oldEvent == null
                    ? null
                    : events.Where(e => e.Name == row[3] && e.Day.Year == year)
                          .OrderBy(e => Math.Abs((e.Day - oldEvent.Day.AddYears(year - previous.Year)).Days))
                          .FirstOrDefault();
            if (nextEvent != null)
                projected = nextEvent.Day.AddDays((previous - oldEvent.Day).Days);
            string[] decision;
            decisions.TryGetValue(group.Key, out decision);
            result.Add(new AnnualCandidate { Year = year, Title = row[0], Category = row[1], Observed = previous,
                                             Preparation = projected, Anchor = nextEvent == null ? "" : row[3],
                                             ObservationYears =
                                                 group.Select(r => ParseCalendar(r[2]).Year).Distinct().Count(),
                                             State = decision == null ? "확인 대기" : decision[2],
                                             TaskId = decision == null || decision[3] == null
                                             ? (long ?) null: Int64.Parse(decision[3]) });
        }
        return result.OrderBy(r => r.Preparation).ToList();
    }

    internal void DecideAnnual(int year, AnnualCandidate candidate, string decision)
    {
        if (!new[] { "올해도 진행", "아직 모름", "올해 해당 없음", "다시 올 수 있음" }.Contains(decision))
            throw new ArgumentException("연간 업무 결정을 확인하세요.");
        WriteTransaction(delegate {
            var actual =
                AnnualCandidates(year).Single(r => r.Title == candidate.Title && r.Category == candidate.Category);
            if (actual.State != candidate.State || actual.TaskId != candidate.TaskId)
                throw new InvalidOperationException("연간 업무 상태가 바뀌었습니다.");
            if (actual.TaskId.HasValue)
                throw new InvalidOperationException("이미 업무로 전환했습니다.");
            long? id = null;
            if (decision == "올해도 진행")
            {
                Add(actual.Title, null);
                id = ReadLastInsertedRowId();
                WorkspaceChange("INSERT INTO task_board(task_id,state,category) VALUES(?,'할 일',?)",
                                id.Value.ToString(), actual.Category);
            }
            WorkspaceChange(
                "INSERT OR REPLACE INTO annual_decisions(title,category,year,state,task_id) VALUES(?,?,?,?,?)",
                actual.Title, actual.Category, year.ToString(), decision, id.HasValue ? id.Value.ToString() : null);
        });
    }
}
}
