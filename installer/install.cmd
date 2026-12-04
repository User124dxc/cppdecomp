@echo off
rem Запуск установщика cppdecomp двойным щелчком.
rem Аргументы передаются в install.ps1, например: install.cmd -All -Yes
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set "RC=%ERRORLEVEL%"
if "%~1"=="" (
  echo.
  pause
)
exit /b %RC%
