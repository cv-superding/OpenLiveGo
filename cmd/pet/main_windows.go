//go:build windows

package main

import (
	"errors"
	"flag"
	"image"
	"os"
	"runtime"
	"syscall"
	"unsafe"

	"github.com/cv-superding/OpenLiveGo/internal/startup"
)

func main() {
	if err := launch(os.Args[1:]); err != nil && !errors.Is(err, flag.ErrHelp) {
		startup.ReportError("OpenLive 桌宠运行失败", err)
		os.Exit(1)
	}
}

func launch(args []string) error {
	flags := flag.NewFlagSet("openlive-pet", flag.ContinueOnError)
	root := flags.String("root", "", "OpenLive 项目根目录（默认自动定位）")
	size := flags.Int("size", baseSize, "canvas side in 96-DPI pixels (128–1024)")
	if err := flags.Parse(args); err != nil {
		return err
	}
	if *size < minSize || *size > maxSize || flags.NArg() != 0 {
		return errors.New("请使用 -size 128 到 1024 之间的数值，不接受位置参数")
	}
	dir, err := startup.Root(*root, spritePath)
	if err != nil {
		return err
	}
	src, err := loadSprite(dir)
	if err != nil {
		return err
	}
	return run(src, *size)
}

type pet struct {
	hwnd             uintptr
	src              *image.RGBA
	canvas           *surface
	size, dpi, wheel int
	motion           motion
	err              error
}

func run(src *image.RGBA, size int) error {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	if setDPIContext.Find() == nil {
		// DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2, then V1 on older Windows.
		if ok, _, _ := setDPIContext.Call(^uintptr(3)); ok == 0 {
			setDPIContext.Call(^uintptr(2))
		}
	} else {
		setDPIAware.Call()
	}
	instance, _, err := getModuleHandle.Call(0)
	if instance == 0 {
		return apiError(getModuleHandle, err)
	}
	cursor, _, err := loadCursor.Call(0, 32512) // IDC_ARROW (shared)
	if cursor == 0 {
		return apiError(loadCursor, err)
	}
	a := &pet{src: src, size: size, dpi: 96}
	a.motion.play(breath)
	name, _ := syscall.UTF16PtrFromString("OpenLivePet")
	title, _ := syscall.UTF16PtrFromString("OpenLiveGo 桌宠")
	// Use the EXE's shared application icon. A bare go run may have no resources.
	icon, _, _ := user32.NewProc("LoadIconW").Call(instance, 1)
	wc := windowClass{instance: instance, proc: syscall.NewCallback(a.wndProc), name: name, cursor: cursor, icon: icon}
	if atom, _, err := registerClass.Call(uintptr(unsafe.Pointer(&wc))); atom == 0 {
		return apiError(registerClass, err)
	}
	defer unregisterClass.Call(uintptr(unsafe.Pointer(name)), instance)

	var work rect
	if ok, _, err := systemParametersInfo.Call(0x30 /* SPI_GETWORKAREA */, 0, uintptr(unsafe.Pointer(&work)), 0); ok == 0 {
		return apiError(systemParametersInfo, err)
	}
	const exStyle = 0x80000 | 0x80 | 0x08 // WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TOPMOST
	a.hwnd, _, err = createWindow.Call(exStyle, uintptr(unsafe.Pointer(name)), uintptr(unsafe.Pointer(title)),
		0x80000000 /* WS_POPUP */, uintptr(work.left), uintptr(work.top), 1, 1, 0, 0, instance, 0)
	if a.hwnd == 0 {
		return apiError(createWindow, err)
	}
	defer func() {
		if a.hwnd != 0 {
			destroyWindow.Call(a.hwnd)
		}
		if a.canvas != nil {
			a.canvas.close()
		}
	}()

	if getDPIForWindow.Find() == nil {
		dpi, _, _ := getDPIForWindow.Call(a.hwnd)
		a.dpi = int(dpi)
	}
	n := int32(pixels(a.size, a.dpi))
	start := point{max(work.left, work.right-n), max(work.top, work.bottom-n)}
	if err := a.paint(&start); err != nil {
		return err
	}
	if timer, _, err := setTimer.Call(a.hwnd, 1, 1000/fps, 0); timer == 0 {
		return apiError(setTimer, err)
	}
	showWindow.Call(a.hwnd, 4) // SW_SHOWNOACTIVATE
	var msg message
	for {
		result, _, err := getMessage.Call(uintptr(unsafe.Pointer(&msg)), 0, 0, 0)
		switch int32(result) {
		case -1:
			return apiError(getMessage, err)
		case 0:
			return a.err
		}
		translateMessage.Call(uintptr(unsafe.Pointer(&msg)))
		dispatchMessage.Call(uintptr(unsafe.Pointer(&msg)))
	}
}

