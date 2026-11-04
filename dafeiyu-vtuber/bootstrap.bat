@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
if exist ".venv\Scripts\python.exe" goto install
rem 本机可用的 Python 3.11+ 启动器探测：py -3.13 / py -3.12 / py -3.11 / python
set "BOOTPY="
for %%V in (3.13 3.12 3.11) do (
  if not defined BOOTPY (
    py -%%V -c "import sys" >nul 2>&1 && set "BOOTPY=py -%%V"
  )
)
if not defined BOOTPY (
  python -c "import sys" >nul 2>&1 && set "BOOTPY=python"
)
if not defined BOOTPY (
  echo No usable Python 3.11+ found. Install Python 3.11 or newer and retry.
  exit /b 1
)
echo Creating .venv with: %BOOTPY%
%BOOTPY% -m venv .venv
if errorlevel 1 exit /b 1
:install
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 exit /b 1
exit /b 0
