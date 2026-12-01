[CmdletBinding()]
param(
    [string]$ProjectRoot = (Join-Path $PSScriptRoot ".."),
    [string]$TaskName = "QmtGateSupervisor",
    [int]$PollSeconds = 15,
    [int]$RestartDelaySeconds = 10,
    [int]$CircuitBreakerThreshold = 5,
    [int]$CircuitBreakerWindowSeconds = 600,
    [int]$CircuitBreakerCooldownSeconds = 300
)

$ErrorActionPreference = "Stop"

function Ensure-Directory([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) {
        New-Item -ItemType Directory -Path $Path -Force | Out-Null
    }
}

function Write-Json([string]$Path, [hashtable]$Data) {
    $Data | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $Path -Encoding ASCII
}

function Read-ControlState {
    if (-not (Test-Path -LiteralPath $ControlPath)) {
        return @{ enabled = $true }
    }
    try {
        $value = Get-Content -LiteralPath $ControlPath -Raw | ConvertFrom-Json
        return @{ enabled = [bool]$value.enabled }
    } catch {
        return @{ enabled = $true }
    }
}

function Write-Log([string]$Message) {
    $timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Add-Content -LiteralPath $LogPath -Value "[$timestamp] $Message" -Encoding ASCII
}

function Write-State([string]$Status, [object]$ManagedPid, [string]$Reason, [object]$Connected) {
    Write-Json -Path $StatePath -Data @{
        task_name = $TaskName
        supervisor_pid = $PID
        managed_pid = $ManagedPid
        status = $Status
        connected = $Connected
        reason = $Reason
        updated_at = (Get-Date).ToString("s")
    }
}

function Write-Heartbeat([object]$ManagedPid, [string]$Status, [object]$Connected) {
    Write-Json -Path $HeartbeatPath -Data @{
        supervisor_pid = $PID
        managed_pid = $ManagedPid
        status = $Status
        connected = $Connected
        last_alive_at = (Get-Date).ToString("s")
    }
}

function Get-Health {
    try {
        $response = Invoke-RestMethod -Uri "http://127.0.0.1:8001/health" -TimeoutSec 5 -ErrorAction Stop
        return [pscustomobject]@{
            reachable = ($response.status -eq "ok")
            connected = [bool]$response.connected
            detail = "status=$($response.status), connected=$($response.connected)"
        }
    } catch {
        return [pscustomobject]@{ reachable = $false; connected = $false; detail = $_.Exception.Message }
    }
}

function Get-ListenerPid {
    try {
        $listener = Get-NetTCPConnection -LocalPort 8001 -State Listen -ErrorAction Stop |
            Select-Object -First 1
        if ($null -ne $listener) {
            return [int]$listener.OwningProcess
        }
    } catch {
    }
    return $null
}

function Stop-ProcessTree([int]$TargetPid) {
    if ($TargetPid -le 0 -or $null -eq (Get-Process -Id $TargetPid -ErrorAction SilentlyContinue)) {
        return
    }
    & taskkill.exe /PID $TargetPid /T /F *> $null
}

function Start-ManagedProcess {
    $runner = Join-Path $ProjectRoot "run.ps1"
    if (-not (Test-Path -LiteralPath $runner)) {
        throw "Runner not found: $runner"
    }

    $process = Start-Process -FilePath "powershell.exe" `
        -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $runner, "start") `
        -WorkingDirectory $ProjectRoot `
        -WindowStyle Hidden `
        -PassThru
    Write-Log "Managed qmt_gate launcher started. pid=$($process.Id)"
    return $process
}

$ProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).Path
$ServiceRoot = Join-Path $ProjectRoot "runtime\service"
Ensure-Directory $ServiceRoot
$ControlPath = Join-Path $ServiceRoot "service_control.json"
$StatePath = Join-Path $ServiceRoot "service_state.json"
$HeartbeatPath = Join-Path $ServiceRoot "supervisor_heartbeat.json"
$LogPath = Join-Path $ServiceRoot "supervisor.log"

if (-not (Test-Path -LiteralPath $ControlPath)) {
    Write-Json -Path $ControlPath -Data @{ enabled = $true; updated_at = (Get-Date).ToString("s"); updated_by = "supervisor-init" }
}

$mutex = New-Object System.Threading.Mutex($false, "Global\QmtGateSupervisor")
$mutexAcquired = $false
$managedProcess = $null
$crashes = [System.Collections.ArrayList]@()
$lastStatus = ""
$consecutiveHealthFailures = 0
$healthFailureThreshold = 2

