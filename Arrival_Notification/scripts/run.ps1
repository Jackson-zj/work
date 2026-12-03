$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
& "$ProjectRoot\.venv\Scripts\python.exe" -m arrival_notification.cli run --project-dir $ProjectRoot
exit $LASTEXITCODE
