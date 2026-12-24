@echo off
setlocal
cd /d "%~dp0"
if not defined IDF_PATH set "IDF_PATH=C:\esp-idf"
if not exist "%IDF_PATH%\export.bat" (
  echo Set IDF_PATH to ESP-IDF v5.5 or open an ESP-IDF command prompt.
  exit /b 1
)
set "JARVIS_IDF=%IDF_PATH%"
set "PYTHONUTF8=1"
if not defined IDF_PYTHON_ENV_PATH call "%IDF_PATH%\export.bat"
rem export.bat returns 0 even when activation fails, but only success sets this variable.
if not defined IDF_PYTHON_ENV_PATH exit /b 1
rem Keep the short junction path if the SDK's real path contains spaces or Cyrillic.
set "IDF_PATH=%JARVIS_IDF%"
if /i "%~1"=="pair" goto pair
if /i "%~1"=="install" goto install
python "%IDF_PATH%\tools\idf.py" %*
exit /b %ERRORLEVEL%

:pair
cd /d "%~dp0..\.."
python -m jarvis.remote.pair
exit /b %ERRORLEVEL%

:install
if "%~2"=="" (
  echo Usage: idf.bat install COM5
  exit /b 1
)
set "PAIR=%~dp0..\..\data\.headset\pairing.bin"
if not exist "%PAIR%" (
  echo Run idf.bat pair first.
  exit /b 1
)
python "%IDF_PATH%\tools\idf.py" build
if errorlevel 1 exit /b 1
cd build
python -m esptool --chip esp32 --port "%~2" --baud 460800 write_flash @flash_args 0x310000 "%PAIR%"
exit /b %ERRORLEVEL%
