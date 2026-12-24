@echo off
cd /d "%~dp0"
setlocal
set "APP=desktop\src-tauri\target\debug\jarvis-desktop.exe"
if not exist "%APP%" call Build_Jarvis.bat
if not exist "%APP%" (
  echo Build failed. Python UI: py -3.13 -m jarvis
  if /i not "%~1"=="--check" pause
  exit /b 1
)
"%APP%" %*
if errorlevel 1 (
  echo.
  echo Exit with error. Install deps: py -3.13 -m pip install -r requirements.txt
  if /i not "%~1"=="--check" pause
  exit /b 1
)
