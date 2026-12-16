package desktop

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/cv-superding/OpenLiveGo/internal/plugins"
)

func extensionPut(t *testing.T, file, data string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(file), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(file, []byte(data), 0600); err != nil {
		t.Fatal(err)
	}
}

func extensionRead(t *testing.T, file string) string {
	t.Helper()
	data, err := os.ReadFile(file)
	if err != nil {
		t.Fatal(err)
	}
	return string(data)
}

func extensionManager(t *testing.T, root string) *plugins.Manager {
	t.Helper()
	m, err := plugins.Load(root)
	if err != nil {
		t.Fatal(err)
	}
	return m
}

// Only copy shipped data files. Manager needs a regular entry, not Python code.
func extensionProject(t *testing.T, ids ...string) (string, *plugins.Manager) {
	t.Helper()
	root := t.TempDir()
	for _, id := range ids {
		dir := filepath.Join("plugins", "builtin", id)
		copyAsset := func(name string) {
			extensionPut(t, filepath.Join(root, dir, name), extensionRead(t, filepath.Join("../..", dir, name)))
		}
		copyAsset("plugin.json")
		switch kind, _, _ := strings.Cut(id, "-"); kind {
		case "theme", "startup":
			copyAsset(kind + ".json")
		case "persona":
			copyAsset("persona.md")
		default:
			extensionPut(t, filepath.Join(root, dir, "plugin.py"), "not executable")
		}
	}
	return root, extensionManager(t, root)
}

// Round trip responses as the launcher does, including empty objects/arrays.
func extensionRequest(t *testing.T, root string, m *plugins.Manager, running, wantOK bool, method string, args ...any) map[string]any {
	t.Helper()
	raw := make([]json.RawMessage, len(args))
	for i, arg := range args {
		var err error
		raw[i], err = json.Marshal(arg)
		if err != nil {
			t.Fatal(err)
		}
	}
	result := extensionCall(root, m, running, method, raw)
	if result["ok"] != wantOK || !wantOK && result["message"] == nil {
		t.Fatalf("%s: want ok=%v, got %v", method, wantOK, result)
	}
	data, err := json.Marshal(result)
	if err != nil {
		t.Fatal(err)
	}
	var decoded map[string]any
	if err := json.Unmarshal(data, &decoded); err != nil {
		t.Fatal(err)
	}
	return decoded
}

func TestExtensionBuiltinMarket(t *testing.T) {
	root, m := extensionProject(t, "hourly-chime", "game-ets2", "theme-dark")
	dir := filepath.Join("plugins", "builtin", "hourly-chime")
	extensionPut(t, filepath.Join(root, dir, "icon.png"), extensionRead(t, filepath.Join("../..", dir, "icon.png")))
	extensionPut(t, filepath.Join(root, "plugins/builtin/theme-dark/icon.png"), "not a png")
	extensionPut(t, filepath.Join(root, "plugins/builtin/other/plugin.json"), `{}`)
	market := func(running bool) map[string]map[string]any {
		t.Helper()
		data := extensionRequest(t, root, m, running, true, "list_plugins")
		if data["sourceKind"] != "builtin" || data["hostRunning"] != running || data["runtimeKnown"] != false {
			t.Fatal("wrong catalog source or runtime")
		}
		items := map[string]map[string]any{}
		for _, v := range data["items"].([]any) {
			row := v.(map[string]any)
			if row["builtin"] != true || row["updateAvailable"] != false || row["rollbackAvailable"] != false {
				t.Fatal("unexpected source/action", row["id"])
			}
			items[row["id"].(string)] = row
		}
		return items
	}
	items := market(false)
	h := items["hourly-chime"]
	if len(items) != 3 || h["installed"] != false || h["runtimeStatus"] != "not-installed" || h["compatible"] != true ||
		h["description"] == "" || h["author"] == nil || h["permissions"].([]any)[0] != "speak" ||
		!strings.HasPrefix(h["icon_data"].(string), "data:image/png;base64,") || items["theme-dark"]["icon_data"] == "not a png" {
		t.Fatal("missing or invalid built-in metadata")
	}
	extensionRequest(t, root, m, false, false, "install_plugin", "other")
	extensionRequest(t, root, m, false, false, "set_plugin_enabled", "game-ets2", true)
	extensionRequest(t, root, m, false, true, "install_plugin", "game-ets2")
	g := market(false)["game-ets2"]
	if g["installed"] != true || g["enabled"] != false || g["installedCompatible"] != true || g["installedType"] != "game" ||
		g["installedGame"].(map[string]any)["kind"] != "ets2" || g["installedManifest"].(map[string]any)["version"] != g["version"] {
		t.Fatal(g)
	}
	for _, args := range [][]any{{}, {"game-ets2"}, {"game-ets2", "false"}, {"game-ets2", nil}, {"game-ets2", 1}} {
		extensionRequest(t, root, m, true, false, "set_plugin_enabled", args...)
	}
	result := extensionRequest(t, root, m, true, true, "set_plugin_enabled", "game-ets2", true)
	if result["restartRequired"] != true || !strings.Contains(result["message"].(string), "重启") ||
		!extensionManager(t, root).Enabled("game-ets2") || market(true)["game-ets2"]["runtimeStatus"] == "loaded" {
		t.Fatal(result)
	}
	extensionRequest(t, root, m, false, true, "set_plugin_enabled", "game-ets2", false)
	result = extensionRequest(t, root, m, false, true, "uninstall_plugin", "game-ets2")
	if result["restartRequired"] != false || market(false)["game-ets2"]["installed"] != false {
		t.Fatal(result)
	}
}

