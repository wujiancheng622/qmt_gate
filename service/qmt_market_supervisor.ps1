# Keeps the 8002 research market-data service alive. Small on purpose.
param([string]$ProjectRoot = (Join-Path $PSScriptRoot ".."), [string]$TaskName = "QmtMarketSupervisor")
$ErrorActionPreference = "Continue"
$log = Join-Path $ProjectRoot "logs\market\supervisor.log"
New-Item -ItemType Directory -Force (Split-Path $log) | Out-Null
$mutex = New-Object System.Threading.Mutex($false, "Global\QmtMarketSupervisor")
if (-not $mutex.WaitOne(0)) { exit 0 }
function Log($m) { Add-Content -LiteralPath $log -Value ("[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m) }
function Healthy { try { (Invoke-RestMethod -Uri "http://127.0.0.1:8002/health" -TimeoutSec 5).status -eq "ok" } catch { $false } }
Log "supervisor started pid=$PID"
$fails = 0
while ($true) {
    if (Healthy) { $fails = 0 } else { $fails++ }
    if ($fails -ge 2) {
        $c = Get-NetTCPConnection -LocalPort 8002 -State Listen -ErrorAction SilentlyContinue
        if ($c) { $c.OwningProcess | Sort-Object -Unique | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue } }
        Log "8002 unhealthy; starting"
        Start-Process -WindowStyle Hidden -FilePath powershell.exe -WorkingDirectory $ProjectRoot `
            -ArgumentList "-NoProfile","-ExecutionPolicy","Bypass","-File",(Join-Path $ProjectRoot "run_market.ps1"),"start" `
            -RedirectStandardOutput (Join-Path $ProjectRoot "logs\market\out.log") -RedirectStandardError (Join-Path $ProjectRoot "logs\market\err.log")
        $fails = 0
        Start-Sleep -Seconds 30
    }
    Start-Sleep -Seconds 15
}
