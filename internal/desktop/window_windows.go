package desktop

import (
	"context"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"syscall"
	"unsafe"

	"github.com/wailsapp/go-webview2/pkg/edge"
	"github.com/wailsapp/go-webview2/webviewloader"
	"golang.org/x/sys/windows"
	"golang.org/x/sys/windows/registry"
)

var (
	user32        = windows.NewLazySystemDLL("user32.dll")
	kernel32      = windows.NewLazySystemDLL("kernel32.dll")
	comdlg32      = windows.NewLazySystemDLL("comdlg32.dll")
	postMessage   = user32.NewProc("PostMessageW")
	defWindowProc = user32.NewProc("DefWindowProcW")
	showWindow    = user32.NewProc("ShowWindow")
	isZoomed      = user32.NewProc("IsZoomed")
	getDPI        = user32.NewProc("GetDpiForWindow")
	copyMemory    = kernel32.NewProc("RtlMoveMemory")
)

const (
	wmClose = 0x10
	wmReply = 0x8001 // WM_APP+1, no pointers cross the native message queue
	wmReady = 0x8002
)

type windowClass struct {
	style                         uint32
	proc                          uintptr
	classExtra, windowExtra       int32
	instance, icon, cursor, brush uintptr
	menu, name                    *uint16
}

type point struct{ x, y int32 }
type rect struct{ left, top, right, bottom int32 }
type message struct {
	hwnd           uintptr
	id             uint32
	wParam, lParam uintptr
	time           uint32
	pt             point
	private        uint32
}

type window struct {
	hwnd                     uintptr
	view                     *edge.Chromium
	page                     *edge.ICoreWebView2
	ready, closed, maximized bool
	err                      error
	requests                 chan request
	replies                  chan string
}

// Run owns the window and the host. WebView2 callbacks and all COM calls on
// the view stay on the thread that pumps its messages.
func Run(app *Launcher) error {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	defer app.Close()
	if version, err := webviewloader.GetAvailableCoreWebView2BrowserVersionString(""); err != nil || version == "" {
		return errors.New("请安装或修复 Microsoft Edge WebView2 运行时，再启动 OpenLive")
	}
	if set := user32.NewProc("SetProcessDpiAwarenessContext"); set.Find() == nil {
		set.Call(^uintptr(3)) // PER_MONITOR_AWARE_V2
	} else {
		user32.NewProc("SetProcessDPIAware").Call()
	}
	w := &window{view: edge.NewChromium(), requests: make(chan request, 64), replies: make(chan string, 64)}
	name, _ := windows.UTF16PtrFromString("OpenLive")
	title, _ := windows.UTF16PtrFromString("OpenLiveGo")
	instance, _, _ := kernel32.NewProc("GetModuleHandleW").Call(0)
	icon, _, _ := user32.NewProc("LoadIconW").Call(instance, 1)
	cursor, _, _ := user32.NewProc("LoadCursorW").Call(0, 32512)
	wc := windowClass{proc: syscall.NewCallback(w.proc), instance: instance, icon: icon, cursor: cursor, name: name}
	if ok, _, err := user32.NewProc("RegisterClassW").Call(uintptr(unsafe.Pointer(&wc))); ok == 0 {
		return fmt.Errorf("注册启动器窗口失败：%w", err)
	}
	defer user32.NewProc("UnregisterClassW").Call(uintptr(unsafe.Pointer(name)), instance)
	var work rect
	if ok, _, err := user32.NewProc("SystemParametersInfoW").Call(0x30, 0, uintptr(unsafe.Pointer(&work)), 0); ok == 0 {
		return err
	}
	dpi := uintptr(96)
	if p := user32.NewProc("GetDpiForSystem"); p.Find() == nil {
		dpi, _, _ = p.Call()
	}
	width, height := work.right-work.left, work.bottom-work.top
	x := min(width*94/100, 1180*int32(dpi)/96)
	y := min(height*94/100, 820*int32(dpi)/96)
	const style = 0x00cf0000 | 0x02000000 // WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN
	hwnd, _, err := user32.NewProc("CreateWindowExW").Call(0, uintptr(unsafe.Pointer(name)), uintptr(unsafe.Pointer(title)), style,
		uintptr(work.left+(width-x)/2), uintptr(work.top+(height-y)/2), uintptr(x), uintptr(y), 0, 0, instance, 0)
	if hwnd == 0 {
		return fmt.Errorf("创建启动器窗口失败：%w", err)
	}
	w.hwnd = hwnd
	defer func() {
		if !w.closed {
			user32.NewProc("DestroyWindow").Call(hwnd)
		}
	}()
	app.pick = func(kind string) string { return pickFolder(hwnd, kind) }
	app.pickFile = func(kind string) (string, error) {
		if kind != "plugin" {
			return "", errors.New("不支持的文件类型")
		}
		return pickPluginZip(hwnd)
	}
	app.open = func(target string) error {
		url, err := windows.UTF16PtrFromString(target)
		if err != nil {
			return err
		}
		return windows.ShellExecute(windows.Handle(hwnd), nil, url, nil, nil, 1)
	}
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	go w.serve(ctx, app)
	user32.NewProc("SetTimer").Call(hwnd, 1, 30000, 0)
	if err := w.embed(); err != nil {
		return err
	}
	var msg message
	get := user32.NewProc("GetMessageW")
	translate, dispatch := user32.NewProc("TranslateMessage"), user32.NewProc("DispatchMessageW")
	for !w.closed {
		r, _, err := get.Call(uintptr(unsafe.Pointer(&msg)), 0, 0, 0)
		if int32(r) == -1 {
			return err
		}
		if r == 0 {
			break
		}
		translate.Call(uintptr(unsafe.Pointer(&msg)))
		dispatch.Call(uintptr(unsafe.Pointer(&msg)))
	}
	return w.err
}

