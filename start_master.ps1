# Start the TRACE JSON master (Gem / Nemo / Rates). Stays up until stop_master.ps1.
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$PidFile = Join-Path $Root "logs\master\master.pid"
$StopFile = Join-Path $Root "logs\master\STOP_REQUESTED"
$LogDir = Join-Path $Root "logs\master"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

$liveMasters = @(
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object {
            $_.CommandLine -and
            ($_.CommandLine -match 'process_json_testcases_master\.py')
        } |
        Select-Object -ExpandProperty ProcessId
)
if ($liveMasters.Count -gt 0) {
    Write-Host "Master already running PID(s)=$($liveMasters -join ', ')"
    Write-Host "Use .\stop_master.ps1 first."
    exit 1
}

if (Test-Path $PidFile) {
    Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
}
Remove-Item $StopFile -Force -ErrorAction SilentlyContinue

$py = (Get-Command python -ErrorAction SilentlyContinue)
if (-not $py) {
    Write-Host "python is not on PATH"
    exit 1
}

$proc = Start-Process -FilePath $py.Source `
    -ArgumentList "-u", "process_json_testcases_master.py" `
    -WorkingDirectory $Root `
    -WindowStyle Normal `
    -PassThru

Write-Host "Waiting for app check (gateway / simulator / adapters)..."
Write-Host "Log: logs\master\master.log"

$deadline = (Get-Date).AddSeconds(180)
$newPid = $null
while ((Get-Date) -lt $deadline) {
    if (Test-Path $PidFile) {
        $newPid = (Get-Content $PidFile | Select-Object -First 1).Trim()
    }
    if ($newPid -match '^\d+$') {
        $logFile = Join-Path $LogDir "master.log"
        $logHit = $null
        if (Test-Path $logFile) {
            $logHit = Select-String -Path $logFile -Pattern "master watching.*pid=$newPid" -ErrorAction SilentlyContinue
        }
        if ($logHit) {
            Write-Host "Master started PID=$newPid (launcher PID=$($proc.Id))"
            Write-Host "Drop JSON into input\   Stop with .\stop_master.ps1"
            Write-Host "Log: logs\master\master.log"
            Write-Host "Per-JSON case logs: logs\{CA|SP|TS}\{json_stem}\ (CompleteDetails / Python / Ollama / master_runner)"
            exit 0
        }
        if (-not (Get-Process -Id ([int]$newPid) -ErrorAction SilentlyContinue)) {
            Write-Host "ERROR master exited during startup. PID=$newPid"
            Write-Host "See logs\master\master.log"
            exit 1
        }
    }
    Start-Sleep -Seconds 2
}

if ($newPid) {
    Write-Host "Master still starting PID=$newPid - check logs\master\master.log"
    exit 0
}
Write-Host "WARNING: PID file not found. Check logs\master\master.log"
exit 1
