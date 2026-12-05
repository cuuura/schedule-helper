[CmdletBinding()]
param([switch]$CompileOnly)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if ($env:OS -ne 'Windows_NT' -or $PSVersionTable.PSEdition -ne 'Desktop' -or
    $PSVersionTable.PSVersion -lt [Version]'5.1') {
    throw 'Run this probe using Windows PowerShell 5.1.'
}
if ([Threading.Thread]::CurrentThread.GetApartmentState() -ne [Threading.ApartmentState]::STA) {
    throw 'Run powershell.exe -NoProfile -STA -File .\windows_poc5_overlay.ps1.'
}

if (-not ('ScheduleHelperOverlayProbe' -as [type])) {
    $sourcePath = Join-Path $PSScriptRoot 'WindowsPoC5Overlay.cs'
    $source = [IO.File]::ReadAllText($sourcePath, [Text.Encoding]::UTF8)
    Add-Type -TypeDefinition $source -Language CSharp -ReferencedAssemblies @(
        'System.dll', 'System.Drawing.dll', 'System.Windows.Forms.dll'
    )
}

if ($CompileOnly) {
    Write-Output 'Overlay source compiled. The probe did not open any windows.'
} else {
    [ScheduleHelperOverlayProbe]::Run()
}
