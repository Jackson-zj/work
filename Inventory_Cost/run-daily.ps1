$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$env:PATH = 'D:\anaconda3;C:\Program Files\nodejs;' + $env:PATH
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUTF8 = '1'
Set-Location -LiteralPath $projectRoot
$logDirectory = Join-Path $projectRoot 'logs'
New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null
$logPath = Join-Path $logDirectory 'inventory-cost.log'
$maxLogBytes = 10MB
function Write-TaskLog([string]$line) {
    Write-Host $line
    $lineBytes = [System.Text.Encoding]::UTF8.GetByteCount($line + [Environment]::NewLine)
    if ((Test-Path -LiteralPath $logPath) -and
        ((Get-Item -LiteralPath $logPath).Length + $lineBytes -gt $maxLogBytes)) {
        $oldestLog = Join-Path $logDirectory 'inventory-cost.2.log'
        $previousLog = Join-Path $logDirectory 'inventory-cost.1.log'
        if (Test-Path -LiteralPath $oldestLog) {
            Remove-Item -LiteralPath $oldestLog
        }
        if (Test-Path -LiteralPath $previousLog) {
            Move-Item -LiteralPath $previousLog -Destination $oldestLog
        }
        Move-Item -LiteralPath $logPath -Destination $previousLog
    }
    $line | Out-File -LiteralPath $logPath -Append -Encoding utf8
}
try {
    foreach ($script in @('run.py', 'sync_base.py', 'child_detail.py')) {
        Write-TaskLog "$(Get-Date -Format o) START $script"
        $startInfo = New-Object System.Diagnostics.ProcessStartInfo
        $startInfo.FileName = 'D:\anaconda3\python.exe'
        $startInfo.Arguments = '-u "' + (Join-Path $projectRoot $script) + '"'
        $startInfo.WorkingDirectory = $projectRoot
        $startInfo.UseShellExecute = $false
        $startInfo.CreateNoWindow = $true
        $startInfo.RedirectStandardOutput = $true
        $startInfo.RedirectStandardError = $true
        $startInfo.StandardOutputEncoding = [System.Text.Encoding]::UTF8
        $startInfo.StandardErrorEncoding = [System.Text.Encoding]::UTF8
        $process = New-Object System.Diagnostics.Process
        $process.StartInfo = $startInfo
        try {
            [void]$process.Start()
            $stdout = $process.StandardOutput.ReadLineAsync()
            $stderr = $process.StandardError.ReadLineAsync()
            while ($null -ne $stdout -or $null -ne $stderr) {
                if ($null -ne $stdout -and $stdout.IsCompleted) {
                    $line = $stdout.GetAwaiter().GetResult()
                    if ($null -eq $line) { $stdout = $null }
                    else {
                        Write-TaskLog $line
                        $stdout = $process.StandardOutput.ReadLineAsync()
                    }
                }
                if ($null -ne $stderr -and $stderr.IsCompleted) {
                    $line = $stderr.GetAwaiter().GetResult()
                    if ($null -eq $line) { $stderr = $null }
                    else {
                        Write-TaskLog $line
                        $stderr = $process.StandardError.ReadLineAsync()
                    }
                }
                if (($null -ne $stdout -and -not $stdout.IsCompleted) -or
                    ($null -ne $stderr -and -not $stderr.IsCompleted)) {
                    Start-Sleep -Milliseconds 20
                }
            }
            $process.WaitForExit()
            $exitCode = $process.ExitCode
        } finally {
            $process.Dispose()
        }
        if ($exitCode -ne 0) { throw "$script failed with exit code $exitCode" }
    }
    Write-TaskLog "$(Get-Date -Format o) SUCCESS"
    exit 0
} catch {
    Write-TaskLog "$(Get-Date -Format o) FAILED: $_"
    exit 1
}
