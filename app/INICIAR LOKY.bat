@echo off
chcp 65001 >nul
cd /d "%~dp0"
start "Loky Control Server" "%~dp0Servidor Loky.bat"
timeout /t 2 /nobreak >nul
start "" "http://127.0.0.1:8765/setup"