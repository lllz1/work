@echo off
setlocal
cd /d "%~dp0" || exit /b 1
python -m app.server --open-browser
if errorlevel 1 pause