// The launcher draws its own caption and resize strips. Constrain a maximized
// borderless window to the current monitor's work area, not the taskbar.
func windowLimits(hwnd, param uintptr) {
	var sizes struct{ reserved, size, position, minimum, maximum point }
	var monitor struct {
		size         uint32
		bounds, work rect
		flags        uint32
	}
	monitor.size = uint32(unsafe.Sizeof(monitor))
	h, _, _ := user32.NewProc("MonitorFromWindow").Call(hwnd, 2)
	if ok, _, _ := user32.NewProc("GetMonitorInfoW").Call(h, uintptr(unsafe.Pointer(&monitor))); ok == 0 {
		return
	}
	copyMemory.Call(uintptr(unsafe.Pointer(&sizes)), param, unsafe.Sizeof(sizes))
	work := monitor.work
	sizes.position = point{work.left - monitor.bounds.left, work.top - monitor.bounds.top}
	sizes.size = point{work.right - work.left, work.bottom - work.top}
	dpi := uintptr(96)
	if getDPI.Find() == nil {
		dpi, _, _ = getDPI.Call(hwnd)
	}
	sizes.minimum = point{min(sizes.size.x, 900*int32(dpi)/96), min(sizes.size.y, 640*int32(dpi)/96)}
	copyMemory.Call(param, uintptr(unsafe.Pointer(&sizes)), unsafe.Sizeof(sizes))
}

