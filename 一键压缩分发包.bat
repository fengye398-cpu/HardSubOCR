@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\build_portable.ps1" %*
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" (
    echo [OK] Portable package completed.
) else (
    echo [FAILED] Portable package failed. Exit code: %RC%
)
if not "%HARDSUB_NO_PAUSE%"=="1" pause
exit /b %RC%
