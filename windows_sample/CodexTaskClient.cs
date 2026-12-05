using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;

namespace ScheduleHelperSample
{
    internal sealed class CodexCliStatus
    {
        internal readonly bool IsInstalled;
        internal readonly bool IsSubscription;
        internal readonly string Version;
        internal readonly string Message;

        internal CodexCliStatus(bool installed, bool subscription, string version, string message)
        {
            IsInstalled = installed;
            IsSubscription = subscription;
            Version = version;
            Message = message;
        }
    }

    internal static class CodexTaskClient
    {
        internal const string IsolationMessage = "Codex CLI는 모든 도구를 차단하고 설정을 격리하는 실행 조건을 확인하지 못해 자료 분석을 보류합니다.";
        private static readonly Regex VersionLine = new Regex(@"\Acodex-cli ([0-9][a-zA-Z0-9.+-]{0,39})\z", RegexOptions.CultureInvariant);

        internal static Task<CodexCliStatus> CheckStatusAsync(CancellationToken token)
        {
            return Task.Run(async delegate
            {
                token.ThrowIfCancellationRequested();
                bool found = false;
                foreach (string path in Candidates())
                {
                    if (!File.Exists(path)) continue;
                    found = true;
                    try
                    {
                        using (File.Open(path, FileMode.Open, FileAccess.Read, FileShare.Read))
                        {
                            if (!VendorSignature.IsOpenAI(path)) continue;
                            return await ProbeStatusAsync(path, token).ConfigureAwait(false);
                        }
                    }
                    catch (IOException) { }
                    catch (UnauthorizedAccessException) { }
                    catch (Win32Exception) { }
                    catch (System.Security.Cryptography.CryptographicException) { }
                }
                return found ? new CodexCliStatus(true, false, null, "공식 OpenAI 서명을 확인한 Codex 실행 파일을 찾지 못했습니다.") :
                    new CodexCliStatus(false, false, null, "Codex CLI가 설치되어 있지 않거나 실행 파일을 찾을 수 없습니다.");
            }, token);
        }

        private static IEnumerable<string> Candidates()
        {
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            string profile = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            yield return Path.Combine(profile, ".codex", "packages", "standalone", "current", "bin", "codex.exe");
            yield return Path.Combine(local, "Programs", "OpenAI", "Codex", "bin", "codex.exe");
            string[] names = { "codex.exe", "codex-x86_64-pc-windows-msvc.exe" };
            foreach (string part in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(Path.PathSeparator))
            {
                string folder = part.Trim().Trim('"');
                if (!Path.IsPathRooted(folder) || folder.IndexOfAny(Path.GetInvalidPathChars()) >= 0) continue;
                foreach (string name in names) yield return Path.Combine(folder, name);
            }
        }

        internal static async Task<CodexCliStatus> ProbeStatusAsync(string officialExecutable, CancellationToken token)
        {
            // Only these two fixed metadata commands ever run; this path accepts no source text or attachments.
            string work = Path.Combine(Path.GetTempPath(), "schedule-codex-status-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(work);
            try
            {
                var version = await RunMetadataCommandAsync(officialExecutable, "--version", work, token).ConfigureAwait(false);
                Match match = VersionLine.Match(version.Item2.Trim());
                if (version.Item1 != 0 || !match.Success)
                    return new CodexCliStatus(true, false, null, "Codex CLI 버전을 확인하지 못했습니다.");

                string cliVersion = match.Groups[1].Value;
                var login = await RunMetadataCommandAsync(officialExecutable, "login status", work, token).ConfigureAwait(false);
                string[] lines = (login.Item2 + "\n" + login.Item3).Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);
                bool chatGpt = login.Item1 == 0 && Array.Exists(lines,
                    line => String.Equals(line.Trim(), "Logged in using ChatGPT", StringComparison.Ordinal));
                if (chatGpt)
                    return new CodexCliStatus(true, true, cliVersion, "Codex CLI에서 ChatGPT 로그인을 확인했습니다. " + IsolationMessage);
                bool signedOut = login.Item1 == 1 && Array.Exists(lines,
                    line => String.Equals(line.Trim(), "Not logged in", StringComparison.Ordinal));
                return new CodexCliStatus(true, false, cliVersion, signedOut
                    ? "Codex CLI에서 로그아웃 상태입니다. ChatGPT 구독으로 로그인하세요."
                    : "Codex CLI에서 ChatGPT 구독 로그인 상태를 확인하지 못했습니다.");
            }
            catch (TimeoutException)
            {
                return new CodexCliStatus(true, false, null, "Codex CLI 상태 확인 시간이 초과됐습니다.");
            }
            finally
            {
                try { Directory.Delete(work, true); }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
        }

        private static async Task<Tuple<int, string, string>> RunMetadataCommandAsync(
            string executable, string arguments, string workingDirectory, CancellationToken token)
        {
            token.ThrowIfCancellationRequested();
            var start = new ProcessStartInfo(executable, arguments)
            {
                WorkingDirectory = workingDirectory, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true
            };
            start.EnvironmentVariables.Clear();
            foreach (var variable in new[] { "SystemRoot", "SystemDrive", "WINDIR", "ProgramFiles", "ProgramW6432", "ProgramData",
                "USERPROFILE", "APPDATA", "LOCALAPPDATA", "HOMEDRIVE", "HOMEPATH" })
            {
                string value = Environment.GetEnvironmentVariable(variable);
                if (!String.IsNullOrEmpty(value)) start.EnvironmentVariables[variable] = value;
            }
            start.EnvironmentVariables["PATH"] = Environment.SystemDirectory;
            start.EnvironmentVariables["TEMP"] = workingDirectory;
            start.EnvironmentVariables["TMP"] = workingDirectory;
            using (Process process = Process.Start(start))
            {
                if (process == null) throw new IOException();
                try
                {
                    process.StandardInput.Close();
                    var output = ReadMetadataAsync(process.StandardOutput);
                    var errors = ReadMetadataAsync(process.StandardError);
                    Task combined = Task.WhenAll(output, errors);
                    Task timeout = Task.Delay(TimeSpan.FromSeconds(8), token);
                    if (await Task.WhenAny(combined, timeout).ConfigureAwait(false) != combined)
                    {
                        ObserveFailure(combined);
                        token.ThrowIfCancellationRequested();
                        throw new TimeoutException();
                    }
                    await combined.ConfigureAwait(false);
                    if (!process.WaitForExit(750)) throw new TimeoutException();
                    return Tuple.Create(process.ExitCode, await output.ConfigureAwait(false), await errors.ConfigureAwait(false));
                }
                finally
                {
                    try { if (!process.HasExited) { process.Kill(); process.WaitForExit(1000); } }
                    catch (InvalidOperationException) { }
                    catch (Win32Exception) { }
                }
            }
        }

        private static async Task<string> ReadMetadataAsync(StreamReader reader)
        {
            var buffer = new char[2048];
            int count;
            var text = new System.Text.StringBuilder();
            while ((count = await reader.ReadAsync(buffer, 0, buffer.Length).ConfigureAwait(false)) != 0)
            {
                if (text.Length + count > 16384) throw new IOException();
                text.Append(buffer, 0, count);
            }
            return text.ToString();
        }

        private static void ObserveFailure(Task task)
        {
            task.ContinueWith(fault => fault.Exception.Handle(error => true), TaskContinuationOptions.OnlyOnFaulted);
        }
    }
}
