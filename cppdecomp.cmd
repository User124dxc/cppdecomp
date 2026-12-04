@echo off
rem Запуск cppdecomp прямо из каталога проекта (без установки).
rem Требуется Python 3.9+ в PATH.
setlocal
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
where python >nul 2>&1
if errorlevel 1 (
  where py >nul 2>&1
  if errorlevel 1 (
    echo [!] Python 3.9+ не найден. Установите его или запустите installer\install.cmd
    exit /b 9009
  )
  py -3 -X utf8 -m cppdecomp %*
  exit /b %ERRORLEVEL%
)
python -X utf8 -m cppdecomp %*
exit /b %ERRORLEVEL%
