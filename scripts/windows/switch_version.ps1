# Switch Version Script for QMT Bridge
# Usage: .\switch_version.ps1 -Version "v1.0.0"
# This script updates the 'current' symlink/junction to point to the specified version
# and restarts the service.

param (
    [Parameter(Mandatory=$true)]
    [string]$Version
)

$ErrorActionPreference = "Stop"

# Configuration
$BaseDir = "C:\QMT-bridge"
$ReleasesDir = "$BaseDir\releases"
$CurrentDir = "$BaseDir\current"
$ServiceName = "QMTBridge"
$TargetVersionDir = "$ReleasesDir\$Version"

# 1. Validate Target Version
if (-not (Test-Path -Path $TargetVersionDir)) {
    Write-Error "Version directory not found: $TargetVersionDir"
    exit 1
}

Write-Host "Switching to version: $Version"

# 2. Stop Service (if running)
$ServiceStatus = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($ServiceStatus -and $ServiceStatus.Status -eq 'Running') {
    Write-Host "Stopping service $ServiceName..."
    Stop-Service -Name $ServiceName -Force
}

# 3. Update Symlink / Junction
# Remove existing 'current' link/dir if it exists
if (Test-Path -Path $CurrentDir) {
    if ((Get-Item $CurrentDir).Attributes -match "ReparsePoint") {
        # It's a symlink/junction
        cmd /c rmdir "$CurrentDir"
    } else {
        # It's a real directory (backup just in case, or error out)
        Write-Warning "'current' is a real directory, renaming to current_backup..."
        Rename-Item -Path $CurrentDir -NewName "current_backup_$(Get-Date -Format 'yyyyMMddHHmmss')"
    }
}

# Create new Junction
Write-Host "Linking $CurrentDir -> $TargetVersionDir"
cmd /c mklink /J "$CurrentDir" "$TargetVersionDir"

if (-not (Test-Path -Path $CurrentDir)) {
    Write-Error "Failed to create junction. Check permissions."
    exit 1
}

# 4. Restart Service
if ($ServiceStatus) {
    Write-Host "Starting service $ServiceName..."
    Start-Service -Name $ServiceName
    
    # Wait and check health
    Start-Sleep -Seconds 5
    try {
        $Health = Invoke-RestMethod -Uri "http://localhost:8001/health" -ErrorAction Stop
        Write-Host "Service Health: $($Health.status)"
        Write-Host "Successfully switched to $Version"
    } catch {
        Write-Warning "Service started but health check failed. Please check logs."
    }
} else {
    Write-Host "Service was not running. Version switched but service not started."
}
