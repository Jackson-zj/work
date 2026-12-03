param([switch]$DryRun)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$nodePath = 'C:\Users\admin\.cache\codex-runtimes\codex-primary-runtime\dependencies\node\bin\node.exe'
$extra = @()
if ($DryRun) { $extra += '--dry-run' }
& $nodePath (Join-Path $PSScriptRoot 'check-allocation.mjs') @extra
exit $LASTEXITCODE
