@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist "build\openlive.exe" call Build-Go.bat || goto failed
if not "%~1"=="" goto custom
"build\openlive.exe" -offline -tts windows -open
goto done
:custom
"build\openlive.exe" %*
:done
if errorlevel 1 goto failed
popd
exit /b 0
:failed
popd
if "%~1"=="" pause
exit /b 1
