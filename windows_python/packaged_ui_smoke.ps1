param(
    [Parameter(Mandatory = $true)][string]$Executable,
    [Parameter(Mandatory = $true)][string]$EvidenceDirectory,
    [Parameter(Mandatory = $true)][string]$IsolatedProfile,
    [ValidateSet('Capture', 'Reset')][string]$Scenario = 'Capture'
)

$ErrorActionPreference = 'Stop'
foreach ($assembly in @('UIAutomationClient', 'UIAutomationTypes', 'System.Drawing', 'System.Windows.Forms')) {
    Add-Type -AssemblyName $assembly
}
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;

[StructLayout(LayoutKind.Sequential)]
public struct ScheduleSmokeRectangle { public int Left, Top, Right, Bottom; }

[StructLayout(LayoutKind.Sequential)]
public struct ScheduleSmokePoint {
    public int X, Y;
    public ScheduleSmokePoint(int x, int y) { X = x; Y = y; }
}

public static class ScheduleSmokeInput {
    // x64 Windows INPUT includes the 32-byte native union after its aligned type.
    [StructLayout(LayoutKind.Explicit, Size = 40)]
    private struct UnicodeKey {
        [FieldOffset(0)] public uint type;
        [FieldOffset(10)] public ushort scan;
        [FieldOffset(12)] public uint flags;
    }
    [DllImport("user32.dll", SetLastError = true)]
    private static extern uint SendInput(uint count, UnicodeKey[] keys, int size);
    public static void TypeText(string text) {
        var keys = new UnicodeKey[2 * text.Length];
        for (int i = 0; i < text.Length; ++i) {
            keys[2*i] = new UnicodeKey { type = 1, scan = text[i], flags = 4 };
            keys[2*i+1] = new UnicodeKey { type = 1, scan = text[i], flags = 6 };
        }
        if (IntPtr.Size != 8 || SendInput((uint)keys.Length, keys, Marshal.SizeOf(typeof(UnicodeKey))) != keys.Length)
            throw new InvalidOperationException("Windows could not enter the synthetic keyboard text.");
    }
    [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr context);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hwnd);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern IntPtr GetAncestor(IntPtr hwnd, uint flags);
    [DllImport("user32.dll")] public static extern IntPtr WindowFromPoint(ScheduleSmokePoint point);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hwnd, out ScheduleSmokeRectangle rectangle);
    [DllImport("user32.dll")] public static extern uint GetDpiForWindow(IntPtr hwnd);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint flags, uint x, uint y, uint data, UIntPtr extra);
}
'@
[void][ScheduleSmokeInput]::SetProcessDpiAwarenessContext([IntPtr](-4))

$application = (Resolve-Path -LiteralPath $Executable).Path
$results = (New-Item -ItemType Directory -Force -Path $EvidenceDirectory).FullName
$captureFixtures = Join-Path (Split-Path -Parent $PSScriptRoot) 'examples\registration'
$capturePages = foreach ($number in 1, 2) {
    (Resolve-Path -LiteralPath (Join-Path $captureFixtures "notice-page-$number.png")).Path
}
$captureMemo = '두 페이지를 한 공문으로 등록'
$captureText = '교육자료 배부 대상은 2학년입니다'
$local = Join-Path $IsolatedProfile 'Local'
$roaming = Join-Path $IsolatedProfile 'Roaming'
$appHome = Join-Path $local 'ScheduleHelper'
if (Test-Path -LiteralPath $IsolatedProfile) { throw "Smoke profile already exists: $IsolatedProfile" }
New-Item -ItemType Directory -Path $IsolatedProfile, $local, $roaming | Out-Null
$script:child = $null
$script:stage = 'start'
$script:caption = '업무 비서 · ScheduleHelper'
$script:intro = '첫 실행 · 시작 안내'
$script:quickCaption = '빠른 입력 · 업무 비서'
$any = [System.Windows.Automation.Condition]::TrueCondition
$automation = [System.Windows.Automation.AutomationElement]
$desktop = $automation::RootElement

function Wait-For([string]$Description, [scriptblock]$Predicate, [int]$Seconds = 20) {
    $clock = [Diagnostics.Stopwatch]::StartNew()
    do {
        $script:child.Refresh()
        if ($script:child.HasExited) { throw "$Description - ScheduleHelper exited $($script:child.ExitCode)" }
        try {
            $value = & $Predicate
            if ($value) { return $value }
        } catch [System.Windows.Automation.ElementNotAvailableException] {
            # A tab or modal changed tree ownership during enumeration.
        }
        Start-Sleep -Milliseconds 180
    } while ($clock.Elapsed.TotalSeconds -lt $Seconds)
    throw "$Description timed out after $Seconds seconds during '$script:stage'"
}

function Process-Windows {
    $pidCondition = [System.Windows.Automation.PropertyCondition]::new($automation::ProcessIdProperty, $script:child.Id)
    $desktop.FindAll([System.Windows.Automation.TreeScope]::Children, $pidCondition)
}

