param(
    [Parameter(Mandatory = $true)][string]$Executable,
    [Parameter(Mandatory = $true)][string]$EvidenceDirectory,
    [Parameter(Mandatory = $true)][string]$IsolatedProfile,
    [ValidateSet('Capture', 'Reset', 'CodexPeriod')][string]$Scenario = 'Capture',
    [switch]$AllowSyntheticTransmission,
    [ValidatePattern('^[0-9a-fA-F]{7,40}$')][string]$BuildCommit
)

$ErrorActionPreference = 'Stop'
if ($Scenario -eq 'CodexPeriod') {
    if (-not $AllowSyntheticTransmission) { throw 'CodexPeriod requires explicit permission to send one fixed synthetic example' }
    if (-not $BuildCommit) { throw 'Specify the commit used to build the Windows executable' }
    $IsolatedProfile = [IO.Path]::GetFullPath($IsolatedProfile)
} elseif ($AllowSyntheticTransmission) {
    throw 'The transmission switch is only valid with CodexPeriod'
}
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
if (Test-Path -LiteralPath $IsolatedProfile) { throw "Smoke profile already exists: $IsolatedProfile" }
New-Item -ItemType Directory -Path $IsolatedProfile, $local, $roaming | Out-Null
$script:child = $null
$script:stage = 'start'
$script:caption = '업무 비서 · ScheduleHelper'
$script:intro = '첫 실행 · 자료 처리 안내'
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
    $groups = [ordered]@{ view = @('dashboard', 'calendar', 'board', 'daily', 'briefing'); plan = @('annual', 'records') }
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

# Settings categories are real buttons named settingsCat.<key> (general, categories, habits, ai, backup, troubleshoot). Qt may expose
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

function Confirm-Capture($Window, [switch]$Mixed) {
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
            $original = Find-Control $Window '분석할 원문' $null
            $original -and (Read-Control $original).Trim() -eq $captureText
        })
    } else {
        [void](Wait-For 'A capture-only draft does not show an empty text preview' {
            -not (Find-Control $Window '원문 미리보기' $null)
        })
    }
}

function Read-Chat($Window, [string]$Expected, [string]$After = '') {
    Wait-For "Chat reply [$Expected]" {
        $history = Find-Control $Window '공유 업무 대화 기록' $null
        if ($history) {
            $text = Read-Control $history
            $index = if ($After) { $text.LastIndexOf($After, [StringComparison]::Ordinal) } else { 0 }
            if ($index -ge 0 -and $text.Substring($index).Contains($Expected)) { return $text }
        }
    }
}

