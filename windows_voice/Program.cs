using System.Diagnostics;
using System.Globalization;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Text;
using Windows.Globalization;
using Windows.Media.SpeechRecognition;

namespace ScheduleHelperVoice;

internal static class Program
{
    private const string PackagePrefix = "ScheduleHelper.VoiceHelper_";
    private const string PublisherSuffix = "_7d1tg3d4szqnw";
    private const string PipePrefix = "ScheduleHelperVoice-";
    private static readonly UTF8Encoding Utf8 = new(false, true);

    private static async Task<int> Main(string[] args)
    {
        // Do not activate the speech APIs when launched as a loose executable.
        string? package = CurrentPackage();
        if (package == null || !package.StartsWith(PackagePrefix, StringComparison.Ordinal) ||
            !package.EndsWith(PublisherSuffix, StringComparison.Ordinal))
            return 2;
        if (args.Length != 2 || args[0] != "--session" || !Guid.TryParseExact(args[1], "N", out Guid id))
            return 1;

        try
        {
            using var pipe = new NamedPipeClientStream(".", PipePrefix + id.ToString("N"), PipeDirection.InOut,
                PipeOptions.Asynchronous);
            await pipe.ConnectAsync(5000);
            using var reader = new StreamReader(pipe, Utf8, leaveOpen: true);
            using var writer = new StreamWriter(pipe, Utf8, leaveOpen: true) { AutoFlush = true, NewLine = "\n" };
            await writer.WriteLineAsync("HELLO\t" + package);
            string? command = await reader.ReadLineAsync().WaitAsync(TimeSpan.FromSeconds(10));
            if (command != "START") return 0;

            Task<string?> stop = reader.ReadLineAsync();
            try
            {
                await RecognizeAsync(writer, stop);
            }
            catch (Exception error) when (error is not IOException)
            {
                string status = error.HResult switch
                {
                    unchecked((int)0x80070005) => "permission_denied",
                    unchecked((int)0x80045509) => "online_speech_disabled",
                    _ => "error_" + unchecked((uint)error.HResult).ToString("X8", CultureInfo.InvariantCulture)
                };
                await SendEndAsync(writer, status, 0, "");
            }
            return 0;
        }
        catch (Exception error) when (error is IOException or TimeoutException or UnauthorizedAccessException)
        {
            return 1;
        }
    }

    private static async Task RecognizeAsync(StreamWriter writer, Task<string?> stop)
    {
        const string language = "ko-KR";
        if (!SpeechRecognizer.SupportedTopicLanguages.Any(item =>
            item.LanguageTag.Equals(language, StringComparison.OrdinalIgnoreCase)))
        {
            await SendEndAsync(writer, "language_unavailable", 0, "");
            return;
        }

        using var recognizer = new SpeechRecognizer(new Language(language));
        recognizer.Constraints.Add(new SpeechRecognitionTopicConstraint(SpeechRecognitionScenario.Dictation, "ko-dictation"));
        var session = recognizer.ContinuousRecognitionSession;
        var completion = new TaskCompletionSource<SpeechRecognitionResultStatus>(TaskCreationOptions.RunContinuationsAsynchronously);
        var transcript = new StringBuilder();
        long idleObserved = 0;
        int listening = 0;
        recognizer.StateChanged += (_, change) =>
        {
            if (change.State == SpeechRecognizerState.Idle && Volatile.Read(ref listening) != 0)
                Interlocked.CompareExchange(ref idleObserved, Stopwatch.GetTimestamp(), 0);
        };
        session.Completed += (_, completed) =>
        {
            Interlocked.CompareExchange(ref idleObserved, Stopwatch.GetTimestamp(), 0);
            completion.TrySetResult(completed.Status);
        };
        session.ResultGenerated += (_, result) =>
        {
            if (result.Result.Status != SpeechRecognitionResultStatus.Success || String.IsNullOrWhiteSpace(result.Result.Text)) return;
            lock (transcript)
            {
                const int limit = 1500;
                if (transcript.Length >= limit) return;
                if (transcript.Length != 0) transcript.Append(' ');
                string text = result.Result.Text.Trim();
                int length = Math.Min(text.Length, limit - transcript.Length);
                if (length > 0 && Char.IsHighSurrogate(text[length - 1])) length--;
                transcript.Append(text, 0, length);
            }
        };

        var compiling = recognizer.CompileConstraintsAsync();
        var compiled = compiling.AsTask();
        if (await Task.WhenAny(compiled, stop) == stop)
        {
            compiling.Cancel();
            await SendEndAsync(writer, "not_started", 0, "");
            return;
        }
        var compilation = await compiled;
        if (compilation.Status != SpeechRecognitionResultStatus.Success)
        {
            await SendEndAsync(writer, "constraint_" + compilation.Status, 0, "");
            return;
        }
        if (stop.IsCompleted)
        {
            await SendEndAsync(writer, "not_started", 0, "");
            return;
        }

        var starting = session.StartAsync();
        var started = starting.AsTask();
        if (await Task.WhenAny(started, stop) == stop && !started.IsCompleted)
        {
            starting.Cancel();
            try { await started.WaitAsync(TimeSpan.FromSeconds(1)); }
            catch (OperationCanceledException) { }
            catch (TimeoutException) { }
            if (recognizer.State != SpeechRecognizerState.Idle) await session.CancelAsync();
            await SendEndAsync(writer, "start_interrupted", 0, "");
            return;
        }
        await started;
        Volatile.Write(ref listening, 1);
        await writer.WriteLineAsync("STARTED\t" + Stopwatch.GetTimestamp().ToString(CultureInfo.InvariantCulture));

        var limit = Task.Delay(TimeSpan.FromMinutes(2));
        Task first = await Task.WhenAny(stop, completion.Task, limit);
        string status = "ok";
        if (first == stop)
        {
            string? request = await stop;
            if (request == "STOP")
            {
                if (recognizer.State != SpeechRecognizerState.Idle)
                    await session.StopAsync();
            }
            else
            {
                status = "cancelled";
                if (recognizer.State != SpeechRecognizerState.Idle)
                    await session.CancelAsync();
            }
        }
        else if (first == limit)
        {
            status = "time_limit";
            if (recognizer.State != SpeechRecognizerState.Idle)
                await session.CancelAsync();
        }
        if (status == "ok" && !completion.Task.IsCompleted)
            await Task.WhenAny(completion.Task, Task.Delay(750));
        if (completion.Task.IsCompletedSuccessfully && status == "ok")
        {
            var result = await completion.Task;
            if (result != SpeechRecognitionResultStatus.Success && result != SpeechRecognitionResultStatus.TimeoutExceeded)
                status = "result_" + result;
        }
        string final;
        lock (transcript) final = status == "ok" ? transcript.ToString() : "";
        await SendEndAsync(writer, status, Interlocked.Read(ref idleObserved), final);
    }

    private static Task SendEndAsync(StreamWriter writer, string status, long ended, string text)
    {
        return writer.WriteLineAsync("END\t" + status + "\t" + ended.ToString(CultureInfo.InvariantCulture) + "\t" +
            Convert.ToBase64String(Utf8.GetBytes(text)));
    }

    private static string? CurrentPackage()
    {
        uint length = 0;
        const int bufferTooSmall = 122;
        if (GetCurrentPackageFullName(ref length, null) != bufferTooSmall || length == 0 || length > 512)
            return null;
        var name = new StringBuilder((int)length);
        return GetCurrentPackageFullName(ref length, name) == 0 ? name.ToString() : null;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern int GetCurrentPackageFullName(ref uint length, StringBuilder? packageFullName);
}
