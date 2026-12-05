[CmdletBinding()]
param([Parameter(Mandatory)] [string]$OutputDirectory)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$output = [IO.Directory]::CreateDirectory([IO.Path]::GetFullPath($OutputDirectory)).FullName
$temp = Join-Path ([IO.Path]::GetTempPath()) ('schedule-pdf-build-' + [Guid]::NewGuid().ToString('N'))
$intermediate = Join-Path $temp 'obj/'
try {
    dotnet publish (Join-Path $PSScriptRoot 'ScheduleHelperPdfReader.csproj') -c Release -r win-x64 --self-contained true `
        --output $output "-p:BaseIntermediateOutputPath=$intermediate" "-p:MSBuildProjectExtensionsPath=$intermediate" `
        "-p:BaseOutputPath=$temp/bin/"
    if ($LASTEXITCODE -ne 0) { throw 'PDF reader compilation failed.' }
    $reader = Join-Path $output 'ScheduleHelperPdfReader.exe'
    if (-not (Test-Path -LiteralPath $reader -PathType Leaf)) { throw 'PDF reader executable was not created.' }
} finally {
    if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp -Recurse -Force }
}
