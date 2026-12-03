param(
    [string]$LogFile,
    [long]$MaxLogBytes = 10MB,
    [int]$MaxArchivedLogs = 5,
    [string]$SyncScriptPath
)

$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)
[Console]::InputEncoding = $utf8
[Console]::OutputEncoding = $utf8
$OutputEncoding = $utf8
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot

if (-not $LogFile) { $LogFile = Join-Path $projectRoot 'logs\inventory-sync.log' }
if (-not $SyncScriptPath) { $SyncScriptPath = Join-Path $projectRoot 'scripts\sync-inventory.mjs' }
if ($MaxLogBytes -lt 1) { throw 'MaxLogBytes 必须大于 0' }
if ($MaxArchivedLogs -lt 1) { throw 'MaxArchivedLogs 必须大于 0' }

$logDirectory = Split-Path -Parent $LogFile
New-Item -ItemType Directory -Force -Path $logDirectory | Out-Null

function Get-BeijingTimestamp {
    $timeZone = [System.TimeZoneInfo]::FindSystemTimeZoneById('China Standard Time')
    $beijingTime = [System.TimeZoneInfo]::ConvertTimeFromUtc([DateTime]::UtcNow, $timeZone)
    return $beijingTime.ToString('yyyy-MM-dd HH:mm:ss')
}

function Write-ExecutionLog {
    param(
        [ValidateSet('INFO', 'SUCCESS', 'ERROR')][string]$Level,
        [string]$Message
    )
    $line = "[$(Get-BeijingTimestamp) Asia/Shanghai] [$Level] $Message"
    Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8
    Write-Output $line
}

function Rotate-ExecutionLog {
    if (-not (Test-Path -LiteralPath $LogFile)) { return }
    if ((Get-Item -LiteralPath $LogFile).Length -lt $MaxLogBytes) { return }

    for ($index = $MaxArchivedLogs; $index -ge 1; $index--) {
        $destination = "$LogFile.$index"
        if ($index -eq $MaxArchivedLogs -and (Test-Path -LiteralPath $destination)) {
            Remove-Item -LiteralPath $destination -Force
        }
        $source = if ($index -eq 1) { $LogFile } else { "$LogFile.$($index - 1)" }
        if (Test-Path -LiteralPath $source) {
            Move-Item -LiteralPath $source -Destination $destination -Force
        }
    }
}

Rotate-ExecutionLog
$startedAt = [DateTime]::UtcNow
Write-ExecutionLog -Level INFO -Message "Task started; script=$SyncScriptPath"

$output = @()
$exitCode = 1
try {
    $previousErrorActionPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $output = @(& node $SyncScriptPath 2>&1)
    $exitCode = if ($null -eq $LASTEXITCODE) { 1 } else { [int]$LASTEXITCODE }
    $ErrorActionPreference = $previousErrorActionPreference

    $outputLevel = if ($exitCode -eq 0) { 'INFO' } else { 'ERROR' }
    foreach ($item in $output) {
        $message = ([string]$item).Trim()
        if ($message) { Write-ExecutionLog -Level $outputLevel -Message $message }
    }

    if ($exitCode -eq 0) {
        $resultLine = $output | ForEach-Object { [string]$_ } | Where-Object { $_.Trim().StartsWith('{') } | Select-Object -Last 1
        if ($resultLine) {
            try {
                $result = $resultLine | ConvertFrom-Json
                Write-ExecutionLog -Level INFO -Message "Mapping rows=$($result.mappingRows); inventory rows=$($result.inventoryRows); target rows=$($result.desiredRecords)"
                for ($index = 0; $index -lt $result.shards.Count; $index++) {
                    $shard = $result.shards[$index]
                    Write-ExecutionLog -Level INFO -Message "Shard $($index + 1): scanned=$($shard.scanned); target=$($shard.records); created=$($shard.created); updated=$($shard.updated); unchanged=$($shard.unchanged); deleted=$($shard.deleted)"
                }
            } catch {
                Write-ExecutionLog -Level INFO -Message 'Summary JSON could not be parsed; raw output was preserved'
            }
        }
    }
} catch {
    $exitCode = 1
    Write-ExecutionLog -Level ERROR -Message $_.Exception.Message
}

$elapsed = ([DateTime]::UtcNow - $startedAt).TotalSeconds.ToString('0.00', [System.Globalization.CultureInfo]::InvariantCulture)
if ($exitCode -eq 0) {
    Write-ExecutionLog -Level SUCCESS -Message "Task completed; duration=$elapsed`s; exitCode=0"
} else {
    Write-ExecutionLog -Level ERROR -Message "Task failed; duration=$elapsed`s; exitCode=$exitCode"
}

exit $exitCode
