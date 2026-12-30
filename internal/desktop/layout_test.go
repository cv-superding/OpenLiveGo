package desktop

import (
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"

	"github.com/cv-superding/OpenLiveGo/internal/config"
)

func layoutTestRoot(t *testing.T) (string, *config.Config) {
	t.Helper()
	root := t.TempDir()
	for _, env := range []string{"ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA", "APPDATA"} {
		t.Setenv(env, filepath.Join(root, env))
	}
	cfg := &config.Config{Overlay: map[string]any{"game_window": "Test:Class:Game.exe", "private": "hidden"}}
	cfg.Server.Host, cfg.Server.Port = "127.0.0.1", 9368
	cfg.Network.Mode = "direct"
	return root, cfg
}

func layoutTestWrite(t *testing.T, path, text string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte(text), 0600); err != nil {
		t.Fatal(err)
	}
}

func layoutTestRead(t *testing.T, path string) string {
	t.Helper()
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	return string(data)
}

func layoutTestJSON(t *testing.T, v any) string {
	t.Helper()
	data, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	return string(data)
}

func layoutTestCall(t *testing.T, root string, cfg *config.Config, running bool, method string, payload ...any) map[string]any {
	t.Helper()
	var args []json.RawMessage
	for _, value := range payload {
		args = append(args, json.RawMessage(layoutTestJSON(t, value)))
	}
	out := layoutCall(root, cfg, running, method, args)
	if out["ok"] != true || out["revision"] == nil || out["revision"] == "" || strings.Contains(layoutTestJSON(t, out), "hidden") {
		t.Fatalf("unexpected %s result: %#v", method, out)
	}
	return out
}

func TestLayoutReadUsesEffectiveConfigWithoutMutatingOrCreatingFiles(t *testing.T) {
	root, cfg := layoutTestRoot(t)
	cfg.Overlay["canvas"] = map[string]any{"width": 1280, "height": 720, "private": "hidden"}
	cfg.Overlay["game"] = map[string]any{"left": 11, "top": 12, "width": 900, "height": 500}
	cfg.Overlay["sources"] = map[string]any{"avatar": false, "unknown": "hidden"}
	cfg.Overlay["game_delay_seconds"] = 1.75
	before := layoutTestJSON(t, cfg)
	net := layoutTestCall(t, root, cfg, true, "get_runtime_config")
	if net["server"].(map[string]any)["port"] != 9368 || net["currentPort"] != 9368 || net["hostRunning"] != true || net["restartRequired"] != false ||
		net["network"].(map[string]any)["mode"] != "direct" || net["network"].(map[string]any)["pip_source"] != "tsinghua" {
		t.Fatal(net)
	}
	out := layoutTestCall(t, root, cfg, true, "get_obs_config")
	if out["revision"] != net["revision"] || out["hostRunning"] != true || out["previewUrl"] != "http://127.0.0.1:9368/overlay/preview/" || out["sceneReady"] != false || out["sceneExists"] != false || out["profileExists"] != false {
		t.Fatal(out)
	}
	o := out["obs"].(map[string]any)
	if o["canvas"].(map[string]any)["height"] != 720 || o["game"].(map[string]any)["left"] != 11 || o["delay"] != 1.75 || o["sources"].(map[string]any)["avatar"] != false || len(o["components"].(map[string]any)) != 4 {
		t.Fatal(o)
	}
	o["game"].(map[string]any)["left"] = 99
	o["sources"].(map[string]any)["avatar"] = true
	if layoutTestJSON(t, cfg) != before {
		t.Fatal("bridge retained private config maps")
	}
	for _, method := range []string{"choose_folder", "open_obs", "open_preview", "test_network", "other"} {
		if got := layoutCall(root, cfg, false, method, nil); got != nil {
			t.Fatalf("%s unexpectedly handled: %v", method, got)
		}
	}
	if entries, err := os.ReadDir(root); err != nil || len(entries) != 0 {
		t.Fatal("read created files", entries, err)
	}
}

