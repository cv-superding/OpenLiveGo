package main

import (
	"os"

	"golang.org/x/sys/windows"
)

// The distributed EXE is a GUI application. Restore terminal IO for explicit
// CLI runs, without opening a console on double-click or replacing pipes.
func attachConsole() {
	attached, _, _ := windows.NewLazySystemDLL("kernel32.dll").NewProc("AttachConsole").Call(0xffffffff)
	if attached == 0 {
		return
	}
	for id, target := range map[uint32]**os.File{windows.STD_INPUT_HANDLE: &os.Stdin, windows.STD_OUTPUT_HANDLE: &os.Stdout, windows.STD_ERROR_HANDLE: &os.Stderr} {
		if _, err := windows.GetFileType(windows.Handle((*target).Fd())); err == nil {
			continue
		}
		if h, err := windows.GetStdHandle(id); err == nil {
			*target = os.NewFile(uintptr(h), (*target).Name())
			if target == &os.Stderr {
				windows.Stderr = h
			}
		}
	}
}
