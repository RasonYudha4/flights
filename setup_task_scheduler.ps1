# setup_task_scheduler.ps1
#
# One-time setup: registers a Windows Task Scheduler job that runs
# run_all.py (ALL enabled sites) once a week automatically.
#
# USAGE:
#   1. Open PowerShell in this project's ROOT folder.
#   2. Run:  .\setup_task_scheduler.ps1
#   3. You may need to run PowerShell as Administrator for task creation.

$ProjectDir = $PSScriptRoot
$PythonExe  = Join-Path $ProjectDir "venv\Scripts\python.exe"
$ScriptPath = Join-Path $ProjectDir "run_all.py"
$TaskName   = "FlightPriceTracker_Weekly"

# --- EDIT THESE if you want a different day/time ---
$DayOfWeek  = "Sunday"
$StartTime  = "09:00"
# ----------------------------------------------------

if (-not (Test-Path $PythonExe)) {
    Write-Host "ERROR: venv python not found at $PythonExe" -ForegroundColor Red
    Write-Host "Make sure you've created a venv and installed requirements first:" -ForegroundColor Yellow
    Write-Host "  python -m venv venv"
    Write-Host "  .\venv\Scripts\Activate.ps1"
    Write-Host "  pip install -r requirements.txt"
    Write-Host "  playwright install chromium"
    exit 1
}

if (-not (Test-Path $ScriptPath)) {
    Write-Host "ERROR: run_all.py not found at $ScriptPath" -ForegroundColor Red
    exit 1
}

# A full multi-site run (2-3 sites x ~48 searches each, with delays) can
# take a couple of hours. ExecutionTimeLimit is generous accordingly —
# bump it further if you enable Agoda too and see timeouts in logs/run_all.log.
$Action  = New-ScheduledTaskAction -Execute $PythonExe -Argument "`"$ScriptPath`"" -WorkingDirectory $ProjectDir
$Trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $DayOfWeek -At $StartTime
$Settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -DontStopOnIdleEnd `
    -RestartCount 1 `
    -RestartInterval (New-TimeSpan -Minutes 10) `
    -ExecutionTimeLimit (New-TimeSpan -Hours 4)

$existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($existing) {
    Write-Host "Existing task '$TaskName' found — removing and recreating with current settings."
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
}

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Description "Weekly multi-site (Tiket/Traveloka/Agoda) flight price tracker for forecasting dataset. Runs run_all.py." | Out-Null

Write-Host ""
Write-Host "Task '$TaskName' registered successfully." -ForegroundColor Green
Write-Host "It will run every $DayOfWeek at $StartTime, covering all sites enabled in config.py."
Write-Host ""
Write-Host "To verify: open Task Scheduler (taskschd.msc) and look under Task Scheduler Library."
Write-Host "To test right now: Start-ScheduledTask -TaskName '$TaskName'"
Write-Host "Then check: logs\run_all.log"
Write-Host "To remove later: Unregister-ScheduledTask -TaskName '$TaskName'"
Write-Host ""
Write-Host "IMPORTANT: Your computer needs to be ON at the scheduled time." -ForegroundColor Yellow