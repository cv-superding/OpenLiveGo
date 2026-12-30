package desktop

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/cv-superding/OpenLiveGo/internal/plugins"
)

const gameTestPath = "dafeiyu-vtuber/runtime/go-games.json"

func checkGameSelection(t *testing.T, root string, m *plugins.Manager, kind, address string) {
	t.Helper()
	if k, a := selectedGame(root, m); k != kind || a != address {
		t.Fatalf("selectedGame = (%q, %q), want (%q, %q)", k, a, kind, address)
	}
}

func TestGameBridgeRoundTripAndSelection(t *testing.T) {
	root, m := extensionProject(t, "game-ats", "game-ets2", "game-minecraft", "theme-dark")
	legacy := filepath.Join(root, "dafeiyu-vtuber/games.json")
	extensionPut(t, legacy, `{"active":"legacy","games":[{"id":"legacy","kind":"ats","enabled":true,"baseUrl":"demo"}]}`)
	data := extensionRequest(t, root, m, false, true, "get_games")
	if data["active"] != "" || len(data["games"].([]any)) != 0 || len(data["gameKinds"].(map[string]any)) != 0 {
		t.Fatal(data)
	}
	if _, err := os.Stat(filepath.Join(root, "dafeiyu-vtuber/runtime")); !os.IsNotExist(err) {
		t.Fatal("read created runtime directory", err)
	}
	for _, id := range []string{"game-ets2", "game-minecraft", "theme-dark"} {
		extensionRequest(t, root, m, false, true, "install_plugin", id)
	}
	data = extensionRequest(t, root, m, false, true, "get_games")
	kinds := data["kinds"].(map[string]any)
	plugin := data["gameKinds"].(map[string]any)["ets2"].(map[string]any)
	if len(kinds) != 2 || kinds["ets2"] != "欧洲卡车模拟 2" || plugin["pluginId"] != "game-ets2" || plugin["enabled"] != false || plugin["compatible"] != true {
		t.Fatal(data)
	}
	// app.js sends back the complete cache. Never store or trust its plugin metadata.
	data["gameKinds"] = map[string]any{"ets2": map[string]any{"enabled": true, "pluginId": "bogus"}}
	const local = "http://127.0.0.1:25555/api/ets2/telemetry"
	data["active"] = "g2"
	data["games"] = []any{
		map[string]any{"id": "g1", "kind": "minecraft", "name": "方块", "baseUrl": "demo", "enabled": true},
		map[string]any{"id": "g2", "kind": "ets2", "name": "  卡车  ", "baseUrl": local, "note": "  本地 ", "enabled": true},
	}
	saved := extensionRequest(t, root, m, true, true, "save_games", data)
	if saved["restartRequired"] != true || !strings.Contains(saved["message"].(string), "重启") || len(saved["games"].([]any)) != 2 ||
		saved["gameKinds"].(map[string]any)["ets2"].(map[string]any)["enabled"] != false {
		t.Fatal(saved)
	}
	if raw := extensionRead(t, filepath.Join(root, gameTestPath)); strings.Contains(raw, "gameKinds") || strings.Contains(raw, "bogus") || !strings.Contains(raw, local) {
		t.Fatal(raw)
	}
	checkGameSelection(t, root, m, "", "")
	extensionRequest(t, root, m, true, true, "set_plugin_enabled", "game-minecraft", true)
	checkGameSelection(t, root, m, "", "")
	extensionRequest(t, root, m, true, true, "set_plugin_enabled", "game-ets2", true)
	m = extensionManager(t, root)
	checkGameSelection(t, root, nil, "", "")
	checkGameSelection(t, root, m, "ets2", local)
	env := extensionRequest(t, root, m, true, true, "get_game_environment")
	game := env["game"].(map[string]any)
	if env["active"] != "g2" || env["hostRunning"] != true || env["runtimeKnown"] != false || env["diagnostics"] != nil || env["diagnosticsAvailable"] != false ||
		game["name"] != "卡车" || game["note"] != "本地" || env["plugin"].(map[string]any)["enabled"] != true {
		t.Fatal(env)
	}
	data = extensionRequest(t, root, m, false, true, "get_games")
	data["games"].([]any)[1].(map[string]any)["enabled"] = false
	extensionRequest(t, root, m, false, true, "save_games", data)
	checkGameSelection(t, root, m, "", "")
	data["active"] = "g1"
	extensionRequest(t, root, m, false, true, "save_games", data)
	checkGameSelection(t, root, m, "minecraft", "demo")
	extensionRequest(t, root, m, false, true, "uninstall_plugin", "game-minecraft")
	checkGameSelection(t, root, m, "", "")
	env = extensionRequest(t, root, m, false, true, "get_game_environment")
	if env["game"].(map[string]any)["kind"] != "minecraft" || len(env["plugin"].(map[string]any)) != 0 || !strings.Contains(extensionRead(t, legacy), "legacy") {
		t.Fatal("uninstalled plugin should leave an editable game and untouched legacy config", env)
	}
}

