@echo off
cd /d "%~dp0..\.."
rem Prefer Python 3.13 with a working pywebview environment.
py -3.13 -c "import webview" >nul 2>nul
if not errorlevel 1 (
  py -3.13 "%~dp0launcher.py"
  if errorlevel 1 pause
  exit /b
)
python -c "import webview" >nul 2>nul
if not errorlevel 1 (
  python "%~dp0launcher.py"
  if errorlevel 1 pause
  exit /b
)
echo.
echo No usable pywebview environment. Install Python 3.13 and pywebview, or use the packaged legacy launcher.
pause