func (w *window) proc(hwnd, msg, wp, lp uintptr) uintptr {
	switch msg {
	case 0x83: // WM_NCCALCSIZE: give the original titlebar the full client area
		return 0
	case 0x24: // WM_GETMINMAXINFO
		windowLimits(hwnd, lp)
		return 0
	case 0x02e0: // WM_DPICHANGED
		var area rect
		copyMemory.Call(uintptr(unsafe.Pointer(&area)), lp, unsafe.Sizeof(area))
		user32.NewProc("SetWindowPos").Call(hwnd, 0, uintptr(area.left), uintptr(area.top), uintptr(area.right-area.left), uintptr(area.bottom-area.top), 0x14)
		return 0
	case 3: // WM_MOVE
		if w.page != nil {
			_ = w.view.NotifyParentWindowPositionChanged()
		}
	case 5: // WM_SIZE
		if w.page != nil && wp != 1 {
			w.view.Resize()
			if w.ready && w.maximized != (wp == 2) {
				w.maximized = wp == 2
				if w.maximized {
					w.view.Eval(`window.setWindowState?.('maximized')`)
				} else {
					w.view.Eval(`window.setWindowState?.('normal')`)
				}
			}
		}
	case 7: // WM_SETFOCUS
		if w.page != nil && w.ready {
			w.view.Focus()
		}
	case wmReady:
		if !w.ready {
			w.ready = true
			user32.NewProc("KillTimer").Call(hwnd, 1)
			showWindow.Call(hwnd, 1)
			user32.NewProc("SetForegroundWindow").Call(hwnd)
		}
		return 0
	case wmReply:
		select {
		case response := <-w.replies:
			w.reply(response)
		default:
		}
		return 0
	case 0x113: // WM_TIMER
		if wp == 1 && !w.ready {
			w.fail(errors.New("启动器界面加载超时，请修复 WebView2 运行时或重新构建 OpenLive"))
		}
		return 0
	case 2: // WM_DESTROY
		w.closed = true
		w.view.ShuttingDown()
		if w.page != nil {
			w.page.Release()
			w.page = nil
			controller := w.view.GetController()
			// go-webview2 exposes Close through the Controller3 vtable.
			if c := controller.GetICoreWebView2Controller3(); c != nil {
				c.Vtbl.Close.Call(uintptr(unsafe.Pointer(c)))
				c.Vtbl.Release.Call(uintptr(unsafe.Pointer(c)))
			}
			controller.Release()
		}
		user32.NewProc("PostQuitMessage").Call(0)
		return 0
	}
	r, _, _ := defWindowProc.Call(hwnd, msg, wp, lp)
	return r
}

func (w *window) command(method, action string) map[string]any {
	zoomed, _, _ := isZoomed.Call(w.hwnd)
	if method == "window_state" {
		return map[string]any{"ok": true, "maximized": zoomed != 0}
	}
	if method == "window_dblclick" {
		action = "toggle-maximize"
	}
	switch method {
	case "window_drag", "window_resize":
		hit := uintptr(2) // HTCAPTION
		if method == "window_resize" {
			hit = map[string]uintptr{"left": 10, "right": 11, "top": 12, "top-left": 13, "top-right": 14, "bottom": 15, "bottom-left": 16, "bottom-right": 17}[action]
			if hit == 0 || zoomed != 0 {
				return failure("无法调整窗口大小")
			}
		}
		pos, _, _ := user32.NewProc("GetMessagePos").Call()
		user32.NewProc("ReleaseCapture").Call()
		postMessage.Call(w.hwnd, 0xa1, hit, pos) // WM_NCLBUTTONDOWN, outside the WebView callback
	case "window_command", "window_dblclick":
		switch action {
		case "minimize":
			postMessage.Call(w.hwnd, 0x112, 0xf020, 0)
		case "toggle-maximize":
			cmd := uintptr(0xf030)
			if zoomed != 0 {
				cmd = 0xf120
			}
			postMessage.Call(w.hwnd, 0x112, cmd, 0)
		case "close":
			postMessage.Call(w.hwnd, wmClose, 0, 0)
		default:
			return failure("未知窗口操作")
		}
	default:
		return failure("未知窗口操作")
	}
	return success("")
}

type openFileName struct {
	structSize    uint32
	owner         uintptr
	instance      uintptr
	filter        *uint16
	customFilter  *uint16
	maxCustom     uint32
	filterIndex   uint32
	file          *uint16
	maxFile       uint32
	fileTitle     *uint16
	maxFileTitle  uint32
	initialDir    *uint16
	title         *uint16
	flags         uint32
	fileOffset    uint16
	fileExtension uint16
	defaultExt    *uint16
	customData    uintptr
	hook          uintptr
	template      *uint16
	reserved      uintptr
	reserved2     uint32
	flagsEx       uint32
}

