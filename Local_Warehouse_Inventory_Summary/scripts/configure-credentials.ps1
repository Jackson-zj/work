$ErrorActionPreference = 'Stop'
$clientId = Read-Host 'Saihe Client ID'
$clientSecret = Read-Host 'Saihe Client Secret' -AsSecureString
$plainSecret = [System.Net.NetworkCredential]::new('', $clientSecret).Password
$projectRoot = Split-Path -Parent $PSScriptRoot
$envPath = Join-Path $projectRoot '.env'
if ($clientId -match "[`r`n]" -or $plainSecret -match "[`r`n]") { throw 'Credentials must be single-line values.' }
@(
  '# Local secrets. Do not commit this file.'
  "SAIHE_CLIENT_ID=$clientId"
  "SAIHE_CLIENT_SECRET=$plainSecret"
) | Set-Content -LiteralPath $envPath -Encoding utf8
$plainSecret = $null
Write-Host "Saihe credentials saved to $envPath"
