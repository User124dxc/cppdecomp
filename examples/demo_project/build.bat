@echo off
rem Сборка демо-проекта (нужен cl.exe в PATH — запускайте из "x64 Native Tools Command Prompt").
setlocal
where cl >nul 2>&1
if errorlevel 1 (
  echo [!] cl.exe не найден.
  echo     Откройте "x64 Native Tools Command Prompt for VS" и повторите.
  exit /b 1
)
if not exist "%~dp0build" mkdir "%~dp0build"
pushd "%~dp0build"
cl /nologo /EHsc /O2 /std:c++17 /W3 /utf-8 /I "..\include" /Fe:demo.exe ..\src\*.cpp
set RC=%ERRORLEVEL%
popd
if "%RC%"=="0" echo [+] собрано: build\demo.exe
exit /b %RC%