func TestGameEnvironmentDoesNotInventHostDiagnostics(t *testing.T) {
	root, m := extensionProject(t, "game-ets2")
	extensionRequest(t, root, m, false, true, "install_plugin", "game-ets2")
	extensionRequest(t, root, m, false, true, "set_plugin_enabled", "game-ets2", true)
	extensionRequest(t, root, m, false, true, "save_games", map[string]any{
		"active": "truck", "games": []any{map[string]any{"id": "truck", "kind": "ets2", "enabled": true, "baseUrl": "demo"}},
	})
	for _, running := range []bool{false, true} {
		env := extensionRequest(t, root, m, running, true, "get_game_environment")
		if env["diagnostics"] != nil || env["diagnosticsAvailable"] != false || env["diagnosticsSource"] != "unavailable" {
			t.Fatalf("saved/enabled game invented host diagnostics: %#v", env)
		}
		if env["hostRunning"] != running || env["game"].(map[string]any)["id"] != "truck" {
			t.Fatalf("saved selection attribution changed: %#v", env)
		}
	}
}

func TestGameBridgeRejectsInvalidSourcesAndAmbiguousSelections(t *testing.T) {
	root, m := extensionProject(t, "game-ats")
	extensionRequest(t, root, m, false, true, "install_plugin", "game-ats")
	extensionRequest(t, root, m, false, true, "set_plugin_enabled", "game-ats", true)
	entry := map[string]any{"id": "a", "kind": "ats", "enabled": true}
	payload := map[string]any{"active": "a", "games": []any{entry}}
	for _, address := range []string{"http://127.0.0.2:8888/telemetry.json", "http://[::1]:8080/data", "demo"} {
		entry["baseUrl"] = address
		extensionRequest(t, root, m, false, true, "save_games", payload)
		checkGameSelection(t, root, m, "ats", address)
	}
	before := extensionRead(t, filepath.Join(root, gameTestPath))
	for _, address := range []string{"", "file:///sample.json", "https://127.0.0.1:1234", "http://localhost:8765/data", "http://example.invalid:8080/", "http://192.168.1.2:8080/", "http://[::]:8000/", "http://127.0.0.1/", "http://127.0.0.1:0/", "http://127.0.0.1:65536/", "http://u@127.0.0.1:1234/", "http://127.0.0.1:1234/a?x=3", "http://127.0.0.1:1234/?", "http://127.0.0.1:1234/x#f", "http://127.0.0.1:1234/#", "http://127.0.0.1:1234/\nx"} {
		entry["baseUrl"] = address
		extensionRequest(t, root, m, false, false, "save_games", payload)
	}
	for _, raw := range []string{
		`null`, `{}`, `{"games":null,"active":""}`, `{"active":"a","games":[]}`,
		`{"active":"a","games":[{"id":"a","kind":"other","baseUrl":"demo"}]}`,
		`{"active":"a","games":[{"id":"a","kind":"ats","baseUrl":"demo","enabled":null}]}`,
		`{"active":"a","games":[{"id":"a","kind":"ats","baseUrl":"demo","enabled":"true"}]}`,
		`{"active":"a","games":[{"id":"a","kind":"ats","baseUrl":"demo"},{"id":"a","kind":"ats","baseUrl":"demo"}]}`,
		`{"active":"a","games":[{"id":"a","kind":"ats","baseUrl":"demo"},{"id":"b","kind":"ats","enabled":false,"baseUrl":"invalid"}]}`,
	} {
		if got := extensionCall(root, m, false, "save_games", []json.RawMessage{json.RawMessage(raw)}); got["ok"] != false {
			t.Fatalf("accepted %s: %v", raw, got)
		}
	}
	if extensionRead(t, filepath.Join(root, gameTestPath)) != before {
		t.Fatal("rejected save changed file")
	}
	extensionRequest(t, root, m, false, true, "save_games", map[string]any{"active": "", "games": []any{}})
	checkGameSelection(t, root, m, "", "")
}

func TestGameBridgeRevalidatesDiskAndPreservesDamage(t *testing.T) {
	root, m := extensionProject(t, "game-ats")
	extensionRequest(t, root, m, false, true, "install_plugin", "game-ats")
	extensionRequest(t, root, m, false, true, "set_plugin_enabled", "game-ats", true)
	path := filepath.Join(root, gameTestPath)
	for _, damaged := range []string{
		``, `{`,
		`{"active":"a","games":[{"id":"a","kind":"ats","baseUrl":"http://remote.invalid:25555","enabled":true}]}`,
		`{"active":"bad","games":[{"id":"a","kind":"ats","baseUrl":"demo","enabled":true}]}`,
		`{"active":"a","games":[{"id":"a","kind":"ats","baseUrl":"demo","enabled":false,"enabled":true}]}`,
		`{"active":"bad","active":"a","games":[{"id":"a","kind":"ats","baseUrl":"demo","enabled":true}]}`,
	} {
		extensionPut(t, path, damaged)
		checkGameSelection(t, root, m, "", "")
		extensionRequest(t, root, m, false, false, "get_games")
		extensionRequest(t, root, m, false, false, "save_games", map[string]any{"active": "", "games": []any{}})
		if extensionRead(t, path) != damaged {
			t.Fatal("overwrote damaged file")
		}
	}
}

func TestGameBridgeRejectsRedirectedRuntime(t *testing.T) {
	root, m := extensionProject(t)
	other := filepath.Join(root, "other")
	extensionPut(t, filepath.Join(other, "go-games.json"), `{"active":"","games":[]}`)
	base := filepath.Join(root, "dafeiyu-vtuber")
	if err := os.MkdirAll(base, 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(other, filepath.Join(base, "runtime")); err != nil {
		t.Skip(err)
	}
	extensionRequest(t, root, m, false, false, "get_games")
	extensionRequest(t, root, m, false, false, "save_games", map[string]any{"active": "", "games": []any{}})
}
