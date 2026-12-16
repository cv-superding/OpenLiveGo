package plugins

import (
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
)

const record = "dafeiyu-vtuber/runtime/go-plugins.json"

func action(t *testing.T, m *Manager, id string, actions ...string) {
	t.Helper()
	for _, op := range actions {
		if err := m.Action(id, op); err != nil {
			t.Fatalf("%s %s: %v", id, op, err)
		}
	}
}

func TestInstallAndRemove(t *testing.T) {
	root := project(t, "game-ats", "game-ets2", "game-minecraft")
	python := filepath.Join(root, "plugins/state.json")
	put(t, python, `{"game-ats":true}`)
	m := load(t, root)
	if m.Enabled("game-ats") || m.Action("game-ats", "enable") == nil || m.Action("game-ats", "update") == nil || m.Action("external", "install") == nil {
		t.Fatal("accepted Python state or invalid action")
	}
	if _, err := os.Stat(filepath.Join(root, record)); !os.IsNotExist(err) {
		t.Fatal("invalid actions wrote state")
	}
	action(t, m, "game-ats", "install")
	if row := load(t, root).List()[0]; row["installed"] != true || row["enabled"] != false {
		t.Fatal(row)
	}
	action(t, m, "game-ats", "enable", "install")
	action(t, m, "game-ets2", "install", "enable")
	action(t, m, "game-minecraft", "install", "enable")
	m = load(t, root)
	if !m.Enabled("game-ats") || !m.Enabled("game-ets2") || !m.Enabled("game-minecraft") {
		t.Fatal("games must not be mutually exclusive")
	}
	action(t, m, "game-ets2", "disable")
	action(t, m, "game-ats", "remove")
	rows := load(t, root).List()
	if rows[0]["installed"] != false || rows[0]["enabled"] != false || rows[1]["installed"] != true || rows[1]["enabled"] != false || rows[2]["enabled"] != true {
		t.Fatal(rows)
	}
	if read(t, python) != `{"game-ats":true}` {
		t.Fatal("modified Python state")
	}
	if entries, err := os.ReadDir(filepath.Dir(filepath.Join(root, record))); err != nil || len(entries) != 1 || entries[0].Name() != "go-plugins.json" {
		t.Fatal(entries, err)
	}
}

func TestLiveGoAdapterLifecycle(t *testing.T) {
	root := project(t, "livego") // No upstream component or executable needed.
	m := load(t, root)
	rows := m.List()
	if len(rows) != 1 || rows[0]["id"] != "livego" || rows[0]["type"] != "relay" ||
		rows[0]["name"] != "LiveGo 本机中转" || rows[0]["version"] != "1.0.0" || rows[0]["error"] != nil {
		t.Fatal(rows)
	}
	if m.Action("livego", "enable") == nil {
		t.Fatal("enabled without installing")
	}
	for _, step := range []struct {
		action             string
		installed, enabled bool
	}{
		{"install", true, false},
		{"enable", true, true},
		{"disable", true, false},
		{"remove", false, false},
	} {
		action(t, m, "livego", step.action)
		m = load(t, root)
		row := m.List()[0]
		if row["installed"] != step.installed || row["enabled"] != step.enabled || m.Enabled("livego") != step.enabled {
			t.Fatalf("after %s: %v", step.action, row)
		}
	}
}

