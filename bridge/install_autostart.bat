@echo off
setlocal
rem ============================================================
rem  ASMR player bridge - install autostart (current user, on logon)
rem  Creates a shortcut in the user's Startup folder that runs
rem  start_player_bridge.bat. Run once; no admin rights needed.
rem ============================================================
set "TARGET=%~dp0start_player_bridge.bat"
set "WORKDIR=%~dp0"
if not exist "%TARGET%" (
  echo [ERROR] start_player_bridge.bat not found next to this script.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -Command "$startup=Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup'; $lnk=Join-Path $startup 'ASMR-player-bridge.lnk'; $ws=New-Object -ComObject WScript.Shell; $sc=$ws.CreateShortcut($lnk); $sc.TargetPath=$env:TARGET; $sc.WorkingDirectory=$env:WORKDIR; $sc.WindowStyle=7; $sc.Description='ASMR player bridge (port 8010)'; $sc.Save(); Write-Host ('[OK] autostart shortcut created: ' + $lnk)"
echo.
echo Autostart installed. It will start after next Windows logon.
echo To remove: delete the shortcut from shell:startup
timeout /t 5 >nul
exit /b 0
