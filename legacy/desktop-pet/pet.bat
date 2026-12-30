@echo off
setlocal
rem Legacy desktop pet launcher. Keep ASCII-only for cmd.exe codepages.
for %%I in ("%~dp0..\..") do set "ROOT=%%~fI\"
pushd "%ROOT%" || exit /b 1

set "PY=%ROOT%dafeiyu-vtuber\.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo [ERROR] Python venv not found:
    echo   %PY%
    goto failed
)

"%PY%" "%~dp0pet.py"
if errorlevel 1 goto failed
popd
exit /b 0
:failed
popd
pause
exit /b 1
