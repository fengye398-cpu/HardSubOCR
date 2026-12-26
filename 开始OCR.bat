@echo off
chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"
set "PY=%~dp0runtime\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "%~dp0src\entry\hardsub_ocr_console.py" "%~1"
echo.
pause
