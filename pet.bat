@echo off
rem Desktop pet launcher. Keep ASCII-only.
rem cmd.exe parses .bat in the system codepage (GBK on zh-CN). UTF-8 Chinese
rem here becomes mojibake and gets run as a command -- that was the crash.
cd /d "%~dp0"

set "PY=%~dp0dafeiyu-vtuber\.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo [ERROR] Python venv not found:
    echo   %PY%
    pause
    exit /b 1
)

"%PY%" "%~dp0pet.py"
if errorlevel 1 pause
