using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace ScheduleHelperSample
{
    internal sealed class VoiceInputController : NativeWindow, IDisposable
    {
        private const string PackagePrefix = "ScheduleHelper.VoiceHelper_";
        private const string PublisherSuffix = "_7d1tg3d4szqnw";
        private const string PipePrefix = "ScheduleHelperVoice-";
        private const string Alias = "ScheduleHelperKoreanVoice.exe";
        private const int ToggleHotkey = 0x4B0, PushToTalkHotkey = 0x4B1;
        private const int F9 = 0x78, F10 = 0x79;
        private const uint Modifiers = 0x4000 | 0x0002 | 0x0004; // NoRepeat + Ctrl + Shift.
        private const int WmHotkey = 0x0312;
        private static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);
        private readonly Action<string> transcript;
        private readonly string aliasPath;
        private Run active;
        private bool toggleRegistered, pttRegistered, disposed;

        internal event Action StateChanged;
        internal bool IsAvailable { get { return !disposed && aliasPath != null; } }
        internal bool IsRunning { get { return active != null; } }
        internal string StatusText { get; private set; }

        internal VoiceInputController(Action<string> transcript)
        {
            this.transcript = transcript;
            if (!VoiceBuildEnabled())
            {
                StatusText = "직접 텍스트를 입력할 수 있습니다.";
                return;
            }
            string candidate = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "Microsoft", "WindowsApps", Alias);
            if (!File.Exists(candidate))
            {
                StatusText = "설치된 음성 도우미를 찾을 수 없습니다. 텍스트를 입력할 수 있습니다.";
                return;
            }
            aliasPath = candidate;
            CreateHandle(new CreateParams { Parent = new IntPtr(-3), Caption = "ScheduleHelper voice input" });
            toggleRegistered = RegisterHotKey(Handle, ToggleHotkey, Modifiers, F9);
            pttRegistered = RegisterHotKey(Handle, PushToTalkHotkey, Modifiers, F10);
            StatusText = "온라인 음성 인식은 Microsoft로 음성을 전송합니다." +
                (toggleRegistered ? " Ctrl+Shift+F9 시작·종료." : " 시작 단축키가 이미 사용 중입니다.") +
                (pttRegistered ? " Ctrl+Shift+F10 누르고 말하기." : " PTT 단축키가 이미 사용 중입니다.");
        }

        private static bool VoiceBuildEnabled()
        {
#if SCHEDULE_HELPER_INSTALLED_VOICE
            return true;
#else
            return false;
#endif
        }

        internal void ToggleButton() { Toggle("A"); }

        protected override void WndProc(ref Message message)
        {
            if (message.Msg == WmHotkey && IsAvailable)
            {
                int id = message.WParam.ToInt32();
                if (id == ToggleHotkey && toggleRegistered)
                    Toggle("B");
                else if (id == PushToTalkHotkey && pttRegistered && active == null && PttDown())
                    Begin("C");
            }
            base.WndProc(ref message);
        }

        private void Toggle(string mode)
        {
            if (!IsAvailable) return;
            if (active == null)
                Begin(mode);
            else
                active.Stop(false);
        }

        private static bool PttDown()
        {
            return (GetAsyncKeyState(F10) & 0x8000) != 0 && (GetAsyncKeyState(0x11) & 0x8000) != 0 &&
                (GetAsyncKeyState(0x10) & 0x8000) != 0;
        }

        private async void Begin(string mode)
        {
            var run = new Run(mode);
            active = run;
            SetStatus("한국어 음성 인식을 준비하고 있습니다.");
            var poll = mode == "C" ? new System.Threading.Timer(delegate
            {
                if (!PttDown()) run.Stop(false);
            }, null, 0, 20) : null;
            string text = null;
            try
            {
                text = await CaptureAsync(run);
            }
            catch (Exception ex)
            {
                if (!disposed)
                    SetStatus(ex is TimeoutException ? "음성 도우미 응답 시간이 초과됐습니다. 텍스트로 입력할 수 있습니다." :
                        "음성 도우미를 실행하지 못했습니다. 설치 및 마이크 설정을 확인하거나 텍스트로 입력하세요.");
                WriteObservation(run, "error", 0);
            }
            finally
            {
                if (poll != null) poll.Dispose();
                run.Dispose();
                if (active == run) active = null;
                if (!disposed) Notify();
            }
            if (!disposed && !String.IsNullOrWhiteSpace(text)) transcript(text);
        }

        private async Task<string> CaptureAsync(Run run)
        {
            var permissions = new PipeSecurity();
            permissions.SetAccessRuleProtection(true, false);
            using (var user = WindowsIdentity.GetCurrent())
                permissions.AddAccessRule(new PipeAccessRule(user.User, PipeAccessRights.FullControl, AccessControlType.Allow));
            run.Pipe = new NamedPipeServerStream(PipePrefix + run.Id, PipeDirection.InOut, 1, PipeTransmissionMode.Byte,
                PipeOptions.Asynchronous, 4096, 4096, permissions);
            run.Helper = Process.Start(new ProcessStartInfo(aliasPath, "--session " + run.Id)
            {
                UseShellExecute = false, CreateNoWindow = true
            });
            if (run.Helper == null) throw new IOException();

            Task connection = run.Pipe.WaitForConnectionAsync();
            if (!await WaitForStartupAsync(connection, run)) return EarlyStop(run);
            using (var reader = new StreamReader(run.Pipe, Utf8, true, 1024, true))
            using (var writer = new StreamWriter(run.Pipe, Utf8, 1024, true) { AutoFlush = true, NewLine = "\n" })
            {
                Task<string> greeting = reader.ReadLineAsync();
                if (!await WaitForStartupAsync(greeting, run)) return EarlyStop(run);
                string hello = await greeting;
                if (hello == null || !hello.StartsWith("HELLO\t" + PackagePrefix, StringComparison.Ordinal) ||
                    !ValidateHelper(run.Pipe, hello.Substring(6)))
                    throw new InvalidDataException();
                if (run.Stopped.Task.IsCompleted) return EarlyStop(run);

                await writer.WriteLineAsync("START");
                Task<string> read = reader.ReadLineAsync();
                bool stopSent = false;
                bool startSeen = false;
                Task timeout = Task.Delay(TimeSpan.FromSeconds(15));
                while (true)
                {
                    Task next = stopSent ? await Task.WhenAny(read, timeout) :
                        await Task.WhenAny(run.Stopped.Task, read, timeout);
                    if (next == timeout) throw new TimeoutException();
                    if (next == run.Stopped.Task)
                    {
                        stopSent = true;
                        await writer.WriteLineAsync(run.Discard ? "CANCEL" : "STOP");
                        if (!disposed) SetStatus("음성 인식을 종료하고 있습니다.");
                        timeout = Task.Delay(TimeSpan.FromSeconds(5));
                        continue;
                    }

                    string line = await read;
                    if (line == null || line.Length > 16 * 1024) throw new InvalidDataException();
                    string[] fields = line.Split('\t');
                    if (fields.Length == 2 && fields[0] == "STARTED" && !startSeen)
                    {
                        startSeen = true;
                        if (!stopSent)
                        {
                            timeout = Task.Delay(TimeSpan.FromSeconds(125));
                            if (!disposed) SetStatus(run.Mode == "C" ? "한국어 음성 인식 중 · 누른 키를 놓으면 종료합니다." :
                                "한국어 음성 인식 중 · 종료 버튼 또는 같은 단축키로 멈출 수 있습니다.");
                        }
                        read = reader.ReadLineAsync();
                        continue;
                    }
                    long stopped;
                    if (fields.Length != 4 || fields[0] != "END" || fields[1].Length > 64 ||
                        !Int64.TryParse(fields[2], NumberStyles.None, CultureInfo.InvariantCulture, out stopped))
                        throw new InvalidDataException();
                    WriteObservation(run, fields[1], stopped);
                    if (run.Discard) return null;
                    string captured = fields[1] == "ok" ? Utf8.GetString(Convert.FromBase64String(fields[3])) : null;
                    if (!disposed) SetStatus(EndMessage(run, fields[1], stopped, captured));
                    return captured;
                }
            }
        }

        private static async Task<bool> WaitForStartupAsync(Task operation, Run run)
        {
            Task winner = await Task.WhenAny(run.Stopped.Task, operation, Task.Delay(TimeSpan.FromSeconds(8)));
            if (winner != operation)
            {
                ObserveFailure(operation);
                if (winner == run.Stopped.Task) return false;
                throw new TimeoutException();
            }
            await operation;
            return true;
        }

        private static void ObserveFailure(Task operation)
        {
            operation.ContinueWith(task => task.Exception.Handle(ex => true), TaskContinuationOptions.OnlyOnFaulted);
        }

        private string EarlyStop(Run run)
        {
            if (!disposed) SetStatus("음성 인식을 시작하기 전에 종료했습니다. 텍스트를 입력할 수 있습니다.");
            WriteObservation(run, "not_started", 0);
            return null;
        }

        private static string EndMessage(Run run, string status, long stopped, string text)
        {
            string message;
            switch (status)
            {
                case "ok": message = String.IsNullOrWhiteSpace(text) ? "인식된 음성이 없습니다. 텍스트로 입력할 수 있습니다." : "음성을 텍스트로 옮겼습니다."; break;
                case "language_unavailable": message = "이 장치에서 한국어 받아쓰기를 사용할 수 없습니다. 텍스트로 입력하세요."; break;
                case "online_speech_disabled": message = "Windows 온라인 음성 인식을 사용할 수 없습니다. 텍스트로 입력하세요."; break;
                case "permission_denied": message = "마이크 접근이 허용되지 않았습니다. 텍스트로 입력하세요."; break;
                case "not_started":
                case "start_interrupted": message = "음성 인식 준비 중에 종료했습니다. 텍스트로 입력할 수 있습니다."; break;
                default: message = "음성 인식이 중단됐습니다. 마이크와 온라인 음성 인식 설정을 확인하거나 텍스트로 입력하세요."; break;
            }
            if (run.Mode == "C")
            {
                long released = run.StopTicks;
                message += released > 0 && stopped >= released
                    ? String.Format(CultureInfo.InvariantCulture, " 키 해제 감지 후 인식기 종료 {0:F0}ms.",
                        (stopped - released) * 1000.0 / Stopwatch.Frequency)
                    : " PTT 종료 지연 측정 불가.";
            }
            return message;
        }

        private static bool ValidateHelper(NamedPipeServerStream pipe, string claimedPackage)
        {
            if (!claimedPackage.EndsWith(PublisherSuffix, StringComparison.Ordinal)) return false;
            uint pid;
            if (!GetNamedPipeClientProcessId(pipe.SafePipeHandle.DangerousGetHandle(), out pid)) return false;
            IntPtr proc = OpenProcess(0x1000, false, pid); // PROCESS_QUERY_LIMITED_INFORMATION
            if (proc == IntPtr.Zero) return false;
            try
            {
                uint length = 0;
                if (GetPackageFullName(proc, ref length, null) != 122 || length == 0 || length > 512) return false;
                var package = new StringBuilder((int)length);
                return GetPackageFullName(proc, ref length, package) == 0 &&
                    String.Equals(package.ToString(), claimedPackage, StringComparison.Ordinal);
            }
            finally { CloseHandle(proc); }
        }

        private static void WriteObservation(Run run, string status, long stopped)
        {
            try
            {
                string folder = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "ScheduleHelperSample");
                Directory.CreateDirectory(folder);
                // Field log records event timing only. It does not retain the recognized text.
                File.AppendAllText(Path.Combine(folder, "voice-probe.log"), String.Format(CultureInfo.InvariantCulture,
                    "{0:o}\t{1}\t{2}\t{3}\t{4}\t{5}\t{6}\r\n", DateTime.UtcNow, run.Id, run.Mode,
                    run.StopTicks, stopped, Stopwatch.Frequency, status), Utf8);
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }

        private void SetStatus(string status)
        {
            StatusText = status;
            Notify();
        }

        private void Notify()
        {
            Action changed = StateChanged;
            if (changed != null) changed();
        }

        internal void Cancel()
        {
            Run run = active;
            if (run != null) run.Stop(true);
        }

        public void Dispose()
        {
            if (disposed) return;
            disposed = true;
            Run run = active;
            if (run != null) { run.Stop(true); run.Dispose(); }
            if (Handle == IntPtr.Zero) return;
            if (toggleRegistered) UnregisterHotKey(Handle, ToggleHotkey);
            if (pttRegistered) UnregisterHotKey(Handle, PushToTalkHotkey);
            DestroyHandle();
        }

        private sealed class Run : IDisposable
        {
            internal readonly string Id = Guid.NewGuid().ToString("N");
            internal readonly string Mode;
            internal readonly TaskCompletionSource<bool> Stopped = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
            internal NamedPipeServerStream Pipe;
            internal Process Helper;
            private long stopTicks;
            internal long StopTicks { get { return Interlocked.Read(ref stopTicks); } }
            internal bool Discard { get; private set; }

            internal Run(string mode) { Mode = mode; }

            internal void Stop(bool discard)
            {
                lock (Stopped)
                {
                    if (discard) Discard = true;
                    if (Stopped.Task.IsCompleted) return;
                    Interlocked.Exchange(ref stopTicks, Stopwatch.GetTimestamp());
                    Stopped.TrySetResult(true);
                }
            }

            public void Dispose()
            {
                if (Pipe != null) { Pipe.Dispose(); Pipe = null; }
                if (Helper == null) return;
                try { if (!Helper.HasExited && !Helper.WaitForExit(150)) Helper.Kill(); }
                catch (InvalidOperationException) { }
                catch (Win32Exception) { }
                Helper.Dispose();
                Helper = null;
            }
        }

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool RegisterHotKey(IntPtr window, int id, uint modifiers, uint key);
        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool UnregisterHotKey(IntPtr window, int id);
        [DllImport("user32.dll")]
        private static extern short GetAsyncKeyState(int key);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool GetNamedPipeClientProcessId(IntPtr pipe, out uint clientProcessId);
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern IntPtr OpenProcess(uint access, bool inherit, uint processId);
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
        private static extern int GetPackageFullName(IntPtr process, ref uint length, StringBuilder packageFullName);
        [DllImport("kernel32.dll")]
        private static extern bool CloseHandle(IntPtr handle);
    }
}
