@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"

if not exist "logs\master" mkdir "logs\master"

set MASTER_WAS_RUNNING=0
if exist "logs\master\master.pid" (
  set /p PID=<"logs\master\master.pid"
  if defined PID (
    tasklist /FI "PID eq !PID!" 2>nul | find "!PID!" >nul
    if not errorlevel 1 (
      set MASTER_WAS_RUNNING=1
      echo Requesting master stop...
      echo stop> "logs\master\STOP_REQUESTED"
      echo Waiting for PID !PID! to exit...
      set /a WAITED=0
      goto waitloop
    )
  )
  echo PID file found but master python is not running.
)

goto stopapps

:waitloop
tasklist /FI "PID eq !PID!" 2>nul | find "!PID!" >nul
if errorlevel 1 goto gone
if "%~1"=="/force" goto force
if !WAITED! GEQ 180 goto force
ping -n 3 127.0.0.1 >nul
set /a WAITED+=2
goto waitloop

:force
echo Force-stopping PID !PID!
taskkill /PID !PID! /T /F >nul 2>&1

:gone
echo Master python stopped.

:stopapps
if exist "logs\master\master.pid" del /q "logs\master\master.pid" >nul 2>&1
if exist "logs\master\STOP_REQUESTED" del /q "logs\master\STOP_REQUESTED" >nul 2>&1

echo Stopping TRACE Linux apps (adapters, gateway, simulator)...
python -u helper_Scripts\ensure_trace_apps.py stop
set APP_RC=!ERRORLEVEL!
if !APP_RC! NEQ 0 (
  echo WARNING: one or more TRACE apps may still be running. See logs\master\master.log
) else (
  echo TRACE apps stopped.
)
exit /b !APP_RC!
