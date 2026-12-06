@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "LOKY_RUN="

rem Find Python installed for this Windows user, even when it is not on PATH.
for /d %%D in ("%USERPROFILE%\AppData\Local\Programs\Python\Python*") do (
  if exist "%%~fD\python.exe" set LOKY_RUN="%%~fD\python.exe"
)

rem Otherwise try a system-wide installation.
if not defined LOKY_RUN for /d %%D in ("%ProgramFiles%\Python*") do (
  if exist "%%~fD\python.exe" set LOKY_RUN="%%~fD\python.exe"
)

if not defined LOKY_RUN (
  where python.exe >nul 2>nul
  if not errorlevel 1 set "LOKY_RUN=python"
)
if not defined LOKY_RUN (
  where py.exe >nul 2>nul
  if not errorlevel 1 set "LOKY_RUN=py -3"
)
if not defined LOKY_RUN goto no_python

:serve
%LOKY_RUN% -u app.py
if exist update-pending.zip (
  echo Applying Loky update and preserving your profiles...
  %LOKY_RUN% -u apply_update.py update-pending.zip
  if errorlevel 1 goto update_failed
  goto serve
)
if errorlevel 1 (
  echo.
  echo Loky stopped with an error. Check the message above.
  pause
)
goto :eof

:no_python
echo Python 3 is not installed on this PC.
echo Install Python 3 from python.org and run INICIAR LOKY.bat again.
pause
exit /b 1

:update_failed
echo The update failed. Your saved profiles and previous app files were not removed.
pause
exit /b 1