[CmdletBinding()]
param([Parameter(Mandatory)] [string] $ReleaseDirectory)
$ErrorActionPreference = 'Stop'
$kit = New-Item -Type Directory -Path (Join-Path $env:RUNNER_TEMP ('schedule-voice-kit-' + [Guid]::NewGuid()))
$certificate = New-SelfSignedCertificate -Type CodeSigningCert -Subject 'CN=ScheduleHelper Local Voice' -CertStoreLocation 'Cert:\CurrentUser\My' -KeyExportPolicy NonExportable -HashAlgorithm SHA256 -KeyLength 3072
try {
    & (Join-Path $PSScriptRoot '../windows_voice/Build-WindowsVoice.ps1') -HelperOnly -OutputDirectory $kit.FullName -SigningThumbprint $certificate.Thumbprint
    $package = Join-Path $kit.FullName 'ScheduleHelperVoice.msix'
    $public = Join-Path $kit.FullName 'ScheduleHelperVoice.cer'
    Export-Certificate -Cert $certificate -FilePath $public | Out-Null
    $signature = Get-AuthenticodeSignature -LiteralPath $package
    if ($signature.SignerCertificate.Thumbprint -ne $certificate.Thumbprint) { throw 'MSIX signer mismatch' }

    # Verify the embedded CMS signature without trusting a development publisher on this PC.
    Add-Type -AssemblyName System.Security.Cryptography.Pkcs
    $zip = [IO.Compression.ZipFile]::OpenRead($package)
    try {
        $stream = $zip.GetEntry('AppxSignature.p7x').Open()
        $data = [IO.MemoryStream]::new()
        $stream.CopyTo($data)
        $payload = $data.ToArray()
        if ([Text.Encoding]::ASCII.GetString($payload, 0, 4) -ne 'PKCX') { throw 'Invalid AppX signature header' }
        $cms = [Security.Cryptography.Pkcs.SignedCms]::new()
        $cms.Decode([byte[]]$payload[4..($payload.Length - 1)])
        $cms.CheckSignature($true)
        if ($cms.SignerInfos.Count -ne 1 -or $cms.SignerInfos[0].Certificate.Thumbprint -ne $certificate.Thumbprint) { throw 'CMS signer mismatch' }
    } finally {
        $zip.Dispose()
    }

    $digest = (Get-FileHash -Algorithm SHA256 -LiteralPath $public).Hash
    "$digest  ScheduleHelperVoice.cer" | Set-Content -Encoding ascii (Join-Path $kit.FullName 'CERTIFICATE-SHA256.txt')
    Write-Output "Verified voice package CMS signature. Public certificate SHA-256: $digest"
    Copy-Item (Join-Path $PSScriptRoot '../windows_voice/Install-WindowsVoice.ps1'),(Join-Path $PSScriptRoot '../windows_voice/README.md') $kit.FullName
    $files = @('ScheduleHelperVoice.msix','ScheduleHelperVoice.cer','CERTIFICATE-SHA256.txt','Install-WindowsVoice.ps1','README.md') | ForEach-Object { Join-Path $kit.FullName $_ }
    Compress-Archive -LiteralPath $files -DestinationPath (Join-Path $ReleaseDirectory 'ScheduleHelper-Voice-Signed.zip')
} finally {
    Remove-Item -LiteralPath ("Cert:\CurrentUser\My\" + $certificate.Thumbprint) -DeleteKey
}
