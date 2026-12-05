using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;

namespace ScheduleHelperSample
{
    internal enum WorkdayOverrideKind { Default, Holiday, Workday, ShortDay }

    internal sealed class WorkdayOverride
    {
        internal readonly DateTime Date;
        internal readonly WorkdayOverrideKind Kind;
        internal readonly TimeSpan? End;

        internal WorkdayOverride(DateTime date, WorkdayOverrideKind kind, TimeSpan? end)
        {
            Date = date.Date;
            Kind = kind;
            End = end;
        }
    }

    internal sealed class WorkdayCalendar
    {
        private readonly TimeSpan? normalEnd;
        private readonly IReadOnlyDictionary<DateTime, WorkdayOverride> changes;

        internal WorkdayCalendar(TimeSpan? normalEnd, IEnumerable<WorkdayOverride> changes)
        {
            this.normalEnd = normalEnd;
            this.changes = changes.ToDictionary(item => item.Date);
        }

        internal bool IsWorkingDay(DateTime localDate)
        {
            WorkdayOverride day;
            if (changes.TryGetValue(localDate.Date, out day) && day.Kind != WorkdayOverrideKind.Default)
                return day.Kind != WorkdayOverrideKind.Holiday;
            return localDate.DayOfWeek != DayOfWeek.Saturday && localDate.DayOfWeek != DayOfWeek.Sunday
                && !KoreanHolidayTable.IsHoliday(localDate);
        }

        internal TimeSpan? EndOn(DateTime localDate)
        {
            if (!IsWorkingDay(localDate))
                return null;
            WorkdayOverride day;
            return changes.TryGetValue(localDate.Date, out day) && day.Kind == WorkdayOverrideKind.ShortDay ? day.End : normalEnd;
        }

        internal DeadlineStatus Classify(DateTime localNow, DateTime dueDate)
        {
            return TaskStore.ClassifyDeadline(localNow, dueDate, EndOn(dueDate));
        }

        internal DeadlineStatus Classify(DateTime localNow, DateTime dueDate, TimeSpan? explicitTime)
        {
            if (!explicitTime.HasValue)
                return Classify(localNow, dueDate);
            return localNow >= dueDate.Date.Add(explicitTime.Value) ? DeadlineStatus.Overdue : DeadlineStatus.Pending;
        }

        internal DateTime SubtractWorkdays(DateTime date, int count)
        {
            if (count < 0)
                throw new ArgumentOutOfRangeException("count");
            DateTime result = date.Date;
            while (count > 0)
            {
                result = result.AddDays(-1);
                if (IsWorkingDay(result))
                    count--;
            }
            return result;
        }
    }

    internal sealed partial class TaskStore
    {
        internal IReadOnlyList<WorkdayOverride> ListWorkdayOverrides()
        {
            const string prefix = "workday_override:";
            var result = new List<WorkdayOverride>();
            foreach (string[] row in WorkspaceRows("SELECT key,value FROM sample_settings WHERE key GLOB 'workday_override:*' ORDER BY key", 2))
            {
                DateTime date = ParseCalendar(row[0].Substring(prefix.Length));
                if (row[1] == "holiday")
                    result.Add(new WorkdayOverride(date, WorkdayOverrideKind.Holiday, null));
                else if (row[1] == "workday")
                    result.Add(new WorkdayOverride(date, WorkdayOverrideKind.Workday, null));
                else if (row[1].StartsWith("short:", StringComparison.Ordinal))
                    result.Add(new WorkdayOverride(date, WorkdayOverrideKind.ShortDay,
                        TimeSpan.ParseExact(row[1].Substring(6), @"hh\:mm", CultureInfo.InvariantCulture)));
                else
                    throw new FormatException("근무일 설정을 읽을 수 없습니다.");
            }
            return result;
        }

        internal WorkdayCalendar ReadWorkdayCalendar()
        {
            return new WorkdayCalendar(ReadWorkEnd(), ListWorkdayOverrides());
        }

        internal void SetWorkdayOverride(DateTime date, WorkdayOverrideKind kind, TimeSpan? end = null)
        {
            string key = "workday_override:" + CalendarDate(date);
            switch (kind)
            {
                case WorkdayOverrideKind.Default:
                    WorkspaceChange("DELETE FROM sample_settings WHERE key=?", key);
                    return;
                case WorkdayOverrideKind.Holiday:
                    SetWorkspaceSetting(key, "holiday");
                    return;
                case WorkdayOverrideKind.Workday:
                    SetWorkspaceSetting(key, "workday");
                    return;
                case WorkdayOverrideKind.ShortDay:
                    if (!end.HasValue || end.Value < TimeSpan.Zero || end.Value >= TimeSpan.FromDays(1)
                        || end.Value.Ticks % TimeSpan.TicksPerMinute != 0)
                        throw new ArgumentException("단축 근무의 종료 시각을 분 단위로 입력하세요.");
                    SetWorkspaceSetting(key, "short:" + end.Value.ToString(@"hh\:mm", CultureInfo.InvariantCulture));
                    return;
                default:
                    throw new ArgumentOutOfRangeException("kind");
            }
        }
    }
}
