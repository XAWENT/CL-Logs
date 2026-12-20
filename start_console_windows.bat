@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Run setup_windows.bat first.
    pause
    exit /b 1
)
if not defined CL_LOGS_NOTIFICATION_URL set "CL_LOGS_NOTIFICATION_URL=http://127.0.0.1:8042"
".venv\Scripts\python.exe" main.py
if errorlevel 1 (
    echo.
    echo CL-Logs console closed with an error.
    pause
)
