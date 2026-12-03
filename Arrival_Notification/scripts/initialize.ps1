$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
if (-not (Test-Path "$ProjectRoot\.venv")) { python -m venv "$ProjectRoot\.venv" }
& "$ProjectRoot\.venv\Scripts\python.exe" -m pip install -e "$ProjectRoot[test]"
if (-not (Test-Path "$ProjectRoot\.env")) { Copy-Item "$ProjectRoot\.env.example" "$ProjectRoot\.env" }
if (-not (Test-Path "$ProjectRoot\config.yaml")) { Copy-Item "$ProjectRoot\config.example.yaml" "$ProjectRoot\config.yaml" }
& "$ProjectRoot\.venv\Scripts\python.exe" -m arrival_notification.cli init --project-dir $ProjectRoot
exit $LASTEXITCODE
