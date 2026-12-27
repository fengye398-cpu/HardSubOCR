@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\update_github.ps1" %*
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" (
    echo [OK] GitHub update completed.
) else (
    echo [FAILED] GitHub update failed. Exit code: %RC%
)
if not "%HARDSUB_NO_PAUSE%"=="1" pause
exit /b %RC%
