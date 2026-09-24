[CmdletBinding()]
param(
    [string]$ProjectRoot = (Join-Path $PSScriptRoot ".."),
    [string]$TaskName = "QmtGateSupervisor",
    [int]$PeriodicMinutes = 5,
    [int]$PeriodicDurationDays = 9999
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).Path
$ServiceRoot = Join-Path $ProjectRoot "runtime\service"
New-Item -ItemType Directory -Path $ServiceRoot -Force | Out-Null

$controlPath = Join-Path $ServiceRoot "service_control.json"
if (-not (Test-Path -LiteralPath $controlPath)) {
    @{ enabled = $true; updated_at = (Get-Date).ToString("s"); updated_by = "install-script" } |
        ConvertTo-Json | Set-Content -LiteralPath $controlPath -Encoding ASCII
}

$supervisor = Join-Path $PSScriptRoot "qmt_gate_supervisor.ps1"
$launcher = Join-Path $PSScriptRoot "launch_qmt_gate_supervisor.vbs"
if (-not (Test-Path -LiteralPath $supervisor) -or -not (Test-Path -LiteralPath $launcher)) {
    throw "qmt_gate supervisor files are missing."
}

$arguments = "`"$launcher`" `"$supervisor`" `"$ProjectRoot`" `"$TaskName`""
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
$settings.ExecutionTimeLimit = "PT0S"
$currentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $currentUser -LogonType Interactive -RunLevel Highest

$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($null -ne $existing) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false | Out-Null
}
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers -Principal $principal -Settings $settings `
    -Description "Supervises qmt_gate: boot, logon, periodic watchdog, and process recovery." -Force | Out-Null
Enable-ScheduledTask -TaskName $TaskName | Out-Null
Start-ScheduledTask -TaskName $TaskName
Write-Host "Scheduled task installed and started: $TaskName"

# qmt_gate depends on the Redis RPC bridge hosted in this WSL distribution.
# Install the warmup task together so a fresh Windows restart restores the full chain.
& (Join-Path $PSScriptRoot "install_wsl_redis_warmup.ps1") -ProjectRoot $ProjectRoot