func pickPluginZip(owner uintptr) (string, error) {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	filter := append(windows.StringToUTF16("ZIP 压缩文件 (*.zip)"), windows.StringToUTF16("*.zip")...)
	filter = append(filter, windows.StringToUTF16("所有文件 (*.*)")...)
	filter = append(filter, windows.StringToUTF16("*.*")...)
	filter = append(filter, 0)
	path := make([]uint16, 32768)
	title, _ := windows.UTF16PtrFromString("选择 OpenLiveGo 插件 ZIP")
	defaultExt, _ := windows.UTF16PtrFromString("zip")
	info := openFileName{
		structSize: uint32(unsafe.Sizeof(openFileName{})), owner: owner, filter: &filter[0],
		filterIndex: 1, file: &path[0], maxFile: uint32(len(path)), title: title,
		flags:      0x00000004 | 0x00000008 | 0x00001000 | 0x00000800 | 0x00080000,
		defaultExt: defaultExt,
	}
	ok, _, _ := comdlg32.NewProc("GetOpenFileNameW").Call(uintptr(unsafe.Pointer(&info)))
	if ok != 0 {
		return windows.UTF16ToString(path), nil
	}
	if code, _, _ := comdlg32.NewProc("CommDlgExtendedError").Call(); code == 0 {
		return "", errFilePickerCancelled
	}
	return "", errors.New("Windows ZIP 文件选择器失败")
}

// Read only local uninstall keys. The caller can stop at the first verified
// installation; registry values are never treated as commands.
func uninstallEntries(yield func(uninstallEntry) bool) {
	const path = `SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall`
	for _, hive := range []registry.Key{registry.CURRENT_USER, registry.LOCAL_MACHINE} {
		for _, view := range []uint32{registry.WOW64_64KEY, registry.WOW64_32KEY} {
			root, err := registry.OpenKey(hive, path, registry.ENUMERATE_SUB_KEYS|view)
			if err != nil {
				continue
			}
			names, _ := root.ReadSubKeyNames(-1)
			root.Close()
			for _, name := range names {
				key, err := registry.OpenKey(hive, path+`\`+name, registry.QUERY_VALUE|view)
				if err != nil {
					continue
				}
				more := yield(func(field string) string {
					value, typ, err := key.GetStringValue(field)
					if err == nil && typ == registry.EXPAND_SZ && field != "DisplayName" {
						value, err = registry.ExpandString(value)
					}
					if err != nil {
						return ""
					}
					return value
				})
				key.Close()
				if !more {
					return
				}
			}
		}
	}
}

// Only inspect the specified local volume. A drive letter alone may refer to
// a mapped network share, and a junction along the way can redirect the probe.
func localCompanionDir(dir string) bool {
	volume := filepath.VolumeName(dir)
	if len(volume) != 2 || volume[1] != ':' || !filepath.IsAbs(dir) {
		return false
	}
	root := volume + `\`
	drive, err := windows.UTF16PtrFromString(root)
	if err != nil {
		return false
	}
	switch windows.GetDriveType(drive) {
	case windows.DRIVE_FIXED, windows.DRIVE_REMOVABLE, windows.DRIVE_RAMDISK:
	default:
		return false
	}
	for part := range strings.SplitSeq(filepath.Clean(dir)[len(root):], `\`) {
		if !filepath.IsLocal(part) {
			return false
		}
		root = filepath.Join(root, part)
		if info, err := os.Lstat(root); err != nil || !info.IsDir() {
			return false
		}
	}
	return true
}

func pickFolder(owner uintptr, kind string) string {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	if err := windows.CoInitializeEx(0, windows.COINIT_APARTMENTTHREADED); err != nil && err != windows.Errno(1) {
		return ""
	}
	defer windows.CoUninitialize()
	shell := windows.NewLazySystemDLL("shell32.dll")
	label := "选择 " + map[string]string{"obs": "OBS Studio", "companion": "抖音直播伴侣"}[kind] + " 安装目录"
	if kind == "plugins" {
		label = "选择含 catalog-go.json 的插件市场目录"
	}
	title, _ := windows.UTF16PtrFromString(label)
	var display, path [windows.MAX_PATH]uint16
	info := struct {
		owner, root     uintptr
		display, title  *uint16
		flags           uint32
		callback, param uintptr
		image           int32
	}{owner: owner, display: &display[0], title: title, flags: 0x51}
	item, _, _ := shell.NewProc("SHBrowseForFolderW").Call(uintptr(unsafe.Pointer(&info)))
	if item == 0 {
		return ""
	}
	defer windows.NewLazySystemDLL("ole32.dll").NewProc("CoTaskMemFree").Call(item)
	if ok, _, _ := shell.NewProc("SHGetPathFromIDListW").Call(item, uintptr(unsafe.Pointer(&path[0]))); ok == 0 {
		return ""
	}
	return windows.UTF16ToString(path[:])
}
