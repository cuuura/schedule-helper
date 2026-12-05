using System;
using System.IO;
using System.Linq;

namespace ScheduleHelperSample
{
    internal static class SelfTest
    {
        internal static int Run(string path)
        {
            if (System.IO.File.Exists(path))
            {
                Console.Error.WriteLine("Self-test requires a new database path.");
                return 1;
            }

            DateTime past = DateTime.UtcNow.Date.AddDays(-1).AddHours(8);
            DateTime future = past.AddHours(4);
            DateTime cutoff = past.AddHours(1);
            long completedId;
            DateTime? completedAt;
            using (var store = new TaskStore(path))
            {
                store.Add("  합성 업무 · 점검표 제출  ", past);
                store.Add("예정 업무", future);
                store.Add("알림 없는 업무", null);
                var tasks = store.List();
                Require(tasks.Count == 3, "three tasks must exist");
                Require(tasks[0].Title == "합성 업무 · 점검표 제출", "UTF-8 title must round trip");
                Require(tasks[0].ReminderUtc == past && tasks[1].ReminderUtc == future &&
                    tasks[2].ReminderUtc == null, "optional UTC reminders must round trip");
                Require(tasks.Count(task => IsDue(task, cutoff)) == 1, "only the elapsed reminder is due");
                Require(!store.Complete(long.MaxValue), "unknown ID must not be updated");
                completedId = tasks[0].Id;
                Require(store.Complete(completedId), "existing task must be completed");
                completedAt = store.List()[0].CompletedUtc;
            }
            using (var reopened = new TaskStore(path))
            {
                var tasks = reopened.List();
                Require(tasks.Count == 3, "all tasks must persist after reopening");
                Require(completedAt.HasValue && tasks[0].CompletedUtc == completedAt,
                    "completion must persist after reopening");
                Require(tasks.Count(task => IsDue(task, cutoff)) == 0, "completed tasks are no longer due");
                Require(reopened.Complete(completedId) && reopened.List()[0].CompletedUtc == completedAt,
                    "repeated completion must preserve its original timestamp");
            }

            Console.WriteLine("PASS SQLite · Korean UTF-8, UTC reminders, completion, persistence");
            VerifyRecovery(path);
            VerifyEditing(path);
            VerifyDeadlines(path);
            VerifyRecurrences(path);
            VerifyBackup(path);
            Require(WindowsStartup.BuildCommand(@"C:\Program Files\ScheduleHelper\ScheduleHelperSample.exe") ==
                "\"C:\\Program Files\\ScheduleHelper\\ScheduleHelperSample.exe\"", "startup path must be quoted");
            Console.WriteLine("PASS Windows startup command · executable path with spaces is quoted");
            return 0;
        }

        private static readonly DateTime RecurrenceStart = new DateTime(2024, 2, 28);

