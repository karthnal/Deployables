@echo off
rem Opens the model downloader in your web browser. Needs only Python 3.9+ (no extra packages).
rem Keep this window open while downloading.
setlocal
cd /d "%~dp0"

set "PY="
where py >nul 2>&1 && set "PY=py -3"
if not defined PY (
    where python >nul 2>&1 && set "PY=python"
)
if not defined PY (
    echo ERROR: Python was not found. Install Python 3.9 or newer from https://www.python.org/downloads/
    pause
    exit /b 1
)

%PY% download_ui.py %*
if errorlevel 1 pause
