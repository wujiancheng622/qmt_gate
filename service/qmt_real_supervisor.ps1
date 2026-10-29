# Keeps the 8003 real-account gateway alive, hidden (no terminal window). Small on purpose; same idea as the 8002 supervisor.
# It restarts the gateway PROCESS only when /health stops answering (not when QMT or the counter is down: /health still
# answers then). A restart never loses an order: the ledger and counter state are durable (acceptance R02).
param([string]$ProjectRoot = (Join-Path $PSScriptRoot ".."), [string]$TaskName = "QmtRealSupervisor")
$ErrorActionPreference = "Continue"
$log = Join-Path $ProjectRoot "logs\real_rw\supervisor.log"
New-Item -ItemType Directory -Force (Split-Path $log) | Out-Null
$mutex = New-Object System.Threading.Mutex($false, "Global\QmtRealSupervisor")
if (-not $mutex.WaitOne(0)) { exit 0 }
function Log($m) { Add-Content -LiteralPath $log -Value ("[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m) }
function Healthy { try { (Invoke-RestMethod -Uri "http://127.0.0.1:8003/health" -TimeoutSec 5).status -eq "ok" } catch { $false } }
Log "supervisor started pid=$PID"
$fails = 0
while ($true) {
    if (Healthy) { $fails = 0 } else { $fails++ }
    if ($fails -ge 2) {
        $c = Get-NetTCPConnection -LocalPort 8003 -State Listen -ErrorAction SilentlyContinue
        if ($c) { $c.OwningProcess | Sort-Object -Unique | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue } }
        Log "8003 unhealthy; starting"
        Start-Process -WindowStyle Hidden -FilePath pwsh.exe -WorkingDirectory $ProjectRoot `
            -ArgumentList "-NoLogo","-NoProfile","-File",(Join-Path $ProjectRoot "data\real_rw\run_real_rw.ps1"),"start-write" `
            -RedirectStandardOutput (Join-Path $ProjectRoot "logs\real_rw\out.log") -RedirectStandardError (Join-Path $ProjectRoot "logs\real_rw\err.log")
        $fails = 0
        Start-Sleep -Seconds 30
    }
    Start-Sleep -Seconds 15
}