        private static void VerifyRecurrences(string path)
        {
            DateTime start = RecurrenceStart;
            DateTime weeklyStart = new DateTime(2028, 12, 27);
            long dailyRuleId;
            long editedId;
            long completedId;

            using (var store = new TaskStore(path))
            {
                dailyRuleId = store.AddRecurrence("매일 합성 업무", start, 1);
                Require(store.MaterializeRecurrences(start.AddDays(-1)) == 0, "future rules cannot create early tasks");
                Require(store.MaterializeRecurrences(start) == 1, "start date creates its first occurrence");
                Require(store.MaterializeRecurrences(start.AddDays(499)) == 499, "all 499 missed days must be materialized");

                var daily = store.List().Where(task => task.Title == "매일 합성 업무").ToArray();
                var dates = store.ListDeadlineDates();
                Require(daily.Length == 500 && daily.Select(task => dates[task.Id])
                    .SequenceEqual(Enumerable.Range(0, 500).Select(day => start.AddDays(day))), "500 distinct dates including leap day");
                Require(daily.All(task => !task.CompletedUtc.HasValue && !task.ReminderUtc.HasValue),
                    "uncompleted occurrences must all remain and have no invented reminder time");
                completedId = daily[0].Id;
                editedId = daily[1].Id;
                Require(store.Complete(completedId), "one occurrence can be completed independently");
                Require(store.UpdateOpenTask(daily[1], "둘째 회차 제목 변경", null) &&
                    store.SetOpenTaskDeadline(editedId, start.AddDays(1), start.AddDays(2)),
                    "an occurrence deadline and title can be edited independently");
            }

            using (var reopened = new TaskStore(path))
            {
                Require(reopened.MaterializeRecurrences(start.AddDays(499)) == 0 &&
                    reopened.MaterializeRecurrences(start.AddDays(250)) == 0,
                    "restart and local clock rollback must not duplicate occurrences");
                var persisted = reopened.List();
                Require(persisted.Single(task => task.Id == completedId).CompletedUtc.HasValue &&
                    persisted.Single(task => task.Id == editedId).Title == "둘째 회차 제목 변경" &&
                    reopened.ListDeadlineDates()[editedId] == start.AddDays(2),
                    "recalculation must preserve completion and edits on existing occurrences");
                Require(reopened.StopRecurrence(dailyRuleId, start.AddDays(499)) &&
                    !reopened.ListRecurrences().Single(rule => rule.Id == dailyRuleId).IsActive,
                    "stopping a rule must preserve existing occurrences and stop future generation");

                reopened.AddRecurrence("주간 합성 업무", weeklyStart, 7);
                reopened.AddRecurrence("주간 합성 업무", weeklyStart, 7);
                Require(reopened.MaterializeRecurrences(weeklyStart.AddDays(7)) == 4,
                    "stopped daily rule must not generate more tasks");
                var dates = reopened.ListDeadlineDates();
                var weekly = reopened.List().Where(task => task.Title == "주간 합성 업무").ToArray();
                Require(weekly.Length == 4 && weekly.Count(task => dates[task.Id] == weeklyStart) == 2 &&
                    weekly.Count(task => dates[task.Id] == weeklyStart.AddDays(7)) == 2,
                    "two same-title weekly series must remain separate across a year boundary");
            }
            Console.WriteLine("PASS recurring tasks · 500 occurrences, calendar boundaries, restart and independent tasks");
        }

        private static void VerifyDeadlines(string path)
        {
            var leapDay = new DateTime(2028, 2, 29);
            var five = TimeSpan.FromHours(17);
            var six = TimeSpan.FromHours(18);
            Require(TaskStore.ClassifyDeadline(leapDay + five, leapDay, null) == DeadlineStatus.Pending,
                "work end stays unset until configured");
            Require(TaskStore.ClassifyDeadline(leapDay + five - TimeSpan.FromSeconds(1), leapDay, six) == DeadlineStatus.Pending &&
                TaskStore.ClassifyDeadline(leapDay + five, leapDay, six) == DeadlineStatus.AdvanceWarning &&
                TaskStore.ClassifyDeadline(leapDay + six, leapDay, six) == DeadlineStatus.Overdue,
                "warning starts at 17:00 and overdue starts exactly at work end");
            Require(TaskStore.ClassifyDeadline(leapDay + five, leapDay, five) == DeadlineStatus.Overdue &&
                TaskStore.ClassifyDeadline(leapDay + TimeSpan.FromHours(16.5), leapDay, five) == DeadlineStatus.Pending &&
                TaskStore.ClassifyDeadline(leapDay.AddDays(1), leapDay, TimeSpan.FromHours(16.5)) == DeadlineStatus.Overdue,
                "early or equal work end skips the advance warning and rolls into overdue");

            long taskId;
            var reminder = DateTime.UtcNow.Date.AddDays(3).AddHours(12);
            using (var store = new TaskStore(path))
            {
                Require(!store.ReadWorkEnd().HasValue, "work end has no default");
                store.SetWorkEnd(six);
                store.Add("마감일과 알림을 구분하는 업무", reminder);
                taskId = store.List().Single(task => task.Title == "마감일과 알림을 구분하는 업무").Id;
                Require(store.SetOpenTaskDeadline(taskId, null, leapDay), "a leap-day deadline must be saved");
                Require(!store.SetOpenTaskDeadline(taskId, null, leapDay.AddDays(1)), "a stale date edit must be refused");
            }
            using (var reopened = new TaskStore(path))
            {
                Require(reopened.ReadWorkEnd() == six && reopened.ListDeadlineDates()[taskId] == leapDay,
                    "deadline and work end must persist independently");
                Require(reopened.List().Single(task => task.Id == taskId).ReminderUtc == reminder,
                    "separate reminder must remain unchanged");
                Require(reopened.Complete(taskId) && !reopened.SetOpenTaskDeadline(taskId, leapDay, null),
                    "a completed task retains its deadline");
            }
            Console.WriteLine("PASS date-only deadline · leap day, work-end boundaries, persistence and separate reminders");
        }

