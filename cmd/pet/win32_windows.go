//go:build windows

package main

import (
	"fmt"
	"syscall"
	"unsafe"
)

var (
	user32 = syscall.NewLazyDLL("user32.dll")
	gdi32  = syscall.NewLazyDLL("gdi32.dll")

	getModuleHandle      = syscall.NewLazyDLL("kernel32.dll").NewProc("GetModuleHandleW")
	registerClass        = user32.NewProc("RegisterClassW")
	unregisterClass      = user32.NewProc("UnregisterClassW")
	loadCursor           = user32.NewProc("LoadCursorW")
	createWindow         = user32.NewProc("CreateWindowExW")
	destroyWindow        = user32.NewProc("DestroyWindow")
	showWindow           = user32.NewProc("ShowWindow")
	defWindowProc        = user32.NewProc("DefWindowProcW")
	getMessage           = user32.NewProc("GetMessageW")
	translateMessage     = user32.NewProc("TranslateMessage")
	dispatchMessage      = user32.NewProc("DispatchMessageW")
	postQuitMessage      = user32.NewProc("PostQuitMessage")
	setTimer             = user32.NewProc("SetTimer")
	killTimer            = user32.NewProc("KillTimer")
	getWindowRect        = user32.NewProc("GetWindowRect")
	systemParametersInfo = user32.NewProc("SystemParametersInfoW")
	setDPIContext        = user32.NewProc("SetProcessDpiAwarenessContext")
	setDPIAware          = user32.NewProc("SetProcessDPIAware")
	getDPIForWindow      = user32.NewProc("GetDpiForWindow")
	setForegroundWindow  = user32.NewProc("SetForegroundWindow")
	createPopupMenu      = user32.NewProc("CreatePopupMenu")
	appendMenu           = user32.NewProc("AppendMenuW")
	trackPopupMenu       = user32.NewProc("TrackPopupMenu")
	destroyMenu          = user32.NewProc("DestroyMenu")
	updateLayeredWindow  = user32.NewProc("UpdateLayeredWindow")

	createCompatibleDC = gdi32.NewProc("CreateCompatibleDC")
	createDIBSection   = gdi32.NewProc("CreateDIBSection")
	selectObject       = gdi32.NewProc("SelectObject")
	deleteObject       = gdi32.NewProc("DeleteObject")
	deleteDC           = gdi32.NewProc("DeleteDC")
)

type point struct{ x, y int32 }
type rect struct{ left, top, right, bottom int32 }

type windowClass struct {
	style                         uint32
	proc                          uintptr
	classExtra, windowExtra       int32
	instance, icon, cursor, brush uintptr
	menu, name                    *uint16
}

type message struct {
	hwnd           uintptr
	id             uint32
	wParam, lParam uintptr
	time           uint32
	pt             point
	private        uint32
}

func apiError(proc *syscall.LazyProc, err error) error {
	if err == syscall.Errno(0) { // not every GDI failure sets LastError
		return fmt.Errorf("%s failed", proc.Name)
	}
	return fmt.Errorf("%s: %w", proc.Name, err)
}

type surface struct {
	dc, bitmap, old uintptr
	bits            []byte
	n               int
}

func newSurface(n int) (*surface, error) {
	// BITMAPINFOHEADER: negative height selects top-down scan lines, BI_RGB.
	info := struct {
		size          uint32
		width, height int32
		planes, bpp   uint16
		rest          [6]uint32
	}{size: 40, width: int32(n), height: -int32(n), planes: 1, bpp: 32}
	dc, _, err := createCompatibleDC.Call(0)
	if dc == 0 {
		return nil, apiError(createCompatibleDC, err)
	}
	s := &surface{dc: dc, n: n}
	var data *byte
	s.bitmap, _, err = createDIBSection.Call(dc, uintptr(unsafe.Pointer(&info)), 0, uintptr(unsafe.Pointer(&data)), 0, 0)
	if s.bitmap == 0 || data == nil {
		s.close()
		return nil, apiError(createDIBSection, err)
	}
	s.old, _, err = selectObject.Call(dc, s.bitmap)
	if s.old == 0 || s.old == ^uintptr(0) {
		s.old = 0
		s.close()
		return nil, apiError(selectObject, err)
	}
	s.bits = unsafe.Slice(data, n*n*4)
	return s, nil
}

func (s *surface) close() {
	if s.old != 0 {
		selectObject.Call(s.dc, s.old)
	}
	if s.bitmap != 0 {
		deleteObject.Call(s.bitmap)
	}
	if s.dc != 0 {
		deleteDC.Call(s.dc)
	}
	*s = surface{}
}

func (s *surface) present(hwnd uintptr, pos *point) error {
	var origin point
	size := point{int32(s.n), int32(s.n)}
	blend := [4]byte{0, 0, 255, 1} // AC_SRC_OVER, full opacity, AC_SRC_ALPHA
	ok, _, err := updateLayeredWindow.Call(hwnd, 0, uintptr(unsafe.Pointer(pos)),
		uintptr(unsafe.Pointer(&size)), s.dc, uintptr(unsafe.Pointer(&origin)), 0,
		uintptr(unsafe.Pointer(&blend)), 2 /* ULW_ALPHA */)
	if ok == 0 {
		return apiError(updateLayeredWindow, err)
	}
	return nil
}
