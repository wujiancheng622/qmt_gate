<#
.SYNOPSIS
    Research/backtest market-data service on port 8002 (no account, no orders).
    .\run_market.ps1 start | stop | health
#>
param([Parameter(Position = 0)][string]$Command = "start")
$ErrorActionPreference = "Stop"
$Port = 8002
switch ($Command.ToLower()) {
    "start" {
        $envFile = Join-Path $PSScriptRoot "runtime\service\market.env"
        foreach ($line in Get-Content -LiteralPath $envFile) {
            if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') {
                Set-Item -Path "Env:$($Matches[1])" -Value $Matches[2]
            }
        }
        Set-Location $PSScriptRoot
        uv run qmt-bridge
    }
    "stop" {
        $c = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
        if ($c) { $c.OwningProcess | Sort-Object -Unique | ForEach-Object { Stop-Process -Id $_ -Force } ; Write-Host "stopped" } else { Write-Host "not running" }
    }
    "health" { Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 5 | ConvertTo-Json }
}
