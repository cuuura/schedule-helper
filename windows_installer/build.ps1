param([string]$CompanionPath,[string]$ReleaseFolder,[string]$Version)
$ErrorActionPreference = 'Stop'
$compiler = Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'
if (-not (Test-Path $compiler)) { $compiler = (Get-Command ISCC.exe -ErrorAction Stop).Source }
& $compiler "/DProductVersion=$Version" "/DCompanionPath=$CompanionPath" "/O$ReleaseFolder" (Join-Path $PSScriptRoot 'ScheduleHelper.iss')
if ($LASTEXITCODE -ne 0) { throw 'Setup compilation failed' }
$setup = Join-Path $ReleaseFolder 'ScheduleHelperSetup.exe'
$destination = Join-Path $env:RUNNER_TEMP 'schedule-installed-smoke'
foreach ($attempt in 1..2) {
    $install = Start-Process $setup -ArgumentList @('/VERYSILENT','/NORESTART','/SUPPRESSMSGBOXES',"/DIR=`"$destination`"") -Wait -PassThru
    if ($install.ExitCode -ne 0) { throw 'Per-user install or update failed' }
    $check = Start-Process (Join-Path $destination 'ScheduleHelper.exe') -ArgumentList '--self-test' -Wait -PassThru
    if ($check.ExitCode -ne 0) { throw 'Installed app self-test failed' }
}
