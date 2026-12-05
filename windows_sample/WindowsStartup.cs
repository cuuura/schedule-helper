using System;
using System.Reflection;
using Microsoft.Win32;

namespace ScheduleHelperSample
{
    internal static class WindowsStartup
    {
        private const string RunPath = @"Software\Microsoft\Windows\CurrentVersion\Run";
        private const string Entry = "ScheduleHelperSample";

        internal static bool IsEnabled(out bool registeredElsewhere)
        {
            string registered;
            using (RegistryKey key = Registry.CurrentUser.OpenSubKey(RunPath))
                registered = key == null ? null : key.GetValue(Entry, null, RegistryValueOptions.DoNotExpandEnvironmentNames) as string;
            bool matches = String.Equals(registered, CurrentCommand(), StringComparison.OrdinalIgnoreCase);
            registeredElsewhere = !matches && !String.IsNullOrEmpty(registered);
            return matches;
        }

        internal static void SetEnabled(bool enabled)
        {
            if (!enabled)
            {
                using (RegistryKey key = Registry.CurrentUser.OpenSubKey(RunPath, writable: true))
                    if (key != null)
                        key.DeleteValue(Entry, throwOnMissingValue: false);
                return;
            }

            string command = CurrentCommand();
            using (RegistryKey key = Registry.CurrentUser.CreateSubKey(RunPath))
            {
                if (key == null)
                    throw new InvalidOperationException("Windows 시작프로그램 설정을 열 수 없습니다.");
                key.SetValue(Entry, command, RegistryValueKind.String);
            }
        }

        private static string CurrentCommand()
        {
            return BuildCommand(Assembly.GetExecutingAssembly().Location);
        }

        internal static string BuildCommand(string executablePath)
        {
            if (String.IsNullOrWhiteSpace(executablePath) || executablePath.IndexOf('"') >= 0 ||
                executablePath.IndexOf('\0') >= 0 || executablePath.EndsWith("\\", StringComparison.Ordinal))
                throw new ArgumentException("실행 파일 경로가 올바르지 않습니다.");
            string command = "\"" + executablePath + "\"";
            if (command.Length >= 260)
                throw new ArgumentException("시작프로그램에 등록하기에는 실행 파일 경로가 너무 깁니다.");
            return command;
        }
    }
}