func TestLayoutRuntimeSaveReturnsFormAndDetectsCrossEditorConflicts(t *testing.T) {
	root, cfg := layoutTestRoot(t)
	const raw = `{"server":{"port":9368,"private":"hidden"},"network":{"no_proxy":"hidden"},"obs":{"preset":"minimal","other":9007199254740993}}`
	file := filepath.Join(root, "launcher_settings.json")
	layoutTestWrite(t, file, raw)
	original := layoutTestCall(t, root, cfg, true, "get_obs_config")
	payload := map[string]any{
		"revision": original["revision"], "server": map[string]any{"port": 11355},
		"network": map[string]any{"mode": "proxy", "host": "cache.local", "port": 8001, "pip_source": "custom", "pip_url": "https://mirror.example/simple"},
	}
	saved := layoutTestCall(t, root, cfg, true, "save_runtime_config", payload)
	if saved["revision"] == original["revision"] || saved["currentPort"] != 9368 || saved["hostRunning"] != true || saved["restartRequired"] != true ||
		saved["server"].(map[string]any)["port"] != 11355 || !reflect.DeepEqual(saved["network"], payload["network"]) || saved["message"] == "" {
		t.Fatal(saved)
	}
	again := layoutTestCall(t, root, cfg, false, "get_runtime_config")
	if again["revision"] != saved["revision"] || again["hostRunning"] != false || !reflect.DeepEqual(again["network"], payload["network"]) || cfg.Server.Port != 9368 || cfg.Network.Mode != "direct" {
		t.Fatal(again)
	}
	stale := map[string]any{"obs": original["obs"], "revision": original["revision"]}
	if refused := layoutCall(root, cfg, true, "save_obs_config", []json.RawMessage{json.RawMessage(layoutTestJSON(t, stale))}); refused["ok"] != false || refused["conflict"] != true {
		t.Fatal("old form overwrote server settings", refused)
	}
	contents := layoutTestRead(t, file)
	if strings.Contains(contents, "revision") || strings.Count(contents, "hidden") != 2 || !strings.Contains(contents, "9007199254740993") || !strings.Contains(contents, "minimal") ||
		layoutTestRead(t, filepath.Join(root, "dafeiyu-vtuber", "runtime", "launcher_settings.json.bak")) != raw {
		t.Fatal("lost data or backup", contents)
	}
}

func TestLayoutOBSFullFormExportUsesSavedLayoutWithoutClaimingImport(t *testing.T) {
	root, cfg := layoutTestRoot(t)
	before := layoutTestJSON(t, cfg)
	file := filepath.Join(root, "launcher_settings.json")
	layoutTestWrite(t, file, `{"server":{"port":9821},"obs":{"preset":"portrait"}}`)
	first := layoutTestCall(t, root, cfg, true, "get_obs_config")
	o := first["obs"].(map[string]any)
	o["preset"], o["delay"] = "custom", 2.25
	o["game"].(map[string]any)["left"] = 17
	o["danmaku"].(map[string]any)["top"] = 881
	o["components"].(map[string]any)["status"].(map[string]any)["width"] = 333
	o["sources"].(map[string]any)["music"] = false
	saved := layoutTestCall(t, root, cfg, true, "save_obs_config", map[string]any{"obs": o, "revision": first["revision"]})
	if saved["revision"] == first["revision"] || !reflect.DeepEqual(o, saved["obs"]) || saved["hostRunning"] != true || saved["sceneReady"] != false || saved["sceneExists"] != false {
		t.Fatal(saved)
	}
	onDisk := layoutTestRead(t, file)
	exported := layoutTestCall(t, root, cfg, true, "make_obs_scene")
	path, _ := exported["path"].(string)
	msg, _ := exported["message"].(string)
	if filepath.Dir(path) != filepath.Join(root, "dafeiyu-vtuber", "runtime") || filepath.Ext(path) != ".json" || !strings.Contains(msg, path) || !strings.Contains(msg, "手动导入") || exported["sceneReady"] != false {
		t.Fatal(exported)
	}
	var scene map[string]any
	data := layoutTestRead(t, path)
	if err := json.Unmarshal([]byte(data), &scene); err != nil || scene["name"] != "DaFeiYu" || scene["virtual-camera"] == nil ||
		!strings.Contains(data, "http://127.0.0.1:9821/overlay/avatar/") || strings.Contains(data, "/overlay/music/") || !strings.Contains(data, "Test:Class:Game.exe") || strings.Contains(data, "hidden") {
		t.Fatal("wrong OBS collection", err)
	}
	sources := scene["sources"].([]any)
	stage := sources[len(sources)-1].(map[string]any)["settings"].(map[string]any)
	item := stage["items"].([]any)[0].(map[string]any)
	if item["pos"].(map[string]any)["x"] != 17.0 || item["bounds"].(map[string]any)["x"] != 1032.0 || !strings.Contains(data, `"width": 1080`) {
		t.Fatal("saved game frame or portrait canvas missing")
	}
	after := layoutTestCall(t, root, cfg, false, "get_obs_config")
	if !reflect.DeepEqual(o, after["obs"]) || after["scenePath"] != path || after["sceneExists"] != true || after["sceneReady"] != false || after["profileExists"] != false || after["previewUrl"] != "" || after["revision"] != saved["revision"] {
		t.Fatal(after)
	}
	if _, err := os.Stat(os.Getenv("APPDATA")); !os.IsNotExist(err) || layoutTestJSON(t, cfg) != before || layoutTestRead(t, file) != onDisk {
		t.Fatal("export touched application data, settings or active config")
	}
}

