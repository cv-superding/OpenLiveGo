package desktop

import (
	"context"
	"encoding/json"
	"errors"
	"net"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/cv-superding/OpenLiveGo/internal/relay"
)

func relayLauncher(t *testing.T) *Launcher {
	t.Helper()
	app, _ := testLauncher(t)
	const adapter = "plugins/go/livego"
	if err := os.CopyFS(filepath.Join(app.root, adapter), os.DirFS(filepath.Join("../..", adapter))); err != nil {
		t.Fatal(err)
	}
	app.plugins = extensionManager(t, app.root)
	return app
}

func TestRelayIsOptionalAndIndependentOfHost(t *testing.T) {
	app := relayLauncher(t)
	status := func() map[string]any { return invoke(t, app, "get_relay_status") }
	if s := status(); s["ok"] != true || s["installed"] != false || s["enabled"] != false || s["running"] != false {
		t.Fatal("unexpected default relay state", s)
	}
	for _, method := range []string{"start_relay", "download_relay", "get_relay_key"} {
		if invoke(t, app, method)["ok"] != false {
			t.Fatal("allowed before install", method)
		}
	}
	if s := invoke(t, app, "install_plugin", "livego"); s["ok"] != true || status()["enabled"] != false {
		t.Fatal("installation must not enable the plugin")
	}
	if invoke(t, app, "start_relay")["ok"] != false {
		t.Fatal("started disabled plugin")
	}
	if invoke(t, app, "start_host")["ok"] != true {
		t.Fatal("preview startup failed")
	}
	if s := invoke(t, app, "set_plugin_enabled", "livego", true); s["ok"] != true || s["restartRequired"] != false {
		t.Fatal("relay requested host restart")
	}
	items := invoke(t, app, "list_plugins")["items"].([]map[string]any)
	if len(items) != 1 || items[0]["consumer"] != "launcher" || items[0]["description"] == nil || items[0]["readme"] == nil {
		t.Fatal("missing desktop adapter metadata")
	}
	invoke(t, app, "stop_host")
	if s := status(); s["enabled"] != true || s["prepared"] != false || s["downloading"] != false || s["running"] != false {
		t.Fatal("enable should only change plugin state", s)
	}
	for _, method := range []string{"download_relay", "get_relay_key", "get_relay_status", "start_relay", "stop_relay"} {
		if invoke(t, app, method, "other.exe")["ok"] != false {
			t.Fatal("accepted arguments", method)
		}
	}
	if invoke(t, app, "start_relay")["ok"] != false {
		t.Fatal("started without verified release")
	}
	if _, err := os.Stat(filepath.Join(app.root, "dafeiyu-vtuber/runtime/livego")); !os.IsNotExist(err) {
		t.Fatal("implicit download or cache creation")
	}
}

type testRelay struct {
	state    relay.State
	download func(context.Context) error
}

func (r *testRelay) Prepared() bool                     { return r.download == nil }
func (r *testRelay) Download(ctx context.Context) error { return r.download(ctx) }
func (r *testRelay) Status(context.Context) relay.State { return r.state }
func (r *testRelay) Start(context.Context) error {
	r.state = relay.State{Running: true, Server: "rtmp://127.0.0.1:1935/live", Key: "local-test-code"}
	return nil
}
func (r *testRelay) Stop() { r.state = relay.State{} }

func enableRelay(t *testing.T, app *Launcher) {
	t.Helper()
	if invoke(t, app, "install_plugin", "livego")["ok"] != true || invoke(t, app, "set_plugin_enabled", "livego", true)["ok"] != true {
		t.Fatal("failed to enable LiveGo")
	}
}

func TestRelayCodeRequiresExplicitRequestAndStopsWithOwner(t *testing.T) {
	for _, action := range []string{"stop_relay", "disable", "uninstall_plugin", "close"} {
		t.Run(action, func(t *testing.T) {
			app := relayLauncher(t)
			r := &testRelay{}
			app.relay.service = r
			enableRelay(t, app)
			if r.state.Running {
				t.Fatal("enabled plugin started itself")
			}
			started := invoke(t, app, "start_relay")
			if started["ok"] != true || started["running"] != true || started["receiving"] != false || app.host != nil {
				t.Fatal("start must wait for OBS without a host")
			}
			r.state.Receiving = true
			invoke(t, app, "stop_host")
			s := invoke(t, app, "get_relay_status")
			if s["receiving"] != true || invoke(t, app, "get_relay_key")["key"] != "local-test-code" {
				t.Fatal("missing stream state or code")
			}
			b, _ := json.Marshal([]any{started, s, invoke(t, app, "list_plugins"), r.state})
			if strings.Contains(string(b), "local-test-code") {
				t.Fatal("code in routine replies")
			}
			switch action {
			case "disable":
				invoke(t, app, "set_plugin_enabled", "livego", false)
			case "uninstall_plugin":
				invoke(t, app, action, "livego")
			case "close":
				app.Close()
			default:
				invoke(t, app, action)
			}
			if r.state.Running || invoke(t, app, "get_relay_key")["ok"] != false {
				t.Fatal("relay or code left active")
			}
		})
	}
}

