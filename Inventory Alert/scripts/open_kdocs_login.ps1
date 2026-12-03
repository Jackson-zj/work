$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $Python)) {
    throw "Python virtual environment not found: $Python"
}

Push-Location $ProjectRoot
try {
    & $Python -m app.open_kdocs_login
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
