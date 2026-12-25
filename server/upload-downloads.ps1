<#
.SYNOPSIS
회원 전용 내려받기 페이지(서버 /download)에 파일을 올린다. 같은 이름은 바꿔 쓴다.

.EXAMPLE
# 안드로이드 APK 두 판 올리기(설치 토큰은 물어봄)
.\server\upload-downloads.ps1 -Server https://schedule.example.com `
  -Path C:\Users\agent\work\mobile-apk\ScheduleHelper-Android.apk, C:\Users\agent\work\mobile-apk\ScheduleHelper-Android-Chorong.apk
#>
param(
    [Parameter(Mandatory = $true)][string]$Server,
    [Parameter(Mandatory = $true)][string[]]$Path,
    # 비우면 환경 변수 SH_SETUP_TOKEN, 그것도 없으면 입력을 받는다(화면에 보이지 않음)
    [string]$Token = $env:SH_SETUP_TOKEN
)
$ErrorActionPreference = 'Stop'
if (-not $Token) {
    $secure = Read-Host -AsSecureString '서버 설치 토큰(SH_SETUP_TOKEN)'
    $Token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
}
foreach ($file in $Path) {
    $item = Get-Item -LiteralPath $file
    if ($item.Name -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]*\.(exe|zip|apk)$') { throw "파일 이름은 영문·숫자·.-_만 쓰고 .exe/.zip/.apk로 끝나야 합니다: $($item.Name)" }
    $uri = "$($Server.TrimEnd('/'))/v1/admin/downloads/$($item.Name)"
    Write-Host "올리는 중: $($item.Name) ($([math]::Round($item.Length / 1MB, 1))MB)"
    $reply = Invoke-RestMethod -Method Put -Uri $uri -InFile $item.FullName -ContentType 'application/octet-stream' `
        -Headers @{ Authorization = "Bearer $Token" }
    Write-Host "  완료: $($reply.bytes) bytes"
}
