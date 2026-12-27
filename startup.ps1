param(
    [Parameter(Mandatory=$true)][string]$ProfilePath,
    [string]$Folder = [Environment]::GetFolderPath('Startup'),
    [switch]$Remove
)
$ErrorActionPreference = 'Stop'
$HomePath = (Resolve-Path -LiteralPath $ProfilePath).Path
$Python = (Resolve-Path -LiteralPath "$PSScriptRoot\.venv\Scripts\pythonw.exe").Path
$LinkPath = Join-Path (Resolve-Path -LiteralPath $Folder).Path 'Tossup Fresh.lnk'
$Arguments = "-m tossup.cli desktop `"$HomePath`""
$Shell = New-Object -ComObject WScript.Shell
$Shortcut = $Shell.CreateShortcut($LinkPath)
if (Test-Path -LiteralPath $LinkPath) {
    if ($Shortcut.TargetPath -ne $Python -or $Shortcut.Arguments -ne $Arguments) {
        throw 'A different shortcut already uses this name.'
    }
    if ($Remove) { Remove-Item -LiteralPath $LinkPath }
} elseif (-not $Remove) {
    if (-not (Test-Path -LiteralPath "$HomePath\settings.json")) { throw 'Missing profile' }
    $Shortcut.TargetPath = $Python
    $Shortcut.Arguments = $Arguments
    $Shortcut.WorkingDirectory = $PSScriptRoot
    $Shortcut.Save()
    if ($Shell.CreateShortcut($LinkPath).Arguments -ne $Arguments) { throw 'Shortcut verification failed' }
}

