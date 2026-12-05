using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading.Tasks;

namespace ScheduleHelperSample
{
    internal static class LocalPdfReader
    {
        internal const string ResourceName = "ScheduleHelperSample.PdfReader.exe";

        internal static ImportedDocument Read(string name, byte[] data)
        {
            string directory = null;
            try
            {
                using (Stream resource = Assembly.GetExecutingAssembly().GetManifestResourceStream(ResourceName))
                {
                    if (resource == null) return Unprocessed(name, data);
                    directory = Path.Combine(Path.GetTempPath(), "schedule-pdf-" + Guid.NewGuid().ToString("N"));
                    Directory.CreateDirectory(directory);
                    string executable = Path.Combine(directory, "ScheduleHelperPdfReader.exe");
                    using (var file = new FileStream(executable, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                        resource.CopyTo(file);
                    using (var held = new FileStream(executable, FileMode.Open, FileAccess.Read, FileShare.Read))
                        return Run(executable, directory, name, data);
                }
            }
            catch (Exception error)
            {
                if (!(error is Win32Exception) && !(error is IOException) && !(error is UnauthorizedAccessException) &&
                    !(error is InvalidOperationException) && !(error is AggregateException)) throw;
                return Unprocessed(name, data);
            }
            finally
            {
                if (directory != null)
                {
                    try { Directory.Delete(directory, true); }
                    catch (IOException) { }
                    catch (UnauthorizedAccessException) { }
                }
            }
        }

        private static ImportedDocument Run(string executable, string directory, string name, byte[] data)
        {
            var start = new ProcessStartInfo(executable)
            {
                WorkingDirectory = directory,
                CreateNoWindow = true,
                UseShellExecute = false,
                RedirectStandardInput = true,
                RedirectStandardOutput = true,
                StandardOutputEncoding = new UTF8Encoding(false, true)
            };
            start.EnvironmentVariables.Clear();
            start.EnvironmentVariables["SystemRoot"] = Environment.GetFolderPath(Environment.SpecialFolder.Windows);
            start.EnvironmentVariables["PATH"] = Environment.SystemDirectory;
            start.EnvironmentVariables["TEMP"] = directory;
            start.EnvironmentVariables["TMP"] = directory;
            start.EnvironmentVariables["DOTNET_BUNDLE_EXTRACT_BASE_DIR"] = Path.Combine(directory, "runtime");
            start.EnvironmentVariables["DOTNET_EnableDiagnostics"] = "0";

            using (var job = new ReaderJob())
            using (Process process = Process.Start(start))
            {
                if (process == null) return Unprocessed(name, data);
                try
                {
                    // The embedded reader waits for stdin before parsing the document.
                    job.Attach(process.Handle);
                    Task write = Task.Run(delegate
                    {
                        using (StreamWriter input = process.StandardInput)
                            input.BaseStream.Write(data, 0, data.Length);
                    });
                    Task<string> read = Task.Run(delegate { return ReadBounded(process.StandardOutput); });
                    var elapsed = Stopwatch.StartNew();
                    if (!process.WaitForExit(15000) ||
                        !Task.WaitAll(new Task[] { read, write }, Math.Max(0, 15000 - (int)elapsed.ElapsedMilliseconds)) ||
                        process.ExitCode != 0)
                        return Unprocessed(name, data);

                    string response = read.Result;
                    int newline = response.IndexOf('\n');
                    if (newline < 0) return Unprocessed(name, data);
                    string status = response.Substring(0, newline).TrimEnd('\r');
                    string text = response.Substring(newline + 1).Trim();
                    if ((status != "EXTRACTED" && status != "PARTIAL") || String.IsNullOrWhiteSpace(text) || text.Length > 7500)
                        return Unprocessed(name, data);
                    return new ImportedDocument(name, data, text, status == "PARTIAL" ? "partial" : "extracted",
                        status == "PARTIAL" ? "PDF 일부에서 텍스트를 읽었습니다. 누락된 영역을 캡처해서 붙여넣으세요."
                            : "PDF 본문을 로컬에서 읽었습니다.");
                }
                finally
                {
                    if (!process.HasExited)
                    {
                        try { process.Kill(); }
                        catch (Win32Exception) { }
                        catch (InvalidOperationException) { }
                        process.WaitForExit(1000);
                    }
                }
            }
        }

        private static string ReadBounded(StreamReader source)
        {
            var buffer = new char[512];
            var text = new StringBuilder();
            int count;
            while ((count = source.Read(buffer, 0, buffer.Length)) > 0)
            {
                if (text.Length + count > 7520) throw new InvalidDataException();
                text.Append(buffer, 0, count);
            }
            return text.ToString();
        }

        private static ImportedDocument Unprocessed(string name, byte[] data)
        {
            return new ImportedDocument(name, data, "", "unprocessed",
                "PDF에서 읽을 수 있는 텍스트를 찾지 못했습니다. 원본을 보관했으니 필요한 페이지를 캡처해서 붙여넣으세요.");
        }

        private sealed class ReaderJob : IDisposable
        {
            private readonly IntPtr handle;

            internal ReaderJob()
            {
                handle = CreateJobObject(IntPtr.Zero, null);
                if (handle == IntPtr.Zero) throw new Win32Exception();
                var limits = new ExtendedLimits();
                limits.Basic.Flags = 0x00002000 | 0x00000008 | 0x00000100;
                limits.Basic.ActiveProcesses = 1;
                limits.ProcessMemory = new UIntPtr(384 * 1024 * 1024u);
                if (!SetInformationJobObject(handle, 9, ref limits, (uint)Marshal.SizeOf(typeof(ExtendedLimits))))
                {
                    int error = Marshal.GetLastWin32Error();
                    CloseHandle(handle);
                    throw new Win32Exception(error);
                }
            }

            internal void Attach(IntPtr process)
            {
                if (!AssignProcessToJobObject(handle, process)) throw new Win32Exception();
            }

            public void Dispose()
            {
                CloseHandle(handle);
            }

            [StructLayout(LayoutKind.Sequential)]
            private struct BasicLimits
            {
                internal long ProcessTime, JobTime;
                internal uint Flags;
                internal UIntPtr MinimumWorkingSet, MaximumWorkingSet;
                internal uint ActiveProcesses;
                internal UIntPtr Affinity;
                internal uint Priority, SchedulingClass;
            }

            [StructLayout(LayoutKind.Sequential)]
            private struct ExtendedLimits
            {
                internal BasicLimits Basic;
                internal ulong ReadOperations, WriteOperations, OtherOperations, ReadBytes, WriteBytes, OtherBytes;
                internal UIntPtr ProcessMemory, JobMemory, PeakProcessMemory, PeakJobMemory;
            }

            [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
            private static extern IntPtr CreateJobObject(IntPtr attributes, string name);
            [DllImport("kernel32.dll", SetLastError = true)]
            private static extern bool SetInformationJobObject(IntPtr job, int informationClass, ref ExtendedLimits info, uint length);
            [DllImport("kernel32.dll", SetLastError = true)]
            private static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
            [DllImport("kernel32.dll", SetLastError = true)]
            private static extern bool CloseHandle(IntPtr handle);
        }
    }
}