        private static void VerifyEditing(string path)
        {
            DateTime deadline = DateTime.UtcNow.Date.AddDays(3).AddHours(8);
            using (var store = new TaskStore(path))
            {
                store.Add("수정할 업무", deadline);
                var original = store.List().Single(task => task.Title == "수정할 업무");
                Require(store.UpdateOpenTask(original, "  수정된 업무  ", deadline.AddHours(1)),
                    "open tasks must accept valid edits");
                Require(!store.UpdateOpenTask(original, "이전 상태에서 수정", null),
                    "stale edits must not overwrite the new state");
                var edited = store.List().Single(task => task.Id == original.Id);
                Require(edited.Title == "수정된 업무" && edited.ReminderUtc == deadline.AddHours(1),
                    "edited title and date must persist on the same task");
                Require(store.UpdateOpenTask(edited, edited.Title, null), "an open task reminder can be stopped");
                var stopped = store.List().Single(task => task.Id == original.Id);
                Require(stopped.ReminderUtc == null && !stopped.CompletedUtc.HasValue,
                    "stopping reminders must leave the task open");
                Require(store.Complete(original.Id) && !store.UpdateOpenTask(stopped, "완료 이후 수정", deadline),
                    "an earlier edit cannot mutate a completed task");
            }
            Console.WriteLine("PASS task editing · stale change, reminder cancellation and completed task protection");
        }

