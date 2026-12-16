package desktop

import (
	"context"
	"encoding/json"
	"fmt"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/cv-superding/OpenLiveGo/internal/live"
)

func testLauncher(t *testing.T) (*Launcher, string) {
	t.Helper()
	root := t.TempDir()
	dir := filepath.Join(root, "dafeiyu-vtuber")
	if err := os.MkdirAll(filepath.Join(dir, "overlay", "avatar"), 0700); err != nil {
		t.Fatal(err)
	}
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	port := l.Addr().(*net.TCPAddr).Port
	l.Close()
	for name, content := range map[string]string{"config.yaml": fmt.Sprintf("server: {port: %d}\n", port), "overlay/avatar/index.html": "<!doctype html>"} {
		if err := os.WriteFile(filepath.Join(dir, name), []byte(content), 0600); err != nil {
			t.Fatal(err)
		}
	}
	app := NewLauncher(root, "", 0, live.Options{TTS: "tone"})
	t.Cleanup(app.Close)
	return app, fmt.Sprintf("http://127.0.0.1:%d", port)
}
func invoke(t *testing.T, app *Launcher, method string, params ...any) map[string]any {
	t.Helper()
	var args []json.RawMessage
	for _, value := range params {
		b, err := json.Marshal(value)
		if err != nil {
			t.Fatal(err)
		}
		args = append(args, b)
	}
	return app.Call(context.Background(), method, args)
}
func TestWindowAndHostHaveSeparateLifetimes(t *testing.T) {
	app, base := testLauncher(t)
	if invoke(t, app, "get_status")["ok"] != false {
		t.Fatal("opening launcher should not start host")
	}
	if v := invoke(t, app, "start_host", "live"); v["ok"] != false {
		t.Fatal("unexpected direct broadcast")
	}
	check := func(want bool) {
		t.Helper()
		d := invoke(t, app, "check")
		if d["items"].(map[string]any)["host"].(map[string]any)["ok"] != want {
			t.Fatal(d)
		}
	}
	check(false)
	if v := invoke(t, app, "start_host", "preview"); v["ok"] != true || v["mode"] != "preview" {
		t.Fatal(v)
	}
	check(true)
	if v := invoke(t, app, "test_chat", "小蓝", "测试窗口", "danmaku"); v["ok"] != true {
		t.Fatal(v)
	}
	st := invoke(t, app, "get_status")
	if st["mode"] != "offline" || st["linkReady"] != false || st["queue_size"] != 1.0 {
		t.Fatal(st)
	}
	if v := invoke(t, app, "stream", "start"); v["ok"] != true {
		t.Fatal(v)
	}
	if v := invoke(t, app, "stream", "end"); v["ok"] != true {
		t.Fatal(v)
	}
	if v := invoke(t, app, "restart_host"); v["ok"] != true {
		t.Fatal(v)
	}
	client := http.Client{Timeout: 2 * time.Second}
	res, err := client.Get(base + "/health")
	if err != nil {
		t.Fatal(err)
	}
	res.Body.Close()
	if res.StatusCode != 200 {
		t.Fatal(res.Status)
	}
	if v := invoke(t, app, "stop_host"); v["ok"] != true {
		t.Fatal(v)
	}
	check(false)
	if v := invoke(t, app, "start_host", "preview"); v["ok"] != true {
		t.Fatal(v)
	}
	app.Close()
	if res, err := client.Get(base + "/health"); err == nil {
		res.Body.Close()
		t.Fatal("orphaned host after closing window")
	}
	if v := invoke(t, app, "start_host", "preview"); v["ok"] == true {
		t.Fatal("restarted after shutdown")
	}
}

func TestBrowserRequiresExplicitPreviewOfRunningHost(t *testing.T) {
	app, base := testLauncher(t)
	var opened []string
	app.open = func(url string) error {
		opened = append(opened, url)
		return nil
	}
	if invoke(t, app, "open_preview")["ok"] != false {
		t.Fatal("preview needs a running host")
	}
	for _, method := range []string{"check", "start_host", "get_status", "restart_host"} {
		if result := invoke(t, app, method); result["ok"] != true {
			t.Fatalf("%s: %v", method, result)
		}
	}
	if len(opened) != 0 {
		t.Fatal("unexpected browser launch", opened)
	}
	if invoke(t, app, "open_preview")["ok"] != true || len(opened) != 1 || opened[0] != base+"/overlay/preview/?avatar" {
		t.Fatal("expected only the local avatar preview", opened)
	}
}

func TestDesktopExportRequiresSavedRevision(t *testing.T) {
	app, _ := testLauncher(t)
	initial := invoke(t, app, "get_obs_config")
	updated := invoke(t, app, "save_runtime_config", map[string]any{
		"revision": initial["revision"], "server": map[string]int{"port": 10123},
	})
	if updated["ok"] != true || updated["revision"] == initial["revision"] {
		t.Fatal(updated)
	}
	if out := invoke(t, app, "make_obs_scene", initial["revision"]); out["conflict"] != true {
		t.Fatal("stale editor must not export unrelated changes", out)
	}
	if _, err := os.Stat(filepath.Join(app.root, layoutScene)); !os.IsNotExist(err) {
		t.Fatal("stale export created a file")
	}
	if out := invoke(t, app, "make_obs_scene", updated["revision"]); out["ok"] != true || out["sceneReady"] != false {
		t.Fatal(out)
	}
}

func TestLauncherSurvivesPortConflict(t *testing.T) {
	app, base := testLauncher(t)
	l, err := net.Listen("tcp", base[len("http://"):])
	if err != nil {
		t.Fatal(err)
	}
	defer l.Close()
	if v := invoke(t, app, "start_host", "preview"); v["ok"] != false || v["message"] == "" {
		t.Fatal(v)
	}
	if v := invoke(t, app, "get_status"); v["ok"] != false {
		t.Fatal(v)
	}
	if v := invoke(t, app, "check"); v["items"] == nil {
		t.Fatal("launcher no longer usable", v)
	}
}
