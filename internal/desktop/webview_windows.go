package desktop

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"unsafe"

	"github.com/cv-superding/OpenLiveGo/internal/startup"
	"github.com/wailsapp/go-webview2/pkg/edge"
)

type request struct {
	ID     uint64            `json:"id"`
	Method string            `json:"method"`
	Args   []json.RawMessage `json:"args"`
}

func (w *window) fail(err error) {
	if w.closed || w.err != nil {
		return
	}
	w.err = err
	postMessage.Call(w.hwnd, wmClose, 0, 0)
}

func (w *window) embed() error {
	cache, err := os.UserCacheDir()
	if err != nil {
		return err
	}
	v := w.view
	v.DataPath = filepath.Join(cache, "OpenLive", "WebView2")
	v.SetErrorCallback(func(err error) {
		// The loader terminates the process on a fatal COM error.
		startup.ReportError("OpenLive 启动器错误", fmt.Errorf("请检查 Microsoft Edge WebView2 运行时：%w", err))
		postMessage.Call(w.hwnd, wmClose, 0, 0)
	})
	v.ProcessFailedCallback = func(_ *edge.ICoreWebView2, args *edge.ICoreWebView2ProcessFailedEventArgs) {
		kind, err := args.GetProcessFailedKind()
		if err == nil && (kind == edge.COREWEBVIEW2_PROCESS_FAILED_KIND_BROWSER_PROCESS_EXITED || kind == edge.COREWEBVIEW2_PROCESS_FAILED_KIND_RENDER_PROCESS_EXITED) {
			w.fail(errors.New("启动器的 WebView2 进程已退出，请重新启动 OpenLive"))
		}
	}
	v.NavigationCompletedCallback = func(page *edge.ICoreWebView2, _ *edge.ICoreWebView2NavigationCompletedEventArgs) {
		source, err := page.GetSource()
		if err != nil || source != launcherPage {
			w.fail(errors.New("未能加载内置的启动器页面"))
		}
	}
	v.MessageCallback = w.receive
	v.WebResourceRequestedCallback = w.resource
	v.SetGlobalPermission(edge.CoreWebView2PermissionStateDeny)
	if !v.Embed(w.hwnd) || w.closed || v.GetController() == nil {
		return errors.New("无法初始化 WebView2 窗口")
	}
	w.page, err = v.GetController().GetCoreWebView2()
	if err != nil {
		return err
	}
	settings, err := v.GetSettings()
	if err != nil {
		return err
	}
	defer settings.Release()
	_ = settings.PutAreDevToolsEnabled(false)
	_ = settings.PutAreDefaultContextMenusEnabled(false)
	_ = settings.PutIsStatusBarEnabled(false)
	_ = settings.PutIsZoomControlEnabled(false)
	_ = settings.PutAreHostObjectsAllowed(false)
	_ = v.AllowExternalDrag(false)
	if c := v.GetController().GetICoreWebView2Controller3(); c != nil {
		_ = c.PutShouldDetectMonitorScaleChanges(true)
		c.Vtbl.Release.Call(uintptr(unsafe.Pointer(c)))
	}
	v.AddWebResourceRequestedFilter("*", edge.COREWEBVIEW2_WEB_RESOURCE_CONTEXT_ALL)
	v.Resize()
	v.Navigate(launcherPage)
	return v.Show()
}

func (w *window) resource(req *edge.ICoreWebView2WebResourceRequest, args *edge.ICoreWebView2WebResourceRequestedEventArgs) {
	uri, err := req.GetUri()
	if err != nil {
		w.fail(err)
		return
	}
	data, mime := asset(uri)
	status, reason := 200, "OK"
	if data == nil {
		// Thumbnails are the only files fetched from the running host.
		if u, err := url.Parse(uri); err == nil && u.Scheme == "http" && u.User == nil && (u.Hostname() == "127.0.0.1" || u.Hostname() == "::1") && strings.HasPrefix(u.Path, "/overlay/media/") {
			return
		}
		status, reason, mime = 404, "Not Found", "text/plain"
	}
	headers := "Content-Type: " + mime + "\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nReferrer-Policy: no-referrer\r\n"
	if uri == launcherPage {
		headers += "Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: http://127.0.0.1:* http://[::1]:*; media-src data: http://127.0.0.1:* http://[::1]:*; base-uri 'none'; frame-ancestors 'none'; form-action 'none'\r\n"
	}
	// go-webview2 v1.0.22 shadows its stream variable in CreateWebResourceResponse.
	// Set the bytes explicitly; passing them to the constructor serves an empty page.
	response, err := w.view.Environment().CreateWebResourceResponse(nil, status, reason, headers)
	if err != nil {
		w.fail(err)
		return
	}
	defer response.Release()
	if len(data) > 0 {
		if err := response.PutByteContent(data); err != nil {
			w.fail(err)
			return
		}
	}
	if err := args.PutResponse(response); err != nil {
		w.fail(err)
	}
}

func (w *window) receive(text string, _ *edge.ICoreWebView2, event *edge.ICoreWebView2WebMessageReceivedEventArgs) {
	if w.closed || len(text) > 33<<20 {
		return
	}
	if source, err := event.GetSource(); err != nil || source != launcherPage {
		return
	}
	var req request
	if json.Unmarshal([]byte(text), &req) != nil || req.ID == 0 {
		return
	}
	if len(text) > 2<<20 && req.Method != "plugin_control" {
		w.reply(req.response(failure("请求超过限额")))
		return
	}
	switch {
	case req.Method == "launcher_error":
		var line int
		if len(req.Args) == 1 {
			_ = json.Unmarshal(req.Args[0], &line)
		}
		if !w.ready {
			w.fail(fmt.Errorf("内置启动器初始化失败（脚本第 %d 行），请重新构建 OpenLive", line))
		}
	case req.Method == "launcher_ready":
		postMessage.Call(w.hwnd, wmReady, 0, 0)
		w.reply(req.response(success("")))
	case strings.HasPrefix(req.Method, "window_"):
		w.reply(req.response(w.command(req.Method, arg(req.Args, 0))))
	default:
		select {
		case w.requests <- req:
		default:
			w.reply(req.response(failure("操作较多，请稍后重试")))
		}
	}
}

func (req request) response(result map[string]any) string {
	data, _ := json.Marshal(map[string]any{"id": req.ID, "result": result})
	return string(data)
}

func (w *window) reply(text string) {
	if w.page == nil || w.closed {
		return
	}
	if source, err := w.page.GetSource(); err == nil && source == launcherPage {
		if err := w.page.PostWebMessageAsString(text); err != nil {
			w.fail(err)
		}
	}
}

// File and host operations are serialized off the UI thread. Only the window
// procedure posts the resulting JSON back to WebView2.
func (w *window) serve(ctx context.Context, app *Launcher) {
	for {
		select {
		case <-ctx.Done():
			return
		case req := <-w.requests:
			result := app.Call(ctx, req.Method, req.Args)
			select {
			case <-ctx.Done():
				return
			case w.replies <- req.response(result):
				postMessage.Call(w.hwnd, wmReply, 0, 0)
			}
		}
	}
}
