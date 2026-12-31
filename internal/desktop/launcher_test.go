package desktop

import (
	"context"
	"encoding/json"
	"fmt"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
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
	checkProvider := func(want string) {
		t.Helper()
		calls = nil
		out := invoke(t, app, "get_tts_provider")
		if len(calls) != 0 || len(out) != 2 || out["ok"] != true || out["provider"] != want {
			t.Errorf("want only saved provider %q without synthesis, got %v, calls %v", want, out, calls)
		}
	}
	checkProvider("windows")
	check("windows:你好，欢迎来到 OpenLive！", "tts_preview", "", "windows")
	for _, provider := range []string{"elevenlabs", "edge"} {
		prefCall(t, root, "save_env_config", true, map[string]string{"TTS_PROVIDER": provider})
		checkProvider(provider)
		check("", "tts_preview", "合成测试文本")
		check("", "tts_preview", "", "windows") // provider changed after lookup
	}
	prefCall(t, root, "save_env_config", true, map[string]string{"EDGE_TTS_VOICE": "zh-CN-XiaoyiNeural", "EDGE_TTS_RATE": "+7%"})
	checkProvider("edge")
	check("edge:zh-CN-XiaoyiNeural:+7%:你好，欢迎来到 OpenLive！", "tts_preview", "", "edge")
	check("windows:你好，欢迎来到 OpenLive！", "tts_check")
	check("", "tts_check", "自定义文本")
	check("", "tts_preview", "文本", "windows")
	check("edge:zh-CN-XiaoyiNeural:+7%:文本", "tts_preview", "文本", "edge")
	prefCall(t, root, "save_env_config", true, map[string]string{"TTS_PROVIDER": "tone"})
	app.host.cfg.Env["TTS_PROVIDER"] = "edge"
	check("", "tts_preview", "", "edge")
	checkProvider("tone")
	check("tone:你好，欢迎来到 OpenLive！", "tts_preview", "", "tone")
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
	rejectLookup := func(args ...any) {
		t.Helper()
		out := invoke(t, app, "get_tts_provider", args...)
		msg, _ := out["message"].(string)
		if out["ok"] != false || len(out) != 2 || msg == "" || strings.Contains(msg, root) || strings.Contains(msg, "PRIVATE") {
			t.Errorf("expected safe provider lookup failure, got %v", out)
		}
	}
	rejectLookup()
	reject("文本", "windows") // missing config.yaml
	prefPut(t, dir, "config.yaml", "{}")
	prefPut(t, dir, ".env", "TTS_PROVIDER=PRIVATE")
	rejectLookup()
	for _, provider := range []string{"PRIVATE", "elevenlabs"} {
		prefPut(t, dir, ".env", "TTS_PROVIDER="+provider+"\nELEVENLABS_API_KEY=PRIVATE\nELEVENLABS_VOICE_ID=abc")
		reject("文本", strings.ToLower(provider))
		reject("文本", "windows")
	}
	prefPut(t, dir, ".env", "TTS_PROVIDER=edge\nOTHER=\"unfinished")
	rejectLookup()
	reject("文本", "edge")
	prefPut(t, dir, ".env", "TTS_PROVIDER=edge")
	rejectLookup("windows")
	reject()
	reject(nil, "edge")
	reject("文本", true)
	reject("文本", "edge", map[string]string{"EDGE_TTS_PYTHON": "PRIVATE"})
	reject(strings.Repeat("字", 151), "edge")
}

func TestGameNarrationRejectsBeforeStartingHost(t *testing.T) {
	root := t.TempDir()
	app := NewLauncher(root, "", 0, live.Options{})
	t.Cleanup(app.Close)
	for _, tc := range []struct {
		name   string
		args   []any
		reason string
	}{
		{"empty object", []any{map[string]any{}}, "host_not_running"},
		{"explicit confirmation", []any{map[string]any{"confirm_online": true}}, "host_not_running"},
		{"no argument", nil, "invalid_arguments"},
		{"null", []any{nil}, "invalid_arguments"},
		{"array", []any{[]any{}}, "invalid_arguments"},
		{"string confirmation", []any{map[string]any{"confirm_online": "true"}}, "invalid_arguments"},
		{"null confirmation", []any{map[string]any{"confirm_online": nil}}, "invalid_arguments"},
		{"text injection", []any{map[string]any{"text": "injected"}}, "invalid_arguments"},
		{"context injection", []any{map[string]any{"confirm_online": true, "context": "private"}}, "invalid_arguments"},
		{"extra argument", []any{map[string]any{}, true}, "invalid_arguments"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			got := invoke(t, app, "narrate_current_game", tc.args...)
			if got["ok"] != false || got["accepted"] != false || got["reason"] != tc.reason {
				t.Fatalf("unexpected game narration rejection: %#v", got)
			}
			if app.host != nil {
				t.Fatal("game narration started a host")
			}
		})
	}
	entries, err := os.ReadDir(root)
	if err != nil || len(entries) != 0 {
		t.Fatal("game narration changed the project", entries, err)
	}
}

