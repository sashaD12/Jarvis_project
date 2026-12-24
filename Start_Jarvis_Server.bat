@echo off
setlocal
cd /d "%~dp0"
py -3.13 -X utf8 -m jarvis.remote %*
if errorlevel 1 (
  if "%~1"=="" pause
  exit /b 1
)
