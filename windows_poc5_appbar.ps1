[CmdletBinding()]
param(
    [switch]$CompileOnly,
    [switch]$ObserveShell,
    [switch]$Child,
    [int]$MonitorX,
    [int]$MonitorY
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT' -or $PSVersionTable.PSEdition -ne 'Desktop' -or
    $PSVersionTable.PSVersion -lt [version]'5.1') {
    throw 'Run this probe with Windows PowerShell 5.1 (powershell.exe).'
}
if ([Threading.Thread]::CurrentThread.GetApartmentState() -ne [Threading.ApartmentState]::STA) {
    throw 'Run powershell.exe with -STA.'
}

if (-not ('ScheduleHelper.AppBarProbe.Native' -as [type])) {
    $sourcePath = Join-Path $PSScriptRoot 'WindowsPoC5AppBar.cs'
    $source = [IO.File]::ReadAllText($sourcePath, [Text.Encoding]::UTF8)
    Add-Type -TypeDefinition $source -Language CSharp -ReferencedAssemblies @(
        'System.dll', 'System.Drawing.dll', 'System.Windows.Forms.dll'
    )
}

if ($CompileOnly) {
    Write-Output 'AppBar source compiled without opening a window or registering an AppBar.'
    return
}

[ScheduleHelper.AppBarProbe.Native]::InitializeDpi()
if ($Child) {
    $point = [Drawing.Point]::new($MonitorX, $MonitorY)
    [ScheduleHelper.AppBarProbe.ProbeBar]::Run($point, $false)
    exit 0
}

$point = [ScheduleHelper.AppBarProbe.Native]::Cursor()
if ($ObserveShell) {
    Write-Output "Before registration rcWork $([ScheduleHelper.AppBarProbe.Native]::WorkArea($point))"
    [ScheduleHelper.AppBarProbe.ProbeBar]::Run($point, $true)
    Write-Output "After closing rcWork $([ScheduleHelper.AppBarProbe.Native]::WorkArea($point))"
    return
}

function Wait-AppBarReservation($process, $monitorPoint, $original) {
    $timer = [Diagnostics.Stopwatch]::StartNew()
    do {
        $process.Refresh()
        if ($process.HasExited) {
            throw "AppBar child exited before reservation. $($process.StandardError.ReadToEnd())"
        }
        $area = [ScheduleHelper.AppBarProbe.Native]::WorkArea($monitorPoint)
        if ($process.MainWindowHandle -ne [IntPtr]::Zero -and
            $area.Left -eq $original.Left -and $area.Top -eq $original.Top -and
            $area.Bottom -eq $original.Bottom -and
            $original.Right - $area.Right -eq [ScheduleHelper.AppBarProbe.ProbeBar]::WidthPx) {
            return $area
        }
        Start-Sleep -Milliseconds 100
    } while ($timer.Elapsed.TotalSeconds -lt 10)
    throw "Right-side work-area reservation was not observed; last rcWork $area."
}

function Wait-WorkAreaRestoration($monitorPoint, $original) {
    $timer = [Diagnostics.Stopwatch]::StartNew()
    do {
        $area = [ScheduleHelper.AppBarProbe.Native]::WorkArea($monitorPoint)
        if ($area.Equals($original)) {
            return $timer.ElapsedMilliseconds
        }
        Start-Sleep -Milliseconds 100
    } while ($timer.Elapsed.TotalSeconds -lt 10)
    throw "Work area did not match the original within 10 seconds; last rcWork $area."
}

$original = [ScheduleHelper.AppBarProbe.Native]::WorkArea($point)
$failed = $false
foreach ($mode in @('Normal', 'Forced')) {
    $process = $null
    try {
        $before = [ScheduleHelper.AppBarProbe.Native]::WorkArea($point)
        Write-Output "$mode before registration rcWork $before (monitor point $point)"
        if (-not $before.Equals($original)) {
            throw 'The original work area has changed before this attempt.'
        }
        $start = [Diagnostics.ProcessStartInfo]::new()
        $start.FileName = Join-Path $PSHOME 'powershell.exe'
        $start.Arguments = "-NoProfile -STA -File `"$PSCommandPath`" -Child -MonitorX $($point.X) -MonitorY $($point.Y)"
        $start.UseShellExecute = $false
        $start.CreateNoWindow = $true
        $start.RedirectStandardError = $true
        $process = [Diagnostics.Process]::Start($start)

        $reserved = Wait-AppBarReservation $process $point $before
        Write-Output "$mode reserved rcWork $reserved (AppBar child PID $($process.Id))"
        if ($mode -eq 'Normal') {
            [ScheduleHelper.AppBarProbe.Native]::RequestClose($process.MainWindowHandle)
        } else {
            $process.Kill()
        }
        if (-not $process.WaitForExit(10000)) {
            throw 'AppBar child did not exit within 10 seconds.'
        }
        if ($mode -eq 'Normal' -and $process.ExitCode -ne 0) {
            throw "Normal AppBar exit failed. $($process.StandardError.ReadToEnd())"
        }
        $restoreMs = Wait-WorkAreaRestoration $point $before
        Write-Output "PASS $mode exit restored rcWork $before ($restoreMs ms after child exit)"
    } catch {
        $failed = $true
        Write-Output "FAIL ${mode}: $_"
    } finally {
        if ($null -ne $process) {
            if (-not $process.HasExited) {
                $process.Kill()
                [void]$process.WaitForExit(10000)
            }
            $process.Dispose()
        }
    }
}
if ($failed) { exit 1 }