function Get-Window([string]$Name) {
    $title = [System.Windows.Automation.PropertyCondition]::new($automation::NameProperty, $Name)
    $kind = [System.Windows.Automation.PropertyCondition]::new($automation::ControlTypeProperty, [System.Windows.Automation.ControlType]::Window)
    $match = [System.Windows.Automation.AndCondition]::new($title, $kind)
    # Qt exposes owned modal dialogs below their parent in the Windows UIA tree.
    foreach ($root in (Process-Windows)) {
        $item = $root.FindFirst([System.Windows.Automation.TreeScope]::Subtree, $match)
        if ($item -and -not $item.Current.IsOffscreen) { return $item }
    }
}

function Wait-Window([string]$Name) {
    Wait-For "Window [$Name]" { Get-Window $Name } 45
}

function Find-Control($Owner, [string]$Name, $Type, [switch]$Regex) {
    foreach ($item in $Owner.FindAll([System.Windows.Automation.TreeScope]::Descendants, $any)) {
        $current = $item.Current
        if ($current.IsOffscreen -or -not $current.IsEnabled) { continue }
        $nameMatches = if ($Regex) { $current.Name -match $Name } else { $Name -eq '' -or $current.Name -eq $Name }
        if ($nameMatches -and ($null -eq $Type -or $current.ControlType -eq $Type)) {
            return $item
        }
    }
}

# Qt exposes objectName as the tail of the UIA AutomationId ("QApplication.QMainWindow...<objectName>").
function Find-ControlById($Owner, [string]$Id, $Type, [string]$NameRegex = '') {
    foreach ($item in $Owner.FindAll([System.Windows.Automation.TreeScope]::Descendants, $any)) {
        $current = $item.Current
        if ($current.IsOffscreen -or -not $current.IsEnabled) { continue }
        $automationId = $current.AutomationId
        if (($automationId -eq $Id -or $automationId.EndsWith(".$Id")) -and
            ($null -eq $Type -or $current.ControlType -eq $Type) -and
            ($NameRegex -eq '' -or $current.Name -match $NameRegex)) {
            return $item
        }
    }
}

function Wait-ControlById($Owner, [string]$Id, $Type, [string]$NameRegex = '') {
    Wait-For "Control id [$Id] ($Type)" { Find-ControlById $Owner $Id $Type $NameRegex }
}

function Press-ControlById($Owner, [string]$Id, $Type, [string]$NameRegex = '') {
    Click-Control $Owner (Wait-ControlById $Owner $Id $Type $NameRegex)
}

# Open a navigation destination. The right-hand tabs (확인함, 미처리 자료함, 설정) never collapse. The two left groups
# collapse into "보기 ▾" / "계획·기록 ▾" menus in narrow windows, so fall back to the group menu when the tab is hidden.
function Open-Section($Owner, [string]$Id, [string]$Name, [string]$NameRegex = '') {
    $key = $Id -replace '^nav\.', ''
    $groups = [ordered]@{ view = @('dashboard', 'calendar', 'board', 'daily', 'briefing'); plan = @('annual', 'records', 'academic') }
    if ($NameRegex -eq '') { $NameRegex = '^' + [regex]::Escape($Name) + '$' }
    $tab = $null
    try { $tab = Wait-For "Navigation tab [$Id]" { Find-ControlById $Owner $Id ([System.Windows.Automation.ControlType]::CheckBox) $NameRegex } 3 } catch { }
    if ($tab) { Click-Control $Owner $tab; return }
    $group = $groups.Keys | Where-Object { $groups[$_] -contains $key } | Select-Object -First 1
    if (-not $group) { Click-Control $Owner (Wait-ControlById $Owner $Id ([System.Windows.Automation.ControlType]::CheckBox) $NameRegex); return }
    Press-ControlById $Owner "nav.group.$group" $null
    [void](Wait-For "Menu item [$Name]" {
        foreach ($root in (Process-Windows)) {
            $found = Find-Control $root ('^' + [regex]::Escape($Name) + '$') ([System.Windows.Automation.ControlType]::MenuItem) -Regex
            if ($found) { $found; break }
        }
    })
    $steps = '{DOWN}' * ([array]::IndexOf($groups[$group], $key) + 1)
    [Windows.Forms.SendKeys]::SendWait($steps + '{ENTER}')
}

# Settings categories are real buttons named settingsCat.<key> (general, categories, habits, academic, ai, backup, troubleshoot). Qt may expose
# a checkable button as Button or CheckBox, so the lookup accepts any control type and checks the visible name instead.
function Open-SettingsCategory($Owner, [string]$Key, [string]$Name) {
    Press-ControlById $Owner "settingsCat.$Key" $null ('^' + [regex]::Escape($Name))
}

function Wait-Control($Owner, [string]$Name, $Type, [switch]$Regex) {
    Wait-For "Control [$Name] ($Type)" { Find-Control $Owner $Name $Type -Regex:$Regex }
}

