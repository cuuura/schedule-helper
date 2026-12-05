[CmdletBinding()]
param([Parameter(Mandatory)][string]$Executable)
$ErrorActionPreference = 'Stop'
Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class ScheduleWindowProbe {
    [DllImport("user32.dll", CharSet=CharSet.Unicode)]
    private static extern IntPtr FindWindow(string type, string title);
    [DllImport("user32.dll")]
    private static extern uint GetWindowThreadProcessId(IntPtr window, out uint process);
    [DllImport("user32.dll")]
    public static extern bool PostMessage(IntPtr window, int message, IntPtr id, IntPtr data);
    public static IntPtr Find(int process, string title) {
        var handle = FindWindow(null, title);
        uint owner;
        GetWindowThreadProcessId(handle, out owner);
        return owner == process ? handle : IntPtr.Zero;
    }
}
'@
function Wait-Window($Process, [string]$Title) {
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while ($clock.Elapsed.TotalSeconds -lt 20) {
        if ($Process.HasExited) { throw "Sample exited before showing $Title" }
        $handle = [ScheduleWindowProbe]::Find($Process.Id, $Title)
        if ($handle -ne [IntPtr]::Zero) { return $handle }
        Start-Sleep -Milliseconds 100
    }
    throw "Sample did not show $Title"
}
$directory = New-Item -ItemType Directory -Path (Join-Path $env:RUNNER_TEMP ([Guid]::NewGuid().ToString()))
$db = Join-Path $directory.FullName 'app.sqlite3'
$child = Start-Process $Executable -ArgumentList ('--db "' + $db + '"') -PassThru
try {
    $dashboard = Wait-Window $child '스케쥴 헬퍼 · Windows 샘플'
    [void](Wait-Window $child '업무 비서 · 오버레이 본문')
    if (-not [ScheduleWindowProbe]::PostMessage($dashboard, 0x312, [IntPtr]0x245, [IntPtr]0)) { throw 'WM_HOTKEY failed' }
    [void](Wait-Window $child '빠른 입력 · 스케쥴 헬퍼')
    if (-not (Test-Path -LiteralPath $db -PathType Leaf)) { throw 'No application database' }
    Write-Output 'PASS released EXE starts the workspace, overlay and quick input using its real entry point'
} finally {
    if (-not $child.HasExited) { $child.Kill(); $child.WaitForExit() }
    $child.Dispose()
    Remove-Item -LiteralPath $directory.FullName -Recurse -Force
}
