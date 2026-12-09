@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoLogo -NoProfile -STA -ExecutionPolicy Bypass -File "%~dp0launch_stage2a.ps1"
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo Stage 2A did not finish successfully. See the message above and Results_Stage2A.
  pause
)
exit /b %RC%