function Activate-Window($Owner) {
    $handle = [IntPtr]$Owner.Current.NativeWindowHandle
    [void][ScheduleSmokeInput]::SetForegroundWindow($handle)
    [void](Wait-For "Activate [$($Owner.Current.Name)]" {
        [ScheduleSmokeInput]::GetForegroundWindow() -eq $handle
    } 4)
}

function Click-Control($Owner, $Control, [switch]$VerifyOnly) {
    [void][ScheduleSmokeInput]::SetForegroundWindow([IntPtr]$Owner.Current.NativeWindowHandle)
    $bounds = $Control.Current.BoundingRectangle
    if ($bounds.IsEmpty -or $bounds.Width -lt 2 -or $bounds.Height -lt 2) {
        throw "Control [$($Control.Current.Name)] has no clickable bounds"
    }
    if ($VerifyOnly -and -not $Owner.Current.BoundingRectangle.Contains($bounds)) {
        throw "Control [$($Control.Current.Name)] extends outside [$($Owner.Current.Name)]"
    }
    $x = [int]($bounds.Left + $bounds.Width / 2)
    $y = [int]($bounds.Top + $bounds.Height / 2)
    if ($VerifyOnly) {
        $monitor = [Windows.Forms.Screen]::FromPoint([Drawing.Point]::new($x, $y))
        $work = $monitor.WorkingArea
        if ($bounds.Left -lt $work.Left -or $bounds.Top -lt $work.Top -or
            $bounds.Right -gt $work.Right -or $bounds.Bottom -gt $work.Bottom) {
            throw "Control [$($Control.Current.Name)] bounds $bounds extend outside Windows work area $work"
        }
        Write-Host "Control [$($Control.Current.Name)] bounds $bounds fit Windows work area $work on $($monitor.DeviceName)"
    }
    $point = [ScheduleSmokePoint]::new($x, $y)
    $expected = [IntPtr]$Owner.Current.NativeWindowHandle
    [void](Wait-For "Expose [$($Control.Current.Name)] in [$($Owner.Current.Name)] at $x,$y" {
        $handle = [ScheduleSmokeInput]::WindowFromPoint($point)
        [uint32]$targetProcess = 0
        [void][ScheduleSmokeInput]::GetWindowThreadProcessId($handle, [ref]$targetProcess)
        $rootHandle = [ScheduleSmokeInput]::GetAncestor($handle, 2)
        if ($targetProcess -ne $script:child.Id) { return $false }
        if ($expected -ne [IntPtr]::Zero) { return $rootHandle -eq $expected }
        # Some owned Qt dialogs expose only a UIA fragment without a native HWND.
        $hit = $automation::FromPoint([System.Windows.Point]::new($x, $y))
        $walker = [System.Windows.Automation.TreeWalker]::RawViewWalker
        while ($hit) {
            if ($hit.Equals($Control)) { return $true }
            $hit = $walker.GetParent($hit)
        }
        return $false
    } 5)
    if ($VerifyOnly) { return }
    [void][ScheduleSmokeInput]::SetCursorPos($x, $y)
    [ScheduleSmokeInput]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero)
    [ScheduleSmokeInput]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero)
}

function Press-Control($Owner, [string]$Name, $Type) {
    Click-Control $Owner (Wait-Control $Owner $Name $Type)
}

function Enter-Text($Owner, $Control, [string]$Text, [switch]$Keyboard) {
    Click-Control $Owner $Control
    $Control.SetFocus()
    [void](Wait-For 'Move keyboard focus to text field' { $Control.Current.HasKeyboardFocus } 5)
    if ($Keyboard) {
        [Windows.Forms.SendKeys]::SendWait('^a')
        [ScheduleSmokeInput]::TypeText($Text)
    } else {
        [void](Wait-For 'Put synthetic text on clipboard' {
            try {
                [Windows.Forms.Clipboard]::SetText($Text)
                return $true
            } catch [Runtime.InteropServices.ExternalException] {
                return $false
            }
        } 5)
        [Windows.Forms.SendKeys]::SendWait('^a^v')
    }
    [void](Wait-For 'Read back entered text through UI Automation' {
        $value = Read-Control $Control
        $value.Trim() -eq $Text
    } 8)
}

function Read-Control($Control) {
    $pattern = $null
    if ($Control.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern, [ref]$pattern)) {
        return [string]$pattern.DocumentRange.GetText(-1)
    }
    if ($Control.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$pattern)) {
        return [string]$pattern.Current.Value
    }
    return [string]$Control.Current.Name
}

