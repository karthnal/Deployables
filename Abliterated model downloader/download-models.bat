@echo off
rem Windows launcher for the model downloader. Needs only Python 3.9+ (no extra packages).
rem Any arguments are passed through, e.g.  download-models.bat --select 1,5-8
setlocal
cd /d "%~dp0"

set "PY="
where py >nul 2>&1 && set "PY=py -3"
if not defined PY (
    where python >nul 2>&1 && set "PY=python"
)
if not defined PY (
    echo ERROR: Python was not found. Install Python 3.9 or newer from https://www.python.org/downloads/
    echo        and tick "Add python.exe to PATH" during setup.
    echo.
    pause
    exit /b 1
)

%PY% download_models.py %*
set "CODE=%ERRORLEVEL%"
echo.
if "%~1"=="" pause
exit /b %CODE%
