@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Instalar pedales analogicos Loky
echo Instalando el puente para pedales analogicos de Loky.
echo Se abrira el instalador del controlador virtual de Xbox. Acepta sus avisos.
echo.
set "LOKY_PY="
for /d %%D in ("%USERPROFILE%\AppData\Local\Programs\Python\Python*") do (
  if exist "%%~fD\python.exe" set LOKY_PY="%%~fD\python.exe"
)
if not defined LOKY_PY (
  where python.exe >nul 2>nul
  if not errorlevel 1 set "LOKY_PY=python"
)
if not defined LOKY_PY (
  where py.exe >nul 2>nul
  if not errorlevel 1 set "LOKY_PY=py -3"
)
if not defined LOKY_PY goto no_python
%LOKY_PY% -m pip install --user "vgamepad==0.1.0"
if errorlevel 1 goto failed
echo.
echo Instalacion completada. Cierra esta ventana, reinicia Loky y FS25.
pause
goto :eof
:no_python
echo No se encontro Python 3. Instala Python 3 y vuelve a ejecutar este archivo.
pause
exit /b 1
:failed
echo No se completo la instalacion. Revisa el acceso a Internet y vuelve a intentarlo.
pause
exit /b 1