        private static void VerifyBackup(string path)
        {
            string directory = Path.Combine(Path.GetTempPath(), "ScheduleHelperBackup-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(directory);
            try
            {
                string destination = Path.Combine(directory, "backup.sqlite3");
                int expectedCount;
                using (var store = new TaskStore(path))
                {
                    expectedCount = store.List().Count;
                    store.BackupTo(destination);
                    byte[] originalBackup = File.ReadAllBytes(destination);
                    try
                    {
                        store.BackupTo(destination);
                        throw new InvalidOperationException("the existing backup must be protected");
                    }
                    catch (IOException)
                    {
                        Require(File.ReadAllBytes(destination).SequenceEqual(originalBackup), "existing backup must be unchanged");
                    }
                    try
                    {
                        store.BackupTo(path);
                        throw new InvalidOperationException("the source database must be protected");
                    }
                    catch (IOException)
                    {
                        Require(store.List().Count == expectedCount, "source database must remain readable");
                    }
                    store.Add("백업 뒤 원본에만 추가", null);
                }
                string restoredPath = Path.Combine(directory, "restored.sqlite3");
                byte[] backupBeforeRestore = File.ReadAllBytes(destination);
                TaskStore.RestoreTo(destination, restoredPath);
                Require(File.ReadAllBytes(destination).SequenceEqual(backupBeforeRestore), "restore must not alter the backup");
                RejectRestore(destination, restoredPath);
                RejectRestore(destination, path);
                RejectRestore(destination, destination);

                string rejectedOutput = Path.Combine(directory, "rejected.sqlite3");
                string empty = Path.Combine(directory, "empty.sqlite3");
                string corrupt = Path.Combine(directory, "corrupt.sqlite3");
                File.WriteAllBytes(empty, new byte[0]);
                File.WriteAllText(corrupt, "not a SQLite database");
                RejectRestore(empty, rejectedOutput);
                RejectRestore(corrupt, rejectedOutput);
                Require(!File.Exists(rejectedOutput), "invalid backups must not publish a database");

                using (var restored = new TaskStore(restoredPath))
                {
                    Require(restored.List().Count == expectedCount, "backup is an independent point-in-time snapshot");
                    Require(restored.List().Any(task => task.Title == "수정된 업무" && task.CompletedUtc.HasValue),
                        "backup must retain edited and completed task data");
                    Require(restored.ReadWorkEnd() == TimeSpan.FromHours(18) &&
                        restored.ListDeadlineDates().Values.Contains(new DateTime(2028, 2, 29)),
                        "restore must retain date-only deadlines and work-end settings");
                    Require(restored.MaterializeRecurrences(new DateTime(2029, 1, 3)) == 0 &&
                        restored.MaterializeRecurrences(new DateTime(2029, 1, 10)) == 2,
                        "restored rules must preserve identity and generate only new occurrences");
                }
                Require(Directory.GetFiles(directory).Length == 4, "backup and restore must not leave staging files");
            }
            finally
            {
                Directory.Delete(directory, true);
            }
            Console.WriteLine("PASS SQLite backup and restore · verified snapshot, invalid input, no overwrite, source preserved");
        }

        private static void RejectRestore(string input, string destination)
        {
            try
            {
                TaskStore.RestoreTo(input, destination);
                throw new InvalidOperationException("invalid or conflicting restore must be rejected");
            }
            catch (IOException)
            {
            }
        }

        private static void VerifyRecovery(string path)
        {
            DateTime firstStart = DateTime.UtcNow;
            DateTime baseline = firstStart.AddHours(1);
            DateTime recoveryTime = baseline.AddHours(2);
            long firstReportId;
            long otherReportId;
            using (var store = new TaskStore(path))
            {
                DateTime? previous;
                Require(store.RecoverMissedReminders(firstStart.AddHours(-2), out previous).Count == 0 && previous == null,
                    "first start must initialize a baseline without marking existing tasks missed");
                store.Add("중단 뒤 등록한 과거 알림", firstStart.AddHours(-1));
                Require(store.RecoverMissedReminders(firstStart, out previous).Count == 0,
                    "a retroactive reminder created after its due time must not be reported as missed");
                store.Add("첫 기준 바로 이전", baseline.AddSeconds(-1));
                store.Add("첫 기준과 동일", baseline);
                store.Add("중단 구간 안", baseline.AddHours(1));
                store.Add("재시작 시각과 동일", recoveryTime);
                store.Add("재시작 이후", recoveryTime.AddHours(1));
                store.Add("중단 전 완료", baseline.AddMinutes(40));
                var completed = store.List().Single(task => task.Title == "중단 전 완료");
                Require(store.Complete(completed.Id), "already-completed fixture must be set up");
                store.AdvanceReminderCheckpoint(baseline);
            }

            using (var store = new TaskStore(path))
            {
                DateTime? previous;
                var reports = store.RecoverMissedReminders(recoveryTime, out previous);
                Require(previous.HasValue && Math.Abs((previous.Value - baseline).TotalMilliseconds) < 1,
                    "recovery must read the prior checkpoint from the reopened database");
                Require(reports.Count == 2, "exactly two unfinished reminders are in the interval");
                firstReportId = reports.Single(report => report.Title == "중단 구간 안").Id;
                otherReportId = reports.Single(report => report.Title == "재시작 시각과 동일").Id;
            }

            using (var store = new TaskStore(path))
            {
                DateTime? previous;
                var afterRestart = store.RecoverMissedReminders(recoveryTime.AddMinutes(1), out previous);
                Require(afterRestart.Select(report => report.Id).OrderBy(id => id)
                    .SequenceEqual(new[] { firstReportId, otherReportId }.OrderBy(id => id)),
                    "unacknowledged recovery reports must persist without duplicates");
                store.AcknowledgeMissedReminders(new[] { firstReportId });
                Require(store.RecoverMissedReminders(baseline, out previous).Single().Id == otherReportId &&
                    previous.HasValue && previous.Value > recoveryTime,
                    "clock rollback must keep the checkpoint and unacknowledged report");
                store.AdvanceReminderCheckpoint(recoveryTime.AddHours(2));
                Require(store.RecoverMissedReminders(recoveryTime.AddHours(3), out previous).Single().Id == otherReportId,
                    "normal online processing must not report an elapsed reminder as missed");
                store.AcknowledgeMissedReminders(new[] { otherReportId });
            }

            using (var store = new TaskStore(path))
            {
                DateTime? previous;
                Require(store.RecoverMissedReminders(recoveryTime.AddHours(4), out previous).Count == 0,
                    "acknowledgement must persist across restarts");
            }
            Console.WriteLine("PASS reminder recovery · interval edges, restart, acknowledgement, online and clock rollback");
        }

        internal static bool IsDue(SampleTask task, DateTime utcNow)
        {
            return !task.CompletedUtc.HasValue && task.ReminderUtc.HasValue && task.ReminderUtc.Value <= utcNow;
        }

        private static void Require(bool condition, string message)
        {
            if (!condition)
                throw new InvalidOperationException(message);
        }
    }
}