func TestLayoutPathsOnlyReturnRecognizedLocalTargets(t *testing.T) {
	root, cfg := layoutTestRoot(t)
	obsDir := filepath.Join(root, "OBS Studio", "bin", "64bit")
	mate := filepath.Join(root, "伴侣")
	layoutTestWrite(t, filepath.Join(obsDir, "obs64.exe"), "")
	layoutTestWrite(t, filepath.Join(mate, "直播伴侣 Launcher.exe"), "")
	paths := map[string]any{"obs": filepath.Join(root, "OBS Studio"), "companion": mate, "game": "hidden"}
	layoutTestWrite(t, filepath.Join(root, "launcher_settings.json"), layoutTestJSON(t, map[string]any{"paths": paths}))
	data := layoutTestCall(t, root, cfg, false, "detect_paths")
	items := data["items"].(map[string]any)
	if len(items) != 2 || len(data["paths"].(map[string]any)) != 2 {
		t.Fatal(data)
	}
	for kind, dir := range map[string]string{"obs": obsDir, "companion": mate} {
		item := items[kind].(map[string]any)
		if item["ok"] != true || item["path"] != dir || item["source"] != "saved" || item["download"] == "" || item["label"] == "" {
			t.Fatal(item)
		}
	}
	if got := layoutTestCall(t, root, cfg, false, "get_obs_config"); got["obsPath"] != obsDir {
		t.Fatal(got)
	}
	if err := os.Remove(filepath.Join(obsDir, "obs64.exe")); err != nil {
		t.Fatal(err)
	}
	miss := layoutTestCall(t, root, cfg, false, "detect_paths")["items"].(map[string]any)["obs"].(map[string]any)
	if miss["ok"] != false || miss["path"] != nil || miss["source"] != nil {
		t.Fatal("a stale path is not an installation", miss)
	}
}

func TestCompanionUninstallRecords(t *testing.T) {
	root, _ := layoutTestRoot(t)
	parent := filepath.Join(t.TempDir(), "自定义安装, 目录", "直播工具")
	dir := filepath.Join(parent, "webcast_mate")
	exe := filepath.Join(dir, "直播伴侣 Launcher.exe")
	layoutTestWrite(t, exe, "fixture")
	for _, tc := range []struct {
		name, display, location, icon string
		want                          bool
	}{
		{"versioned name", "直播伴侣 9.8.7", dir, exe, true},
		{"parent", "抖音直播伴侣", parent, "", true},
		{"quoted location", "直播伴侣", `"` + dir + `"`, "", true},
		{"stale location, quoted icon", "抖音直播伴侣 2.4", filepath.Join(root, "missing"), `"` + exe + `",-12`, true},
		{"unquoted icon", "直播伴侣", "", exe + ",0", true},
		{"unrelated product", "其他直播伴侣 9.8.7", dir, exe, false},
		{"plugin", "直播伴侣 插件", dir, exe, false},
		{"version suffix", "直播伴侣 1.2 helper", dir, exe, false},
		{"command line", "直播伴侣", "", `"` + exe + `" /start`, false},
		{"bad icon index", "直播伴侣", "", `"` + exe + `",run`, false},
		{"other icon executable", "直播伴侣", "", filepath.Join(dir, "helper.exe"), false},
		{"no executable", "直播伴侣", root, "", false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			entries := func(yield func(uninstallEntry) bool) {
				record := map[string]string{"DisplayName": tc.display, "InstallLocation": tc.location, "DisplayIcon": tc.icon}
				yield(func(key string) string { return record[key] })
			}
			got := detectProgram(root, "companion", nil, entries)
			if got["ok"] != tc.want || tc.want && (got["source"] != "registry" || got["path"] != dir) ||
				!tc.want && (got["path"] != nil || got["source"] != nil) {
				t.Fatal(got)
			}
		})
	}
}

