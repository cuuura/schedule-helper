using System;
using System.IO;
using System.Reflection;
using System.Threading;
using ScheduleHelperSample;

internal static class CodexStatusSmoke
{
    private static int Main(string[] args)
    {
        if (args.Length == 1 && args[0] == "--version")
        {
            if (HasCredentialEnvironment()) return 41;
            Console.WriteLine("codex-cli 0.172.0-test");
            return 0;
        }
        if (args.Length == 2 && args[0] == "login" && args[1] == "status")
        {
            if (HasCredentialEnvironment()) return 41;
            string filename = Path.GetFileName(Assembly.GetExecutingAssembly().Location);
            if (filename == "signed-in.exe") { Console.Error.WriteLine("Logged in using ChatGPT"); return 0; }
            if (filename == "api-key.exe") { Console.Error.WriteLine("API key configured - sk-example"); return 0; }
            Console.Error.WriteLine("Not logged in");
            return 1;
        }
        if (args.Length != 1 && args.Length != 2 || args[0] != "--run") return 42;
        string work = Path.Combine(Path.GetTempPath(), "codex-status-smoke-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(work);
        try
        {
            string source = Assembly.GetExecutingAssembly().Location;
            string personal = Path.Combine(work, "signed-in.exe");
            string key = Path.Combine(work, "api-key.exe");
            File.Copy(source, personal);
            File.Copy(source, key);
            Environment.SetEnvironmentVariable("OPENAI_API_KEY", "synthetic-not-a-key");
            Environment.SetEnvironmentVariable("CODEX_API_KEY", "synthetic-not-a-key");
            Environment.SetEnvironmentVariable("CODEX_ACCESS_TOKEN", "synthetic-not-a-token");
            var status = CodexTaskClient.ProbeStatusAsync(personal, CancellationToken.None).GetAwaiter().GetResult();
            Check(status.IsInstalled && status.IsSubscription && status.Version == "0.172.0-test", "ChatGPT status and version");
            var apiKey = CodexTaskClient.ProbeStatusAsync(key, CancellationToken.None).GetAwaiter().GetResult();
            Check(!apiKey.IsSubscription && !apiKey.Message.Contains("sk-example"), "API credentials rejected and output redacted");
            var signedOut = CodexTaskClient.ProbeStatusAsync(source, CancellationToken.None).GetAwaiter().GetResult();
            Check(signedOut.IsInstalled && !signedOut.IsSubscription && signedOut.Message.Contains("로그아웃"), "signed-out status");

            string database = Path.Combine(work, "tasks.sqlite3");
            using (var store = new TaskStore(database))
            {
                Check(store.ReadAiEngine() == AiEngine.ClaudeCode, "new database selects Claude Code");
                store.SetAiEngine(AiEngine.Codex);
            }
            using (var store = new TaskStore(database))
            {
                Check(store.ReadAiEngine() == AiEngine.Codex, "manual engine selection persists");
                bool stopped = false;
                try { EngineRouting.RequireClaude(store); }
                catch (InvalidOperationException error) { stopped = error.Message == CodexTaskClient.IsolationMessage; }
                Check(stopped, "Codex cannot send source through the Claude path");
            }
            if (args.Length == 2)
            {
                Check(VendorSignature.IsOpenAI(args[1]), "official Windows executable signature");
                var official = CodexTaskClient.ProbeStatusAsync(args[1], CancellationToken.None).GetAwaiter().GetResult();
                Check(official.IsInstalled && !official.IsSubscription && official.Version != null && official.Message.Contains("로그아웃"),
                    "official Windows CLI version and signed-out status");
            }
            return 0;
        }
        finally { Directory.Delete(work, true); }
    }

    private static bool HasCredentialEnvironment()
    {
        return Environment.GetEnvironmentVariable("OPENAI_API_KEY") != null ||
            Environment.GetEnvironmentVariable("CODEX_API_KEY") != null ||
            Environment.GetEnvironmentVariable("CODEX_ACCESS_TOKEN") != null;
    }

    private static void Check(bool condition, string name)
    {
        if (!condition) throw new InvalidOperationException(name);
        Console.WriteLine("PASS " + name);
    }
}
