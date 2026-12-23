@echo off
cd /d "%~dp0"

echo Starting Jarvis (Tkinter)...
py -3.13 intro.py
if errorlevel 1 (
  echo.
  echo Program exited with an error.
  pause
)