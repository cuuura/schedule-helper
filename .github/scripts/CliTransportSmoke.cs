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
            File.Copy(executable, malformedExecutable);
            var timeout = TimeSpan.FromSeconds(20);
            var raw = AiTaskClient.AnalyzeReceiptWithExecutableAsync(executable, source, new[] { image },
                timeout, CancellationToken.None).GetAwaiter().GetResult();
            var malformed = AiTaskClient.AnalyzeReceiptWithExecutableAsync(malformedExecutable, source, new[] { image },
                timeout, CancellationToken.None).GetAwaiter().GetResult();
            Check(malformed == "{not valid JSON", "transport delivers bounded response before task validation");

            long validId, malformedId, changedId, dismissedId;
            using (var store = new TaskStore(database))
            {
                validId = store.CreateAiRequest(source);
                malformedId = store.CreateAiRequest(source + " · 잘못된 응답");
                changedId = store.CreateAiRequest(source + " · 수정 예정");
                dismissedId = store.CreateAiRequest(source + " · 제외 예정");
                var mode = AiReviewMode.AlwaysReview;
                Check(store.SaveAiReceipt(validId, 0, raw, mode) && !store.SaveAiReceipt(validId, 0, malformed, mode),
                    "first receipt for a revision wins");
                Check(store.SaveAiReceipt(malformedId, 0, malformed, mode), "malformed receipt stored before validation");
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
                Check(store.ReplayAiReceipt(validId) == AiReceiptReplay.Missing &&
                    store.ReplayAiReceipt(malformedId) == AiReceiptReplay.Missing &&
                    store.ReplayAiReceipt(changedId) == AiReceiptReplay.Missing &&
                    store.ReplayAiReceipt(dismissedId) == AiReceiptReplay.Missing && store.List().Count == 0,
                    "replay consumes each receipt once and requires approval");
            }
        }
        finally { Directory.Delete(folder, true); }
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
        if (actual == null || !actual.Contains("합성 입력") || !actual.Contains("image/png") || !actual.Contains("iVBORw0KGgo="))
            throw new Exception("Incorrect multimodal payload");
        if (Path.GetFileNameWithoutExtension(typeof(CliTransportSmoke).Assembly.Location) == "MalformedReceipt")
        {
            SendResult("{not valid JSON");
            return 0;
        }
        Result(new[] { new { title = "점검표 제출", due_date = "2029-03-14", date_status = "explicit", date_evidence = "2029년 3월 14일까지" } });
        return 0;
    }
}