type gameBridgeHost struct {
	*live.Server
	handler http.Handler
}

func (s *gameBridgeHost) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	s.handler.ServeHTTP(w, r)
}

func TestGameNarrationForwardsOnlyConfirmationAndHonorsFailures(t *testing.T) {
	for _, tc := range []struct {
		name, body, reason string
		payload            map[string]any
		status             int
		accepted           bool
	}{
		{"empty", `{"ok":true,"accepted":true,"reason":"queued","context":"private","api_key":"private"}`, "queued", map[string]any{}, 200, true},
		{"confirmed", `{"ok":true,"accepted":true,"reason":"queued"}`, "queued", map[string]any{"confirm_online": true}, 200, true},
		{"not confirmed", `{"ok":false,"accepted":false,"reason":"online_confirmation_required","error":"private"}`, "online_confirmation_required", map[string]any{"confirm_online": false}, 400, false},
		{"inactive session", `{"ok":false,"accepted":false,"reason":"session_inactive"}`, "session_inactive", map[string]any{}, 409, false},
		{"http error is not accepted", `{"ok":true,"accepted":true,"reason":"queued"}`, "unavailable", map[string]any{}, 503, false},
		{"non json", `<html>private</html>`, "unavailable", map[string]any{}, 500, false},
		{"missing accepted", `{"ok":true,"reason":"queued"}`, "unavailable", map[string]any{}, 200, false},
		{"unknown reason", `{"ok":true,"accepted":true,"reason":"unknown"}`, "unavailable", map[string]any{}, 200, false},
		{"inconsistent success", `{"ok":false,"accepted":true,"reason":"queued"}`, "unavailable", map[string]any{}, 200, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			calls := 0
			app := &Launcher{host: &host{base: "http://127.0.0.1:8765", done: make(chan struct{}), app: &gameBridgeHost{handler: http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				calls++
				if r.Method != http.MethodPost || r.URL.Path != "/api/game/narrate" || r.Header.Get("Origin") != "http://127.0.0.1:8765" {
					t.Fatal("invalid same-origin game request", r.Method, r.URL.Path, r.Header.Get("Origin"))
				}
				var payload map[string]any
				if err := json.NewDecoder(r.Body).Decode(&payload); err != nil {
					t.Fatal(err)
				}
				if len(payload) != len(tc.payload) || payload["confirm_online"] != tc.payload["confirm_online"] {
					t.Fatalf("unexpected forwarded fields: %#v", payload)
				}
				w.WriteHeader(tc.status)
				fmt.Fprint(w, tc.body)
			})}}}
			got := invoke(t, app, "narrate_current_game", tc.payload)
			if calls != 1 || got["ok"] != tc.accepted || got["accepted"] != tc.accepted || got["reason"] != tc.reason {
				t.Fatalf("unexpected narration result: calls=%d result=%#v", calls, got)
			}
			if got["context"] != nil || got["api_key"] != nil || got["error"] != nil {
				t.Fatal("private host response escaped the bridge", got)
			}
			if got := invoke(t, app, "narrate_current_game", map[string]any{"confirm_online": true, "text": "injected"}); got["reason"] != "invalid_arguments" || calls != 1 {
				t.Fatal("injected fields reached the host", got, calls)
			}
		})
	}
}