func (a *pet) paint(pos *point) error {
	n := pixels(a.size, a.dpi)
	if a.canvas == nil || a.canvas.n != n {
		if pos == nil { // Preserve the center when changing size or crossing monitors.
			var r rect
			if ok, _, err := getWindowRect.Call(a.hwnd, uintptr(unsafe.Pointer(&r))); ok == 0 {
				return apiError(getWindowRect, err)
			}
			pos = &point{(r.left + r.right - int32(n)) / 2, (r.top + r.bottom - int32(n)) / 2}
		}
		s, err := newSurface(n)
		if err != nil {
			return err
		}
		if a.canvas != nil {
			a.canvas.close()
		}
		a.canvas = s
	}
	render(a.canvas.bits, n, a.src, a.motion.pose())
	return a.canvas.present(a.hwnd, pos)
}

func coords(v uintptr) (int32, int32) { return int32(int16(v)), int32(int16(v >> 16)) }
func wheelDelta(v uintptr) int        { return int(int16(v >> 16)) }

func (a *pet) wndProc(hwnd uintptr, msg uint32, w, l uintptr) uintptr {
	var err error
	switch msg {
	case 0x0084: // WM_NCHITTEST: let Windows drag opaque pixels like a caption.
		return 2 // HTCAPTION; zero-alpha pixels already pass through layered windows.
	case 0x00a4: // WM_NCRBUTTONDOWN: suppress the system menu.
		return 0
	case 0x00a5, 0x007b: // WM_NCRBUTTONUP, WM_CONTEXTMENU
		err = a.menu(coords(l))
	case 0x020a: // WM_MOUSEWHEEL: accumulate partial high-resolution wheel ticks.
		a.wheel += wheelDelta(w)
		a.size = resize(a.size, a.wheel/120)
		a.wheel %= 120
		return 0
	case 0x02e0: // WM_DPICHANGED: resize on the next frame, outside the move callback.
		a.dpi = int(w & 0xffff)
		return 0
	case 0x0113: // WM_TIMER
		if w == 1 {
			a.motion.tick()
			err = a.paint(nil)
		}
	case 0x0002: // WM_DESTROY
		killTimer.Call(hwnd, 1)
		a.hwnd = 0
		postQuitMessage.Call(0)
		return 0
	default:
		if msg == 0x00a1 { // WM_NCLBUTTONDOWN
			a.motion.react()
		}
		// DefWindowProc handles drag capture, movement, release and WM_CLOSE.
		result, _, _ := defWindowProc.Call(hwnd, uintptr(msg), w, l)
		return result
	}
	if err != nil {
		a.err = err
		postQuitMessage.Call(1)
	}
	return 0
}

func (a *pet) menu(x, y int32) error {
	menu, _, err := createPopupMenu.Call()
	if menu == 0 {
		return apiError(createPopupMenu, err)
	}
	defer destroyMenu.Call(menu)
	add := func(parent, flags, id uintptr, label string) error {
		text, _ := syscall.UTF16PtrFromString(label)
		if ok, _, err := appendMenu.Call(parent, flags, id, uintptr(unsafe.Pointer(text))); ok == 0 {
			return apiError(appendMenu, err)
		}
		return nil
	}
	sub, _, err := createPopupMenu.Call()
	if sub == 0 {
		return apiError(createPopupMenu, err)
	}
	if err := add(menu, 0x10 /* MF_POPUP */, sub, "程序动作"); err != nil {
		destroyMenu.Call(sub) // the parent owns it only after successful insertion
		return err
	}
	const firstAction = 100
	for i, item := range actions {
		if err := add(sub, 0, firstAction+uintptr(i), item.label); err != nil {
			return err
		}
	}
	for i, label := range []string{"放大 (+)", "缩小 (-)", "恢复默认大小", "退出"} {
		if err := add(menu, 0, uintptr(i+1), label); err != nil {
			return err
		}
	}
	setForegroundWindow.Call(a.hwnd)
	id, _, _ := trackPopupMenu.Call(menu, 0x102 /* TPM_RETURNCMD | TPM_RIGHTBUTTON */, uintptr(x), uintptr(y), 0, a.hwnd, 0)
	switch id {
	case 1:
		a.size = resize(a.size, 1)
	case 2:
		a.size = resize(a.size, -1)
	case 3:
		a.size = baseSize
	case 4:
		if ok, _, err := destroyWindow.Call(a.hwnd); ok == 0 {
			return apiError(destroyWindow, err)
		}
	default:
		if id >= firstAction && id < firstAction+uintptr(len(actions)) {
			a.motion.play(action(id - firstAction))
		}
	}
	return nil
}
