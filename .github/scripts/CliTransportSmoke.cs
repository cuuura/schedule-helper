using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using ScheduleHelperSample;

// The fixture is compiled only for Windows CI. The shipping app resolves its own official CLI.
internal static class CliTransportSmoke
{
    private static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    private static readonly object[] Empty = new object[0];

    private static void Send(object value)
    {
        Console.WriteLine(Json.Serialize(value));
        Console.Out.Flush();
    }

    private static void Control(string command, object reply)
    {
        var packet = Json.Deserialize<Dictionary<string, object>>(Console.ReadLine());
        if (!Equals(packet["request_id"], command)) throw new Exception("Unexpected control request");
        Send(new { type = "control_response", response = new { subtype = "success", request_id = command,
            pending_permission_requests = Empty, pending_user_dialog_requests = Empty, response = reply } });
    }

    private static void Result(object tasks)
    {
        SendResult(Json.Serialize(new { tasks = tasks }));
    }

    private static void SendResult(string result)
    {
        Send(new { type = "result", subtype = "success", is_error = false, permission_denials = Empty, result = result });
    }

    private static void VerifyCancellation(string executable)
    {
        string testFolder = Path.Combine(Path.GetTempPath(), Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(testFolder);
        string childPath = Path.Combine(testFolder, "CancelSmoke.exe");
        string pidPath = childPath + ".pid";
        File.Copy(executable, childPath);
        try
        {
            using (var token = new CancellationTokenSource())
            {
                var run = AiTaskClient.AnalyzeWithExecutableAsync(childPath, "취소 검증", null, TimeSpan.FromSeconds(20), token.Token);
                if (!SpinWait.SpinUntil(() => File.Exists(pidPath) && new FileInfo(pidPath).Length > 0, 8000))
                    throw new Exception("Fixture did not reach cancellation checkpoint");
                using (var child = Process.GetProcessById(Int32.Parse(File.ReadAllText(pidPath))))
                {
                    token.Cancel();
                    try
                    {
                        run.GetAwaiter().GetResult();
                        throw new Exception("Cancellation did not interrupt the operation");
                    }
                    catch (OperationCanceledException) { }
                    if (!child.WaitForExit(4000))
                    {
                        child.Kill();
                        throw new Exception("CLI process survived cancellation");
                    }
                }
            }
        }
        finally
        {
            Directory.Delete(testFolder, true);
        }
    }

    private static void VerifyDurableReceipt(string executable, AiAnalysisImage image)
    {
        string folder = Path.Combine(Path.GetTempPath(), "schedule-receipt-smoke-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(folder);
        try
        {
            const string source = "합성 입력 · 점검표 제출";
            string database = Path.Combine(folder, "test.sqlite3");
            string malformedExecutable = Path.Combine(folder, "MalformedReceipt.exe");
            string referenceExecutable = Path.Combine(folder, "ReferenceReceipt.exe");
            File.Copy(executable, malformedExecutable);
            File.Copy(executable, referenceExecutable);
            var timeout = TimeSpan.FromSeconds(20);
            const string screenshotPrompt = "첨부한 이미지에서 업무를 추출해 주세요.";
            var raw = AiTaskClient.AnalyzeReceiptWithExecutableAsync(executable, screenshotPrompt, new[] { image },
                timeout, CancellationToken.None).GetAwaiter().GetResult();
            var reference = AiTaskClient.AnalyzeReceiptWithExecutableAsync(referenceExecutable, screenshotPrompt, new[] { image },
                timeout, CancellationToken.None).GetAwaiter().GetResult();
            var malformed = AiTaskClient.AnalyzeReceiptWithExecutableAsync(malformedExecutable, source, new[] { image },
                timeout, CancellationToken.None).GetAwaiter().GetResult();
            Check(malformed == "{not valid JSON", "transport delivers bounded response before task validation");
            RejectReceipt("{\"tasks\":[],\"document\":{\"number\":\"A1\",\"sender\":null,\"issued\":\"2029-02-29\",\"evidence\":\"fixture\"}}");
            RejectReceipt(raw.Substring(0, raw.Length - 1) + ",\"no_action_required\":\"contradictory\"}");


            long validId, malformedId, changedId, dismissedId, referenceId;
            using (var store = new TaskStore(database))
            {
                validId = store.CreateAiRequest("", new[] { image });
                referenceId = store.CreateAiRequest("", new[] { image });
                malformedId = store.CreateAiRequest(source + " · 잘못된 응답");
                changedId = store.CreateAiRequest(source + " · 수정 예정");
                dismissedId = store.CreateAiRequest(source + " · 제외 예정");
                var mode = AiReviewMode.AlwaysReview;
                Check(store.SaveAiReceipt(validId, 0, raw, mode) && !store.SaveAiReceipt(validId, 0, malformed, mode),
                    "first receipt for a revision wins");
                Check(store.SaveAiReceipt(malformedId, 0, malformed, mode), "malformed receipt stored before validation");
                Check(store.SaveAiReceipt(referenceId, 0, reference, AiReviewMode.Automatic), "reference receipt stored");
                Check(store.SaveAiReceipt(changedId, 0, raw, mode) && store.SaveAiRequestMemo(changedId, "새 메모") &&
                    !store.SaveAiReceipt(changedId, 0, raw, mode), "source edit invalidates in-flight and saved responses");
                Check(store.SaveAiReceipt(dismissedId, 0, raw, mode) && store.DismissAiRequest(dismissedId) &&
                    !store.SaveAiReceipt(dismissedId, 0, raw, mode), "dismissed request clears receipts");
                Check(store.ListPendingAiRequests().All(item => !item.IsReady) && store.List().Count == 0,
                    "receipt commit leaves tasks and proposals untouched");
            }
            using (var store = new TaskStore(database))
            {
                store.SetAiEngine(AiEngine.Codex);
                store.ReplayPendingAiReceipts();
                var valid = store.ListPendingAiRequests().Single(item => item.Id == validId);
                var invalid = store.ListPendingAiRequests().Single(item => item.Id == malformedId);
                Check(valid.IsReady && valid.Proposals.Single().DueDate == new DateTime(2029, 3, 14) &&
                    !invalid.IsReady && invalid.AnalysisFailed, "reopen applies valid receipt and marks invalid retryable");
                AiDocumentSuggestion suggestion = store.ReadAiDocumentSuggestion(validId);
                Check(suggestion.Number == "안전-33" && suggestion.Sender == "교육지원청" &&
                    suggestion.Issued == new DateTime(2029, 3, 5) && suggestion.Evidence.Contains("문서 번호"),
                    "screenshot-only response retains bounded untrusted identity and evidence");
                var referenceSource = store.ListPendingAiRequests().Single(item => item.Id == referenceId);
                Check(referenceSource.IsReady && referenceSource.Proposals.Count == 0 && !referenceSource.AnalysisFailed &&
                    store.ReadAiReferenceReason(referenceId) == "연수 변경 없이 일정을 공유했습니다." &&
                    store.ApplyAiReviewPolicy(referenceId) == 0, "reference notice saved as a successful result with zero work");
                Check(store.ReplayAiReceipt(validId) == AiReceiptReplay.Missing &&
                    store.ReplayAiReceipt(malformedId) == AiReceiptReplay.Missing &&
                    store.ReplayAiReceipt(changedId) == AiReceiptReplay.Missing &&
                    store.ReplayAiReceipt(dismissedId) == AiReceiptReplay.Missing && store.List().Count == 0,
                    "replay consumes each receipt once and requires approval");
                long seed = store.CreateAiRequest("기존 공문의 업무");
                store.SetDocumentKey(seed, "안전-33", "교육지원청 본부", "2029-03-05");
                Check(store.RegisterAiRequestManually(seed, "기존 업무", null), "confirmed matching task fixture");
                Check(store.SourceKey(validId).All(value => value.Length == 0) &&
                    store.SimilarDocumentTasks(validId).Count == 0, "unconfirmed AI identity does not match tasks");
                store.SetDocumentKey(validId, suggestion.Number, "교육지원청 본부", "2029-03-05");
                Check(store.SimilarDocumentTasks(validId).Count == 1 && store.List().Count == 1,
                    "user-edited and confirmed identity finds matching task without creating any");
                Check(store.DismissAiRequest(referenceId) && store.ReadAiReferenceReason(referenceId) == null &&
                    store.List().Count == 1, "explicit reference dismissal retires the result without adding work");
            }
        }
        finally { Directory.Delete(folder, true); }
    }

    private static void RejectReceipt(string response)
    {
        try { AiTaskClient.ParseReceipt(response); }
        catch (FormatException) { return; }
        throw new Exception("Invalid creation response was accepted");
    }

    private static void Check(bool value, string message)
    {
        if (!value) throw new Exception(message);
    }

    private static int Main(string[] args)
    {
        Console.InputEncoding = new UTF8Encoding(false);
        Console.OutputEncoding = new UTF8Encoding(false);
        if (args.Length == 1 && args[0] == "--idle")
        {
            File.WriteAllText(typeof(CliTransportSmoke).Assembly.Location + ".escaped", "child ran");
            return 1;
        }
        if (args.Length == 1 && args[0] == "--run")
        {
            string executable = typeof(CliTransportSmoke).Assembly.Location;
            var image = new AiAnalysisImage("image/png", Convert.FromBase64String("iVBORw0KGgo="));
            var items = AiTaskClient.AnalyzeWithExecutableAsync(executable, "합성 입력", new[] { image },
                TimeSpan.FromSeconds(20), CancellationToken.None).GetAwaiter().GetResult();
            if (items.Length != 1 || items[0].Title != "점검표 제출" || items[0].DueDate != new DateTime(2029, 3, 14))
                throw new Exception("Unexpected child process response");
            VerifyCancellation(executable);
            VerifyDurableReceipt(executable, image);
            Console.WriteLine("PASS Windows child process protocol, Korean UTF-8, inline image, parsed response and offline receipt replay");
            return 0;
        }
        bool stall = Path.GetFileNameWithoutExtension(typeof(CliTransportSmoke).Assembly.Location) == "CancelSmoke";
        if (args.Contains("auth") && stall)
        {
            string binary = typeof(CliTransportSmoke).Assembly.Location;
            try
            {
                using (var attempted = Process.Start(new ProcessStartInfo(binary, "--idle") { UseShellExecute = false }))
                    attempted.WaitForExit(2000);
            }
            catch (System.ComponentModel.Win32Exception) { }
            if (File.Exists(binary + ".escaped")) throw new Exception("Fixture spawned an unconfined descendant");
            using (var self = Process.GetCurrentProcess())
                File.WriteAllText(binary + ".pid", self.Id.ToString());
            Thread.Sleep(TimeSpan.FromMinutes(2));
            return 1;
        }
        if (args.Contains("auth"))
        {
            Send(new { loggedIn = true, authMethod = "claude.ai", apiProvider = "firstParty", subscriptionType = "pro", apiKeySource = "none" });
            return 0;
        }
        if (Array.IndexOf(args, "--tools") < 0 || args[Array.IndexOf(args, "--tools") + 1] != "" || !args.Contains("--safe-mode"))
            throw new Exception("Child isolation flags missing");
        Control("initialize", new { commands = Empty, account = new { apiProvider = "firstParty" } });
        Control("mcp_status", new { mcpServers = Empty });
        Control("get_context_usage", new { memoryFiles = Empty, mcpTools = Empty });
        var preflight = Console.ReadLine();
        if (preflight == null || preflight.Contains("합성 입력") || preflight.Contains("image/png"))
            throw new Exception("Source sent before isolation verification");
        Send(new { type = "system", subtype = "init", tools = Empty, plugins = Empty, skills = Empty,
            mcp_servers = Empty, apiKeySource = "none", permissionMode = "dontAsk", cwd = Environment.CurrentDirectory });
        Result(Empty);
        var actual = Console.ReadLine();
        bool screenshotOnly = actual != null && actual.Contains("첨부한 이미지");
        if (actual == null || (!actual.Contains("합성 입력") && !screenshotOnly) || !actual.Contains("image/png") || !actual.Contains("iVBORw0KGgo="))
            throw new Exception("Incorrect multimodal payload");
        if (Path.GetFileNameWithoutExtension(typeof(CliTransportSmoke).Assembly.Location) == "MalformedReceipt")
        {
            SendResult("{not valid JSON");
            return 0;
        }
        if (Path.GetFileNameWithoutExtension(typeof(CliTransportSmoke).Assembly.Location) == "ReferenceReceipt")
        {
            SendResult(Json.Serialize(new { tasks = Empty, no_action_required = "연수 변경 없이 일정을 공유했습니다." }));
            return 0;
        }
        var taskProposals = new[] { new { title = "점검표 제출", due_date = "2029-03-14", date_status = "explicit",
            date_evidence = "2029년 3월 14일까지" } };
        if (screenshotOnly)
            SendResult(Json.Serialize(new { tasks = taskProposals, document = new { number = "안전-33", sender = "교육지원청",
                issued = "2029-03-05", evidence = "문서 번호 안전-33 / 교육지원청 / 시행일 2029-03-05" } }));
        else
            Result(taskProposals);
        return 0;
    }
}
