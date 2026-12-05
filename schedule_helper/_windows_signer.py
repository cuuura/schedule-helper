"""Verify an executable's Windows Authenticode trust and exact publisher."""

from pathlib import Path

from ._claude_process import CliProcess

_SCRIPT = """
$ErrorActionPreference='Stop'
$sig = Get-AuthenticodeSignature -LiteralPath $env:SCHEDULE_SIGNED_EXE
if($sig.Status -eq 'Valid' -and $sig.SignerCertificate -and
   $sig.SignerCertificate.GetNameInfo([System.Security.Cryptography.X509Certificates.X509NameType]::SimpleName,$false) -ceq $env:SCHEDULE_SIGNED_PUBLISHER) {
    Write-Output 'VERIFIED'
} else { exit 3 }
"""


def verify_publisher(path, publisher, work, env, deadline):
    root = env.get("SystemRoot")
    if not root:
        return False
    shell = str(Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")
    settings = {**env, "SCHEDULE_SIGNED_EXE": str(path), "SCHEDULE_SIGNED_PUBLISHER": publisher}
    command = [shell, "-NoProfile", "-NonInteractive", "-Command", _SCRIPT]
    with CliProcess(command, shell, work, settings, deadline) as process:
        process.send(None)
        first = process.read()
        return (first is not None and first.strip() == b"VERIFIED" and process.read() is None
                and process.wait() == 0)
