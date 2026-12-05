using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;

namespace ScheduleHelperSample
{
    internal sealed class NotificationPreferences
    {
        internal readonly TimeSpan? QuietStart;
        internal readonly TimeSpan? QuietEnd;
        internal readonly IReadOnlyDictionary<long, NativeNotificationMode> TaskModes;
        internal readonly IReadOnlyDictionary<string, NativeNotificationMode> CategoryModes;
        private readonly IReadOnlyDictionary<long, string> categories;

        internal NotificationPreferences(TimeSpan? start, TimeSpan? end,
            IReadOnlyDictionary<long, NativeNotificationMode> taskModes, IReadOnlyDictionary<string, NativeNotificationMode> categoryModes,
            IReadOnlyDictionary<long, string> categories)
        {
            QuietStart = start;
            QuietEnd = end;
            TaskModes = taskModes;
            CategoryModes = categoryModes;
            this.categories = categories;
        }

        internal NativeNotificationMode ModeFor(long taskId, NativeNotificationMode fallback)
        {
            NativeNotificationMode result;
            if (TaskModes.TryGetValue(taskId, out result))
                return result;
            string category;
            if (!categories.TryGetValue(taskId, out category))
                category = "";
            return CategoryModes.TryGetValue(category, out result) ? result : fallback;
        }

        internal bool IsQuiet(DateTime local)
        {
            if (!QuietStart.HasValue || !QuietEnd.HasValue)
                return false;
            TimeSpan start = QuietStart.Value, end = QuietEnd.Value, at = local.TimeOfDay;
            return start < end ? at >= start && at < end : at >= start || at < end;
        }

        internal static int CountRechecksInRecovery(IEnumerable<DateTime> dates, DateTime? previousUtc, DateTime nowUtc)
        {
            if (!previousUtc.HasValue || previousUtc.Value >= nowUtc)
                return 0;
            DateTime previous = previousUtc.Value.ToKoreanTime();
            DateTime now = nowUtc.ToKoreanTime();
            return dates.Count(date => previous < date.Date && date.Date <= now);
        }
    }

    internal sealed partial class TaskStore
    {
        private const string TaskModePrefix = "notification_task:";
        private const string CategoryModePrefix = "notification_category:";

        internal NotificationPreferences ReadNotificationPreferences()
        {
            var tasks = new Dictionary<long, NativeNotificationMode>();
            var categories = new Dictionary<string, NativeNotificationMode>(StringComparer.Ordinal);
            TimeSpan? start = null, end = null;
            foreach (string[] row in WorkspaceRows("SELECT key,value FROM sample_settings WHERE " +
                "key GLOB 'notification_task:*' OR key GLOB 'notification_category:*' OR key='notification_quiet_hours'", 2))
            {
                if (row[0] == "notification_quiet_hours")
                {
                    string[] pair = row[1].Split('/');
                    if (pair.Length != 2)
                        throw new FormatException("조용한 시간 설정을 읽을 수 없습니다.");
                    start = ParsePreferenceTime(pair[0]);
                    end = ParsePreferenceTime(pair[1]);
                    if (start == end)
                        throw new FormatException("조용한 시간의 시작과 종료를 다르게 설정하세요.");
                    continue;
                }
                int numeric;
                if (!Int32.TryParse(row[1], NumberStyles.None, CultureInfo.InvariantCulture, out numeric) || numeric < 0 || numeric > 3)
                    throw new FormatException("알림 강도 설정을 읽을 수 없습니다.");
                var mode = (NativeNotificationMode)numeric;
                if (row[0].StartsWith(TaskModePrefix, StringComparison.Ordinal))
                    tasks.Add(Int64.Parse(row[0].Substring(TaskModePrefix.Length), CultureInfo.InvariantCulture), mode);
                else
                    categories.Add(row[0].Substring(CategoryModePrefix.Length), mode);
            }
            return new NotificationPreferences(start, end, tasks, categories, ListTaskCategories());
        }

        internal IReadOnlyDictionary<long, string> ListTaskCategories()
        {
            return WorkspaceRows("SELECT task_id,category FROM task_board", 2)
                .ToDictionary(row => Int64.Parse(row[0], CultureInfo.InvariantCulture), row => row[1]);
        }

        internal IReadOnlyDictionary<long, DateTime> ListScheduledRechecks()
        {
            return WorkspaceRows("SELECT t.id,b.recheck_date FROM tasks t JOIN task_board b ON t.id=b.task_id " +
                "WHERE t.completed_at IS NULL AND b.state=? AND b.recheck_date IS NOT NULL " +
                "AND NOT EXISTS (SELECT 1 FROM task_archive a WHERE a.task_id=t.id)", 2, WaitingState)
                .ToDictionary(row => Int64.Parse(row[0], CultureInfo.InvariantCulture), row => ParseCalendar(row[1]));
        }

        internal void SetQuietHours(TimeSpan? start, TimeSpan? end)
        {
            if (!start.HasValue && !end.HasValue)
            {
                WorkspaceChange("DELETE FROM sample_settings WHERE key='notification_quiet_hours'");
                return;
            }
            if (!start.HasValue || !end.HasValue || start == end)
                throw new ArgumentException("서로 다른 시작 시각과 종료 시각을 입력하세요.");
            SetWorkspaceSetting("notification_quiet_hours", PreferenceTime(start.Value) + "/" + PreferenceTime(end.Value));
        }

        internal void SetTaskNotificationMode(long taskId, NativeNotificationMode? mode)
        {
            if (taskId <= 0)
                throw new ArgumentOutOfRangeException("taskId");
            SetNotificationMode(TaskModePrefix + taskId.ToString(CultureInfo.InvariantCulture), mode);
        }

        internal void SetCategoryNotificationMode(string category, NativeNotificationMode? mode)
        {
            if (category == null || category.Length > 300 || category.IndexOf('\0') >= 0)
                throw new ArgumentException("분류를 확인하세요.");
            SetNotificationMode(CategoryModePrefix + category, mode);
        }

        private void SetNotificationMode(string key, NativeNotificationMode? mode)
        {
            if (!mode.HasValue)
            {
                WorkspaceChange("DELETE FROM sample_settings WHERE key=?", key);
                return;
            }
            if (!Enum.IsDefined(typeof(NativeNotificationMode), mode.Value))
                throw new ArgumentOutOfRangeException("mode");
            SetWorkspaceSetting(key, ((int)mode.Value).ToString(CultureInfo.InvariantCulture));
        }

        internal static TimeSpan ParsePreferenceTime(string value)
        {
            TimeSpan result;
            if (!TimeSpan.TryParseExact(value, @"hh\:mm", CultureInfo.InvariantCulture, out result) || result >= TimeSpan.FromDays(1))
                throw new FormatException("시각을 HH:mm으로 입력하세요.");
            return result;
        }

        private static string PreferenceTime(TimeSpan time)
        {
            if (time < TimeSpan.Zero || time >= TimeSpan.FromDays(1) || time.Ticks % TimeSpan.TicksPerMinute != 0)
                throw new ArgumentException("시각을 HH:mm으로 입력하세요.");
            return time.ToString(@"hh\:mm", CultureInfo.InvariantCulture);
        }
    }
}
