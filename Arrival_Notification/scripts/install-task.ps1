param([string]$TaskName = 'Arrival Notification', [string]$At = '09:00')
$ErrorActionPreference = 'Stop'
$RunScript = Join-Path $PSScriptRoot 'run.ps1'
$Action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$RunScript`""
$Trigger = New-ScheduledTaskTrigger -Daily -At $At
Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Force | Out-Null
Write-Output "Scheduled task '$TaskName' installed for $At."
