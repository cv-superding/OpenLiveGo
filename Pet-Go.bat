@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist "build\OpenLiveGo-pet.exe" call Build-Go.bat || goto failed
start "" "build\OpenLiveGo-pet.exe" %* || goto failed
popd
exit /b 0
:failed
popd
pause
exit /b 1