func TestGameStatusFiltersDiagnosticsWithoutInventingReadiness(t *testing.T) {
	root, manager := extensionProject(t, "game-ets2")
	extensionRequest(t, root, manager, false, true, "install_plugin", "game-ets2")
	extensionRequest(t, root, manager, false, true, "set_plugin_enabled", "game-ets2", true)
	extensionRequest(t, root, manager, false, true, "save_games", map[string]any{
		"active": "saved-truck", "games": []any{map[string]any{"id": "saved-truck", "kind": "ets2", "enabled": true, "baseUrl": "demo"}},
	})
	for _, tc := range []struct {
		name        string
		diagnostics any
		available   bool
	}{
		{"absent", nil, false},
		{"wrong type", "private", false},
		{"no supported contract", map[string]any{"can_narrate": true}, false},
		{"real snapshot", map[string]any{
			"supported": true, "session_active": false, "online": true, "voice_online": true,
			"provider_id": "new-provider", "provider_name": "Running provider", "runtime_status": "running",
			"source_status": "fresh", "demo": true, "observed_at_ms": 1250, "expires_at_ms": 2250,
			"character": "Public character", "location": "Public location", "context_available": true,
			"can_narrate": false, "block_reason": "session_inactive", "context": "private", "api_key": "private",
			"narration": map[string]any{"stage": "blocked", "reason": "session_inactive", "at_ms": 1250, "text": "公开台词", "context": "private"},
		}, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			calls := 0
			app := &Launcher{root: root, plugins: manager, host: &host{base: "http://127.0.0.1:8765", done: make(chan struct{}), app: &gameBridgeHost{handler: http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				calls++
				if r.Method != http.MethodGet || r.URL.Path != "/api/status" {
					t.Fatal("status fetch performed another operation", r.Method, r.URL.Path)
				}
				json.NewEncoder(w).Encode(map[string]any{"ok": true, "since": nil, "game_stream": false, "game_diagnostics": tc.diagnostics})
			})}}}
			status := invoke(t, app, "get_status")
			env := invoke(t, app, "get_game_environment")
			if calls != 2 || env["diagnosticsAvailable"] != tc.available || env["runtimeKnown"] != tc.available {
				t.Fatalf("unexpected runtime availability: calls=%d env=%#v", calls, env)
			}
			if env["game"].(launcherGame).ID != "saved-truck" {
				t.Fatal("running provider overwrote the saved source", env)
			}
			if !tc.available {
				if status["game_diagnostics"] != nil || env["diagnostics"] != nil || env["diagnosticsSource"] != "unavailable" {
					t.Fatal("missing snapshot became valid diagnostics", status, env)
				}
				return
			}
			for _, value := range []any{status["game_diagnostics"], env["diagnostics"]} {
				d, ok := value.(map[string]any)
				if !ok || d["provider_id"] != "new-provider" || d["session_active"] != false || d["can_narrate"] != false || d["block_reason"] != "session_inactive" || d["context_available"] != true {
					t.Fatal("real host diagnostics lost or inferred from game_stream", value)
				}
				if d["context"] != nil || d["api_key"] != nil || d["narration"].(map[string]any)["context"] != nil {
					t.Fatal("private diagnostics escaped the allowlist", d)
				}
			}
			if env["diagnosticsSource"] != "host" {
				t.Fatal("missing diagnostic provenance", env)
			}
		})
	}
}

func TestGameConfirmationRejectsDuplicateKeysAndMalformedJSON(t *testing.T) {
	for _, raw := range []json.RawMessage{
		json.RawMessage(`{"confirm_online":false,"confirm_online":true}`),
		json.RawMessage(`{"confirm_online":true,"confirm_online":true}`),
		json.RawMessage(`{"confirm_online":true} {}`),
		json.RawMessage(`{"confirm_online":true,"text":"injected"}`),
		json.RawMessage{'{', '"', 0xff, '"', ':', 't', 'r', 'u', 'e', '}'},
		json.RawMessage("{\"confirm_online\":true}\x00"),
	} {
		for _, method := range []string{"narrate_current_game", "start_host", "restart_host"} {
			app := NewLauncher(t.TempDir(), "", 0, live.Options{})
			args := []json.RawMessage{raw}
			if method != "narrate_current_game" {
				args = []json.RawMessage{json.RawMessage(`"online"`), raw}
			}
			result := app.Call(context.Background(), method, args)
			if result["ok"] != false || result["reason"] != "invalid_arguments" || app.host != nil {
				t.Fatal("ambiguous cost confirmation was accepted", method, result)
			}
			app.Close()
		}
	}
}

func TestOnlineHostRequiresExplicitStrictConfirmation(t *testing.T) {
	app := NewLauncher(t.TempDir(), "", 0, live.Options{})
	t.Cleanup(app.Close)
	for _, method := range []string{"start_host", "restart_host"} {
		for _, tc := range []struct {
			name   string
			args   []any
			reason string
		}{
			{"missing confirmation", []any{"online"}, "online_confirmation_required"},
			{"empty confirmation", []any{"online", map[string]any{}}, "online_confirmation_required"},
			{"false confirmation", []any{"online", map[string]any{"confirm_online": false}}, "online_confirmation_required"},
			{"string confirmation", []any{"online", map[string]any{"confirm_online": "true"}}, "invalid_arguments"},
			{"null confirmation", []any{"online", nil}, "invalid_arguments"},
			{"injected options", []any{"online", map[string]any{"confirm_online": true, "platform": "bilibili"}}, "invalid_arguments"},
			{"extra args", []any{"online", map[string]any{"confirm_online": true}, true}, "invalid_arguments"},
			{"preview options", []any{"preview", map[string]any{"confirm_online": true}}, "invalid_arguments"},
		} {
			t.Run(method+"/"+tc.name, func(t *testing.T) {
				result := invoke(t, app, method, tc.args...)
				if result["ok"] != false || result["reason"] != tc.reason || app.host != nil {
					t.Fatal("online start was not explicitly confirmed", result)
				}
			})
		}
	}
}

