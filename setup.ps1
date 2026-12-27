$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (-not (Test-Path -LiteralPath '.venv\Scripts\python.exe')) {
    python -m venv .venv
    if ($LASTEXITCODE) { throw 'Install Python 3.12 or newer first' }
}
& .\.venv\Scripts\python.exe -m pip install -e .
if ($LASTEXITCODE) { throw 'Project installation failed' }