func TestCompanionProbeOrderAndRecheck(t *testing.T) {
	root, _ := layoutTestRoot(t)
	saved := filepath.Join(root, "saved")
	known := filepath.Join(root, "DouyinMoyu")
	registered := filepath.Join(t.TempDir(), "custom")
	for _, dir := range []string{saved, known, registered} {
		layoutTestWrite(t, filepath.Join(dir, "直播伴侣.exe"), "fixture")
	}
	paths := map[string]any{"companion": saved}
	visits := 0
	entries := func(yield func(uninstallEntry) bool) {
		visits++
		yield(func(key string) string {
			if key != "DisplayName" {
				t.Fatal("unrelated product path read")
			}
			return "other app"
		})
		yield(func(key string) string {
			switch key {
			case "DisplayName":
				return "直播伴侣 8.2"
			case "InstallLocation":
				return registered
			}
			return ""
		})
	}
	check := func(path, source string, scans int) {
		t.Helper()
		got := detectProgram(root, "companion", paths, entries)
		if got["path"] != path || got["source"] != source || visits != scans || paths["companion"] != saved {
			t.Fatal(got, visits, paths)
		}
	}
	detectProgram(root, "obs", paths, entries)
	check(saved, "saved", 0)
	if err := os.Remove(filepath.Join(saved, "直播伴侣.exe")); err != nil {
		t.Fatal(err)
	}
	check(registered, "registry", 1)
	if err := os.Remove(filepath.Join(registered, "直播伴侣.exe")); err != nil {
		t.Fatal(err)
	}
	check(known, "known", 2)
	layoutTestWrite(t, filepath.Join(registered, "直播伴侣.exe"), "fixture")
	check(registered, "registry", 3)
	if _, err := os.Stat(filepath.Join(root, "launcher_settings.json")); !os.IsNotExist(err) {
		t.Fatal("automatic discovery must not persist a path", err)
	}
}

func TestCompanionRejectsRelativeRegistrationAndNonFiles(t *testing.T) {
	root, _ := layoutTestRoot(t)
	layoutTestWrite(t, filepath.Join(root, "relative", "直播伴侣.exe"), "fixture")
	fake := filepath.Join(root, "fake")
	if err := os.MkdirAll(filepath.Join(fake, "直播伴侣 Launcher.exe"), 0700); err != nil {
		t.Fatal(err)
	}
	for _, value := range []string{"relative", filepath.Join("relative", "直播伴侣.exe"), fake} {
		entries := func(yield func(uninstallEntry) bool) {
			yield(func(key string) string {
				if key == "DisplayName" {
					return "直播伴侣"
				}
				return value
			})
		}
		if got := detectProgram(root, "companion", nil, entries); got["ok"] != false || got["path"] != nil || got["source"] != nil {
			t.Fatal("not an installed companion", got)
		}
	}
}

func TestCompanionRegistrationRejectsNonlocalPathsBeforeProbing(t *testing.T) {
	for _, path := range []string{
		`\\server\share\webcast_mate`, `//server/share/webcast_mate`, `\\.\C:\app`,
		`\\?\C:\app`, `\??\C:\app`, `\rooted`, `C:relative`, `../webcast_mate`,
		`relative`, `"relative"`, `https://example.invalid/app`,
	} {
		if got := registrationPath(path); got != "" {
			t.Errorf("non-local/relative registration %q accepted: %q", path, got)
		}
	}
}