function Paste-Capture($Owner, [string]$Path, [int]$Number) {
    $entry = Wait-Control $Owner '직접 입력할 원문' $edit
    Click-Control $Owner $entry
    $entry.SetFocus()
    [void](Wait-For 'Focus quick input for keyboard paste' { $entry.Current.HasKeyboardFocus } 5)
    $source = [Drawing.Image]::FromFile($Path)
    try {
        $image = [Drawing.Bitmap]::new($source)
        try {
            [void](Wait-For "Copy synthetic capture page $Number to the clipboard" {
                try {
                    [Windows.Forms.Clipboard]::SetImage($image)
                    return $true
                } catch [Runtime.InteropServices.ExternalException] {
                    return $false
                }
            } 5)
            [Windows.Forms.SendKeys]::SendWait('^v')
            [void](Wait-Control $Owner "원본 캡처 $Number" $null)
        } finally {
            $image.Dispose()
        }
    } finally {
        $source.Dispose()
    }
}

# The source facts (원본 보관됨 label, 자료 메모, 원문 미리보기) live behind the collapsed 자세히 button of the chat-style
# composer. A source opened from the inbox starts expanded, so only press the button while the memo field is hidden.
function Open-QuickDetails($Window) {
    if (Find-Control $Window '자료 메모' $edit) { return }
    Press-ControlById $Window 'quick.details' $null '^자세히'
    [void](Wait-Control $Window '자료 메모' $edit)
}

function Confirm-Capture($Window, [switch]$Mixed) {
    Open-QuickDetails $Window
    [void](Wait-Control $Window '원본 보관됨 · 캡처 2장' $null)
    [void](Wait-Control $Window '원본 캡처 1' $null)
    [void](Wait-Control $Window '원본 캡처 2' $null)
    [void](Wait-For 'Both preview thumbnails and the same capture memo are visible' {
        $memo = Find-Control $Window '자료 메모' $edit
        $memo -and (Read-Control $memo).Trim() -eq $captureMemo
    })
    if ($Mixed) {
        [void](Wait-Control $Window '원문 미리보기' $null)
        [void](Wait-For 'The typed original remains readable with both captures' {
            $original = Find-Control $Window '보관할 원문' $null
            $original -and (Read-Control $original).Trim() -eq $captureText
        })
    } else {
        [void](Wait-For 'A capture-only draft does not show an empty text preview' {
            -not (Find-Control $Window '원문 미리보기' $null)
        })
    }
}

function Save-Window($Owner, [string]$Name) {
    $rectangle = [ScheduleSmokeRectangle]::new()
    $handle = [IntPtr]$Owner.Current.NativeWindowHandle
    if ($handle -ne [IntPtr]::Zero) {
        Activate-Window $Owner
        if (-not [ScheduleSmokeInput]::GetWindowRect($handle, [ref]$rectangle)) {
            throw 'Could not retrieve window dimensions for the evidence capture'
        }
    } else {
        $handle = [ScheduleSmokeInput]::GetForegroundWindow()
        [uint32]$foregroundProcess = 0
        [void][ScheduleSmokeInput]::GetWindowThreadProcessId($handle, [ref]$foregroundProcess)
        $bounds = $Owner.Current.BoundingRectangle
        if ($foregroundProcess -ne $script:child.Id -or $Owner.Current.IsOffscreen -or $bounds.IsEmpty) {
            throw 'The owner of the UI Automation fragment is not visible in the foreground process'
        }
        $rectangle.Left = [int][Math]::Floor($bounds.Left)
        $rectangle.Top = [int][Math]::Floor($bounds.Top)
        $rectangle.Right = [int][Math]::Ceiling($bounds.Right)
        $rectangle.Bottom = [int][Math]::Ceiling($bounds.Bottom)
    }
    $width = $rectangle.Right - $rectangle.Left
    $height = $rectangle.Bottom - $rectangle.Top
    if ($width -le 0 -or $height -le 0) { throw "Invalid screenshot dimensions $width x $height" }
    $dpi = [ScheduleSmokeInput]::GetDpiForWindow($handle)
    $scale = if ($dpi) { "$([Math]::Round($dpi * 100.0 / 96, 1))%" } else { 'unavailable' }
    $center = [Drawing.Point]::new([int]($rectangle.Left + $width / 2), [int]($rectangle.Top + $height / 2))
    $monitor = [Windows.Forms.Screen]::FromPoint($center)
    $coordinates = "[$($rectangle.Left),$($rectangle.Top),$($rectangle.Right),$($rectangle.Bottom)]"
    $image = [Drawing.Bitmap]::new($width, $height)
    try {
        $canvas = [Drawing.Graphics]::FromImage($image)
        try {
            $canvas.CopyFromScreen($rectangle.Left, $rectangle.Top, 0, 0, $image.Size)
            $prefix = switch ($Scenario) {
                'Reset' { 'ScheduleHelper-ui-reset' }
                default { 'ScheduleHelper-ui-smoke' }
            }
            $path = Join-Path $results "$prefix-$Name.png"
            $image.Save($path, [Drawing.Imaging.ImageFormat]::Png)
            Write-Host "Captured $Name at ${width}x${height}: $path"
            Write-Host "Capture geometry [$Name] window=$coordinates dpi=$dpi scale=$scale monitor=$($monitor.DeviceName) display=$($monitor.Bounds) work=$($monitor.WorkingArea)"
        } finally {
            $canvas.Dispose()
        }
    } finally {
        $image.Dispose()
    }
}

