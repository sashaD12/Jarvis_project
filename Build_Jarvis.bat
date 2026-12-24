@echo off
setlocal
cd /d "%~dp0"
if exist ".build\cargo\bin\cargo.exe" (
  set "CARGO_HOME=%CD%\.build\cargo"
  set "RUSTUP_HOME=%CD%\.build\rustup"
  set "PATH=%CD%\.build\cargo\bin;%PATH%"
)
where cargo >nul 2>&1 || (echo Install Rust stable MSVC first. & exit /b 1)
where npm.cmd >nul 2>&1 || (echo Install Node.js first. & exit /b 1)
pushd desktop
if not exist "node_modules\.bin\vite.cmd" call npm.cmd ci --ignore-scripts --no-audit --no-fund
call npm.cmd run desktop
set "RESULT=%ERRORLEVEL%"
popd
exit /b %RESULT%
