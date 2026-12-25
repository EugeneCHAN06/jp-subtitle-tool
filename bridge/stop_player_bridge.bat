@echo off
setlocal
rem ============================================================
rem  ASMR player bridge - stop script
rem  Stops ONLY the process listening on port 8010 (player_bridge).
rem  It never touches the subtitle tool on port 8000.
rem ============================================================
powershell -NoProfile -ExecutionPolicy Bypass -Command "$c=Get-NetTCPConnection -LocalPort 8010 -State Listen -ErrorAction SilentlyContinue; if($c){$c|ForEach-Object{Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue}; Write-Host '[OK] player_bridge stopped (port 8010 released).'} else {Write-Host '[INFO] player_bridge is not running (port 8010 is free).'}"
timeout /t 3 >nul
exit /b 0