function Start-Application([string]$Database) {
    $arguments = if ($Database) { '--dashboard --db "' + $Database + '"' } else { '--dashboard' }
    $options = [Diagnostics.ProcessStartInfo]::new($application, $arguments)
    $options.UseShellExecute = $false
    $options.WorkingDirectory = $IsolatedProfile
    if ($Database) {
        # Keep the existing Windows user and native CLI search path for Credential Manager.
        # The application never receives caller API keys or custom CLI configuration overrides.
        $options.EnvironmentVariables.Clear()
        foreach ($name in @('SystemRoot', 'SystemDrive', 'WINDIR', 'USERPROFILE', 'HOME', 'APPDATA', 'LOCALAPPDATA',
                'HOMEDRIVE', 'HOMEPATH', 'ProgramW6432', 'ProgramFiles', 'ProgramData', 'TEMP', 'TMP', 'PATH', 'COMSPEC')) {
            $value = [Environment]::GetEnvironmentVariable($name)
            if ($value) { $options.EnvironmentVariables[$name] = $value }
        }
    } else {
        $options.EnvironmentVariables['LOCALAPPDATA'] = $local
        $options.EnvironmentVariables['APPDATA'] = $roaming
        $options.EnvironmentVariables['USERPROFILE'] = $IsolatedProfile
        $options.EnvironmentVariables['PATH'] = Join-Path $env:SystemRoot 'System32'
    }
    # The packaged app keeps data\, backups\ and logs\ beside its exe; keep the isolated profile out of dist\.
    $options.EnvironmentVariables['SCHEDULEHELPER_HOME'] = $appHome
    $options.EnvironmentVariables['SCHEDULEHELPER_NO_SPLASH'] = '1'  # the loading window is not what this smoke drives
    $script:child = [Diagnostics.Process]::Start($options)
    Write-Host "Started packaged EXE (PID $($script:child.Id))"
}

function Stop-Application {
    if ($null -eq $script:child) { return }
    try {
        $script:child.Refresh()
        if (-not $script:child.HasExited) {
            $script:child.Kill()
            if (-not $script:child.WaitForExit(10000)) { throw 'The isolated smoke process did not close' }
        }
    } finally {
        $script:child.Dispose()
        $script:child = $null
    }
}

function Check-ResetDatabase([string]$Phase) {
    python -m windows_python.verify_workspace_reset $IsolatedProfile $Phase
    if ($LASTEXITCODE) { throw "Isolated reset database check failed at phase $Phase" }
}

function Find-ResetPreference($Window, [string]$Id) {
    $bounds = $Window.Current.BoundingRectangle
    $point = [Drawing.Point]::new([int]($bounds.Left + 0.75 * $bounds.Width), [int]($bounds.Top + 0.6 * $bounds.Height))
    if (-not [Windows.Forms.Screen]::FromPoint($point).WorkingArea.Contains($point)) {
        throw 'The preferences scroll point is outside the Windows work area'
    }
    Activate-Window $Window
    for ($position = 0; $position -lt 12; $position++) {
        $control = Find-ControlById $Window $Id $null
        if ($control) {
            $rect = $control.Current.BoundingRectangle
            if (-not $rect.IsEmpty) {
                $hit = $automation::FromPoint([System.Windows.Point]::new($rect.Left + $rect.Width / 2, $rect.Top + $rect.Height / 2))
                $walker = [System.Windows.Automation.TreeWalker]::RawViewWalker
                while ($hit) {
                    if ($hit.Equals($control)) {
                        Click-Control $Window $control -VerifyOnly
                        return $control
                    }
                    $hit = $walker.GetParent($hit)
                }
            }
        }
        [void][ScheduleSmokeInput]::SetCursorPos($point.X, $point.Y)
        [ScheduleSmokeInput]::mouse_event(0x0800, 0, 0, [uint32]4294967176, [UIntPtr]::Zero)
        Start-Sleep -Milliseconds 180
    }
    throw "Could not expose preference [$Id] by scrolling"
}

function Request-WorkspaceReset($Window) {
    $script:stage = 'request work-data reset from the troubleshooting category'
    Open-Section $Window 'nav.settings' '설정'
    Open-SettingsCategory $Window 'troubleshoot' '문제 해결'
    $entry = Find-ResetPreference $Window 'prefs.workspaceReset'
    Click-Control $Window $entry
    $row = Wait-Control $Window '^업무 데이터 초기화' $listItem -Regex
    $rows = @($Window.FindAll([System.Windows.Automation.TreeScope]::Descendants, $any) | Where-Object {
        $_.Current.ControlType -eq $listItem -and -not $_.Current.IsOffscreen -and $_.Current.Name -match '^업무 데이터 초기화'
    })
    if ($rows.Count -ne 1) { throw "Expected only one work-data reset confirmation, saw $($rows.Count)" }
    return $row
}

