@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist "build\OpenLiveGo.exe" call Build-Go.bat || goto failed
if not "%~1"=="" goto custom
start "" "build\OpenLiveGo.exe"
goto done
:custom
"build\OpenLiveGo.exe" %*
:done
if errorlevel 1 goto failed
popd
exit /b 0
:failed
popd
if "%~1"=="" pause
exit /b 1
