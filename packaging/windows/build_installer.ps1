# Build the Windows installer from dist\gusset (packaging/build.py) with Inno Setup 6.
#   pwsh packaging/windows/build_installer.ps1
$ErrorActionPreference = "Stop"
$root = (Resolve-Path "$PSScriptRoot\..\..").Path
$version = (Select-String -Path "$root\src\gusset\__init__.py" -Pattern '^__version__ = "(.+)"').Matches[0].Groups[1].Value
$iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe", "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 (ISCC.exe) not found; choco install innosetup" }
& pwsh "$PSScriptRoot\sign.ps1" "$root\dist\gusset\Gusset.exe" "$root\dist\gusset\gusset-cli.exe"
if ($LASTEXITCODE -ne 0) { throw "signing the executables failed" }
& $iscc "/DAppVersion=$version" "/DSourceDir=$root\dist\gusset" "/DOutputDir=$root\dist" "$PSScriptRoot\gusset.iss"
if ($LASTEXITCODE -ne 0) { throw "ISCC failed" }
$setup = "$root\dist\Gusset-$version-windows-x64-setup.exe"
& pwsh "$PSScriptRoot\sign.ps1" $setup
if ($LASTEXITCODE -ne 0) { throw "signing the installer failed" }
Write-Host "installer: $setup ($([math]::Round((Get-Item $setup).Length / 1MB, 1)) MB)"
