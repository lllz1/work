@echo off
setlocal
cd /d "%~dp0" || exit /b 1
python -X utf8 -m app.agentarts_demo %*
if errorlevel 1 (
    pause
    exit /b 1
)
