@echo off
chcp 65001 >/dev/null
cd /d "%~dp0"
rem 优先使用能正常加载 pywebview 的 Python 3.13；Anaconda 的 pythonnet 可能损坏。
py -3.13 -c "import webview" >/dev/null 2>/dev/null
if not errorlevel 1 (
  py -3.13 launcher.py
  if errorlevel 1 pause
  exit /b
)
python -c "import webview" >/dev/null 2>/dev/null
if not errorlevel 1 (
  python launcher.py
  if errorlevel 1 pause
  exit /b
)
echo.
echo 没找到可用的 pywebview 环境。请安装 Python 3.13 + pywebview，或运行打包好的 DaFeiYu-Live.exe。
pause
