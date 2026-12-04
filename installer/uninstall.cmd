@echo off
rem Удаление cppdecomp.
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall.ps1" %*
set "RC=%ERRORLEVEL%"
if "%~1"=="" (
  echo.
  pause
)
exit /b %RC%
