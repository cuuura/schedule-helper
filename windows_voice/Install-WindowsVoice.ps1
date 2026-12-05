[CmdletBinding()]
param(
    [Parameter(Mandatory)] [string]$PackagePath,
    [string]$CompanionApp
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$package = (Resolve-Path -LiteralPath $PackagePath).ProviderPath
if ($CompanionApp) { $source = (Resolve-Path -LiteralPath $CompanionApp).ProviderPath }
$signature = Get-AuthenticodeSignature -LiteralPath $package
if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -ne 'CN=ScheduleHelper Local Voice') {
    throw 'The helper package must be signed by the trusted ScheduleHelper Local Voice certificate.'
}

Add-AppxPackage -Path $package
$installed = Get-AppxPackage -Name 'ScheduleHelper.VoiceHelper'
if (-not $installed) { throw 'The voice helper package is not registered for this user.' }
Write-Output "Voice helper package: $($installed.PackageFullName)"
if ($CompanionApp) {
    $folder = [IO.Directory]::CreateDirectory((Join-Path $env:LOCALAPPDATA 'Programs\ScheduleHelperVoiceSample')).FullName
    $destination = Join-Path $folder 'ScheduleHelperSample.exe'
    Copy-Item -LiteralPath $source -Destination $destination -Force
    Write-Output "Installed legacy companion: $destination"
}
