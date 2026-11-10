@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"

if not exist "logs\master" mkdir "logs\master"

if exist "logs\master\master.pid" (
  set /p OLD_PID=<"logs\master\master.pid"
  tasklist /FI "PID eq !OLD_PID!" 2>nul | find "!OLD_PID!" >nul
  if not errorlevel 1 (
    echo Master is already running PID=!OLD_PID!
    echo Use stop_master.bat first.
    exit /b 1
  )
  del /q "logs\master\master.pid" >nul 2>&1
)

if exist "logs\master\STOP_REQUESTED" del /q "logs\master\STOP_REQUESTED" >nul 2>&1

echo Starting TRACE JSON master...
echo Drop testcase JSON files into input\
echo Stop with stop_master.bat
echo.
echo Waiting for app check (gateway / simulator / adapters)...
echo Log: logs\master\master.log
echo.

start "TRACE JSON Master" python -u process_json_testcases_master.py

set NEW_PID=
for /L %%I in (1,1,90) do (
  if exist "logs\master\master.pid" (
    set /p NEW_PID=<"logs\master\master.pid"
  )
  if defined NEW_PID (
    findstr /C:"master watching" "logs\master\master.log" 2>nul | findstr /C:"pid=!NEW_PID!" >nul 2>&1
    if not errorlevel 1 (
      echo Master started PID=!NEW_PID!
      echo Log: logs\master\master.log
      echo Per-JSON runner logs: logs\master\runs\
      exit /b 0
    )
    tasklist /FI "PID eq !NEW_PID!" 2>nul | find "!NEW_PID!" >nul
    if errorlevel 1 (
      echo ERROR master exited during startup. PID=!NEW_PID!
      echo See logs\master\master.log
      exit /b 1
    )
  )
  ping -n 3 127.0.0.1 >nul
)

if defined NEW_PID (
  echo Master still starting PID=!NEW_PID! — check logs\master\master.log
  echo Per-JSON runner logs: logs\master\runs\
  exit /b 0
)

echo WARNING: PID file not found. Check logs\master\master.log
exit /b 1
