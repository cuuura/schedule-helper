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
            VerifySnoozes(path);
            VerifyEditing(path);
            VerifyDeadlines(path);
            VerifyRecurrences(path);
            VerifyAiRegistration(path);
            VerifyDocumentOriginals(path);
            VerifyAiReviewPolicy(path);
            VerifyArchive(path);
            VerifyInsights(path);
            VerifyWorkspaceDataFiles(path);
            VerifyBackup(path);
            Require(WindowsStartup.BuildCommand(@"C:\Program Files\ScheduleHelper\ScheduleHelperSample.exe") ==
                "\"C:\\Program Files\\ScheduleHelper\\ScheduleHelperSample.exe\"", "startup path must be quoted");
            Console.WriteLine("PASS Windows startup command · executable path with spaces is quoted");
            return 0;
        }

        private const string AiCaptureMemo = "마감 근거를 따로 확인";
        private const string AiCapturePng =
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aNusAAAAASUVORK5CYII=";

        private static void VerifySnoozes(string path)
        {
            DateTime baseline = DateTime.UtcNow.Date.AddDays(2);
            DateTime due = baseline.AddMinutes(15);
            long online, offline, future;
            using (var store = new TaskStore(path))
            {
                store.AdvanceReminderCheckpoint(baseline);
                store.Add("평상시 연기", null);
                store.Add("재시작할 때 연기", baseline.AddMinutes(5));
                store.Add("아직 남은 연기", null);
                online = store.List().Single(task => task.Title == "평상시 연기").Id;
                offline = store.List().Single(task => task.Title == "재시작할 때 연기").Id;
                future = store.List().Single(task => task.Title == "아직 남은 연기").Id;
                Require(store.SnoozeNotification(online, due) && store.SnoozeNotification(offline, due) &&
                    store.SnoozeNotification(future, due.AddDays(2)) && !store.SnoozeNotification(long.MaxValue, due),
                    "eligible notifications can be durably postponed");
            }
            using (var store = new TaskStore(path))
            {
                Require(store.ListNotificationSnoozes().Count == 3 && store.ListNotificationSnoozes()[online] == due,
                    "pending snoozes survive reopening at their exact UTC time");
                Require(!store.BeginNotificationDispatch(online, due.AddMinutes(-1), snoozed: true).HasValue &&
                    !store.BeginNotificationDispatch(online, due).HasValue,
                    "an obsolete or ordinary signal cannot dispatch while a snooze is pending");
                long? claimed = store.BeginNotificationDispatch(online, due, snoozed: true);
                Require(claimed.HasValue && !store.BeginNotificationDispatch(online, due, snoozed: true).HasValue &&
                    !store.ListNotificationSnoozes().ContainsKey(online), "repeated ticks can claim the snooze only once");
            }
            using (var store = new TaskStore(path))
            {
                store.RecoverPendingNotificationDispatches();
                Require(store.ListUnknownNotificationDispatches().Count == 1,
                    "a restart between a snooze claim and display leaves the visible outcome unknown");
                store.AcknowledgeUnknownNotificationDispatches();
                var summary = store.RecoverMissedReminders(due);
                var entry = summary.Single(item => item.TaskId == offline);
                Require(entry.ReminderUtc == due && !summary.Any(item => item.TaskId == online) &&
                    store.ListNotificationSnoozes().Single().Key == future,
                    "a due offline snooze appears in the summary once and supersedes the original schedule");
                Require(store.RecoverMissedReminders(due.AddMinutes(1)).Single(item => item.TaskId == offline).Id == entry.Id,
                    "the same unacknowledged summary entry persists on repeat recovery");
                store.AcknowledgeMissedReminders(new[] { entry.Id });
                Require(!store.RecoverMissedReminders(due.AddMinutes(2)).Any(item => item.TaskId == offline),
                    "acknowledged snoozes are not recreated");
                Require(store.SnoozeNotification(online, due.AddDays(1)) && store.ArchiveTask(online) &&
                    !store.ListNotificationSnoozes().ContainsKey(online),
                    "archiving a task clears its pending snooze");
            }
            Console.WriteLine("PASS durable snoozes · exactly-once dispatch, restart summary and acknowledgement");
        }

        private static void VerifyWorkspaceDataFiles(string path)
        {
            var calendar = new WorkdayCalendar(TimeSpan.FromHours(18), new WorkdayOverride[0]);
            DateTime observed = new DateTime(2026, 3, 2);
            Require(KoreanHolidayTable.GetName(observed) == "삼일절 대체 휴일" &&
                KoreanHolidayTable.GetName(new DateTime(2026, 7, 17)) == "제헌절" &&
                KoreanHolidayTable.GetName(new DateTime(2028, 10, 5)) == "추석 대체 휴일" &&
                KoreanHolidayTable.GetName(new DateTime(2031, 1, 1)) == null &&
                !calendar.IsWorkingDay(observed) &&
                calendar.SubtractWorkdays(observed.AddDays(1), 1) == new DateTime(2026, 2, 27),
                "the offline Korean calendar skips ordinary and substitute holidays within its supported range");
            var localOverride = new WorkdayCalendar(TimeSpan.FromHours(18),
                new[] { new WorkdayOverride(observed, WorkdayOverrideKind.Workday, null) });
            Require(localOverride.IsWorkingDay(observed), "manual working day overrides built-in holidays");

            const string sample = "\"여러 줄\n회의 \"\"기록\"\"\"\t2028-02-29\t합성\t\r\n";
            var rows = WorkspaceDataFiles.ParseTsv("\uFEFF" + WorkspaceDataFiles.TemplateTsv(false) + sample, false);
            Require(rows.Count == 1 && rows[0][0] == "여러 줄\n회의 \"기록\"" &&
                rows[0][1] == "2028-02-29" && rows[0][3] == "",
                "annual TSV imports optional headers, trailing columns and quoted Korean newline text");
            Require(WorkspaceDataFiles.ParseTsv("1학기 개강\t2028-03-02", true).Count == 1,
                "headerless legacy academic rows remain valid");

            string folder = Path.Combine(Path.GetTempPath(), "ScheduleHelperExport-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(folder);
            try
            {
                using (var store = new TaskStore(path))
                {
                    store.Add("=1+1", null);
                    store.Add("한글, \"점검\"\n다음 줄", null);
                    var exported = store.ExportWorkspaceRows();
                    string csv = Path.Combine(folder, "업무.csv");
                    string xlsx = Path.Combine(folder, "업무.xlsx");
                    WorkspaceDataFiles.ExportTasks(csv, exported);
                    WorkspaceDataFiles.ExportTasks(xlsx, exported);
                    byte[] bytes = File.ReadAllBytes(csv);
                    string text = File.ReadAllText(csv);
                    Require(bytes.Take(3).SequenceEqual(new byte[] { 239, 187, 191 }) &&
                        text.Contains("\"'=1+1\"") && text.Contains("\"한글, \"\"점검\"\"\n다음 줄\""),
                        "CSV preserves Korean multiline cells while escaping spreadsheet formulas");
                    using (var stream = File.OpenRead(xlsx))
                    using (var archive = new System.IO.Compression.ZipArchive(stream))
                    using (var sheet = archive.GetEntry("xl/worksheets/sheet1.xml").Open())
                    {
                        var document = System.Xml.Linq.XDocument.Load(sheet);
                        System.Xml.Linq.XNamespace ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main";
                        Require(!document.Descendants(ns + "f").Any() && document.Descendants(ns + "c")
                            .Any(cell => (string)cell.Attribute("t") == "inlineStr" && cell.Value == "=1+1"),
                            "XLSX preserves formula-like values as inline text without a formula node");
                    }
                    string template = Path.Combine(folder, "annual.tsv");
                    WorkspaceDataFiles.WriteTemplate(template, false);
                    Require(File.ReadAllText(template) == WorkspaceDataFiles.TemplateTsv(false), "templates are UTF-8 TSV files");
                }
            }
            finally
            {
                Directory.Delete(folder, true);
            }
            Console.WriteLine("PASS offline holidays, Korean TSV, and formula-safe CSV/XLSX export");
        }

        private static void VerifyDocumentOriginals(string path)
        {
            long requestId;
            long originalRevision;
            byte[] content = { 1, 9, 5, 0, 3 };
            var document = new ImportedDocument("합성 회의록.hwp", content, "회의록 발송", "extracted", "");
            var waiting = new ImportedDocument("판독 대기.pdf", new byte[] { 1, 2 }, "", "unprocessed", "미처리");
            using (var store = new TaskStore(path))
            {
                requestId = store.CreateAiRequestWithDocuments(new[] { document }, "첨부 메모");
                AiRegistrationRequest original = store.ListPendingAiRequests().Single(item => item.Id == requestId);
                originalRevision = original.Revision;
                Require(original.Input == "" && original.DocumentCount == 1 && original.Memo == "첨부 메모",
                    "a document is a standalone original even without pasted text");
                Require(store.AppendAiRequestDocuments(requestId, new[] { waiting }) &&
                    !store.SaveAiResponse(requestId, new AiTaskProposal[0], originalRevision),
                    "appending a document atomically changes the analysis revision");
            }

            using (var store = new TaskStore(path))
            {
                var reopened = store.ListPendingAiRequests().Single(item => item.Id == requestId);
                var originals = store.ReadAiRequestDocuments(requestId, reopened.Revision);
                Require(reopened.DocumentCount == 2 && originals[0].Data.SequenceEqual(content) &&
                    originals[0].ExtractedText == "회의록 발송" && originals[1].Status == "unprocessed",
                    "original bytes, extraction and unprocessed state survive a restart");
                Require(store.ReadAiRequestDocuments(requestId, reopened.Revision, includeData: false)[0].Data == null &&
                    store.SearchWorkspace("합성 회의록").Any(hit => hit.Kind == "원본" && hit.Id == requestId),
                    "attachments can be listed and searched without allocating their original bytes");
            }
            Console.WriteLine("PASS document originals · atomic attachments, stable raw bytes and extraction metadata");
        }

        private static void VerifyInsights(string path)
        {
            const string title = "정산 점검";
            const string category = "예산";
            DateTime today = ScheduleClock.Today;
            DateTime next = today.AddDays(2).AddHours(9);
            long proposalId;
            using (var store = new TaskStore(path))
            {
                for (int i = 0; i < 3; i++)
                {
                    store.Add(title, null);
                    SampleTask task = store.List().Last(item => item.Title == title);
                    store.SetBoardDetails(task.Id, "하는 중", category, null);
                    DateTime completed = today.AddDays(-1 - i * 7).AddHours(15).ToKoreanUtc();
                    store.WorkspaceRows("UPDATE tasks SET completed_at=? WHERE id=?", 0,
                        completed.ToString("o", System.Globalization.CultureInfo.InvariantCulture),
                        task.Id.ToString(System.Globalization.CultureInfo.InvariantCulture));
                    if (i == 0)
                        Require(store.ArchiveTask(task.Id), "archived completions remain pattern evidence");
                    if (i < 2)
                        Require(store.RefreshHabitProposals() == 0, "fewer than three completed days produce no suggestion");
                }

                Require(store.RefreshHabitProposals() == 1 && store.RefreshHabitProposals() == 0 &&
                    store.CountHabitConfirmations() == 1 && store.MaterializeHabitReminders(today) == 0,
                    "three completed weeks create one pending habit and no preapproval reminders");
                HabitProposal proposal = store.ListHabitProposals().Single();
                proposalId = proposal.Id;
                Require(proposal.IntervalDays == 7 && proposal.Evidence.Count == 3 && proposal.Category == category,
                    "weekly proposals retain three dated completion records and category");

                long source = store.CreateAiRequest("정산 원본 근거 및 요건");
                Require(store.SearchWorkspace("정산").Any(item => item.Kind == "원본" && item.Id == source) &&
                    store.SearchWorkspace("정산").Any(item => item.Kind == "업무 기록") &&
                    store.SearchWorkspace("예산").Any(item => item.Kind == "업무" && item.Detail.Contains("보관")) &&
                    store.SearchWorkspace("%").Count == 0,
                    "literal Korean search covers two-character terms, categories, archived tasks, logs and original material");
                WorkspaceReportGroup report = store.GetWorkspaceReport(today.AddDays(-20), today).Single(r => r.Category == category);
                Require(report.Created == 3 && report.Completed == 3 && report.Archived == 1,
                    "period report counts registered, completed and archived categorized items");
            }

            using (var store = new TaskStore(path))
            {
                Require(store.ResolveHabitProposal(proposalId, next) && !store.ResolveHabitProposal(proposalId, next) &&
                    store.CountHabitConfirmations() == 0 && store.MaterializeHabitReminders(next) == 0,
                    "confirmation after restart schedules one timed prep reminder and cannot run twice");
                var first = store.List().Single(item => item.Title == "준비 알림 · " + title);
                Require(first.ReminderUtc == next.ToKoreanUtc() && !store.ListDeadlineDates().ContainsKey(first.Id),
                    "approved habit schedules a reminder without a task deadline");
                Require(store.MaterializeHabitReminders(next.AddDays(7)) == 1 &&
                    store.MaterializeHabitReminders(next.AddDays(-1)) == 0 && store.StopHabitReminder(proposalId) &&
                    !store.StopHabitReminder(proposalId) && store.MaterializeHabitReminders(next.AddDays(14)) == 0,
                    "habit reminders deduplicate after clock rollback and stop on user request");
                Require(store.List().Where(item => item.Title == first.Title).All(item => item.ReminderUtc == null),
                    "stopping the habit cancels future planned reminders");
            }
            Console.WriteLine("PASS insights · real completion evidence, consented reminders, archived search and period counts");
        }

        private static void VerifyArchive(string path)
        {
            const string sourceMarker = "source-erase-fixture-93d7d77c";
            DateTime now = DateTime.UtcNow.AddDays(3);
            var sourceImage = new AiAnalysisImage("image/png", Convert.FromBase64String(AiCapturePng));
            long sourceId;
            long sharedTask;
            long remainingTask;
            long annualTask;
            using (var store = new TaskStore(path))
            {
                sourceId = store.CreateAiRequest(sourceMarker, new[] { sourceImage }, "합성 삭제 메모");
                Require(store.AppendAiRequestDocuments(sourceId, new[]
                {
                    new ImportedDocument("삭제할 합성 원본.txt", System.Text.Encoding.UTF8.GetBytes(sourceMarker),
                        sourceMarker, "extracted", "")
                }), "a linked source can contain an uploaded original as well");
                store.SetDocumentKey(sourceId, "합성-1", "가상 부서", "2030-04-04");
                Require(store.SaveAiResponse(sourceId, new[]
                {
                    new AiTaskProposal("공유 원본 업무", null, AiDateStatus.None, null),
                    new AiTaskProposal("나머지 원본 업무", null, AiDateStatus.None, null)
                }) && store.ApproveAiRequest(sourceId, new[] { 0, 1 }) == 2, "record source links for each approved task");
                sharedTask = store.List().Single(item => item.Title == "공유 원본 업무").Id;
                remainingTask = store.List().Single(item => item.Title == "나머지 원본 업무").Id;
                Require(store.ArchiveTask(sharedTask) && !store.ArchiveTask(sharedTask) &&
                    !store.List().Any(item => item.Id == sharedTask) && store.List(includeArchived: true).Any(item => item.Id == sharedTask),
                    "archiving hides one task without removing its identity");
                var shared = store.ReadArchivedSourceCounts(sharedTask);
                Require(shared.Removable == 0 && shared.Shared == 1 &&
                    store.DeleteArchivedTaskSources(sharedTask, shared).Shared == 1 &&
                    store.WorkspaceRows("SELECT input FROM ai_registration_requests WHERE id=?", 1,
                        sourceId.ToString(System.Globalization.CultureInfo.InvariantCulture)).Single()[0] == sourceMarker,
                    "source cleanup detaches a shared original and preserves the remaining task's source");

                string recurrenceTitle = "보관할 반복 회차";
                var occurrence = new DateTime(2028, 1, 2);
                long rule = store.AddRecurrence(recurrenceTitle, occurrence, 1);
                Require(store.MaterializeRecurrences(occurrence) > 0, "create an occurrence to archive");
                long occurrenceId = store.List().Single(item => item.Title == recurrenceTitle).Id;
                Require(store.ArchiveTask(occurrenceId) && store.MaterializeRecurrences(occurrence) == 0 &&
                    !store.List().Any(item => item.Id == occurrenceId), "archiving an occurrence leaves its deduplication key");
                Require(store.StopRecurrence(rule, occurrence) && store.RestoreArchivedTask(occurrenceId) &&
                    store.List().Single(item => item.Title == recurrenceTitle).Id == occurrenceId,
                    "restoring an archived occurrence returns the same task");

                store.Add("보관할 알림", now.AddMinutes(5));
                var scheduled = store.List().Single(item => item.Title == "보관할 알림");
                store.AdvanceReminderCheckpoint(now);
                Require(store.ArchiveTask(scheduled.Id) &&
                    !store.RecoverMissedReminders(now.AddMinutes(10)).Any(item => item.TaskId == scheduled.Id),
                    "archived tasks are excluded from recovery");

                store.ImportCalendarRows(new[] { new[] { "취소할 연간 업무", "2033-05-10", "합성", "" } }, false);
                var candidate = store.AnnualCandidates(2034).Single(item => item.Title == "취소할 연간 업무");
                store.DecideAnnual(2034, candidate, "올해도 진행");
                annualTask = store.AnnualCandidates(2034).Single(item => item.Title == candidate.Title).TaskId.Value;
                Require(store.CanCancelAnnualTask(annualTask) && store.CancelAnnualTask(annualTask) &&
                    !store.CancelAnnualTask(annualTask) && !store.RestoreArchivedTask(annualTask) &&
                    store.ListAnnualCancellationConfirmations().Single().TaskId == annualTask,
                    "annual cancellation archives the converted task and creates one durable confirmation");
            }

            using (var store = new TaskStore(path))
            {
                Require(store.ReadArchivedSourceCounts(sharedTask).Shared == 0 && store.ArchiveTask(remainingTask),
                    "detached shared source must stay detached after reopening");
                var lastCopy = store.ReadArchivedSourceCounts(remainingTask);
                Require(lastCopy.Shared == 0 && lastCopy.Removable == 1 &&
                    store.DeleteArchivedTaskSources(remainingTask, lastCopy).Removable == 1 &&
                    store.WorkspaceRows("SELECT input,memo FROM ai_registration_requests WHERE id=?", 2,
                        sourceId.ToString(System.Globalization.CultureInfo.InvariantCulture)).Single().All(String.IsNullOrEmpty) &&
                    store.WorkspaceRows("SELECT data FROM ai_registration_images WHERE request_id=?", 1,
                        sourceId.ToString(System.Globalization.CultureInfo.InvariantCulture)).Count == 0 &&
                    store.WorkspaceRows("SELECT data FROM ai_registration_documents WHERE request_id=?", 1,
                        sourceId.ToString(System.Globalization.CultureInfo.InvariantCulture)).Count == 0 &&
                    store.SourceKey(sourceId).All(String.IsNullOrEmpty),
                    "the last linked task can remove stored original text, memo, images, attachments and document keys");
                Require(store.ListAnnualCancellationConfirmations().Single().Year == 2034 &&
                    store.ResolveAnnualCancellation(annualTask, false) && !store.ResolveAnnualCancellation(annualTask, true) &&
                    store.AnnualCandidates(2034).Single(item => item.Title == "취소할 연간 업무").State == "올해 해당 없음",
                    "annual cancellation confirmation survives reopening and applies exactly once");
            }
            Require(!System.Text.Encoding.UTF8.GetString(File.ReadAllBytes(path)).Contains(sourceMarker),
                "secure deletion clears the erased text from the live database file");
            Console.WriteLine("PASS archive · hidden reminders, recurrence identity, shared source deletion and annual cancellation");
        }

        private static void VerifyAiReviewPolicy(string path)
        {
            DateTime due = new DateTime(2028, 2, 29);
            var dated = new AiTaskProposal("자동 검증 제출", due, AiDateStatus.Explicit, "2028년 2월 29일까지");
            var undated = new AiTaskProposal("자동 검증 안내", null, AiDateStatus.None, null);
            var uncertain = new AiTaskProposal("자동 검증 추정", due, AiDateStatus.Inferred, "추정 일정");
            var wrong = new AiTaskProposal("잘못된 마감 읽기", due.AddDays(1), AiDateStatus.Explicit, "2028년 2월 29일까지");
            var issued = new AiTaskProposal("발행일 자료", due, AiDateStatus.Explicit, "2028년 2월 29일");
            const string original = "자동 검증 제출 2028년 2월 29일까지\n자동 검증 안내\n자동 검증 추정" +
                "\n잘못된 마감 읽기 2028년 2월 29일까지\n발행일 자료 시행 2028년 2월 29일";
            const string boardSource = "진행 중 자동 업무, 마감: 2028-02-29";
            long mixed;
            long guarded;
            int tasksBefore;
            int confirmationsBefore;
            using (var store = new TaskStore(path))
            {
                tasksBefore = store.List().Count;
                confirmationsBefore = store.CountAiConfirmations();
                Require(store.ReadAiReviewMode() == AiReviewMode.AlwaysReview, "existing users keep explicit approvals");
                long preview = store.CreateAiRequest(original);
                Require(store.SaveAiResponse(preview, new[] { dated }) && store.ApplyAiReviewPolicy(preview) == 0 &&
                    store.List().Count == tasksBefore && store.DismissAiRequest(preview),
                    "preview mode never applies even an explicit deadline");

                store.SetAiReviewMode(AiReviewMode.ImportantOnly);
                mixed = store.CreateAiRequest(original);
                Require(store.SaveAiResponse(mixed, new[] { dated, undated, uncertain, wrong, issued },
                    reviewMode: store.ReadAiReviewMode()) && store.List().Count == tasksBefore,
                    "even an automatic intent is saved before being applied");
                store.SetAiReviewMode(AiReviewMode.Automatic);
                long capture = store.CreateAiRequest("", new[] { new AiAnalysisImage("image/png", Convert.FromBase64String(AiCapturePng)) },
                    memo: original);
                Require(store.SaveAiResponse(capture, new[] { dated }, reviewMode: store.ReadAiReviewMode()) &&
                    store.ApplyAiReviewPolicy(capture) == 0 && store.DismissAiRequest(capture),
                    "image-only claims and memo text do not corroborate explicit dates");
            }

            using (var store = new TaskStore(path))
            {
                Require(store.ReadAiReviewMode() == AiReviewMode.Automatic &&
                    store.ApplyPendingAiReviewPolicies() == 1 && store.ApplyAiReviewPolicy(mixed) == 0,
                    "a saved policy uses the original mode after restart and does not apply twice");
                var automaticTask = store.List().Single(task => task.Title == dated.Title);
                Require(store.ListDeadlineDates()[automaticTask.Id] == due &&
                    store.CountAiConfirmations() == confirmationsBefore + 4,
                    "only the independently confirmed date is applied and all other proposals await review");
                Require(store.ListAiAutomaticRegistrations().Single().RequestId == mixed &&
                    store.UndoAiAutomaticRegistration(mixed) == 1 && store.UndoAiAutomaticRegistration(mixed) == 0 &&
                    !store.ListDeadlineDates().ContainsKey(automaticTask.Id),
                    "undo survives reopen, removes only the auto task and deadline, and is idempotent");
                Require(store.ApplyPendingAiReviewPolicies() == 0 && store.CountAiConfirmations() == confirmationsBefore + 5 &&
                    store.RegisterAiRequestManually(mixed, "확인 후 정정한 업무", due.AddDays(1), 0),
                    "undo routes the proposal to confirmation for explicit correction only");

                guarded = store.CreateAiRequest(boardSource + "\n자동 검증 안내");
                var protectedProposal = new AiTaskProposal("진행 중 자동 업무", due, AiDateStatus.Explicit, "2028-02-29");
                Require(store.SaveAiResponse(guarded, new[] { protectedProposal, undated }, reviewMode: AiReviewMode.Automatic) &&
                    store.ApplyAiReviewPolicy(guarded) == 2, "automatic mode also applies unambiguous undated work");
                var changed = store.List().Single(task => task.Title == protectedProposal.Title);
                store.SetBoardState(changed.Id, "하는 중");
                try
                {
                    store.UndoAiAutomaticRegistration(guarded);
                    throw new Exception("Undo must protect an automatically created task that was moved on the board");
                }
                catch (InvalidOperationException)
                {
                    Require(store.List().Any(task => task.Title == undated.Title) && store.ListBoardStates()[changed.Id] == "하는 중",
                        "a failed batch undo must not remove any task");
                }
            }

            Console.WriteLine("PASS AI review policy · default preview, grounded auto-registration, persisted undo and correction");
        }

        private static void VerifyAiRegistration(string path)
        {
            DateTime leapDay = new DateTime(2028, 2, 29);
            var original = new AiAnalysisImage("image/png", Convert.FromBase64String(AiCapturePng));
            var proposed = new[]
            {
                new AiTaskProposal("제출 계획 작성", leapDay, AiDateStatus.Explicit, "제출 기한 2028.02.29"),
                new AiTaskProposal("  내부 점검  ", leapDay.AddDays(1), AiDateStatus.Inferred, "다음 날까지 점검"),
                new AiTaskProposal("판독 불가 예시", null, AiDateStatus.Unreadable, "기한이 잘림")
            };
            long request;
            long discarded;
            long unprocessed;
            long originalRevision;
            int startingTasks;
            using (var store = new TaskStore(path))
            {
                startingTasks = store.List().Count;
                request = store.CreateAiRequest("", new[] { original });
                originalRevision = store.ListPendingAiRequests().Single(item => item.Id == request).Revision;
                Require(store.MarkAiAnalysisFailed(request, originalRevision), "failed analysis keeps the original");
                Require(store.ApproveAiRequest(request, new[] { 0 }) == 0, "a pending request cannot be approved");

                discarded = store.CreateAiRequest("버리기 테스트");
                Require(store.SaveAiResponse(discarded, proposed) && store.DismissAiRequest(discarded),
                    "an unapproved proposal may be dismissed");
                Require(store.ApproveAiRequest(discarded, new[] { 0 }) == 0, "a dismissed request cannot add tasks");

                unprocessed = store.CreateAiRequest("원본 텍스트", new[] { original }, AiCaptureMemo);
                Require(store.MarkAiAnalysisFailed(unprocessed), "pending capture is kept for backup and retry");
            }

            using (var store = new TaskStore(path))
            {
                var pending = store.ListPendingAiRequests().Single(item => item.Id == request);
                Require(!pending.IsReady && pending.AnalysisFailed && pending.ImageCount == 1 &&
                    store.ReadAiRequestImages(request, pending.Revision)[0].Data.SequenceEqual(original.Data),
                    "capture bytes and failed analysis must survive reopening");
                Require(store.AppendAiRequestInput(request, "가상 공문", new[] { original }) &&
                    store.SaveAiRequestMemo(request, AiCaptureMemo), "append and memo update the saved draft");
                pending = store.ListPendingAiRequests().Single(item => item.Id == request);
                Require(pending.Input == "가상 공문" && pending.Memo == AiCaptureMemo &&
                    pending.ImageCount == 2 && !pending.AnalysisFailed && pending.CreatedUtc.HasValue,
                    "saved draft returns its complete original and editable memo");
                Require(!store.SaveAiResponse(request, proposed, originalRevision) &&
                    !store.MarkAiAnalysisFailed(request, originalRevision),
                    "a stale analysis cannot be attached when the source changed");
                Require(store.SaveAiResponse(request, proposed, pending.Revision), "first valid response is persisted");
                Require(!store.SaveAiResponse(request, proposed), "a saved response cannot be replaced on retry");
                Require(store.List().Count == startingTasks, "receiving a proposal must not add tasks");
            }

            using (var store = new TaskStore(path))
            {
                var ready = store.ListPendingAiRequests().Single(item => item.Id == request);
                Require(ready.IsReady && ready.Proposals.Count == 3 && ready.Proposals[0].DueDate == leapDay &&
                    ready.Proposals[0].DateEvidence == "제출 기한 2028.02.29" &&
                    ready.Proposals[1].Title == "내부 점검" && ready.Proposals[1].DateStatus == AiDateStatus.Inferred &&
                    ready.Proposals[2].DateStatus == AiDateStatus.Unreadable && ready.Proposals[2].DueDate == null,
                    "stored proposals preserve normalized title, date, status and evidence after reopening");

                RejectAiApproval(store, request, new[] { 0, 99 }, startingTasks, "out-of-range selection");
                RejectAiApproval(store, request, new[] { 0, 1 }, startingTasks, "unchecked inferred date");
                RejectAiApproval(store, request, new[] { 0, 2 }, startingTasks, "unchecked unreadable date");
                Require(store.ApproveAiRequest(request, new[] { 0, 0 }) == 1 &&
                    store.ApproveAiRequest(request, new[] { 0 }) == 0,
                    "selected positions are only approved once while the request remains open");
                var partial = store.ListPendingAiRequests().Single(item => item.Id == request);
                Require(partial.IsReady && partial.Proposals[0].IsApproved && !partial.Proposals[1].IsApproved &&
                    !partial.Proposals[2].IsApproved, "unselected proposals remain available with their original positions");
                Require(store.ApproveAiRequest(request, new[] { 0, 1, 1 }, new System.Collections.Generic.Dictionary<int, DateTime?>
                    { { 1, null } }) == 1, "a remaining proposal can be approved with a deliberate blank");
                Require(store.ApproveAiRequest(request, new[] { 0 }) == 0 &&
                    store.List().Count == startingTasks + 2 &&
                    !store.List().Any(task => task.Title == "판독 불가 예시"),
                    "approval is idempotent and unselected proposals never add tasks");
                var tasks = store.List();
                var deadlines = store.ListDeadlineDates();
                Require(deadlines[tasks.Single(task => task.Title == "제출 계획 작성").Id] == leapDay &&
                    !deadlines.ContainsKey(tasks.Single(task => task.Title == "내부 점검").Id),
                    "only the approved deadline is entered as a date-only value");
                Require(tasks.Where(task => task.Title == "제출 계획 작성" || task.Title == "내부 점검")
                    .All(task => task.ReminderUtc == null), "an approved date does not invent a reminder time");

                long empty = store.CreateAiRequest("참고용 문서");
                Require(store.SaveAiResponse(empty, new AiTaskProposal[0]) &&
                    store.ListPendingAiRequests().Single(item => item.Id == empty).Proposals.Count == 0 &&
                    store.ApproveAiRequest(empty, new int[0]) == 0, "an empty response is saved without creating tasks");
                Require(store.RegisterAiRequestManually(empty, "직접 등록한 업무", leapDay) &&
                    !store.RegisterAiRequestManually(empty, "직접 등록한 업무", leapDay),
                    "manual registration after a saved analysis is atomic and idempotent");

                long edited = store.CreateAiRequest("직접 제목과 날짜를 채울 제안");
                Require(store.SaveAiResponse(edited, proposed) &&
                    store.RegisterAiRequestManually(edited, "직접 입력한 원문 제목", null, 2) &&
                    !store.RegisterAiRequestManually(edited, "직접 입력한 원문 제목", null, 2),
                    "manual edits to a selected proposal register it only once");
                var editedProposals = store.ListPendingAiRequests().Single(item => item.Id == edited).Proposals;
                Require(!editedProposals[0].IsApproved && !editedProposals[1].IsApproved && editedProposals[2].IsApproved &&
                    store.List().Count(task => task.Title == "직접 입력한 원문 제목") == 1,
                    "manual registration leaves other proposals available");

                long separatelyProposed = store.CreateAiRequest("같은 이름의 서로 다른 업무");
                Require(store.SaveAiResponse(separatelyProposed, new[]
                {
                    new AiTaskProposal("같은 업무명", leapDay, AiDateStatus.Explicit, "2028.02.29"),
                    new AiTaskProposal("같은 업무명", leapDay.AddDays(1), AiDateStatus.Explicit, "2028.03.01")
                }) && store.ApproveAiRequest(separatelyProposed, new[] { 0, 1 },
                    new System.Collections.Generic.Dictionary<int, DateTime?> { { 1, leapDay } }) == 2 &&
                    !store.ListPendingAiRequests().Any(item => item.Id == separatelyProposed),
                    "two approved positions are both applied even when their confirmed dates coincide");
            }
            Console.WriteLine("PASS AI registration · capture recovery, date confirmation, atomic approval and no duplicates");
        }

        private static void RejectAiApproval(TaskStore store, long request, int[] selected, int tasksBefore, string reason)
        {
            try
            {
                store.ApproveAiRequest(request, selected);
                throw new InvalidOperationException("AI approval must reject " + reason);
            }
            catch (ArgumentException)
            {
                Require(store.List().Count == tasksBefore && store.ListPendingAiRequests().Any(item => item.Id == request),
                    reason + " cannot partially add tasks or consume the proposal");
            }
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
                    var pending = restored.ListPendingAiRequests().Single(item => item.Input == "원본 텍스트");
                    Require(pending.Memo == AiCaptureMemo && pending.AnalysisFailed && pending.ImageCount == 1 &&
                        restored.ReadAiRequestImages(pending.Id)[0].Data.SequenceEqual(Convert.FromBase64String(AiCapturePng)),
                        "restore must preserve unprocessed captures, the original text and retry state");
                    var partial = restored.ListPendingAiRequests().Single(item => item.Input == "가상 공문");
                    Require(partial.Proposals[0].IsApproved && partial.Proposals[1].IsApproved &&
                        !partial.Proposals[2].IsApproved && restored.ApproveAiRequest(partial.Id, new[] { 0, 1 }) == 0 &&
                        restored.DismissAiRequest(partial.Id) && restored.List().Count == expectedCount,
                        "restore preserves per-item approval and safely dismisses remaining proposals");
                    Require(restored.ListAiAutomaticRegistrations().Count == 2 &&
                        restored.ListAiAutomaticRegistrations().Any(item => item.UndoneUtc.HasValue) &&
                        restored.ReadAiReviewMode() == AiReviewMode.Automatic,
                        "restore preserves automatic registration, undo history and the selected review mode");
                    Require(restored.ListArchivedTasks().Any(item => item.AnnualCancellation) &&
                        restored.AnnualCandidates(2034).Single(item => item.Title == "취소할 연간 업무").State == "올해 해당 없음" &&
                        restored.WorkspaceRows("SELECT request_id FROM ai_deleted_sources", 1).Count == 1,
                        "restore preserves archive, permanent source deletion and annual cancellation decisions");
                    var stillSnoozed = restored.List().Single(item => item.Title == "아직 남은 연기");
                    Require(restored.ListNotificationSnoozes().ContainsKey(stillSnoozed.Id) &&
                        restored.Complete(stillSnoozed.Id) && !restored.ListNotificationSnoozes().ContainsKey(stillSnoozed.Id),
                        "restore preserves future snoozes and completion clears them");
                    Require(restored.ListHabitProposals().Single().State == "stopped" &&
                        restored.ListHabitProposals().Single().Evidence.Count == 3,
                        "restore preserves habit evidence and stopped preparation reminders");
                    var attached = restored.ListPendingAiRequests().Single(item => item.Memo == "첨부 메모");
                    Require(restored.ReadAiRequestDocuments(attached.Id)[0].Data.SequenceEqual(new byte[] { 1, 9, 5, 0, 3 }),
                        "restore preserves original attachment bytes and extraction state");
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
