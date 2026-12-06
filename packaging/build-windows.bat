@echo off
rem Construye LokyControl.exe (carpeta app\dist\LokyControl) con PyInstaller.
rem Requisitos: Python 3.11+ de 64 bits y: pip install pyinstaller vgamepad
cd /d "%~dp0\..\app"
python -m PyInstaller --noconfirm --clean --onedir --name LokyControl --icon ..\packaging\loky.ico ^
  --add-data "index.html;." --add-data "setup.html;." --add-data "manifest.json;." --add-data "app-meta.json;." ^
  --add-data "icon.svg;." --add-data "cab.svg;." --add-data "field.svg;." --add-data "night.svg;." --add-data "sunset.svg;." ^
  --collect-all vgamepad --hidden-import vgamepad --hidden-import app loky_launcher.py
if errorlevel 1 exit /b 1
echo Listo: app\dist\LokyControl\LokyControl.exe
