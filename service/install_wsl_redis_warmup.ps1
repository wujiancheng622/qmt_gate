[CmdletBinding()]
param(
    [string]$ProjectRoot = (Join-Path $PSScriptRoot ".."),
    [string]$TaskName = "QmtRedisWarmup",
    [string]$Distribution = "Ubuntu-24.04",
    [int]$PeriodicMinutes = 5,
    [int]$PeriodicDurationDays = 9999
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).Path
$runner = Join-Path $PSScriptRoot "wsl_redis_warmup.ps1"
$launcher = Join-Path $PSScriptRoot "launch_wsl_redis_warmup.vbs"
if (-not (Test-Path -LiteralPath $runner) -or -not (Test-Path -LiteralPath $launcher)) {
    throw "Redis warmup runner or hidden launcher not found."
}

$arguments = "`"$launcher`" `"$runner`" `"$ProjectRoot`" `"$Distribution`""
$action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\wscript.exe" -Argument $arguments -WorkingDirectory $ProjectRoot
$periodic = New-ScheduledTaskTrigger -Once -At (Get-Date) `
    -RepetitionInterval (New-TimeSpan -Minutes $PeriodicMinutes) `
    -RepetitionDuration (New-TimeSpan -Days $PeriodicDurationDays)
$triggers = @(
    (New-ScheduledTaskTrigger -AtStartup),
    (New-ScheduledTaskTrigger -AtLogOn),
    $periodic
)
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew
$settings.ExecutionTimeLimit = "PT5M"
$currentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $currentUser -LogonType Interactive -RunLevel Highest

$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($null -ne $existing) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false | Out-Null
}
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers -Principal $principal -Settings $settings `
    -Description "Starts WSL $Distribution and verifies redis-server for the QMT gateway." -Force | Out-Null
Enable-ScheduledTask -TaskName $TaskName | Out-Null
Start-ScheduledTask -TaskName $TaskName
Write-Host "Scheduled task installed and started: $TaskName"
