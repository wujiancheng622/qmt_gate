# Watchdog Script for QMT Bridge & MiniQMT
# Checks if MiniQMT is running and if the Bridge service is healthy
# Restarts Bridge if unhealthy; Logs alerts if MiniQMT is down

$ErrorActionPreference = "Stop"

# Configuration
$MiniQmtProcessName = "XtMiniQmt"
$BridgeServiceUrl = "http://localhost:8001/health"
$LogFile = "C:\QMT-bridge\logs\watchdog.log"
$BridgeServiceName = "QMTBridge"

function Log-Message {
    param([string]$Message)
    $Timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    "$Timestamp - $Message" | Out-File -FilePath $LogFile -Append
}

# 1. Check MiniQMT Process
$MiniQmt = Get-Process -Name $MiniQmtProcessName -ErrorAction SilentlyContinue
if (-not $MiniQmt) {
    Log-Message "CRITICAL: MiniQMT process ($MiniQmtProcessName) is NOT running! Trading APIs will fail."
    # Optional: Trigger alert (email/webhook)
    # Optional: Attempt to start MiniQMT (requires auto-login setup)
} else {
    # Log-Message "INFO: MiniQMT is running."
}

# 2. Check Bridge Service Health
try {
    $Response = Invoke-RestMethod -Uri $BridgeServiceUrl -Method Get -TimeoutSec 5
    if ($Response.status -eq "ok" -and $Response.connected -eq $true) {
        # Log-Message "INFO: Bridge service is healthy and connected to QMT."
    } elseif ($Response.status -eq "ok" -and $Response.connected -eq $false) {
        Log-Message "WARNING: Bridge service is running but NOT connected to QMT. Attempting restart..."
        Restart-Service -Name $BridgeServiceName
    }
} catch {
    Log-Message "ERROR: Bridge service is unreachable or returned error. Attempting restart..."
    Restart-Service -Name $BridgeServiceName -ErrorAction SilentlyContinue
}
