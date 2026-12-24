@echo off
cd /d "%~dp0"
echo Starting Jarvis voice assistant...
py -3.13 -m jarvis
if errorlevel 1 (
  echo.
  echo Exit with error. Install deps: py -3.13 -m pip install -r requirements.txt
  pause
)