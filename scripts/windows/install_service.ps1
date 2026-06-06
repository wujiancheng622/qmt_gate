# 1. Download and use NSSM (Non-Sucking Service Manager) if available, or use nssm.exe directly if placed in scripts folder
# Assuming nssm.exe is available or we use sc.exe with care. 
# However, New-Service with Python script often fails because of stdout buffering or interactive shell requirements.
# The most robust way for Python scripts is NSSM.
# Here we fallback to a simpler approach: wrapping in a bat file or using pythonw.exe if GUI not needed, 
# but QMT might need GUI context even if bridged. 
# Actually, since we need to set PYTHONPATH and Working Directory, pure New-Service is insufficient.

# Let's create a wrapper .bat file to handle environment and path
$WrapperScript = "C:\QMT-bridge\current\start_service.bat"
$BatContent = @"
@echo off
set PYTHONPATH=C:\QMT-bridge\current\src
set MINI_QMT_PATH=C:\国金证券QMT交易端\userdata_mini
set ACCOUNT_ID=8884542315
set TRADING_ENABLED=False
set PORT=8001
cd C:\QMT-bridge\current\src\qmt_bridge
C:\Users\zhang\miniconda3\python.exe main.py > C:\QMT-bridge\logs\service.log 2>&1
"@
Set-Content -Path $WrapperScript -Value $BatContent

$ServiceName = "QMTBridge"
# Use cmd /c to execute the bat file. Note: This creates a process tree.
# For production, NSSM is highly recommended. 
# Here we use New-Service with cmd /c, but it might timeout if it doesn't signal "started".
# Python scripts don't signal SCM.
# So we REALLY need NSSM. 
# Plan B: Use a background job runner or just let the user run it via Task Scheduler if NSSM is missing.
# Let's try to use sc create with binPath pointing to cmd /c (warning: service might report failure but keep running)

# BETTER APPROACH WITHOUT NSSM: Windows Task Scheduler "On Startup"
# Services are hard for raw Python.
Write-Host "Creating Scheduled Task instead of Service for stability without NSSM..."
$TaskName = "QMTBridgeTask"
$Action = New-ScheduledTaskAction -Execute "C:\QMT-bridge\current\start_service.bat"
$Trigger = New-ScheduledTaskTrigger -AtStartup
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit 0
Register-ScheduledTask -Action $Action -Trigger $Trigger -Settings $Settings -TaskName $TaskName -User "zhang" -Force
Start-ScheduledTask -TaskName $TaskName
