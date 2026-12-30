@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "GOROOT="
set "GOTOOLCHAIN=local"
where go.exe >nul 2>&1 || (echo Go 1.25+ is required to build. & goto failed)
if not exist build mkdir build || goto failed
call go run -C tools\winicon -mod=readonly . || goto failed
call go build -trimpath -ldflags="-H windowsgui" -o build\OpenLiveGo.exe ./cmd/openlive || goto failed
echo Built OpenLiveGo.exe in build\
if /I not "%~1"=="--with-pet" goto done
if not exist "build\legacy\desktop-pet" mkdir "build\legacy\desktop-pet" || goto failed
call go build -trimpath -ldflags="-H windowsgui" -o build\legacy\desktop-pet\OpenLiveGo-pet.exe ./cmd/pet || goto failed
echo Built legacy desktop pet in build\legacy\desktop-pet\
:done
popd
exit /b 0
:failed
popd
exit /b 1