function Confirm-WorkspaceResetPaths($Dialog) {
    $database = Join-Path $local 'ScheduleHelper\data\schedule.db'
    $backupDirectory = Join-Path $appHome 'backups'
    $details = Wait-Control $Dialog '경로 자세히 보기' $null
    if ($details.Current.ControlType -notin @($button, $navigation)) {
        throw 'The reset path disclosure is not an accessible button or checkbox'
    }
    Click-Control $Dialog $details
    $visiblePaths = {
        foreach ($control in $Dialog.FindAll([System.Windows.Automation.TreeScope]::Descendants, $any)) {
            $current = $control.Current
            if ($current.IsOffscreen -or ($current.ControlType -ne $edit -and $current.ControlType -ne $document)) { continue }
            $value = Read-Control $control
            if ($value.IndexOf($database, [StringComparison]::OrdinalIgnoreCase) -ge 0 -and
                $value.IndexOf($backupDirectory, [StringComparison]::OrdinalIgnoreCase) -ge 0) {
                return $true
            }
        }
        return $false
    }
    [void](Wait-For 'Expanded reset details contain both complete isolated paths' $visiblePaths)
    Click-Control $Dialog $details
    [void](Wait-For 'Collapse reset paths before capturing the confirmation' { -not (& $visiblePaths) })
}

function Open-WorkspaceReset($Window, $Row) {
    Click-Control $Window $Row
    [Windows.Forms.SendKeys]::SendWait('{ENTER}')
    $dialog = Wait-Window '업무 데이터 초기화 확인'
    $content = ($dialog.FindAll([System.Windows.Automation.TreeScope]::Descendants, $any) | ForEach-Object {
        if (-not $_.Current.IsOffscreen) { $_.Current.Name }
    }) -join "`n"
    foreach ($fragment in @('원본 사본', '업무 이력', '반복', '습관', '사용자 설정', '업무 구분', '연결 경로의 원래 파일', '30일', '복원', '종료')) {
        if ($content.IndexOf($fragment, [StringComparison]::OrdinalIgnoreCase) -lt 0) {
            throw "Reset confirmation did not show [$fragment]"
        }
    }
    Confirm-WorkspaceResetPaths $dialog
    return $dialog
}

function Test-WorkspaceReset {
    $script:stage = 'seed an isolated synthetic work database'
    Check-ResetDatabase 'seed'
    Start-Application
    $window = Wait-Window $script:caption
    $row = Request-WorkspaceReset $window
    Save-Window $window '01-confirmation-inbox'
    Check-ResetDatabase 'requested'

    $script:stage = 'open and cancel workspace reset'
    $dialog = Open-WorkspaceReset $window $row
    Save-Window $dialog '02-reset-scope-and-cancel'
    Press-Control $dialog '취소' $button
    [void](Wait-For 'Reset confirmation closes after cancellation' { -not (Get-Window '업무 데이터 초기화 확인') })
    if (Find-Control $window '^업무 데이터 초기화' $listItem -Regex) { throw 'Cancelled reset remains in confirmation inbox' }
    Check-ResetDatabase 'cancelled'
    Save-Window $window '03-cancelled'

    $row = Request-WorkspaceReset $window
    $script:stage = 'approve displayed work-data reset and wait for normal packaged exit'
    $dialog = Open-WorkspaceReset $window $row
    Check-ResetDatabase 'requested'
    Save-Window $dialog '04-before-approval'
    Press-Control $dialog '업무 데이터 초기화' $button
    if (-not $script:child.WaitForExit(40000)) { throw 'Packaged application did not exit after approved reset' }
    if ($script:child.ExitCode -ne 0) { throw "Reset exit code was $($script:child.ExitCode)" }
    Stop-Application
    Check-ResetDatabase 'approved'

    $script:stage = 'relaunch the same isolated work database'
    Start-Application
    $window = Wait-Window $script:caption
    if (Get-Window $script:intro) { throw 'Completed onboarding reopened after workspace reset' }
    [void](Wait-ControlById $window 'masthead.agent' $button '^AI 연결 안 됨$')
    Save-Window $window '05-restarted-empty-workspace'
    Open-Section $window 'nav.settings' '설정'
    [void](Wait-Control $window '근무 종료 시각' $null)
    Save-Window $window '06-restarted-settings'
    Open-SettingsCategory $window 'categories' '업무 구분'
    [void](Wait-Control $window '초기화 시험 구분' $listItem)
    Save-Window $window '07-restarted-work-categories'
    Check-ResetDatabase 'restarted'
    Write-Host 'Packaged F workspace reset verified after cancellation, approval and restart.'
}

