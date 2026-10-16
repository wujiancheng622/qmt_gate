<#
.SYNOPSIS
    QMT 数据桥接服务 - Windows PowerShell 启动脚本

.DESCRIPTION
    用法: .\run.ps1 <命令名>
    示例: .\run.ps1 start          # 启动服务 (连接真实QMT)
          .\run.ps1 health         # 检查服务状态
          .\run.ps1 stop           # 停止服务

    注意: 首次运行可能需要执行 Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
#>

param(
    [Parameter(Position = 0)]
    [string]$Command = "help"
)

$ErrorActionPreference = "Stop"

# QMT Bridge 默认端口, 默认为 8001
$Port = 8001

switch ($Command.ToLower()) {

    "help" {
        Write-Host ""
        Write-Host "QMT 数据桥接服务 - 命令列表" -ForegroundColor Cyan
        Write-Host ""
        Write-Host "用法: .\run.ps1 <命令>" -ForegroundColor Yellow
        Write-Host ""
        Write-Host "服务管理:" -ForegroundColor Cyan
        Write-Host "  start           启动服务 (连接真实 QMT 终端)"
        Write-Host "  stop            停止运行中的服务"
        Write-Host "  restart         重启服务"
        Write-Host "  health          检查服务健康状态"
        Write-Host ""
        Write-Host "环境管理:" -ForegroundColor Cyan
        Write-Host "  install         安装依赖 (含 server extras)"
        Write-Host "  install-dev     安装开发依赖"
        Write-Host ""
        Write-Host "诊断:" -ForegroundColor Cyan
        Write-Host "  logs            查看最近日志 (实时跟踪)"
        Write-Host "  status          查看服务进程状态"
        Write-Host ""
    }

    # ============ 服务管理 ============
    "start" {
        Write-Host "Starting QMT Bridge service on port $Port..." -ForegroundColor Green
        # Optional local backend selection (KEY=VALUE per line, not in git).
        # Process variables win over .env, which python-dotenv never overrides.
        $backendEnv = Join-Path $PSScriptRoot "runtime\service\backend.env"
        if (Test-Path -LiteralPath $backendEnv) {
            foreach ($line in Get-Content -LiteralPath $backendEnv) {
                if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') {
                    Set-Item -Path "Env:$($Matches[1])" -Value $Matches[2]
                }
            }
            Write-Host "  Backend settings loaded from $backendEnv" -ForegroundColor DarkGray
        }
        uv run qmt-bridge
    }

    "stop" {
        Write-Host "Stopping QMT Bridge service..." -ForegroundColor Yellow
        $conns = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
        if ($conns) {
            $pids = $conns.OwningProcess | Sort-Object -Unique
            foreach ($procId in $pids) {
                $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
                if ($proc) {
                    Write-Host "  Killing PID $procId ($($proc.ProcessName))" -ForegroundColor DarkGray
                    Stop-Process -Id $procId -Force
                }
            }
            Write-Host "Service stopped." -ForegroundColor Green
        } else {
            Write-Host "  No process listening on port $Port." -ForegroundColor DarkGray
        }
    }

    "restart" {
        Write-Host "Restarting QMT Bridge service..." -ForegroundColor Yellow
        & $PSCommandPath stop
        Start-Sleep -Seconds 2
        & $PSCommandPath start
    }

    # ============ 健康检查 ============
    "health" {
        Write-Host "Checking QMT Bridge health..." -ForegroundColor Cyan
        try {
            $response = Invoke-RestMethod -Uri "http://localhost:$Port/health" -TimeoutSec 5
            Write-Host "  Status:   $($response.status)" -ForegroundColor Green
            Write-Host "  Connected: $($response.connected)" -ForegroundColor $(if ($response.connected) { 'Green' } else { 'Yellow' })
        } catch {
            Write-Host "  Service is NOT running on port $Port" -ForegroundColor Red
            Write-Host "  Start with: .\run.ps1 start" -ForegroundColor DarkGray
        }
    }

    # ============ 环境管理 ============
    "install" {
        Write-Host "Installing dependencies (with server extras)..." -ForegroundColor Green
        uv sync
        uv pip install -e ".[server]"
        Write-Host "Dependencies installed." -ForegroundColor Green
    }

    "install-dev" {
        Write-Host "Installing development dependencies..." -ForegroundColor Green
        uv sync
        uv pip install -e ".[server]"
        uv pip install pytest ruff mypy
        Write-Host "Dev dependencies installed." -ForegroundColor Green
    }

    # ============ 诊断 日志查看 ============
    "logs" {
        $logFile = "logs/service.log"
        if (Test-Path $logFile) {
            Write-Host "Tailing $logFile (Ctrl+C to stop)..." -ForegroundColor Cyan
            Get-Content $logFile -Wait -Tail 50
        } else {
            Write-Host "  Log file not found: $logFile" -ForegroundColor Yellow
            Write-Host "  Logs are created when the service runs with LOG_TO_FILE=True" -ForegroundColor DarkGray
        }
    }

    "status" {
        Write-Host "QMT Bridge Service Status" -ForegroundColor Cyan
        Write-Host ""
        $conns = Get-NetTCPConnection -LocalPort $Port -ErrorAction SilentlyContinue
        if ($conns) {
            $procId = ($conns | Select-Object -First 1).OwningProcess
            $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
            Write-Host "  Running: YES" -ForegroundColor Green
            Write-Host "  PID:     $procId"
            Write-Host "  Process: $($proc.ProcessName)"
            Write-Host "  Port:    $Port"
        } else {
            Write-Host "  Running: NO" -ForegroundColor Red
        }
        Write-Host ""
        Write-Host "  .env file:    $(if (Test-Path .env) { 'EXISTS' } else { 'MISSING' })"
        Write-Host "  xtquant:      $(if (Test-Path 'xtquant_250516/xtquant/xtdata.py') { 'FOUND' } else { 'NOT FOUND' })"
        Write-Host "  uv.lock:      $(if (Test-Path 'uv.lock') { 'EXISTS' } else { 'MISSING' })"
    }

    default {
        Write-Host "Unknown command: $Command" -ForegroundColor Red
        Write-Host "Run .\run.ps1 help for available commands" -ForegroundColor Yellow
    }
}
