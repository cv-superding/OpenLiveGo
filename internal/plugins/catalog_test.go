package plugins

import (
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
)

const builtin = "plugins/builtin/"

func put(t *testing.T, path, data string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte(data), 0600); err != nil {
		t.Fatal(err)
	}
}

func read(t *testing.T, path string) string {
	t.Helper()
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	return string(data)
}

// Copy only shipped manifests and their data. No installed tree or runtime state.
func project(t *testing.T, ids ...string) string {
	t.Helper()
	root := t.TempDir()
	if len(ids) == 0 {
		ids = strings.Fields(`break-reminder chat-milestones hourly-chime keyword-checkin stream-welcome
			game-ats game-ets2 game-minecraft persona-deepsea persona-tsundere
			startup-live-preview startup-preview startup-radio theme-dark theme-default theme-forest theme-high-contrast livego`)
	}
	for _, id := range ids {
		if id == "livego" {
			const manifest = "plugins/go/livego/plugin.json"
			put(t, filepath.Join(root, manifest), read(t, filepath.Join("../..", manifest)))
			continue
		}
		dir := filepath.Join(builtin, id)
		copyFile := func(file string) {
			put(t, filepath.Join(root, dir, file), read(t, filepath.Join("../..", dir, file)))
		}
		copyFile("plugin.json")
		switch strings.Split(id, "-")[0] {
		case "theme":
			copyFile("theme.json")
		case "startup":
			copyFile("startup.json")
		case "persona":
			copyFile("persona.md")
		default:
			put(t, filepath.Join(root, dir, "plugin.py"), "not executable")
		}
	}
	return root
}

func load(t *testing.T, root string) *Manager {
	t.Helper()
	m, err := Load(root)
	if err != nil {
		t.Fatal(err)
	}
	return m
}

func TestCatalog(t *testing.T) {
	root := project(t)
	put(t, filepath.Join(root, builtin, "third-party/plugin.json"), `{"id":"third-party","type":"python"}`)
	put(t, filepath.Join(root, "plugins/installed/stream-welcome/plugin.json"), "broken")
	m := load(t, root)
	counts := map[string]int{}
	prev := ""
	for _, item := range m.List() {
		id := item["id"].(string)
		if id <= prev || item["name"] == "" || item["version"] == "" || item["installed"] != false || item["enabled"] != false || item["error"] != nil {
			t.Fatalf("unexpected initial plugin: %#v", item)
		}
		prev = id
		counts[item["type"].(string)]++
	}
	if !reflect.DeepEqual(counts, map[string]int{"python": 5, "game": 3, "persona": 2, "theme": 4, "startup": 3, "relay": 1}) {
		t.Fatal(counts)
	}
	if _, err := os.Stat(filepath.Join(root, "dafeiyu-vtuber")); !os.IsNotExist(err) {
		t.Fatal("Load/List created runtime files")
	}
}

func TestBuiltinDir(t *testing.T) {
	for id, want := range map[string]string{
		"livego": "plugins/go/livego", "game-ats": "plugins/builtin/game-ats",
		"unknown": "", "../go/livego": "", "LiveGo": "", "": "",
	} {
		if dir, ok := BuiltinDir(id); dir != want || ok != (want != "") {
			t.Errorf("BuiltinDir(%q) = %q, %v", id, dir, ok)
		}
	}
}

func TestLiveGoFixedManifest(t *testing.T) {
	root := project(t, "livego", "hourly-chime")
	manifest := filepath.Join(root, "plugins/go/livego/plugin.json")
	original := read(t, manifest)
	for _, tc := range []struct{ old, replacement string }{
		{`"livego"`, `"other"`},
		{`"relay"`, `"game"`},
		{`"1.0.0"`, `"0.0.20"`},
		{`"LiveGo 本机中转"`, `"LiveGo"`},
		{`{`, `{"entry":"plugin.py",`},
		{`{`, `{"file":"relay.json",`},
		{`{`, `{"executable":"other.exe",`},
		{`{`, `{"readmeFile":"../README.md",`},
		{`{`, `{"icon":"icon.png",`},
	} {
		put(t, manifest, strings.Replace(original, tc.old, tc.replacement, 1))
		m := load(t, root)
		rows := m.List()
		if len(rows) != 2 || rows[0]["error"] != nil || rows[1]["error"] == nil || m.Action("livego", "install") == nil {
			t.Fatalf("unexpected catalog for %s: %v", tc.replacement, rows)
		}
	}
}

func TestInvalidPluginIsIsolated(t *testing.T) {
	for _, tc := range []struct{ file, old, replacement string }{
		{"game-ats/plugin.json", `"ats"`, `"ets2"`},
		{"game-ats/plugin.json", `"game-ats"`, `"game-ets2"`},
		{"game-ats/plugin.json", `"plugin.py"`, `"../plugin.py"`},
		{"game-ats/plugin.json", "127.0.0.1", "example.com"},
		{"stream-welcome/plugin.json", `"python"`, `"game"`},
		{"stream-welcome/plugin.json", `"apiVersion": 1`, `"apiVersion": "1"`},
		{"stream-welcome/plugin.json", `"speak"`, `"speak","memory"`},
		{"stream-welcome/plugin.json", `"1.0.2"`, `"01.0.2"`},
		{"stream-welcome/plugin.json", `{`, `{"id":"duplicated",`},
		{"persona-deepsea/plugin.json", "persona.md", "../persona.md"},
		{"persona-deepsea/persona.md", "", " \n"},
		{"theme-dark/plugin.json", "{", `{"entry":"plugin.py",`},
		{"theme-dark/theme.json", `"bad"`, `"extra"`},
		{"theme-dark/theme.json", `"tokens": {`, `"tokens": {"bg":"#111318",`},
		{"theme-dark/theme.json", "#111318", "#f5f7fa"},
		{"theme-dark/theme.json", "#425c81", "red"},
		{"startup-preview/startup.json", `{`, `{"command":"ignored",`},
		{"startup-preview/startup.json", `"preview"`, `"unknown"`},
		{"startup-preview/startup.json", `false`, `null`},
		{"startup-preview/startup.json", `1`, `1.0`},
		{"startup-preview/startup.json", "", `{`},
	} {
		t.Run(tc.file+"/"+tc.old, func(t *testing.T) {
			id, _, _ := strings.Cut(tc.file, "/")
			root := project(t, id, "hourly-chime")
			path := filepath.Join(root, builtin, tc.file)
			bad := tc.replacement
			if tc.old != "" {
				bad = strings.Replace(read(t, path), tc.old, bad, 1)
			}
			put(t, path, bad)
			items := load(t, root).List()
			if len(items) != 2 {
				t.Fatal(items)
			}
			for _, item := range items {
				if (item["error"] != nil) != (item["id"] == id) || item["enabled"] != false {
					t.Fatalf("bad plugin must not affect its neighbor: %v", items)
				}
			}
		})
	}
}

func TestRejectLinkedPayload(t *testing.T) {
	root := project(t, "persona-deepsea")
	path := filepath.Join(root, builtin, "persona-deepsea/persona.md")
	if err := os.Rename(path, path+".bak"); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink("persona.md.bak", path); err != nil {
		t.Skip(err)
	}
	if items := load(t, root).List(); len(items) != 1 || items[0]["error"] == nil {
		t.Fatal(items)
	}
}
