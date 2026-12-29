package desktop

import (
	"context"
	"encoding/json"
	"fmt"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/cv-superding/OpenLiveGo/internal/config"
	"github.com/cv-superding/OpenLiveGo/internal/live"
	"github.com/cv-superding/OpenLiveGo/internal/speech"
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

func TestTTSPreviewRejectsStaleHostSettings(t *testing.T) {
	root, dir := prefProject(t)
	prefPut(t, dir, "config.yaml", "{}")
	// A running offline host keeps its own snapshot. No server is started.
	app := &Launcher{root: root, host: &host{cfg: &config.Config{Env: map[string]string{"TTS_PROVIDER": "tone"}}}}
	var calls []string
	app.previewSAPI = func(_ context.Context, text string, _ float64) (speech.Audio, error) {
		calls = append(calls, "windows:"+text)
		return speech.Audio{Ext: ".wav", Data: []byte("mock")}, nil
	}
	app.previewSpeech = func(_ context.Context, _ *http.Client, env map[string]string, text string, offline bool, _ float64) (speech.Audio, error) {
		if offline {
			calls = append(calls, "tone:"+text)
			return speech.Audio{Ext: ".wav", Data: []byte("mock")}, nil
		}
		calls = append(calls, env["TTS_PROVIDER"]+":"+env["EDGE_TTS_VOICE"]+":"+env["EDGE_TTS_RATE"]+":"+text)
		return speech.Audio{Ext: ".mp3", Data: []byte("mock")}, nil
	}
	check := func(want, method string, args ...any) {
		t.Helper()
		calls = nil
		out := invoke(t, app, method, args...)
		if want == "" {
			if len(calls) != 0 || out["ok"] != false || out["audioUrl"] != nil || out["message"] == "" {
				t.Errorf("%s %v: expected rejection without synthesis, got %v, calls %v", method, args, out, calls)
			}
			return
		}
		mime := "audio/wav"
		if strings.HasPrefix(want, "edge:") {
			mime = "audio/mpeg"
		}
		if len(calls) != 1 || calls[0] != want || out["ok"] != true || out["audioUrl"] != "data:"+mime+";base64,bW9jaw==" {
			t.Errorf("%s: want %s, got %v, calls %v", method, want, out, calls)
		}
	}
	check("windows:你好，欢迎来到 OpenLive！", "tts_preview", "", "windows")
	for _, provider := range []string{"elevenlabs", "edge"} {
		prefCall(t, root, "save_env_config", true, map[string]string{"TTS_PROVIDER": provider})
		check("", "tts_preview", "合成测试文本")
	}
	prefCall(t, root, "save_env_config", true, map[string]string{"EDGE_TTS_VOICE": "zh-CN-XiaoyiNeural", "EDGE_TTS_RATE": "+7%"})
	check("windows:你好，欢迎来到 OpenLive！", "tts_check")
	check("", "tts_check", "自定义文本")
	check("", "tts_preview", "文本", "windows")
	check("edge:zh-CN-XiaoyiNeural:+7%:文本", "tts_preview", "文本", "edge")
	prefCall(t, root, "save_env_config", true, map[string]string{"TTS_PROVIDER": "tone"})
	app.host.cfg.Env["TTS_PROVIDER"] = "edge"
	check("", "tts_preview", "文本", "edge")
	check("tone:文本", "tts_preview", "文本", "tone")
}

func TestTTSPreviewFailsClosed(t *testing.T) {
	root, dir := prefProject(t)
	app := &Launcher{root: root}
	app.previewSAPI = func(context.Context, string, float64) (speech.Audio, error) {
		t.Error("unexpected SAPI fallback")
		return speech.Audio{}, nil
	}
	app.previewSpeech = func(context.Context, *http.Client, map[string]string, string, bool, float64) (speech.Audio, error) {
		t.Error("unexpected synthesis")
		return speech.Audio{}, nil
	}
	reject := func(args ...any) {
		t.Helper()
		out := invoke(t, app, "tts_preview", args...)
		msg, _ := out["message"].(string)
		if out["ok"] != false || out["audioUrl"] != nil || msg == "" || strings.Contains(msg, root) || strings.Contains(msg, "PRIVATE") {
			t.Errorf("expected safe rejection for %v, got %v", args, out)
		}
	}
	reject("文本", "windows") // missing config.yaml
	prefPut(t, dir, "config.yaml", "{}")
	for _, provider := range []string{"PRIVATE", "elevenlabs"} {
		prefPut(t, dir, ".env", "TTS_PROVIDER="+provider+"\nELEVENLABS_API_KEY=PRIVATE\nELEVENLABS_VOICE_ID=abc")
		reject("文本", strings.ToLower(provider))
		reject("文本", "windows")
	}
	prefPut(t, dir, ".env", "TTS_PROVIDER=edge\nOTHER=\"unfinished")
	reject("文本", "edge")
	prefPut(t, dir, ".env", "TTS_PROVIDER=edge")
	reject()
	reject(nil, "edge")
	reject("文本", true)
	reject("文本", "edge", map[string]string{"EDGE_TTS_PYTHON": "PRIVATE"})
	reject(strings.Repeat("字", 151), "edge")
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

func TestFolderSelectionDoesNotSaveAfterCancellationOrClose(t *testing.T) {
	for _, closeLauncher := range []bool{false, true} {
		name := "cancel"
		if closeLauncher {
			name = "close"
		}
		t.Run(name, func(t *testing.T) {
			app, _ := testLauncher(t)
			const original = `{"other":{"untouched":true}}`
			settings := filepath.Join(app.root, "launcher_settings.json")
			layoutTestWrite(t, settings, original)
			path := filepath.Join(t.TempDir(), "OBS Studio")
			layoutTestWrite(t, filepath.Join(path, "bin", "64bit", "obs64.exe"), "test executable, never run")
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			var closeDone chan struct{}
			app.pick = func(string) string {
				if !closeLauncher {
					cancel()
					return path
				}
				closeDone = make(chan struct{})
				go func() {
					app.Close()
					close(closeDone)
				}()
				deadline := time.NewTimer(5 * time.Second)
				defer deadline.Stop()
				tick := time.NewTicker(time.Millisecond)
				defer tick.Stop()
				for {
					if app.mu.TryLock() {
						closed := app.closed
						app.mu.Unlock()
						if closed {
							return path
						}
					}
					select {
					case <-deadline.C:
						t.Error("folder picker blocked the launcher from marking itself closed")
						return path
					case <-tick.C:
					}
				}
			}
			args := []json.RawMessage{json.RawMessage(`"obs"`)}
			if result := app.Call(ctx, "choose_folder", args); result["ok"] != false {
				t.Error("cancelled folder selection was accepted")
			}
			if layoutTestRead(t, settings) != original {
				t.Error("cancelled folder selection changed settings")
			}
			if _, err := os.Stat(filepath.Join(app.root, "dafeiyu-vtuber/runtime/launcher_settings.json.bak")); !os.IsNotExist(err) {
				t.Error("cancelled folder selection rotated the settings backup", err)
			}
			if closeDone != nil {
				select {
				case <-closeDone:
				case <-time.After(5 * time.Second):
					t.Fatal("launcher close did not finish after the picker returned")
				}
			}
		})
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
