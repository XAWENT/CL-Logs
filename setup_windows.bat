@echo off
setlocal
cd /d "%~dp0"
echo.
echo ==========================================
echo   CL-Logs Desktop - Windows setup
echo ==========================================
echo.

if not exist ".venv\Scripts\python.exe" (
    where py >nul 2>nul
    if not errorlevel 1 (
        py -3 -m venv .venv
    ) else (
        python -m venv .venv
    )
    if errorlevel 1 goto :failed
)

".venv\Scripts\python.exe" -c "import sys; print('Python:', sys.version); raise SystemExit(0 if sys.version_info >= (3,12) else 1)"
if errorlevel 1 (
    echo ERROR: Python 3.12 or newer is required.
    goto :failed
)

".venv\Scripts\python.exe" -m ensurepip --upgrade
if errorlevel 1 goto :failed
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --prefer-binary -r requirements.txt
if errorlevel 1 goto :failed
".venv\Scripts\python.exe" -m pip check
if errorlevel 1 goto :failed
".venv\Scripts\python.exe" -c "import requests, textual, cryptography, tkinter; print('OK: requests, Textual, cryptography, Tkinter')"
if errorlevel 1 goto :failed

echo.
echo Desktop dependencies are ready.
echo Next: run start_gui_windows.bat or start_console_windows.bat.
pause
exit /b 0

:failed
echo.
echo ERROR: desktop setup failed. Check Python and network access to PyPI.
pause
exit /b 1
