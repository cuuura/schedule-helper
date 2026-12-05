[CmdletBinding()]
param([string]$OfficialExecutable)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$temporary = New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ('codex-status-' + [Guid]::NewGuid().ToString('N')))
try {
    $sources = @(Get-ChildItem (Join-Path $root 'windows_sample\*.cs') | ForEach-Object FullName)
    $compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    $test = Join-Path $temporary.FullName 'CodexStatusSmoke.exe'
    & $compiler /nologo /warnaserror+ /main:CodexStatusSmoke /platform:x64 /codepage:65001 "/out:$test" `
        /reference:System.dll /reference:System.Core.dll /reference:System.Drawing.dll `
        /reference:System.Windows.Forms.dll /reference:System.Web.Extensions.dll `
        /reference:System.Xml.dll /reference:System.Xml.Linq.dll /reference:System.IO.Compression.dll `
        (Join-Path $PSScriptRoot 'CodexStatusSmoke.cs') $sources
    if ($LASTEXITCODE -ne 0) { throw 'Codex status smoke compilation failed.' }
    if ($OfficialExecutable) {
        & $test --run (Resolve-Path -LiteralPath $OfficialExecutable).ProviderPath
    } else {
        & $test --run
    }
    if ($LASTEXITCODE -ne 0) { throw 'Codex status smoke failed.' }
} finally {
    Remove-Item -LiteralPath $temporary.FullName -Recurse -Force
}
