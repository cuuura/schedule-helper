[CmdletBinding()]
param(
    [Parameter(Mandatory)] [string]$OutputDirectory,
    [Version]$PackageVersion = [Version]'1.0.0.0',
    [ValidatePattern('^[0-9a-fA-F]{40}$')] [string]$SigningThumbprint,
    [switch]$HelperOnly,
    [string]$PdfReaderExecutable
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$output = [IO.Directory]::CreateDirectory([IO.Path]::GetFullPath($OutputDirectory)).FullName
$temp = New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ('schedule-voice-' + [Guid]::NewGuid().ToString('N')))

function Find-SdkTool([string]$Name) {
    $bin = Join-Path ${env:ProgramFiles(x86)} 'Windows Kits\10\bin'
    $paths = @(Get-ChildItem -LiteralPath $bin -Directory |
        Sort-Object @{Expression = { try { [version]$_.Name } catch { [version]'0.0' } }; Descending = $true} |
        ForEach-Object { Join-Path $_.FullName ('x64\' + $Name) } |
        Where-Object { Test-Path -LiteralPath $_ -PathType Leaf })
    if ($paths.Count -eq 0) { throw "Windows SDK tool not found: $Name" }
    return $paths[0]
}

function New-PackageLogo([string]$Path, [int]$Size) {
    $image = New-Object System.Drawing.Bitmap $Size, $Size
    $drawing = [System.Drawing.Graphics]::FromImage($image)
    $ink = New-Object System.Drawing.SolidBrush ([System.Drawing.Color]::FromArgb(250, 252, 255))
    try {
        $drawing.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
        $drawing.Clear([System.Drawing.Color]::FromArgb(33, 83, 146))
        $unit = [single]($Size / 10.0)
        $drawing.FillEllipse($ink, 4*$unit, 1.5*$unit, 2*$unit, 4.8*$unit)
        $drawing.FillRectangle($ink, 4.7*$unit, 6.0*$unit, 0.6*$unit, 2.3*$unit)
        $drawing.FillRectangle($ink, 3.6*$unit, 8.0*$unit, 2.8*$unit, 0.5*$unit)
        $image.Save($Path, [System.Drawing.Imaging.ImageFormat]::Png)
    } finally {
        $ink.Dispose()
        $drawing.Dispose()
        $image.Dispose()
    }
}

try {
    foreach ($value in @($PackageVersion.Major, $PackageVersion.Minor, $PackageVersion.Build, $PackageVersion.Revision)) {
        if ($value -lt 0 -or $value -gt 65535) { throw 'MSIX versions require four numeric components from 0 to 65535.' }
    }

    $stage = Join-Path $temp.FullName 'package'
    $obj = Join-Path $temp.FullName 'obj\'
    dotnet publish (Join-Path $PSScriptRoot 'ScheduleHelperVoice.csproj') -c Release -r win-x64 --self-contained true `
        --output $stage "-p:BaseIntermediateOutputPath=$obj" "-p:MSBuildProjectExtensionsPath=$obj"
    if ($LASTEXITCODE -ne 0) { throw 'Speech helper compilation failed.' }

    $identity = Start-Process -FilePath (Join-Path $stage 'ScheduleHelperVoice.exe') `
        -ArgumentList '--session 00000000000000000000000000000000' -Wait -PassThru
    if ($identity.ExitCode -ne 2) { throw 'Unpackaged speech helper did not refuse activation.' }

    [xml]$manifest = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'AppxManifest.xml') -Raw
    $manifest.Package.Identity.Version = $PackageVersion.ToString()
    $manifest.Save((Join-Path $stage 'AppxManifest.xml'))
    Add-Type -AssemblyName System.Drawing
    $assets = New-Item -ItemType Directory -Path (Join-Path $stage 'Assets')
    New-PackageLogo (Join-Path $assets.FullName 'StoreLogo.png') 50
    New-PackageLogo (Join-Path $assets.FullName 'Square150x150Logo.png') 150
    New-PackageLogo (Join-Path $assets.FullName 'Square44x44Logo.png') 44

    $msix = Join-Path $output 'ScheduleHelperVoice.msix'
    & (Find-SdkTool 'makeappx.exe') pack /d $stage /p $msix /o
    if ($LASTEXITCODE -ne 0) { throw 'MSIX package validation or creation failed.' }
    if ($SigningThumbprint) {
        & (Find-SdkTool 'signtool.exe') sign /fd SHA256 /sha1 $SigningThumbprint $msix
        if ($LASTEXITCODE -ne 0) { throw 'MSIX signing failed.' }
    }
    if (-not $SigningThumbprint) { Write-Output 'MSIX compiled but is unsigned. Sign it before installing.' }
    if ($HelperOnly) {
        Get-FileHash -Algorithm SHA256 -LiteralPath $msix
        return
    }

    if (-not $PdfReaderExecutable) {
        $pdfOutput = Join-Path $temp.FullName 'pdf'
        & (Join-Path $repo 'windows_pdf\Build-PdfReader.ps1') -OutputDirectory $pdfOutput
        $PdfReaderExecutable = Join-Path $pdfOutput 'ScheduleHelperPdfReader.exe'
    }
    $pdfReader = (Resolve-Path -LiteralPath $PdfReaderExecutable).ProviderPath
    $appSource = Join-Path $repo 'windows_sample'
    $app = Join-Path $output 'ScheduleHelperInstalled.exe'
    $sources = @(Get-ChildItem -LiteralPath $appSource -Filter '*.cs' | ForEach-Object FullName)
    $compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    & $compiler /nologo /warnaserror+ /optimize+ /target:winexe /platform:x64 /codepage:65001 `
        /define:SCHEDULE_HELPER_INSTALLED_VOICE "/win32manifest:$appSource\ScheduleHelperSample.manifest" "/out:$app" `
        /reference:System.dll /reference:System.Core.dll /reference:System.Drawing.dll `
        /reference:System.Windows.Forms.dll /reference:System.Web.Extensions.dll `
        /reference:System.Xml.dll /reference:System.Xml.Linq.dll /reference:System.IO.Compression.dll "/resource:$pdfReader,ScheduleHelperSample.PdfReader.exe" $sources
    if ($LASTEXITCODE -ne 0) { throw 'Installed companion app compilation failed.' }
    $selfTest = Start-Process -FilePath $app -ArgumentList '--self-test' -Wait -PassThru
    if ($selfTest.ExitCode -ne 0) { throw 'Installed companion app self-test failed.' }
    Get-FileHash -Algorithm SHA256 -LiteralPath @($msix, $app)
} finally {
    Remove-Item -LiteralPath $temp.FullName -Recurse -Force
}