try {
    try { $mutexAcquired = $mutex.WaitOne(0, $false) } catch [System.Threading.AbandonedMutexException] { $mutexAcquired = $true }
    if (-not $mutexAcquired) {
        Write-Log "Another supervisor instance is already running."
        exit 0
    }

    Write-Log "Supervisor started. pid=$PID"
    while ($true) {
        try {
            $control = Read-ControlState
            if (-not $control.enabled) {
                if ($null -ne $managedProcess -and -not $managedProcess.HasExited) {
                    Stop-ProcessTree $managedProcess.Id
                }
                $managedProcess = $null
                $consecutiveHealthFailures = 0
                $lastStatus = "disabled"
                Write-State "disabled" $null "Control switch disabled" $false
                Write-Heartbeat $null $lastStatus $false
                Start-Sleep -Seconds $PollSeconds
                continue
            }

            if ($null -ne $managedProcess -and $managedProcess.HasExited) {
                $exitCode = $managedProcess.ExitCode
                $managedProcess = $null
                $consecutiveHealthFailures = 0
                $null = $crashes.Add((Get-Date))
                Write-Log "Managed process exited. exit_code=$exitCode"
            }

            $health = Get-Health
            if ($health.reachable) {
                $consecutiveHealthFailures = 0
                if ($null -eq $managedProcess) {
                    $listenerPid = Get-ListenerPid
                    if ($null -ne $listenerPid) {
                        $managedProcess = Get-Process -Id $listenerPid -ErrorAction SilentlyContinue
                        Write-Log "Adopted healthy listener. pid=$listenerPid"
                    }
                }
                $lastStatus = "running"
                Write-State "running" $(if ($null -ne $managedProcess) { $managedProcess.Id } else { $null }) $health.detail $health.connected
                Write-Heartbeat $(if ($null -ne $managedProcess) { $managedProcess.Id } else { $null }) $lastStatus $health.connected
                Start-Sleep -Seconds $PollSeconds
                continue
            }

            if ($null -ne $managedProcess -and -not $managedProcess.HasExited) {
                $consecutiveHealthFailures++
                if ($consecutiveHealthFailures -lt $healthFailureThreshold) {
                    $detail = "Health probe failed ($consecutiveHealthFailures/$healthFailureThreshold); retrying. error=$($health.detail)"
                    Write-Log $detail
                    $lastStatus = "health_check_retry"
                    Write-State $lastStatus $managedProcess.Id $detail $false
                    Write-Heartbeat $managedProcess.Id $lastStatus $false
                    Start-Sleep -Seconds $PollSeconds
                    continue
                }
            }
            $consecutiveHealthFailures = 0

            $cutoff = (Get-Date).AddSeconds(-$CircuitBreakerWindowSeconds)
            $recent = @($crashes | Where-Object { $_ -gt $cutoff })
            $crashes = [System.Collections.ArrayList]@($recent)
            $null = $crashes.Add((Get-Date))
            if ($crashes.Count -ge $CircuitBreakerThreshold) {
                $message = "Circuit breaker: $($crashes.Count) failed checks within $CircuitBreakerWindowSeconds seconds; waiting $CircuitBreakerCooldownSeconds seconds. Last error: $($health.detail)"
                Write-Log $message
                $lastStatus = "circuit_breaker"
                Write-State $lastStatus $null $message $false
                Write-Heartbeat $null $lastStatus $false
                Start-Sleep -Seconds $CircuitBreakerCooldownSeconds
                $crashes.Clear()
                continue
            }

            if ($null -ne $managedProcess -and -not $managedProcess.HasExited) {
                Write-Log "Health endpoint failed $healthFailureThreshold consecutive checks; restarting managed process. error=$($health.detail)"
                Stop-ProcessTree $managedProcess.Id
                $managedProcess = $null
            }

            $listenerPid = Get-ListenerPid
            if ($null -ne $listenerPid) {
                Write-Log "Port 8001 is owned by pid=$listenerPid but health is unavailable; refusing to kill an unmanaged process."
                $lastStatus = "port_conflict"
                Write-State $lastStatus $listenerPid $health.detail $false
                Write-Heartbeat $listenerPid $lastStatus $false
                Start-Sleep -Seconds $RestartDelaySeconds
                continue
            }

            Write-Log "Health endpoint unavailable; starting qmt_gate after $RestartDelaySeconds seconds. error=$($health.detail)"
            $lastStatus = "waiting_restart"
            Write-State $lastStatus $null $health.detail $false
            Start-Sleep -Seconds $RestartDelaySeconds
            $managedProcess = Start-ManagedProcess
        } catch {
            $message = "Supervisor iteration error: $($_.Exception.Message)"
            Write-Log $message
            $lastStatus = "iteration_error"
            Write-State $lastStatus $null $message $false
        }
        Write-Heartbeat $(if ($null -ne $managedProcess) { $managedProcess.Id } else { $null }) $lastStatus $false
        Start-Sleep -Seconds $PollSeconds
    }
} finally {
    if ($mutexAcquired -and $null -ne $mutex) {
        try { $mutex.ReleaseMutex() } catch {}
    }
    if ($null -ne $mutex) { $mutex.Dispose() }
}
