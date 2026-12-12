@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install.ps1"
if errorlevel 1 (
  pause
  exit /b 1
)
echo Installation verified. Open Start.cmd or Demo.cmd.
pause
