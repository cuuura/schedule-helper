using System;
using System.Collections.Generic;
using System.Globalization;

namespace ScheduleHelperSample
{
    internal sealed class SampleRecurrence
    {
        public readonly long Id;
        public readonly string Title;
        public readonly DateTime FirstDate;
        public readonly int IntervalDays;
        public readonly bool IsActive;

        internal SampleRecurrence(long id, string title, DateTime firstDate, int intervalDays, bool isActive)
        {
            Id = id;
            Title = title;
            FirstDate = firstDate;
            IntervalDays = intervalDays;
            IsActive = isActive;
        }
    }

    internal sealed partial class TaskStore
    {
        private void EnsureRecurrenceSchema()
        {
            Execute("CREATE TABLE IF NOT EXISTS recurrence_rules (" +
                "id INTEGER PRIMARY KEY, title TEXT NOT NULL, first_date TEXT NOT NULL, " +
                "interval_days INTEGER NOT NULL CHECK (interval_days IN (1, 7)), " +
                "is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)))");
            Execute("CREATE TABLE IF NOT EXISTS recurrence_occurrences (" +
                "rule_id INTEGER NOT NULL REFERENCES recurrence_rules(id), occurrence_date TEXT NOT NULL, " +
                "task_id INTEGER NOT NULL UNIQUE REFERENCES tasks(id), PRIMARY KEY (rule_id, occurrence_date))");
        }

        internal long AddRecurrence(string title, DateTime firstDate, int intervalDays)
        {
            if (String.IsNullOrWhiteSpace(title))
                throw new ArgumentException("반복 업무 제목을 입력하세요.", "title");
            if (intervalDays != 1 && intervalDays != 7)
                throw new ArgumentOutOfRangeException("intervalDays", "매일 또는 매주 반복만 지원합니다.");

            long id = 0;
            WriteTransaction(delegate
            {
                using (var statement = Prepare("INSERT INTO recurrence_rules (title, first_date, interval_days) VALUES (?, ?, ?)"))
                {
                    BindText(statement.Handle, 1, title.Trim());
                    BindText(statement.Handle, 2, FormatLocalDate(firstDate));
                    Check(Native.sqlite3_bind_int64(statement.Handle, 3, intervalDays), Ok);
                    Check(Native.sqlite3_step(statement.Handle), Done);
                }
                id = ReadLastInsertedRowId();
            });
            return id;
        }

        internal IReadOnlyList<SampleRecurrence> ListRecurrences()
        {
            var rules = new List<SampleRecurrence>();
            using (var statement = Prepare("SELECT id, title, first_date, interval_days, is_active FROM recurrence_rules ORDER BY id"))
            {
                int result;
                while ((result = Native.sqlite3_step(statement.Handle)) == Row)
                {
                    string title = ReadText(statement.Handle, 1);
                    long intervalDays = Native.sqlite3_column_int64(statement.Handle, 3);
                    long active = Native.sqlite3_column_int64(statement.Handle, 4);
                    if (String.IsNullOrWhiteSpace(title) || (intervalDays != 1 && intervalDays != 7) || (active != 0 && active != 1))
                        throw new FormatException("반복 규칙의 제목, 간격 또는 상태가 올바르지 않습니다.");
                    rules.Add(new SampleRecurrence(Native.sqlite3_column_int64(statement.Handle, 0), title,
                        ParseRecurrenceDate(ReadText(statement.Handle, 2)), (int)intervalDays, active == 1));
                }
                Check(result, Done);
            }
            return rules;
        }

        internal int MaterializeRecurrences(DateTime throughDate)
        {
            DateTime through = throughDate.Date;
            int created = 0;
            WriteTransaction(delegate
            {
                foreach (var rule in ListRecurrences())
                {
                    if (rule.IsActive)
                        created = checked(created + MaterializeRule(rule, through));
                }
            });
            return created;
        }

        internal bool StopRecurrence(long ruleId, DateTime throughDate)
        {
            bool stopped = false;
            WriteTransaction(delegate
            {
                foreach (var rule in ListRecurrences())
                {
                    if (rule.Id != ruleId || !rule.IsActive)
                        continue;

                    MaterializeRule(rule, throughDate.Date);
                    using (var statement = Prepare("UPDATE recurrence_rules SET is_active = 0 WHERE id = ?"))
                    {
                        Check(Native.sqlite3_bind_int64(statement.Handle, 1, ruleId), Ok);
                        Check(Native.sqlite3_step(statement.Handle), Done);
                    }
                    stopped = true;
                    break;
                }
            });
            return stopped;
        }

        private int MaterializeRule(SampleRecurrence rule, DateTime through)
        {
            DateTime? latest = ReadLatestOccurrenceDate(rule.Id);
            DateTime occurrence = rule.FirstDate;
            if (latest.HasValue)
            {
                if ((through - latest.Value).Days < rule.IntervalDays)
                    return 0;
                occurrence = latest.Value.AddDays(rule.IntervalDays);
            }

            int created = 0;
            while (occurrence <= through)
            {
                AddOccurrence(rule, occurrence);
                created++;
                // Test the remaining span before adding days, including DateTime.MaxValue.
                if ((through - occurrence).Days < rule.IntervalDays)
                    break;
                occurrence = occurrence.AddDays(rule.IntervalDays);
            }
            return created;
        }

        private DateTime? ReadLatestOccurrenceDate(long ruleId)
        {
            using (var statement = Prepare("SELECT MAX(occurrence_date) FROM recurrence_occurrences WHERE rule_id = ?"))
            {
                Check(Native.sqlite3_bind_int64(statement.Handle, 1, ruleId), Ok);
                Check(Native.sqlite3_step(statement.Handle), Row);
                string latest = ReadText(statement.Handle, 0);
                return latest == null ? (DateTime?)null : ParseRecurrenceDate(latest);
            }
        }

        private void AddOccurrence(SampleRecurrence rule, DateTime date)
        {
            // Each occurrence has its own editable task and date-only deadline.
            Add(rule.Title, null);
            long taskId = ReadLastInsertedRowId();
            string occurrenceDate = FormatLocalDate(date);
            using (var deadline = Prepare("INSERT INTO task_deadlines (task_id, due_date) VALUES (?, ?)"))
            {
                Check(Native.sqlite3_bind_int64(deadline.Handle, 1, taskId), Ok);
                BindText(deadline.Handle, 2, occurrenceDate);
                Check(Native.sqlite3_step(deadline.Handle), Done);
            }
            using (var occurrence = Prepare("INSERT INTO recurrence_occurrences (rule_id, occurrence_date, task_id) VALUES (?, ?, ?)"))
            {
                Check(Native.sqlite3_bind_int64(occurrence.Handle, 1, rule.Id), Ok);
                BindText(occurrence.Handle, 2, occurrenceDate);
                Check(Native.sqlite3_bind_int64(occurrence.Handle, 3, taskId), Ok);
                Check(Native.sqlite3_step(occurrence.Handle), Done);
            }
        }

        private long ReadLastInsertedRowId()
        {
            using (var statement = Prepare("SELECT last_insert_rowid()"))
            {
                Check(Native.sqlite3_step(statement.Handle), Row);
                return Native.sqlite3_column_int64(statement.Handle, 0);
            }
        }

        private static DateTime ParseRecurrenceDate(string date)
        {
            return DateTime.ParseExact(date, "yyyy-MM-dd", CultureInfo.InvariantCulture);
        }
    }
}