func TestRelayStatusStopsWhenAnotherLauncherDisablesOrRemovesPlugin(t *testing.T) {
	for _, action := range []string{"disable", "uninstall", "corrupt-record"} {
		t.Run(action, func(t *testing.T) {
			app := relayLauncher(t)
			r := &testRelay{}
			app.relay.service = r
			enableRelay(t, app)
			if result := invoke(t, app, "start_relay"); result["ok"] != true || !r.state.Running {
				t.Fatal("fake relay did not start")
			}
			r.state.Receiving = true
			other := extensionManager(t, app.root)
			switch action {
			case "disable":
				extensionRequest(t, app.root, other, false, true, "set_plugin_enabled", "livego", false)
			case "uninstall":
				extensionRequest(t, app.root, other, false, true, "uninstall_plugin", "livego")
			case "corrupt-record":
				extensionPut(t, filepath.Join(app.root, "dafeiyu-vtuber/runtime/go-plugins.json"), "{")
			}
			status := invoke(t, app, "get_relay_status")
			if r.state.Running || r.state.Receiving || app.relay.done != nil {
				t.Error("status polling left a relay active after its plugin became unavailable")
			}
			if action == "corrupt-record" {
				if status["ok"] != false {
					t.Error("status polling accepted an unreadable plugin record")
				}
			} else if status["ok"] != true || status["enabled"] != false || status["running"] != false || status["receiving"] != false || status["server"] != "" {
				t.Error("status polling reported a stale enabled or running relay")
			}
			if action == "uninstall" && status["installed"] != false {
				t.Error("status polling reported a stale installation")
			}
		})
	}
}

// This opt-in exercise uses the same bridge and fixed ports as the EXE.
func TestRelayDesktopRelease(t *testing.T) {
	path := os.Getenv("OPENLIVE_TEST_LIVEGO")
	if path == "" || !relay.Supported() {
		t.Skip("requires the official Windows x64 LiveGo archive")
	}
	app := relayLauncher(t)
	enableRelay(t, app)
	archive, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	dir := filepath.Join(app.root, "dafeiyu-vtuber/runtime/livego")
	if err := os.Mkdir(dir, 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "livego_0.0.20_windows_amd64.tar.gz"), archive, 0600); err != nil {
		t.Fatal(err)
	}
	addresses := []string{"127.0.0.1:1935", "127.0.0.1:7001", "127.0.0.1:7002"}
	for _, addr := range addresses {
		ln, err := net.Listen("tcp4", addr)
		if err != nil {
			t.Skipf("%s already occupied, leaving the existing service alone", addr)
		}
		ln.Close()
	}
	for _, action := range []string{"stop", "disable", "remove", "close"} {
		enableRelay(t, app)
		if s := invoke(t, app, "get_relay_status"); s["prepared"] != true || s["running"] != false {
			t.Fatal("not ready for explicit start")
		}
		s := invoke(t, app, "start_relay")
		if s["ok"] != true || s["server"] != "rtmp://127.0.0.1:1935/live" || s["key"] != nil || s["flv"] != "http://127.0.0.1:7001/live/openlive.flv" || s["hls"] != "http://127.0.0.1:7002/live/openlive.m3u8" {
			t.Fatal("unexpected start result", s["message"])
		}
		if key, _ := invoke(t, app, "get_relay_key")["key"].(string); len(key) != 48 {
			t.Fatal("missing local code")
		}
		switch action {
		case "stop":
			invoke(t, app, "stop_relay")
		case "disable":
			invoke(t, app, "set_plugin_enabled", "livego", false)
		case "remove":
			invoke(t, app, "uninstall_plugin", "livego")
		case "close":
			app.Close()
		}
		for _, addr := range addresses {
			ln, err := net.Listen("tcp4", addr)
			if err != nil {
				t.Fatalf("%s left %s occupied: %v", action, addr, err)
			}
			ln.Close()
		}
		t.Log(action, "released all three media ports")
	}
}

func TestRelayDownloadIsCancellableAndDoesNotBlockLauncher(t *testing.T) {
	app := relayLauncher(t)
	finished := make(chan struct{})
	app.relay.service = &testRelay{download: func(ctx context.Context) error {
		defer close(finished)
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(3 * time.Second):
			return errors.New("download timed out")
		}
	}}
	enableRelay(t, app)
	if s := invoke(t, app, "download_relay"); s["ok"] != true || s["downloading"] != true {
		t.Fatal("missing progress")
	}
	if invoke(t, app, "download_relay")["ok"] != false || invoke(t, app, "start_relay")["ok"] != false {
		t.Fatal("accepted overlapping operation")
	}
	if invoke(t, app, "check")["ok"] != true {
		t.Fatal("launcher unavailable during download")
	}
	invoke(t, app, "set_plugin_enabled", "livego", false)
	select {
	case <-finished:
	case <-time.After(time.Second):
		t.Fatal("disable did not cancel download")
	}
	if s := invoke(t, app, "get_relay_status"); s["enabled"] != false || s["downloading"] != false {
		t.Fatal("stale progress")
	}
}