func TestCompanionPickerSavesProgramDirNotParent(t *testing.T) {
	root, _ := layoutTestRoot(t)
	parent := filepath.Join(t.TempDir(), "应用 空间", "直播工具")
	dir := filepath.Join(parent, "webcast_mate")
	layoutTestWrite(t, filepath.Join(dir, "直播伴侣 Launcher.exe"), "fixture")
	settings := filepath.Join(root, "launcher_settings.json")
	layoutTestWrite(t, settings, `{"paths":{"obs":"my-obs"},"other":42}`)
	app := &Launcher{root: root, pick: func(string) string { return parent }}
	result := invoke(t, app, "choose_folder", "companion")
	if result["ok"] != true || result["path"] != dir {
		t.Fatal("expected the actual webcast_mate directory", result)
	}
	view, err := config.ReadDesktopLayout(root, nil)
	if err != nil || view.Paths["companion"] != dir || view.Paths["obs"] != "my-obs" {
		t.Fatal("wrong saved program path", view.Paths, err)
	}
	before := layoutTestRead(t, settings)
	app.pick = func(string) string { return root }
	if result := invoke(t, app, "choose_folder", "companion"); result["ok"] != false || layoutTestRead(t, settings) != before {
		t.Fatal("an unrelated folder must not be accepted or saved", result)
	}
}

func TestLayoutRejectsMalformedOrNonWhitelistedEditsWithoutRotatingBackup(t *testing.T) {
	root, cfg := layoutTestRoot(t)
	file := filepath.Join(root, "launcher_settings.json")
	const raw = `{"obs":{"preset":"standard","private":"hidden"}}`
	layoutTestWrite(t, file, raw)
	base := layoutTestCall(t, root, cfg, false, "get_obs_config")
	rev := base["revision"].(string)
	obsForm := layoutTestJSON(t, map[string]any{"revision": rev, "obs": base["obs"]})
	for _, tc := range []struct{ method, input string }{
		{"save_runtime_config", `{}`},
		{"save_runtime_config", `{"server":{"port":9010}}`},
		{"save_runtime_config", `{"revision":"REV","server":{"port":9000,"port":8000}}`},
		{"save_runtime_config", `{"revision":"REV","server":{"port":80}}`},
		{"save_runtime_config", `{"revision":"REV","server":{"port":9030,"host":"0.0.0.0"}}`},
		{"save_runtime_config", `{"revision":"REV","network":{"mode":"proxy","port":9368}}`},
		{"save_runtime_config", `{"revision":"REV","network":{"host":"user@hidden"}}`},
		{"save_runtime_config", `{"revision":"REV","network":{"no_proxy":"hidden"}}`},
		{"save_runtime_config", `{"revision":"REV","network":{"pip_source":"custom","pip_url":"https://user:hidden@mirror.example"}}`},
		{"save_runtime_config", `{"revision":"REV","network":{"pip_source":"custom","pip_url":"file:///hidden"}}`},
		{"save_runtime_config", `{"revision":"REV","paths":{"obs":"hidden"}}`},
		{"save_obs_config", `{"revision":"REV","obs":null}`},
		{"save_obs_config", strings.Replace(obsForm, `"standard"`, `"hidden"`, 1)},
		{"save_obs_config", strings.Replace(obsForm, `"delay":0`, `"delay":31`, 1)},
		{"save_obs_config", strings.Replace(obsForm, `"height":1080`, `"height":123`, 1)},
		{"save_obs_config", strings.Replace(obsForm, `"left":456`, `"left":9999`, 1)},
		{"save_obs_config", strings.Replace(obsForm, `"width":600`, `"width":0.5`, 1)},
		{"save_obs_config", strings.Replace(obsForm, `"avatar":{`, `"avatar":{"hidden":1,`, 1)},
		{"save_obs_config", strings.Replace(obsForm, `"stage":true`, `"stage":"hidden"`, 1)},
		{"save_obs_config", strings.Replace(obsForm, `"stage":true`, `"hidden":true`, 1)},
		{"make_obs_scene", `{"path":"hidden"}`},
	} {
		input := strings.ReplaceAll(tc.input, "REV", rev)
		out := layoutCall(root, cfg, false, tc.method, []json.RawMessage{json.RawMessage(input)})
		if out["ok"] != false || out["message"] == "" || strings.Contains(layoutTestJSON(t, out), "hidden") {
			t.Fatalf("unsafe %s input %s: %v", tc.method, input, out)
		}
	}
	if _, err := os.Stat(filepath.Join(root, "dafeiyu-vtuber", "runtime", "launcher_settings.json.bak")); !os.IsNotExist(err) || layoutTestRead(t, file) != raw {
		t.Fatal("invalid save touched settings or backup")
	}
}
