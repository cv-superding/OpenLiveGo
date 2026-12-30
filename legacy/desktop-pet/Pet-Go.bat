@echo off
setlocal
for %%I in ("%~dp0..\..") do set "ROOT=%%~fI\"
pushd "%ROOT%" || exit /b 1
if not exist "build\legacy\desktop-pet\OpenLiveGo-pet.exe" call "%ROOT%tools\windows\Build-Go.bat" --with-pet || goto failed
start "" "build\legacy\desktop-pet\OpenLiveGo-pet.exe" %* || goto failed
popd
exit /b 0
:failed
popd
pause
exit /b 1
