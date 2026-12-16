@echo off
setlocal
pushd "%~dp0" || exit /b 1
set "GOROOT="
set "GOTOOLCHAIN=local"
where go.exe >nul 2>&1 || (echo Go 1.25+ is required to build. & goto failed)
if not exist build mkdir build || goto failed
go run -C tools\winicon -mod=readonly . || goto failed
go build -trimpath -ldflags="-H windowsgui" -o build\OpenLiveGo.exe ./cmd/openlive || goto failed
go build -trimpath -ldflags="-H windowsgui" -o build\OpenLiveGo-pet.exe ./cmd/pet || goto failed
echo Built OpenLiveGo.exe and OpenLiveGo-pet.exe in build\
popd
exit /b 0
:failed
popd
exit /b 1
