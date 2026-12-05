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
$app = (Get-ChildItem -Path '.\release\ScheduleHelperSample-v*.exe' -File | Select-Object -First 1).FullName
$log = Join-Path $env:RUNNER_TEMP 'signed-out-error.txt'
$probe = Start-Process $app -ArgumentList '--verify-ai-registration' -RedirectStandardError $log -Wait -PassThru
if ($probe.ExitCode -ne 3) { throw "Unexpected signed-out application exit code $($probe.ExitCode)" }
# Inspect the actual Windows executable's inventory using a fixed synthetic input.
$work = New-Item -ItemType Directory -Path (Join-Path $env:RUNNER_TEMP 'claude-isolation-check')
$stdin = Join-Path $work 'input.jsonl'
$stdout = Join-Path $work 'output.jsonl'
$stderr = Join-Path $work 'error.log'
Set-Content -Encoding Ascii (Join-Path $work 'mcp.json') '{"mcpServers":{}}'
Set-Content -Encoding Ascii (Join-Path $work 'settings.json') '{"disableAllHooks":true,"disableClaudeAiConnectors":true,"autoMemoryEnabled":false,"disableWorkflows":true,"claudeMdExcludes":["**"]}'
Set-Content -Encoding Ascii (Join-Path $work 'instructions.txt') 'Return only {"tasks":[]}.'
Set-Content -Encoding Ascii $stdin '{"type":"user","message":{"role":"user","content":[{"type":"text","text":"Synthetic isolation check"}]},"parent_tool_use_id":null}'
$flags = '-p --restricted --safe-mode --tools "" --setting-sources "" --strict-mcp-config --mcp-config mcp.json --disallowedTools "mcp__*" --settings settings.json --system-prompt-file instructions.txt --no-chrome --no-session-persistence --permission-mode dontAsk --permission-prompts none --disable-slash-commands --include-hook-events --max-turns 3 --input-format stream-json --output-format stream-json --verbose'
$env:ENABLE_CLAUDEAI_MCP_SERVERS = 'false'
$env:CLAUDE_CODE_DISABLE_AUTO_MEMORY = '1'
$env:CLAUDE_CODE_DISABLE_WORKFLOWS = '1'
$env:CLAUDE_CODE_DISABLE_ATTACHMENTS = '1'
$env:DISABLE_AUTOUPDATER = '1'
$cli = Start-Process $binary -ArgumentList $flags -WorkingDirectory $work -RedirectStandardInput $stdin -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru
if (-not $cli.WaitForExit(30000)) { $cli.Kill(); throw 'Timed out checking CLI tool inventory' }
$events = @(Get-Content $stdout | Where-Object { $_ } | ForEach-Object { $_ | ConvertFrom-Json })
$init = @($events | Where-Object { $_.type -eq 'system' -and $_.subtype -eq 'init' })
if ($init.Count -ne 1) { throw 'Missing initial CLI inventory' }
foreach ($field in @('tools', 'mcp_servers', 'skills')) {
    if ($null -eq $init[0].PSObject.Properties[$field] -or @($init[0].$field).Count -ne 0) {
        throw "Unexpected CLI inventory for $field"
    }
}
if ($init[0].permissionMode -ne 'dontAsk' -or $init[0].apiKeySource -ne 'none') { throw 'Unexpected session configuration' }
Write-Host "Verified zero tools on the official Windows executable."
Write-Host "Verified official Windows CLI $version and the application subscription check."
exit 0