function Ask-Chat($Window, [string]$Prompt, [string]$Reply) {
    $entry = Wait-Control $Window '업무 대화 입력' $null
    Enter-Text $Window $entry $Prompt -Keyboard
    Press-Control $Window '보내기' $button
    $text = Read-Chat $Window $Reply $Prompt
    if (-not $text.Contains($Prompt) -or -not $text.Contains('로컬 조회')) {
        throw "Read reply did not record the prompt and local lookup: $text"
    }
    Write-Host "Local chat reply confirmed: $Reply"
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
                'CodexPeriod' { 'ScheduleHelper-ui-codex-period' }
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

function Check-CodexPeriodDatabase([string]$Phase, [string]$Database) {
    $output = python -m windows_python.verify_codex_period_ui $Phase $Database
    if ($LASTEXITCODE) { throw "Codex period database verification failed at phase $Phase" }
    if ($output) { return ($output | ConvertFrom-Json) }
}

function Open-CodexPeriodCalendar($Window) {
    Open-Section $Window 'nav.calendar' '달력'
    $caption = Wait-Control $Window '^\d{4}년 \d{1,2}월$' $null -Regex
    $parts = [regex]::Match($caption.Current.Name, '^(\d{4})년 (\d{1,2})월$')
    $current = [datetime]::new([int]$parts.Groups[1].Value, [int]$parts.Groups[2].Value, 1)
    $target = [datetime]::new(2027, 1, 1)
    while ($current -ne $target) {
        $direction = if ($current -lt $target) { 1 } else { -1 }
        $arrow = if ($direction -gt 0) { '다음 달' } else { '이전 달' }
        Press-Control $Window $arrow $button
        $current = $current.AddMonths($direction)
        [void](Wait-Control $Window ("{0}년 {1}월" -f $current.Year, $current.Month) $null)
    }
}

function Test-CodexPeriod {
    $database = Join-Path $IsolatedProfile 'codex-period\schedule.db'
    $report = Join-Path $results 'ScheduleHelper-ui-codex-period.json'
    if ((Test-Path -LiteralPath $report) -or (Get-ChildItem -LiteralPath $results -Filter 'ScheduleHelper-ui-codex-period-*.png')) {
        throw 'Use a fresh evidence directory for the live Codex test'
    }
    $original = (Get-Content -LiteralPath (Join-Path $captureFixtures 'codex-period-ui.txt') -Raw -Encoding UTF8).Trim()
    $hash = (Get-FileHash -LiteralPath $application -Algorithm SHA256).Hash.ToLowerInvariant()
    $script:stage = 'open and bind the packaged EXE to a fresh disposable database'
    Check-CodexPeriodDatabase 'create' $database
    Start-Application -Database $database
    $window = Wait-Window $script:caption
    [void](Check-CodexPeriodDatabase 'opened' $database)

    $script:stage = 'select Codex and verify its installation and default login without source material'
    Open-Section $window 'nav.settings' '설정'
    Open-SettingsCategory $window 'ai' 'AI 연결'
    Press-ControlById $window 'ai.useCodex' $button '^Codex 사용$'
    Press-ControlById $window 'ai.codexCheck' $button '^Codex 연결 확인$'
    [void](Wait-For 'Codex connection check finishes with a recorded result' {
        Find-Control $window '^\d\d:\d\d · ' $null -Regex
    } 95)
    [void](Check-CodexPeriodDatabase 'preflight' $database)
    [void](Wait-Control $window 'ChatGPT 구독 로그인 확인' $null -Regex)
    Save-Window $window '01-connection-preflight'

    $script:stage = 'type the fixed notice and use the Codex primary registration control once'
    Click-Control $window (Wait-ControlById $window 'masthead.quickInput' $button '^[+＋]\s*빠른 입력$')
    $quick = Wait-Window $script:quickCaption
    Enter-Text $quick (Wait-ControlById $quick 'quick.originalInput' $edit '^직접 입력할 원문$') $original -Keyboard
    $submit = Wait-ControlById $quick 'quick.submit' $button '^Codex로 등록$'
    Save-Window $quick '02-fixed-input'
    Click-Control $quick $submit
    # [Codex로 등록] hands the work to the background: Quick Input closes at once and a result notice reports the outcome.
    [void](Wait-For 'Quick input closes at once after the registration action' { -not (Get-Window $script:quickCaption) } 15)
    [void](Wait-For 'One Codex registration action automatically saves one verified task' {
        if (Get-Window '날짜 확인') { throw 'The exact period requested a separate date confirmation' }
        foreach ($root in (Process-Windows)) {
            if (Find-Control $root '분석하지 못했습니다' $null) { throw 'The live provider returned an analysis error' }
            if (Find-Control $root '^확인할 제안 \d+건$' $null -Regex) { throw 'The exact period required a second registration action' }
            if (Find-Control $root '자동 등록 1건' $null) { $root; break }
        }
    } 185)
    $before = Check-CodexPeriodDatabase 'registered' $database
    $window = Wait-Window $script:caption
    Save-Window $window '03-automatic-registration'

    $script:stage = 'restart the same EXE and inspect both calendar dates'
    Stop-Application
    if ((Get-FileHash -LiteralPath $application -Algorithm SHA256).Hash.ToLowerInvariant() -ne $hash) {
        throw 'The tested executable changed before restart'
    }
    Start-Application -Database $database
    $window = Wait-Window $script:caption
    $after = Check-CodexPeriodDatabase 'restarted' $database
    if ($after.task_id -ne $before.task_id -or $after.source_id -ne $before.source_id) {
        throw 'The original task/source identity changed after restart'
    }
    Open-CodexPeriodCalendar $window
    Save-Window $window '04-restarted-calendar'
    foreach ($event in @(@{ Day = '28'; Kind = '기간 시작'; Capture = '05-period-start' },
            @{ Day = '29'; Kind = '기간 끝'; Capture = '06-period-end' })) {
        Click-Control $window (Wait-Control $window ("^2027년 1월 $($event.Day)일 .+요일$") $button -Regex)
        $pattern = '1\s*학기\s*예비\s*수강\s*신청[\s\S]*' + $event.Kind
        [void](Wait-Control $window $pattern $listItem -Regex)
        Save-Window $window $event.Capture
        if ($event.Day -eq '28') { Open-CodexPeriodCalendar $window }
    }
    $summary = [ordered]@{
        outcome = 'verified'; engine = $after.engine; cli_version = $after.cli_version
        build_commit = $BuildCommit.ToLowerInvariant(); executable_sha256 = $hash
        windows_version = [Environment]::OSVersion.Version.ToString()
        connection_metadata = $after.connection_metadata
        registration_clicks = 1; fresh_process_relaunch = $true; auto_registered = $after.auto_registered
        tasks = $after.tasks; sources = $after.sources; original_link_verified = $after.original_link_verified
        period_start = $after.period_start; period_end = $after.period_end; actual_due = $null
        native_calendar_start_visible = $true; native_calendar_end_visible = $true
    }
    $stream = [IO.FileStream]::new($report, [IO.FileMode]::CreateNew)
    try {
        $encoded = [Text.Encoding]::UTF8.GetBytes(($summary | ConvertTo-Json) + "`n")
        $stream.Write($encoded, 0, $encoded.Length)
    } finally { $stream.Dispose() }
    Write-Host 'Verified one real Codex period registration, disposable DB persistence, and both native calendar dates.'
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
    $backupDirectory = Join-Path (Split-Path -Parent $database) 'schedule-automatic-backups'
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
    foreach ($fragment in @('원본 사본', '업무 이력', '반복', '습관', '사용자 설정', '업무 구분', '연결 경로의 원래 파일', '30일', '복구', '종료')) {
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
    Press-ControlById $window 'masthead.chat' $button '^AI 대화$'
    Ask-Chat $window '오늘 할 일 알려줘' '찾은 업무가 없습니다.'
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
    if ($Scenario -eq 'CodexPeriod') {
        Test-CodexPeriod
        return
    }
    if ($Scenario -eq 'Reset') {
        Test-WorkspaceReset
        return
    }
    $script:stage = 'complete first-run setup without a subscription'
    Start-Application
    $setup = Wait-Window $script:intro
    Press-Control $setup '다음' $button
    [void](Wait-Control $setup 'Claude Code 연결 확인' $button)
    Press-Control $setup '다음' $button
    [void](Wait-Control $setup '음성 입력 확인' $null)
    Press-Control $setup '다음' $button
    [void](Wait-Control $setup '업무일지 가져오기' $button)
    Press-Control $setup '다음' $button
    [void](Wait-Control $setup '패널과 근무 시간' $null)
    Enter-Text $setup (Wait-Control $setup '' $edit) '17:30'
    Press-Control $setup '설정 완료' $button
    [void](Wait-For 'First-run setup closes' { -not (Get-Window $script:intro) })
    $window = Wait-Window $script:caption

    $script:stage = 'empty local lookup'
    Press-ControlById $window 'masthead.chat' $button '^AI 대화$'
    Ask-Chat $window '오늘 할 일 알려줘' '찾은 업무가 없습니다.'
    Save-Window $window '01-empty-local-query'

    $script:stage = 'navigate settings and preserve the shared chat'
    Open-Section $window 'nav.settings' '설정'
    [void](Wait-Control $window '근무 종료 시각' $null)
    Open-SettingsCategory $window 'ai' 'AI 연결'
    [void](Wait-ControlById $window 'ai.claudeCheck' $button '^Claude Code 연결 확인$')
    [void](Wait-Control $window '선택 안 함' $null)
    [void](Wait-ControlById $window 'ai.codexCheck' $button '^Codex 연결 확인$')
    Save-Window $window '02-connection-settings'
    # With no AI selected the Claude diagnostic tool lives on the troubleshooting page, never on the connection page.
    if (Find-ControlById $window 'ai.diagnosticTools' $button) { throw 'The Claude diagnostic tool is shown on the AI connection page' }
    Open-SettingsCategory $window 'troubleshoot' '문제 해결'
    [void](Wait-ControlById $window 'ai.diagnosticTools' $button '^Claude 진단 도구')
    if (Find-ControlById $window 'ai.registrationCheck' $button) { throw 'The Claude registration trial is shown with no AI selected' }
    Open-SettingsCategory $window 'ai' 'AI 연결'
    Press-ControlById $window 'ai.useCodex' $button '^Codex 사용$'
    # The selected engine's button is disabled (UI Automation lookups skip disabled controls); its row title says so.
    [void](Wait-Control $window 'Codex · 사용 중' $null)
    [void](Wait-Control $window '현재 Codex는 빠른 입력 등록만 지원합니다.' $null)
    [void](Wait-ControlById $window 'ai.codexLogin' $button '^Codex 구독 로그인')
    Save-Window $window '05-codex-selected'
    [void](Wait-For 'Codex settings hide Claude checks and trial' {
        -not (Find-ControlById $window 'ai.diagnosticTools' $button) -and
        -not (Find-ControlById $window 'ai.registrationCheck' $button) -and
        -not (Find-ControlById $window 'ai.claudeCheck' $button)
    })
    # The same hiding rule must hold on the troubleshooting page that now hosts the Claude tools.
    Open-SettingsCategory $window 'troubleshoot' '문제 해결'
    [void](Wait-ControlById $window 'prefs.diagnose' $button)
    [void](Wait-For 'Codex troubleshooting hides the Claude tools' {
        -not (Find-ControlById $window 'ai.diagnosticTools' $button) -and
        -not (Find-ControlById $window 'ai.registrationCheck' $button) -and
        -not (Find-ControlById $window 'ai.claudeCheck' $button)
    })
    Open-SettingsCategory $window 'ai' 'AI 연결'
    Press-ControlById $window 'ai.codexCheck' $button '^Codex 연결 확인$'
    [void](Wait-Control $window '설치된 Codex CLI를 찾지 못했습니다\.' $null -Regex)
    [void](Wait-Control $window '설치 필요' $null -Regex)
    if (Get-Window 'Claude 등록 시험') { throw 'The Codex diagnostic opened a Claude trial' }
    Save-Window $window '10-codex-diagnostic-guard'
    Press-ControlById $window 'ai.useClaude' $button '^Claude Code 사용$'
    Open-SettingsCategory $window 'troubleshoot' '문제 해결'
    [void](Wait-ControlById $window 'ai.registrationCheck' $button '^합성 공문 등록 시험')
    Open-Section $window 'nav.records' '업무 기록'
    # 업무 기록 is a single page, so its sub-tab bar (and the '검색·기록·보고' tab item) is hidden. Wait for the view selector instead.
    [void](Wait-ControlById $window 'records.kind' $null '^업무 기록 보기$')
    Open-Section $window 'nav.dashboard' '통합 현황'
    [void](Read-Chat $window '찾은 업무가 없습니다.')

    $script:stage = 'failed AI message, connection test and draft recovery'
    $draft = '업무를 작게 나누면 어떤 장점이 있어?'
    Enter-Text $window (Wait-Control $window '업무 대화 입력' $null) $draft -Keyboard
    Press-Control $window '보내기' $button
    [void](Wait-Control $window '공식 Claude Code CLI를 찾지 못했습니다.' $null)
    Press-Control $window 'AI 연결 설정…' $button
    Press-ControlById $window 'ai.claudeCheck' $button '^Claude Code 연결 확인$'
    [void](Wait-Control $window 'Claude Code를 실행하지 못했습니다\.' $null -Regex)
    if (Get-Window 'Claude 등록 시험') { throw 'The primary Claude connection check opened a registration trial' }
    Save-Window $window '04-signed-out-test-guidance'
    Press-Control $window '작성하던 대화로 돌아가기' $button
    $restored = Read-Control (Wait-Control $window '업무 대화 입력' $null)
    if ($restored.Trim() -ne $draft) { throw 'Connection settings lost the original unsent draft' }

    $script:stage = 'paste two synthetic captures and save the memo'
    Click-Control $window (Wait-ControlById $window 'masthead.quickInput' $button '^[+＋]\s*빠른 입력$')
    $quick = Wait-Window $script:quickCaption
    for ($index = 0; $index -lt $capturePages.Count; $index++) {
        Paste-Capture $quick $capturePages[$index] ($index + 1)
    }
    Enter-Text $quick (Wait-Control $quick '자료 메모' $edit) $captureMemo
    Confirm-Capture $quick
    Click-Control $quick (Wait-Control $quick 'Claude Code로 분석' $button) -VerifyOnly
    Save-Window $quick '06-capture-preview'

    $script:stage = 'submit mixed material with Enter and preserve the source when analysis is unavailable'
    $captureBounds = $quick.Current.BoundingRectangle
    $chatInputName = [System.Windows.Automation.PropertyCondition]::new($automation::NameProperty, '업무 대화 입력')
    $descendants = [System.Windows.Automation.TreeScope]::Descendants
    if ($quick.FindFirst($descendants, $chatInputName)) { throw 'Quick Input unexpectedly starts with chat docked' }
    Enter-Text $quick (Wait-Control $quick '직접 입력할 원문' $edit) $captureText
    [void](Wait-ControlById $quick 'quick.submit' $button '^Claude Code로 등록$')
    [Windows.Forms.SendKeys]::SendWait('{ENTER}')
    [void](Wait-Control $quick '공식 Claude Code CLI를 찾지 못했습니다.' $null)
    Confirm-Capture $quick -Mixed
    $afterEnter = $quick.Current.BoundingRectangle
    if ($afterEnter.Width -ne $captureBounds.Width -or $afterEnter.Height -ne $captureBounds.Height) {
        throw "Saving original text with Enter resized Quick Input: $captureBounds -> $afterEnter"
    }
    if ($quick.FindFirst($descendants, $chatInputName)) { throw 'Saving original text with Enter docked chat' }
    Write-Host "Quick Input Enter saved the original with chat closed and window bounds unchanged in size: $afterEnter"
    Click-Control $quick (Wait-Control $quick 'Claude Code로 분석' $button) -VerifyOnly
    Save-Window $quick '10-capture-mixed-preview'
    Save-Window $quick '07-capture-service-unavailable'
    Press-Control $quick 'AI 연결 설정 열기' $button
    [void](Wait-For 'Quick input closes while connection settings are visible' { -not (Get-Window $script:quickCaption) })
    $window = Wait-Window $script:caption
    [void](Wait-ControlById $window 'ai.claudeCheck' $button '^Claude Code 연결 확인$')
    Press-Control $window '입력하던 일정으로 돌아가기' $button
    $quick = Wait-Window $script:quickCaption
    Confirm-Capture $quick -Mixed
    Save-Window $quick '08-capture-returned-from-settings'
    [Windows.Forms.SendKeys]::SendWait('{ESC}')
    [void](Wait-For 'Quick input closes without deleting the source' { -not (Get-Window $script:quickCaption) })
    $window = Wait-Window $script:caption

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
    Ask-Chat $window '합성 시설점검 업무 목록 보여줘' '합성 시설점검 · 할 일 · 기한 없음'

    $script:stage = 'restart and verify persisted task by a new local query'
    Stop-Application
    Start-Application
    $window = Wait-Window $script:caption
    Press-ControlById $window 'masthead.chat' $button '^AI 대화$'
    Ask-Chat $window '합성 시설점검 찾아줘' '합성 시설점검 · 할 일 · 기한 없음'
    if (Get-Window $script:intro) { throw 'Completed setup unexpectedly reopened after restart' }
    Save-Window $window '03-restarted-local-query'

    $script:stage = 'reopen the failed capture draft from the materials inbox after restart'
    Open-Section $window 'nav.materials' '미처리 자료함' '^미처리 자료함, 1건$'
    $inbox = Wait-Control $window '저장한 자료 목록' $null
    Click-Control $window (Wait-Control $inbox $captureText $listItem)
    Press-Control $window '처리 화면 열기' $button
    $quick = Wait-Window $script:quickCaption
    Confirm-Capture $quick -Mixed
    Save-Window $quick '09-capture-reopened-after-restart'
    $script:stage = 'open capture chat through its explicit button'
    Press-ControlById $quick 'quick.chat' $button '^AI 대화$'
    [void](Wait-For 'Only an explicit click docks the chat input' { $quick.FindFirst($descendants, $chatInputName) })
    Save-Window $quick '11-capture-chat-opened-explicitly'
    Write-Host 'Packaged GUI smoke passed: first setup, local lookup, settings, direct registration, two-page capture and draft recovery.'
} catch {
    Write-Host "Packaged GUI smoke failed during '$script:stage': $_"
    if ($Scenario -ne 'CodexPeriod' -and $script:child -and -not $script:child.HasExited) {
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
