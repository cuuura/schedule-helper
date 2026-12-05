# Probe the official CLI on a fresh Windows runner without signing in.
$ErrorActionPreference = 'Stop'
$version = '2.1.332'
$expectedHash = 'e6652f9170a07df45f1db3e0520f1df0f7b385181ff74f70f49398a67b5fd320'
$folder = Join-Path $env:USERPROFILE '.local\bin'
New-Item -ItemType Directory -Path $folder -Force | Out-Null
$binary = Join-Path $folder 'claude.exe'
if (Test-Path $binary) { throw 'Runner already has a Claude Code installation' }
$url = "https://downloads.claude.ai/claude-code-releases/$version/win32-x64/claude.exe"
curl.exe --fail --silent --show-error --location --retry 3 --output $binary $url
if ($LASTEXITCODE -ne 0) { throw 'Official Windows CLI download failed' }
if ((Get-FileHash $binary -Algorithm SHA256).Hash -ne $expectedHash) { throw 'Unexpected Windows CLI hash' }
$actualVersion = & $binary --version
if ($LASTEXITCODE -ne 0 -or $actualVersion -notmatch [regex]::Escape($version)) { throw 'Unexpected CLI version' }
$helpText = (& $binary --help) -join "`n"
foreach ($flag in @('--tools', '--strict-mcp-config', '--setting-sources', '--no-session-persistence', '--input-format', '--output-format')) {
    if (-not $helpText.Contains($flag)) { throw "Missing CLI option $flag" }
}
$auth = (& $binary auth status --json) | ConvertFrom-Json
if ($null -eq $auth -or $auth.loggedIn -ne $false) { throw 'Expected an unauthenticated runner' }
$app = (Get-ChildItem -Path '.\release\*.exe' -File | Select-Object -First 1).FullName
$log = Join-Path $env:RUNNER_TEMP 'signed-out-error.txt'
$probe = Start-Process $app -ArgumentList '--verify-ai-registration' -RedirectStandardError $log -Wait -PassThru
if ($probe.ExitCode -ne 3) { throw "Unexpected signed-out application exit code $($probe.ExitCode)" }
Write-Host "Verified official Windows CLI $version and the application subscription check."
exit 0
