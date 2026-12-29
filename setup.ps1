param([string]$Menu = [Environment]::GetFolderPath('Programs'))
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (-not (Test-Path -LiteralPath '.venv\Scripts\python.exe')) {
    python -m venv .venv
    if ($LASTEXITCODE) { throw 'Install Python 3.12 or newer first' }
}
& .\.venv\Scripts\python.exe -m pip install -e .
if ($LASTEXITCODE) { throw 'Project installation failed' }

$HomePath = Join-Path $env:USERPROFILE '.tossup'
if (-not (Test-Path -LiteralPath "$HomePath\settings.json")) {
    New-Item -ItemType Directory -Force $HomePath | Out-Null
    '{"servers":{},"running":0}' | Set-Content -Encoding ascii "$HomePath\settings.json"
}
.\startup.ps1 -Folder $Menu

# The name and icon on notifications. Windows files those of Python from the Microsoft Store
# under its package, and hides what that Python itself writes to the registry.
$Family = & .\.venv\Scripts\python.exe -c 'import ctypes; n = ctypes.c_uint32(256); b = ctypes.create_unicode_buffer(256); ctypes.windll.kernel32.GetCurrentPackageFamilyName(ctypes.byref(n), b); print(b.value)'
$Id = if ($Family) { "$Family!Tossup" } else { 'Tossup' }
$Key = "HKCU:\Software\Classes\AppUserModelId\$Id"
New-Item -Force $Key | Out-Null
Set-ItemProperty -LiteralPath $Key DisplayName 'Tossup'
Set-ItemProperty -LiteralPath $Key IconUri "$PSScriptRoot\tossup\icon.png"
Write-Host 'Ready. Open Tossup from the Start menu.'