$button = [System.Windows.Automation.ControlType]::Button
$navigation = [System.Windows.Automation.ControlType]::CheckBox
$edit = [System.Windows.Automation.ControlType]::Edit
$document = [System.Windows.Automation.ControlType]::Document
$tab = [System.Windows.Automation.ControlType]::TabItem
$listItem = [System.Windows.Automation.ControlType]::ListItem
$clipboard = [Windows.Forms.Clipboard]::GetDataObject()
$cursor = [Windows.Forms.Cursor]::Position
try {
    if ($Scenario -eq 'Reset') {
        Test-WorkspaceReset
        return
    }
    $script:stage = 'complete first-run setup without an AI app'
    Start-Application
    $setup = Wait-Window $script:intro
    Press-Control $setup '다음' $button
    # Role presets: 대학 행정 keeps the seeded categories the later steps of this run expect.
    [void](Wait-Control $setup '어떤 일을 하시나요?' $null)
    Click-Control $setup (Wait-Control $setup '^대학 행정' $null -Regex)
    Press-Control $setup '다음' $button
    # The old 기본 설정 page is two pages now: 패널과 알림 (radio cards, nothing to type) and 근무 시간 (the work end).
    [void](Wait-Control $setup '패널과 알림' $null)
    Press-Control $setup '다음' $button
    [void](Wait-Control $setup '근무 시간' $null)
    Enter-Text $setup (Wait-Control $setup '' $edit) '17:30'
    Press-Control $setup '다음' $button
    [void](Wait-Control $setup '자주 하는 반복 업무 (선택)' $null)
    Press-Control $setup '다음' $button
    # The AI app page is optional: it is skipped here.
    [void](Wait-Control $setup '^AI 앱 연결' $null -Regex)
    Press-Control $setup '다음' $button
    [void](Wait-Control $setup '표준 파일 열기' $button)
    Press-Control $setup '다음' $button
    [void](Wait-Control $setup '이제 사용할 수 있습니다' $null)
    Press-Control $setup '시작하기' $button
    [void](Wait-For 'First-run setup closes' { -not (Get-Window $script:intro) })
    $window = Wait-Window $script:caption

    $script:stage = 'title bar shows the AI connection state and has no chat'
    [void](Wait-ControlById $window 'masthead.agent' $button '^AI 연결 안 됨$')
    Save-Window $window '01-no-ai-connection'

    $script:stage = 'navigate settings: AI 연결 category, 업무 습관, troubleshooting without AI tools'
    Open-Section $window 'nav.settings' '설정'
    [void](Wait-Control $window '근무 종료 시각' $null)
    Open-SettingsCategory $window 'ai' 'AI 연결'
    Save-Window $window '02-connection-settings'
    foreach ($removed in @('ai.claudeCheck', 'ai.codexCheck', 'ai.useClaude', 'ai.useCodex', 'ai.diagnosticTools', 'ai.registrationCheck')) {
        if (Find-ControlById $window $removed $null) { throw "The removed AI control [$removed] is still shown" }
    }
    Open-SettingsCategory $window 'habits' '업무 습관'
    Open-SettingsCategory $window 'troubleshoot' '문제 해결'
    [void](Wait-ControlById $window 'prefs.diagnose' $button)
    foreach ($removed in @('ai.diagnosticTools', 'ai.registrationCheck')) {
        if (Find-ControlById $window $removed $null) { throw "The removed AI tool [$removed] is on the troubleshooting page" }
    }
    Open-Section $window 'nav.records' '업무 기록'
    # 업무 기록 is a single page, so its sub-tab bar (and the '검색·기록·보고' tab item) is hidden. Wait for the view selector instead.
    [void](Wait-ControlById $window 'records.kind' $null '^업무 기록 보기$')
    Open-Section $window 'nav.dashboard' '통합 현황'

    $script:stage = 'paste two synthetic captures and save the memo'
    Click-Control $window (Wait-ControlById $window 'masthead.quickInput' $button '^[+＋]\s*빠른 입력$')
    # 빠른 입력 opens the manual entry popup (caption 직접 등록); the paste/capture window is its secondary link.
    $entry = Wait-Window '직접 등록'
    Press-Control $entry '원문·캡처 붙여넣기(입력함)' $button
    [void](Wait-For 'Manual entry popup closes when switching to the paste window' { -not (Get-Window '직접 등록') })
    $quick = Wait-Window $script:quickCaption
    for ($index = 0; $index -lt $capturePages.Count; $index++) {
        Paste-Capture $quick $capturePages[$index] ($index + 1)
    }
    Open-QuickDetails $quick
    Enter-Text $quick (Wait-Control $quick '자료 메모' $edit) $captureMemo
    Confirm-Capture $quick
    Click-Control $quick (Wait-ControlById $quick 'quick.submit' $button '^입력함에 보관$') -VerifyOnly
    foreach ($removed in @('AI 분석', '분석 취소', '날짜 확인', '선택 업무 등록', 'AI 대화')) {
        if (Find-Control $quick $removed $button) { throw "The removed Quick Input button [$removed] is shown" }
    }
    Save-Window $quick '06-capture-preview'

    $script:stage = 'keep mixed material in the inbox with Ctrl+Enter'
    $descendants = [System.Windows.Automation.TreeScope]::Descendants
    Enter-Text $quick (Wait-Control $quick '직접 입력할 원문' $edit) $captureText
    # Enter now means "save, then ask the AI"; Ctrl+Enter only keeps the source in the inbox.
    [Windows.Forms.SendKeys]::SendWait('^{ENTER}')
    [void](Wait-For 'Quick Input closes after the source is kept in the inbox' { -not (Get-Window $script:quickCaption) })
    $window = Wait-Window $script:caption
    Open-Section $window 'nav.materials' '미처리 자료함' '^미처리 자료함, 1건$'
    [void](Wait-Control $window '^직접 등록하려면' $null -Regex)  # the 미처리 자료함 hint (qt_inbox.INBOX_HINT)
    Save-Window $window '07-capture-kept-in-inbox'

    $script:stage = 'direct registration through the packaged dialog'
    # Direct registration lives in the quick-input split button's menu (PHASE 2). Verify the item is exposed, then
    # choose it with the keyboard because the popup is a separate top-level window.
    Press-ControlById $window 'masthead.quickMenu' $null '^빠른 입력 메뉴$'
    $directItem = Wait-For 'Direct registration menu item' {
        foreach ($root in (Process-Windows)) {
            $found = Find-Control $root '^직접 등록$' ([System.Windows.Automation.ControlType]::MenuItem) -Regex
            if ($found) { $found; break }
        }
    }
    [Windows.Forms.SendKeys]::SendWait('{DOWN}{ENTER}')
    $manual = Wait-Window '직접 등록'
    Enter-Text $manual (Wait-Control $manual '' $edit) '합성 시설점검'
    Press-Control $manual '등록' $button
    [void](Wait-For 'Direct registration closes' { -not (Get-Window '직접 등록') })
    Open-Section $window 'nav.dashboard' '통합 현황'
    [void](Wait-Control $window '합성 시설점검' $null -Regex)

    $script:stage = 'restart and verify the persisted task'
    Stop-Application
    Start-Application
    $window = Wait-Window $script:caption
    [void](Wait-Control $window '합성 시설점검' $null -Regex)
    if (Get-Window $script:intro) { throw 'Completed setup unexpectedly reopened after restart' }
    Save-Window $window '03-restarted-task-kept'

    $script:stage = 'reopen the kept capture source from the materials inbox after restart'
    Open-Section $window 'nav.materials' '미처리 자료함' '^미처리 자료함, 1건$'
    $inbox = Wait-Control $window '저장한 자료 목록' $null
    Click-Control $window (Wait-Control $inbox $captureText $listItem)
    Press-Control $window '처리 화면 열기' $button
    $quick = Wait-Window $script:quickCaption
    Confirm-Capture $quick -Mixed
    Save-Window $quick '09-capture-reopened-after-restart'
    Write-Host 'Packaged GUI smoke passed: first setup, AI chip, settings, inbox keep, direct registration, two-page capture and reopen.'
} catch {
    Write-Host "Packaged GUI smoke failed during '$script:stage': $_"
    if ($script:child -and -not $script:child.HasExited) {
        foreach ($window in (Process-Windows)) {
            Write-Host "Window [$($window.Current.Name)] visible=$(-not $window.Current.IsOffscreen)"
            if ($window.Current.IsOffscreen) { continue }
            $controls = $window.FindAll([System.Windows.Automation.TreeScope]::Descendants, $any)
            $shown = 0
            foreach ($control in $controls) {
                $current = $control.Current
                if (-not $current.IsOffscreen -and $current.Name) {
                    Write-Host "  $($current.ControlType.ProgrammaticName) [$($current.Name)] enabled=$($current.IsEnabled)"
                    if ((++$shown) -ge 60) { break }
                }
            }
        }
        try {
            $visibleWindow = $null
            if ($Scenario -eq 'Reset') {
                $visibleWindow = Get-Window '업무 데이터 초기화 확인'
                if (-not $visibleWindow) { $visibleWindow = Get-Window '업무 데이터 초기화' }
            }
            if (-not $visibleWindow) { $visibleWindow = Get-Window $script:intro }
            if (-not $visibleWindow) { $visibleWindow = Get-Window $script:quickCaption }
            if (-not $visibleWindow) { $visibleWindow = Get-Window $script:caption }
            if ($visibleWindow) { Save-Window $visibleWindow 'failure' }
        } catch { Write-Host "Failure screenshot unavailable: $_" }
    }
    throw
} finally {
    Stop-Application
    try {
        if ($clipboard) { [Windows.Forms.Clipboard]::SetDataObject($clipboard) }
        else { [Windows.Forms.Clipboard]::Clear() }
    } catch {
        Write-Host "Could not restore the test desktop clipboard: $_"
    } finally {
        [Windows.Forms.Cursor]::Position = $cursor
    }
}
