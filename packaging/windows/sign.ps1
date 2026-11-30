# Authenticode-sign files when a code-signing certificate is configured; otherwise do nothing.
#
#   pwsh packaging/windows/sign.ps1 dist\gusset\Gusset.exe dist\gusset\gusset-cli.exe
#
# The certificate comes from CI secrets: WINDOWS_CERT_PFX_BASE64 (a .pfx, base64) and
# WINDOWS_CERT_PASSWORD. Without them the build is unsigned, which is the default: Windows
# SmartScreen then warns on first run ("Windows protected your PC"; More info, Run anyway).
# WINDOWS_SIGN_TIMESTAMP_URL overrides the RFC 3161 timestamp server.
param([Parameter(ValueFromRemainingArguments = $true)][string[]] $Files)
$ErrorActionPreference = "Stop"
if (-not $env:WINDOWS_CERT_PFX_BASE64) {
    Write-Host "sign: no certificate configured (WINDOWS_CERT_PFX_BASE64); leaving $($Files.Count) file(s) unsigned"
    exit 0
}
$pfx = Join-Path $env:RUNNER_TEMP "gusset-signing.pfx"
[IO.File]::WriteAllBytes($pfx, [Convert]::FromBase64String($env:WINDOWS_CERT_PFX_BASE64))
try {
    $signtool = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\signtool.exe" |
        Sort-Object FullName -Descending | Select-Object -First 1
    if (-not $signtool) { throw "signtool.exe not found (Windows SDK)" }
    $ts = if ($env:WINDOWS_SIGN_TIMESTAMP_URL) { $env:WINDOWS_SIGN_TIMESTAMP_URL } else { "http://timestamp.digicert.com" }
    foreach ($f in $Files) {
        & $signtool.FullName sign /fd SHA256 /f $pfx /p $env:WINDOWS_CERT_PASSWORD /tr $ts /td SHA256 /d "Gusset" $f
        if ($LASTEXITCODE -ne 0) { throw "signtool failed on $f" }
        Write-Host "sign: signed $f"
    }
} finally {
    Remove-Item $pfx -Force -ErrorAction SilentlyContinue
}
