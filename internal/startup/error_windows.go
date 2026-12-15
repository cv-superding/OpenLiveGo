//go:build windows

package startup

import (
	"fmt"
	"os"
	"unsafe"

	"golang.org/x/sys/windows"
)

// ReportError keeps Explorer launches readable when the console would disappear
// (or, for the GUI pet, never existed). Don't block a terminal or redirected CLI.
func ReportError(title string, err error) {
	fmt.Fprintln(os.Stderr, title+":", err)
	kind, _ := windows.GetFileType(windows.Stderr)
	if kind == windows.FILE_TYPE_PIPE || kind == windows.FILE_TYPE_DISK {
		return
	}
	var pid uint32
	count, _, _ := windows.NewLazySystemDLL("kernel32.dll").NewProc("GetConsoleProcessList").Call(uintptr(unsafe.Pointer(&pid)), 1)
	if count > 1 {
		return
	}
	text, _ := windows.UTF16PtrFromString(err.Error())
	caption, _ := windows.UTF16PtrFromString(title)
	windows.MessageBox(0, text, caption, windows.MB_ICONERROR|windows.MB_SETFOREGROUND)
}
