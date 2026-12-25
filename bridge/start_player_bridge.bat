@echo off
setlocal
rem ============================================================
rem  ASMR player bridge - start script (background, hidden window)
rem  Service: player_bridge.py  port 8010
rem  This script only launches python; it does not stop anything.
rem ============================================================
set "PY=python"
set "DIR=%~dp0"
set "PORT=8010"

if not exist "%PY%" (
  echo [ERROR] Python not found: %PY%
  pause
  exit /b 1
)
if not exist "%DIR%player_bridge.py" (
  echo [ERROR] player_bridge.py not found in %DIR%
  pause
  exit /b 1
)

"%PY%" -c "import socket,sys;s=socket.socket();s.settimeout(0.6);sys.exit(0 if s.connect_ex(('127.0.0.1',%PORT%))==0 else 2)"
if %errorlevel%==0 goto running

powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%PY%' -ArgumentList '-u','%DIR%player_bridge.py','--port','%PORT%' -WorkingDirectory '%DIR%' -WindowStyle Hidden"
echo [OK] player_bridge started on port %PORT% (hidden background process).
echo      PC page : http://127.0.0.1:%PORT%/
echo      Phone   : http://192.168.1.100:%PORT%/
echo      Log     : %DIR%player_bridge.log
goto end

:running
echo [OK] port %PORT% is already listening - player_bridge is already running.

:end
timeout /t 3 >nul
exit /b 0
