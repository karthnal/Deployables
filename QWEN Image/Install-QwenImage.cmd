@echo off
rem Double-click launcher for Install-QwenImage.ps1. Keep both files in the same folder.
rem Runs the script with the execution policy bypassed for this one run only,
rem and keeps the window open afterwards so any error stays on screen.
title Qwen-Image setup
cd /d "%~dp0"

if not exist "%~dp0Install-QwenImage.ps1" (
    echo Install-QwenImage.ps1 was not found next to this launcher.
    echo Put both files in the same folder and try again.
    echo.
    pause
    exit /b 1
)

powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install-QwenImage.ps1" -NoPause %*
set "QWEN_EXIT=%ERRORLEVEL%"

echo.
if not "%QWEN_EXIT%"=="0" (
    echo Setup stopped with exit code %QWEN_EXIT%.
    echo The error is shown above and in Install-QwenImage.log in this folder.
) else (
    echo Finished.
)
echo.
pause
exit /b %QWEN_EXIT%
