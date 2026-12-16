package plugins

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"os"
	"runtime"
	"strings"

	"golang.org/x/sys/windows"
)

func lockState(r *os.Root) (func(), error) {
	sum := sha256.Sum256([]byte(strings.ToLower(r.Name())))
	name, _ := windows.UTF16PtrFromString(`Local\OpenLiveGoPlugins-` + hex.EncodeToString(sum[:]))
	h, err := windows.CreateMutex(nil, false, name)
	if err != nil {
		return nil, err
	}
	runtime.LockOSThread()
	status, err := windows.WaitForSingleObject(h, 0)
	if err != nil || status != windows.WAIT_OBJECT_0 && status != windows.WAIT_ABANDONED {
		windows.CloseHandle(h)
		runtime.UnlockOSThread()
		return nil, errors.New("插件状态忙，请重试")
	}
	return func() { windows.ReleaseMutex(h); windows.CloseHandle(h); runtime.UnlockOSThread() }, nil
}