func TestExclusiveData(t *testing.T) {
	root := project(t, "theme-forest", "theme-dark", "startup-radio", "startup-preview", "persona-tsundere", "persona-deepsea")
	m := load(t, root)
	if m.Persona() != "" || m.Preset() != nil || m.Theme() != nil {
		t.Fatal("unexpected defaults")
	}
	for _, id := range []string{"theme-forest", "theme-dark", "startup-radio", "startup-preview", "persona-tsundere", "persona-deepsea"} {
		action(t, m, id, "install", "enable")
		if !m.Enabled(id) {
			t.Fatal(id)
		}
	}
	m = load(t, root)
	if m.Enabled("theme-forest") || m.Enabled("startup-radio") || m.Enabled("persona-tsundere") || !strings.Contains(m.Persona(), "深夜电台") || strings.Contains(m.Persona(), "傲娇加强") {
		t.Fatal(m.List(), m.Persona())
	}
	want := map[string]any{"schema": 1, "hostMode": "preview", "openPreview": true, "openObs": false}
	if !reflect.DeepEqual(m.Preset(), want) {
		t.Fatal(m.Preset())
	}
	tokens := m.Theme()["tokens"].(map[string]any)
	if len(tokens) != 24 || tokens["bg"] != "#111318" || m.Theme()["schema"] != 1 {
		t.Fatal(m.Theme())
	}
	tokens["bg"] = "changed"
	m.Preset()["openObs"] = true
	if m.Theme()["tokens"].(map[string]any)["bg"] != "#111318" || m.Preset()["openObs"] != false {
		t.Fatal("caller modified validated payload")
	}
	action(t, m, "persona-deepsea", "disable")
	action(t, m, "theme-dark", "remove")
	action(t, m, "startup-preview", "disable")
	if m.Persona() != "" || m.Preset() != nil || m.Theme() != nil {
		t.Fatal("disabled data still active")
	}
	action(t, m, "startup-radio", "enable")
	if m.Preset()["hostMode"] != "live" || m.Preset()["openPreview"] != false {
		t.Fatal(m.Preset())
	}
}

func TestBrokenInstalledPlugin(t *testing.T) {
	root := project(t, "persona-deepsea", "stream-welcome")
	m := load(t, root)
	action(t, m, "persona-deepsea", "install", "enable")
	action(t, m, "stream-welcome", "install", "enable")
	put(t, filepath.Join(root, builtin, "persona-deepsea/plugin.json"), "{")
	m = load(t, root)
	if !m.Enabled("stream-welcome") || m.Enabled("persona-deepsea") || m.Persona() != "" || m.Action("persona-deepsea", "enable") == nil || m.Action("persona-deepsea", "install") == nil {
		t.Fatal(m.List())
	}
	action(t, m, "persona-deepsea", "remove")
}

func TestMissingInstalledDirectoryCanBeRemoved(t *testing.T) {
	root := project(t, "hourly-chime")
	m := load(t, root)
	action(t, m, "hourly-chime", "install", "enable")
	if err := os.Rename(filepath.Join(root, builtin), filepath.Join(root, "gone")); err != nil {
		t.Fatal(err)
	}
	m = load(t, root)
	if rows := m.List(); len(rows) != 1 || rows[0]["error"] == nil || rows[0]["enabled"] != false || rows[0]["installed"] != true {
		t.Fatal("missing installed plugin was hidden or still enabled", rows)
	}
	action(t, m, "hourly-chime", "remove")
	if err := os.Rename(filepath.Join(root, "gone"), filepath.Join(root, builtin)); err != nil {
		t.Fatal(err)
	}
	if load(t, root).Enabled("hourly-chime") {
		t.Fatal("removed plugin unexpectedly re-enabled")
	}
}

func TestCorruptRecordNeverOverwritten(t *testing.T) {
	root := project(t, "theme-forest", "theme-dark")
	m := load(t, root)
	action(t, m, "theme-dark", "install", "enable")
	action(t, m, "theme-forest", "install")
	path := filepath.Join(root, record)
	for _, bad := range []string{"", "{", "null", "{}", `{"schema":1,"installed":null}`,
		`{"schema":1,"installed":{"theme-dark":1}}`, `{"schema":1,"installed":{"../external":true}}`,
		`{"schema":1,"installed":{"theme-dark":false,"theme-dark":true}}`,
		`{"schema":1,"installed":{"theme-dark":true,"theme-forest":true}}`} {
		put(t, path, bad)
		if _, err := Load(root); err == nil {
			t.Fatalf("invalid record accepted: %q", bad)
		}
		if m.Action("theme-forest", "enable") == nil || !m.Enabled("theme-dark") || m.Enabled("theme-forest") || read(t, path) != bad {
			t.Fatal("save did not fail closed", m.List())
		}
	}
}

func TestRuntimeLinkRejected(t *testing.T) {
	root := project(t, "game-ats")
	m := load(t, root)
	if err := os.Mkdir(filepath.Join(root, "dafeiyu-vtuber"), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(filepath.Join(root, "plugins"), filepath.Join(root, "dafeiyu-vtuber/runtime")); err != nil {
		t.Skip(err)
	}
	if m.Action("game-ats", "install") == nil || m.List()[0]["installed"] != false {
		t.Fatal("wrote state under linked runtime")
	}
}