func TestOnlineHostUsesSavedSnapshotWithoutStartingASession(t *testing.T) {
	var requests atomic.Int32
	model := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests.Add(1)
		http.Error(w, "unexpected fixture request", http.StatusServiceUnavailable)
	}))
	defer model.Close()
	app, _ := testLauncher(t)
	app.options.TTS = "windows" // The desktop default must not override saved Edge.
	dir := filepath.Join(app.root, "dafeiyu-vtuber")
	settings := fmt.Sprintf("DEEPSEEK_BASE_URL=%s/v1\nDEEPSEEK_HOST_API_KEY=fixture-key\nDEEPSEEK_HOST_MODEL=fixture-model\nTTS_PROVIDER=edge\nEDGE_TTS_VOICE=zh-CN-XiaoyiNeural\nEDGE_TTS_RATE=-5%%\n", model.URL)
	prefPut(t, dir, ".env", settings)
	if result := invoke(t, app, "start_host", "preview"); result["ok"] != true {
		t.Fatal(result)
	}
	preview := app.host
	confirmation := map[string]any{"confirm_online": true}
	if result := invoke(t, app, "start_host", "online", confirmation); result["ok"] != false || result["reason"] != "mode_mismatch" || app.host != preview {
		t.Fatal("online start silently reused or replaced preview", result)
	}
	if result := invoke(t, app, "restart_host", "online", confirmation); result["ok"] != true || result["mode"] != "online" {
		t.Fatal("explicit online restart failed", result)
	}
	online := app.host
	status := invoke(t, app, "get_status")
	stream, _ := status["stream"].(map[string]any)
	if status["hostMode"] != "online" || status["mode"] != "dry-run" || status["tts"] != "edge" || stream["live"] != false || stream["since"] != nil || status["platform"] != "" || status["bridge"] != "" {
		t.Fatal("online host was mislabeled or started a session", status)
	}
	if app.host.cfg.Env["EDGE_TTS_VOICE"] != "zh-CN-XiaoyiNeural" || app.host.cfg.Env["EDGE_TTS_RATE"] != "-5%" || requests.Load() != 0 {
		t.Fatal("saved voice was changed or online startup made provider requests")
	}
	for _, method := range []string{"start_host", "restart_host"} {
		if result := invoke(t, app, method, "online"); result["ok"] != false || result["reason"] != "online_confirmation_required" || app.host != online {
			t.Fatal("unconfirmed online request touched the running host", result)
		}
	}
	if result := invoke(t, app, "restart_host"); result["ok"] != false || result["reason"] != "online_confirmation_required" || app.host != online {
		t.Fatal("generic restart silently changed online mode", result)
	}
	if result := invoke(t, app, "start_host"); result["ok"] != false || result["reason"] != "mode_mismatch" || app.host != online {
		t.Fatal("default start silently changed online mode", result)
	}
	// A saved change is only a draft for the running host; status stays tied to
	// its startup snapshot until an explicitly confirmed restart.
	changed := strings.Replace(settings, "TTS_PROVIDER=edge", "TTS_PROVIDER=tone", 1)
	prefPut(t, dir, ".env", changed)
	if status := invoke(t, app, "get_status"); status["hostMode"] != "online" || status["tts"] != "edge" {
		t.Fatal("saved settings rewrote the running snapshot", status)
	}
	if result := invoke(t, app, "restart_host", "online", confirmation); result["ok"] != true || result["mode"] != "online" {
		t.Fatal(result)
	}
	if status := invoke(t, app, "get_status"); status["tts"] != "tone" || status["stream"].(map[string]any)["since"] != nil {
		t.Fatal("confirmed restart did not load saved settings", status)
	}
	if app.options.Online || app.options.TTS != "windows" || requests.Load() != 0 {
		t.Fatal("online mode polluted default preview options or made requests")
	}
	if saved := extensionRead(t, filepath.Join(dir, ".env")); saved != changed {
		t.Fatal("online host rewrote saved settings")
	}
	invoke(t, app, "stop_host")
	if result := invoke(t, app, "start_host"); result["ok"] != true || result["mode"] != "preview" {
		t.Fatal("default preview no longer remains offline", result)
	}
	if status := invoke(t, app, "get_status"); status["hostMode"] != "preview" || status["mode"] != "offline" {
		t.Fatal("preview inherited online mode", status)
	}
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
