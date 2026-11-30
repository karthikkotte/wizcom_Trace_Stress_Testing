# Stop the TRACE JSON master and the Linux TRACE apps (adapters, gateway, simulator).
# Use -Force to kill the Python master immediately, then still stop the apps.
param(
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$PidFile = Join-Path $Root "logs\master\master.pid"
$StopFile = Join-Path $Root "logs\master\STOP_REQUESTED"
$LogDir = Join-Path $Root "logs\master"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Get-MasterPythonPids {
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object {
            $_.CommandLine -and
            ($_.CommandLine -match 'process_json_testcases_master\.py')
        } |
        Select-Object -ExpandProperty ProcessId
}

if (Test-Path $PidFile) {
    $pidText = (Get-Content $PidFile | Select-Object -First 1).Trim()
    if ($pidText -match '^\d+$') {
        $MasterPid = [int]$pidText
        if (Get-Process -Id $MasterPid -ErrorAction SilentlyContinue) {
            Set-Content -Path $StopFile -Value "stop`n" -Encoding ascii
            Write-Host "Requested master stop."
            Write-Host "Waiting for PID $MasterPid to exit..."
            $deadline = (Get-Date).AddSeconds(180)
            while (Get-Process -Id $MasterPid -ErrorAction SilentlyContinue) {
                if ($Force -or (Get-Date) -ge $deadline) {
                    Write-Host "Force-stopping PID $MasterPid"
                    taskkill /PID $MasterPid /T /F | Out-Null
                    break
                }
                Start-Sleep -Seconds 2
            }
            Write-Host "Master python stopped."
        } else {
            Write-Host "PID $MasterPid is not running."
        }
    } else {
        Write-Host "Invalid PID file."
    }
} else {
    Write-Host "Master pid file missing."
}

# Always sweep orphans (stale pid file can leave a second master racing the same JSON).
$orphans = @(Get-MasterPythonPids)
if ($orphans.Count -gt 0) {
    foreach ($op in $orphans) {
        Write-Host "Force-stopping orphan/extra master PID=$op"
        taskkill /PID $op /T /F 2>$null | Out-Null
    }
    Start-Sleep -Seconds 1
} else {
    Write-Host "No process_json_testcases_master.py processes remain."
}

Remove-Item $PidFile, $StopFile -Force -ErrorAction SilentlyContinue

Write-Host "Stopping TRACE Linux apps (adapters, gateway, simulator)..."
& python -u (Join-Path $Root "helper_Scripts\ensure_trace_apps.py") stop
$appRc = $LASTEXITCODE
if ($appRc -ne 0) {
    Write-Host "WARNING: one or more TRACE apps may still be running. See logs\master\master.log"
} else {
    Write-Host "TRACE apps stopped."
}
exit $appRc
