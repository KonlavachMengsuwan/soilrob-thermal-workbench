@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run Install.cmd first.
  pause
  exit /b 1
)
if not exist "local_demo\inputs\01 Synthetic AX8 PNG.jpg" (
  ".venv\Scripts\python.exe" -X utf8 -m soilrob demo "local_demo\inputs"
  if errorlevel 1 (
    pause
    exit /b 1
  )
)
call Start.cmd "local_demo\inputs"
