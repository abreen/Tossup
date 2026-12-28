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
Write-Host 'Ready. Open Tossup from the Start menu.'