func TestExtensionUnavailableAndUnknown(t *testing.T) {
	root, m := extensionProject(t, "theme-dark")
	for _, manager := range []*plugins.Manager{nil, m} {
		for _, name := range []string{"other", "update_plugin", "refresh_plugin_catalog", "setup_plugin_environment"} {
			if extensionCall(root, manager, true, name, nil) != nil {
				t.Fatal("claimed unrelated method", name)
			}
		}
	}
	extensionRequest(t, root, nil, true, false, "list_plugins")
	extensionRequest(t, root, nil, true, false, "install_plugin", "theme-dark")
	extensionRequest(t, root, nil, true, false, "set_launcher_theme", "")
	fallback := extensionRequest(t, root, nil, false, true, "get_launcher_theme")
	if fallback["pluginId"] != "" || fallback["fallback"] != true || fallback["tokens"] == nil {
		t.Fatal(fallback)
	}
	extensionRequest(t, root, m, false, true, "install_plugin", "theme-dark")
	extensionPut(t, filepath.Join(root, "plugins/builtin/theme-dark/theme.json"), `{}`)
	m = extensionManager(t, root)
	row := extensionRequest(t, root, m, false, true, "list_plugins")["items"].([]any)[0].(map[string]any)
	if row["compatible"] != false || row["installedCompatible"] != false || row["installedBroken"] != true || row["runtimeStatus"] != "failed" {
		t.Fatal(row)
	}
	extensionRequest(t, root, m, false, false, "set_plugin_enabled", "theme-dark", true)
	extensionRequest(t, root, m, false, true, "uninstall_plugin", "theme-dark")
}

func TestExtensionThemePreviewIsReadOnly(t *testing.T) {
	root, m := extensionProject(t, "theme-dark", "theme-forest", "startup-preview")
	call := func(method string, args ...any) map[string]any {
		t.Helper()
		return extensionRequest(t, root, m, true, true, method, args...)
	}
	if data := call("get_launcher_theme"); data["pluginId"] != "" || len(data["tokens"].(map[string]any)) != 24 {
		t.Fatal(data)
	}
	for _, id := range []string{"theme-dark", "theme-forest", "startup-preview"} {
		call("install_plugin", id)
	}
	call("set_plugin_enabled", "theme-dark", true)
	call("set_plugin_enabled", "startup-preview", true)
	for _, id := range []any{"theme-forest", "startup-preview", nil, 1} {
		extensionRequest(t, root, m, false, false, "set_launcher_theme", id)
		extensionRequest(t, root, m, false, false, "preview_launcher_theme", id)
	}
	record := filepath.Join(root, "dafeiyu-vtuber/runtime/go-plugins.json")
	before := extensionRead(t, record)
	if data := call("preview_launcher_theme", ""); data["pluginId"] != "" || data["tokens"].(map[string]any)["bg"] != "#f4f5f7" {
		t.Fatal(data)
	}
	if data := call("preview_launcher_theme", "theme-dark"); data["tokens"].(map[string]any)["bg"] != "#111318" || extensionRead(t, record) != before {
		t.Fatal(data)
	}
	if data := call("set_launcher_theme", "theme-dark"); data["restartRequired"] != false || data["pluginId"] != "theme-dark" {
		t.Fatal(data)
	}
	call("set_plugin_enabled", "theme-forest", true)
	if data := call("get_launcher_theme"); data["pluginId"] != "theme-forest" || m.Enabled("theme-dark") {
		t.Fatal(data)
	}
	if data := call("set_launcher_theme", ""); data["pluginId"] != "" || extensionManager(t, root).Theme() != nil || !m.Enabled("startup-preview") {
		t.Fatal(data)
	}
}

func TestExtensionPresetDoesNotExecute(t *testing.T) {
	root, m := extensionProject(t, "startup-live-preview", "startup-preview")
	const id = "startup-live-preview"
	extensionRequest(t, root, m, false, true, "install_plugin", id)
	extensionRequest(t, root, m, false, false, "prepare_startup_plugin", id)
	extensionRequest(t, root, m, false, true, "set_plugin_enabled", id, true)
	if extensionManager(t, root).Preset()["hostMode"] != "live" {
		t.Fatal("selection not saved")
	}
	record := filepath.Join(root, "dafeiyu-vtuber/runtime/go-plugins.json")
	before := extensionRead(t, record)
	plan := extensionRequest(t, root, m, false, true, "prepare_startup_plugin", id)
	if plan["pluginId"] != id || plan["hostMode"] != "live" || plan["revision"].(string) == "" || len(plan["steps"].([]any)) != 3 {
		t.Fatal(plan)
	}
	cancel := extensionRequest(t, root, m, false, false, "run_startup_plugin", id, plan["revision"], false)
	if cancel["cancelled"] != true {
		t.Fatal(cancel)
	}
	for _, id := range []string{"startup-live-preview", "startup-preview"} {
		extensionRequest(t, root, m, false, true, "install_plugin", id)
		extensionRequest(t, root, m, false, true, "set_plugin_enabled", id, true)
		plan = extensionRequest(t, root, m, false, true, "prepare_startup_plugin", id)
		result := extensionRequest(t, root, m, false, false, "run_startup_plugin", id, plan["revision"], true)
		if len(result["completed"].([]any)) != 0 || !strings.Contains(result["message"].(string), "未启动") ||
			id == "startup-live-preview" && extensionRead(t, record) != before {
			t.Fatal(result)
		}
	}
}
