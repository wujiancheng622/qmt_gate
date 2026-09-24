[CmdletBinding()]
param(
    [string]$ProjectRoot = (Join-Path $PSScriptRoot ".."),
    [string]$Distribution = "Ubuntu-24.04",
    [string]$ServiceName = "redis-server"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).Path
$ServiceRoot = Join-Path $ProjectRoot "runtime\service"
New-Item -ItemType Directory -Path $ServiceRoot -Force | Out-Null
$LogPath = Join-Path $ServiceRoot "wsl_redis_warmup.log"

function Write-Log([string]$Message) {
    $timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Add-Content -LiteralPath $LogPath -Value "[$timestamp] $Message" -Encoding ASCII
}

try {
    # Invoking wsl.exe starts the distribution when it is stopped.  systemd then
    # owns Redis after this command returns, including its own service restart policy.
    # The default WSL user is not allowed to control a systemd unit without a
    # password.  WSL's explicit root user switch keeps this boot task noninteractive.
    & wsl.exe -d $Distribution -u root -- systemctl start $ServiceName
    if ($LASTEXITCODE -ne 0) {
        throw "systemctl start $ServiceName returned exit code $LASTEXITCODE"
    }

    & wsl.exe -d $Distribution -u root -- systemctl is-active --quiet $ServiceName
    if ($LASTEXITCODE -ne 0) {
        throw "$ServiceName is not active after startup (exit code $LASTEXITCODE)"
    }

    Write-Log "Redis is active in $Distribution."
    exit 0
} catch {
    Write-Log "Redis warmup failed: $($_.Exception.Message)"
    exit 1
}
