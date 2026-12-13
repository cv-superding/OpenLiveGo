package config

import (
	"encoding/json"
	"math"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
)

const settingsFixture = `{
  "server": {"host":"127.0.0.1", "port":9100, "token":"private-value"},
  "network": {"mode":"direct","host":"cache.local","port":3128,"no_proxy":"localhost"},
  "obs": {"preset":"standard","delay":1.25,"sources":{"music":false},"extra":9},
  "paths": {"obs":"C:\\OBS Studio","game":"private-value"},
  "other": [9007199254740993, null, {"password":"private-value"}]
}`

func settingsFile(root string) string    { return filepath.Join(root, "launcher_settings.json") }
func settingsRuntime(root string) string { return filepath.Join(root, "dafeiyu-vtuber", "runtime") }

func putSettingsFile(t *testing.T, path, content string) {
	t.Helper()
	if err := os.WriteFile(path, []byte(content), 0600); err != nil {
		t.Fatal(err)
	}
}

func settingsBytes(t *testing.T, path string) string {
	t.Helper()
	b, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}

func readEditor(t *testing.T, root string) map[string]any {
	t.Helper()
	got, err := ReadSettings(root)
	if err != nil {
		t.Fatal(err)
	}
	if revision, _ := got["revision"].(string); revision == "" {
		t.Fatal("missing revision")
	}
	return got
}

func editSettings(t *testing.T, root string, values map[string]any) map[string]any {
	t.Helper()
	rev := readEditor(t, root)["revision"].(string)
	got, err := SaveSettings(root, values, rev, false)
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(got, readEditor(t, root)) {
		t.Fatal("save did not return the persisted public settings")
	}
	return got
}

func settingsJSON(t *testing.T, raw string) map[string]any {
	t.Helper()
	var obj map[string]any
	dec := json.NewDecoder(strings.NewReader(raw))
	dec.UseNumber()
	if err := dec.Decode(&obj); err != nil {
		t.Fatal(err)
	}
	return obj
}

func TestReadSettingsMissingIsReadOnly(t *testing.T) {
	root := t.TempDir()
	got := readEditor(t, root)
	want := map[string]any{
		"port": 8765, "mode": "system", "proxyHost": "127.0.0.1", "proxyPort": 7897,
		"preset": "landscape", "delay": 0.0, "obsPath": "", "hasBackup": false,
		"revision": readEditor(t, root)["revision"],
	}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("unexpected defaults: %v", got)
	}
	if entries, err := os.ReadDir(root); err != nil || len(entries) != 0 {
		t.Fatal("read created files or directories", err)
	}
}

func TestReadSettingsOnlyPublicFields(t *testing.T) {
	root := t.TempDir()
	putSettingsFile(t, settingsFile(root), settingsFixture)
	got := readEditor(t, root)
	want := map[string]any{
		"port": 9100, "mode": "direct", "proxyHost": "cache.local", "proxyPort": 3128,
		"preset": "landscape", "delay": 1.25, "obsPath": `C:\OBS Studio`, "hasBackup": false,
		"revision": got["revision"],
	}
	if !reflect.DeepEqual(got, want) || strings.Contains(got["revision"].(string), "private-value") {
		t.Fatal("unexpected field, value or disclosure in public settings")
	}
	if settingsBytes(t, settingsFile(root)) != settingsFixture {
		t.Fatal("read modified original bytes")
	}
}

func TestSettingsRejectCorruptFileWithoutEcho(t *testing.T) {
	for _, raw := range []string{
		``, `null`, `[]`, `{`, `{} {}`, `{"key":"` + string([]byte{0xff}) + `"}`,
		`{"server":null}`, `{"paths":[]}`, `{"obs":"private-value"}`, `{"network":42}`,
		`{"server":{"port":9000,"port":9001}}`, `{"server":{"port":80}}`,
		`{"server":{"port":"private-value"}}`, `{"network":{"mode":"private-value"}}`,
		`{"network":{"host":"user:private-value@host"}}`, `{"network":{"port":-1}}`,
		`{"obs":{"delay":31}}`, `{"obs":{"game":"private-value"}}`,
		`{"paths":{"obs":"https://user:private-value@host"}}`,
	} {
		root := t.TempDir()
		rev := readEditor(t, root)["revision"].(string)
		putSettingsFile(t, settingsFile(root), raw)
		got, err := ReadSettings(root)
		if err == nil || got != nil || strings.Contains(err.Error(), "private-value") {
			t.Errorf("did not safely reject invalid settings %q", raw)
		}
		if _, err := SaveSettings(root, map[string]any{"port": 9050}, rev, false); err == nil || strings.Contains(err.Error(), "private-value") {
			t.Error("unsafe write to invalid file")
		}
		if settingsBytes(t, settingsFile(root)) != raw {
			t.Fatal("damaged input overwritten")
		}
	}
}

func TestSettingsPartialCreateAndProxyDefaults(t *testing.T) {
	root := t.TempDir()
	original := readEditor(t, root)
	got := editSettings(t, root, map[string]any{"obsPath": `D:\工具\OBS 64\obs64.exe`})
	if got["revision"] == original["revision"] || got["hasBackup"] != false {
		t.Fatal("unexpected first save metadata")
	}
	want := settingsJSON(t, `{"paths":{"obs":"D:\\工具\\OBS 64\\obs64.exe"}}`)
	if !reflect.DeepEqual(settingsJSON(t, settingsBytes(t, settingsFile(root))), want) {
		t.Fatal("unrequested defaults would override YAML")
	}
	editSettings(t, root, map[string]any{"mode": "proxy"})
	onDisk := settingsJSON(t, settingsBytes(t, settingsFile(root)))
	want["network"] = settingsJSON(t, `{"mode":"proxy","host":"127.0.0.1","port":7897}`)
	if !reflect.DeepEqual(onDisk, want) {
		t.Fatal("partial proxy settings cannot be used by Load")
	}
}

func TestSettingsPartialPatchDoesNotCompleteUnrelatedSections(t *testing.T) {
	root := t.TempDir()
	putSettingsFile(t, settingsFile(root), `{"network":{"mode":"proxy"}}`)
	editSettings(t, root, map[string]any{"delay": 0.5})
	want := settingsJSON(t, `{"network":{"mode":"proxy"},"obs":{"delay":0.5}}`)
	if !reflect.DeepEqual(settingsJSON(t, settingsBytes(t, settingsFile(root))), want) {
		t.Fatal("an OBS-only edit rewrote network settings")
	}
}

func TestSettingsLoadAfterPresetSwitch(t *testing.T) {
	root := t.TempDir()
	if err := os.Mkdir(filepath.Join(root, "dafeiyu-vtuber"), 0700); err != nil {
		t.Fatal(err)
	}
	putSettingsFile(t, filepath.Join(root, "dafeiyu-vtuber", "config.yaml"), "overlay: {canvas: {width: 1920, height: 1080}}\n")
	putSettingsFile(t, settingsFile(root), `{"obs":{"preset":"standard","canvas":{"width":1920,"height":1080},"game":{"left":456}}}`)
	editSettings(t, root, map[string]any{"preset": "portrait", "mode": "proxy"})
	cfg, err := Load(root, "", 0)
	if err != nil || cfg.Network.Host != "127.0.0.1" || cfg.Network.Port != 7897 || cfg.Overlay["canvas"].(map[string]any)["height"] != 1920 || cfg.Overlay["game"].(map[string]any)["left"] != 24 {
		t.Fatal("Go host did not activate proxy and portrait defaults", err)
	}
	editSettings(t, root, map[string]any{"preset": "landscape"})
	cfg, err = Load(root, "", 0)
	if err != nil || cfg.Overlay["canvas"].(map[string]any)["height"] != 1080 {
		t.Fatal("landscape did not fall back to original overlay", err)
	}
}

func TestSettingsExplicitLandscapeAndNoopPreserveBackup(t *testing.T) {
	root := t.TempDir()
	const raw = `{"paths":{"game":"private-value"}}`
	putSettingsFile(t, settingsFile(root), raw)
	view := editSettings(t, root, map[string]any{"preset": "landscape"})
	want := settingsJSON(t, `{"paths":{"game":"private-value"},"obs":{"preset":"landscape"}}`)
	if !reflect.DeepEqual(settingsJSON(t, settingsBytes(t, settingsFile(root))), want) {
		t.Error("explicit landscape was not saved, or defaults leaked into other sections")
	}
	editSettings(t, root, view)
	editSettings(t, root, map[string]any{"preset": "landscape"})
	if _, err := SaveSettings(root, nil, view["revision"].(string), true); err != nil || settingsBytes(t, settingsFile(root)) != raw {
		t.Fatal("repeated save destroyed the last pre-change backup", err)
	}
}

func TestSettingsBackupFailureLeavesOriginalIntact(t *testing.T) {
	root := t.TempDir()
	putSettingsFile(t, settingsFile(root), settingsFixture)
	view := editSettings(t, root, map[string]any{"port": 9210})
	current := settingsBytes(t, settingsFile(root))
	entries, err := os.ReadDir(settingsRuntime(root))
	if err != nil || len(entries) != 1 {
		t.Fatal("missing backup", err)
	}
	// A directory cannot be atomically replaced with a file, even as admin.
	backup := filepath.Join(settingsRuntime(root), entries[0].Name())
	if err := os.Remove(backup); err != nil {
		t.Fatal(err)
	}
	if err := os.Mkdir(backup, 0700); err != nil {
		t.Fatal(err)
	}
	if _, err := SaveSettings(root, map[string]any{"port": 9211}, view["revision"].(string), false); err == nil {
		t.Fatal("save continued despite backup failure")
	}
	if settingsBytes(t, settingsFile(root)) != current {
		t.Fatal("failed backup damaged the launcher file")
	}
	if entries, err := os.ReadDir(settingsRuntime(root)); err != nil || len(entries) != 1 {
		t.Fatal("temporary file or lock leaked on failure", err)
	}
}

func TestSettingsSavePreservesOtherDataAndRestoresExactBytes(t *testing.T) {
	root := t.TempDir()
	putSettingsFile(t, settingsFile(root), settingsFixture)
	before := readEditor(t, root)
	got := editSettings(t, root, map[string]any{
		"port": float64(1024), "mode": "proxy", "proxyHost": "proxy-2.local", "proxyPort": 65535,
		"delay": 30, "obsPath": `E:\OBS Studio`,
	})
	if got["revision"] == before["revision"] || got["hasBackup"] != true {
		t.Fatal("version and backup not updated")
	}
	want := settingsJSON(t, `{
		"server":{"host":"127.0.0.1","port":1024,"token":"private-value"},
		"network":{"mode":"proxy","host":"proxy-2.local","port":65535,"no_proxy":"localhost"},
		"obs":{"preset":"standard","delay":30,"sources":{"music":false},"extra":9},
		"paths":{"obs":"E:\\OBS Studio","game":"private-value"},
		"other":[9007199254740993,null,{"password":"private-value"}]}`)
	if !reflect.DeepEqual(settingsJSON(t, settingsBytes(t, settingsFile(root))), want) {
		t.Fatal("patch overwrote other data or rounded an unknown integer")
	}
	entries, err := os.ReadDir(settingsRuntime(root))
	if err != nil || len(entries) != 1 || settingsBytes(t, filepath.Join(settingsRuntime(root), entries[0].Name())) != settingsFixture {
		t.Fatal("missing exact backup in ignored runtime directory or temporary files left behind", err)
	}
	if entries, err := os.ReadDir(root); err != nil || len(entries) != 2 {
		t.Fatal("backup or temp files left beside the launcher file", err)
	}
	if _, err := SaveSettings(root, nil, before["revision"].(string), true); err == nil {
		t.Fatal("accepted stale restore")
	}
	restored, err := SaveSettings(root, nil, got["revision"].(string), true)
	if err != nil || restored["revision"] != before["revision"] || settingsBytes(t, settingsFile(root)) != settingsFixture {
		t.Fatal("restore did not replace the whole document byte-for-byte", err)
	}
}

func TestSettingsRefuseInvalidPatchesWithoutBackupOrDisclosure(t *testing.T) {
	root := t.TempDir()
	putSettingsFile(t, settingsFile(root), settingsFixture)
	rev := readEditor(t, root)["revision"].(string)
	for _, patch := range []map[string]any{
		{"port": 1023}, {"port": 65536}, {"port": 8765.5}, {"port": true}, {"port": nil},
		{"mode": "private-value"}, {"proxyHost": "user:private-value@test"}, {"proxyHost": "a/b"},
		{"proxyHost": ""}, {"proxyHost": strings.Repeat("a", 121)}, {"proxyPort": 0}, {"proxyPort": 65536},
		{"mode": "proxy", "proxyPort": 9100}, {"preset": "private-value"}, {"delay": -0.1},
		{"delay": 30.001}, {"delay": math.NaN()}, {"delay": math.Inf(1)}, {"delay": "private-value"},
		{"obsPath": "a\x00b"}, {"obsPath": "a\r\nb"}, {"obsPath": "https://user:private-value@host"},
		{"obsPath": `\\user:private-value@host\obs`}, {"obsPath": `C:\OBS\obs64.exe:extra`},
		{"paths": map[string]any{"game": "private-value"}}, {"port": 9222, "private-value": 1},
	} {
		got, err := SaveSettings(root, patch, rev, false)
		if err == nil || got != nil || strings.Contains(err.Error(), "private-value") {
			t.Errorf("unsafe handling of invalid patch %v", patch)
		}
	}
	if settingsBytes(t, settingsFile(root)) != settingsFixture || readEditor(t, root)["hasBackup"] != false {
		t.Fatal("invalid save changed the file or rotated the backup")
	}
}

func TestSettingsRestoreRejectsMissingOrInvalidBackup(t *testing.T) {
	root := t.TempDir()
	putSettingsFile(t, settingsFile(root), settingsFixture)
	if _, err := SaveSettings(root, nil, readEditor(t, root)["revision"].(string), true); err == nil {
		t.Fatal("restored without backup")
	}
	rev := editSettings(t, root, map[string]any{"port": 9200})["revision"].(string)
	current := settingsBytes(t, settingsFile(root))
	entries, err := os.ReadDir(settingsRuntime(root))
	if err != nil || len(entries) != 1 {
		t.Fatal("expected one backup", err)
	}
	backup := filepath.Join(settingsRuntime(root), entries[0].Name())
	for _, raw := range []string{`{"private-value":`, `{"network":{"mode":"private-value"}}`, `{"server":{"port":80}}`} {
		putSettingsFile(t, backup, raw)
		got, err := SaveSettings(root, nil, rev, true)
		if err == nil || got != nil || strings.Contains(err.Error(), "private-value") || settingsBytes(t, settingsFile(root)) != current || settingsBytes(t, backup) != raw {
			t.Fatal("restore did not safely reject a bad backup")
		}
	}
}

func TestSettingsRevisionIncludesHiddenChangesAndSerializesWriters(t *testing.T) {
	root := t.TempDir()
	putSettingsFile(t, settingsFile(root), settingsFixture)
	old := readEditor(t, root)["revision"].(string)
	updated := strings.ReplaceAll(settingsFixture, "private-value", "external-edit")
	putSettingsFile(t, settingsFile(root), updated)
	for _, rev := range []string{"", old} {
		if _, err := SaveSettings(root, map[string]any{"port": 9101}, rev, false); err == nil {
			t.Fatal("accepted missing or outdated revision")
		}
	}
	if settingsBytes(t, settingsFile(root)) != updated || readEditor(t, root)["hasBackup"] != false {
		t.Fatal("stale save modified data")
	}
	rev := readEditor(t, root)["revision"].(string)
	start := make(chan struct{})
	results := make(chan error, 8)
	for i := 0; i < cap(results); i++ {
		go func() {
			<-start
			_, err := SaveSettings(root, map[string]any{"port": 9200 + i}, rev, false)
			results <- err
		}()
	}
	close(start)
	winners := 0
	for range cap(results) {
		if <-results == nil {
			winners++
		}
	}
	if winners != 1 {
		t.Fatalf("%d successful writes with one revision", winners)
	}
	if _, err := SaveSettings(root, nil, readEditor(t, root)["revision"].(string), true); err != nil || settingsBytes(t, settingsFile(root)) != updated {
		t.Fatal("competing writers lost the original backup", err)
	}
}

func TestSettingsSwitchPresetAndRecoverCustomLayout(t *testing.T) {
	root := t.TempDir()
	const custom = `{"obs":{"preset":"custom","canvas":{"width":1440,"height":900},
		"game":{"left":70},"danmaku":{"width":380},"components":{"avatar":{"top":200},"extra":{"id":5}},
		"sources":{"music":false},"other":"private-value","delay":2}}`
	putSettingsFile(t, settingsFile(root), custom)
	editSettings(t, root, map[string]any{"preset": "custom", "delay": 1.75})
	want := settingsJSON(t, strings.Replace(custom, `"delay":2`, `"delay":1.75`, 1))
	if !reflect.DeepEqual(settingsJSON(t, settingsBytes(t, settingsFile(root))), want) {
		t.Fatal("editing delay destroyed custom layout")
	}
	for _, preset := range []string{"portrait", "landscape"} {
		got := editSettings(t, root, map[string]any{"preset": preset})
		obs := settingsJSON(t, settingsBytes(t, settingsFile(root)))["obs"].(map[string]any)
		if got["preset"] != preset || obs["other"] != "private-value" || obs["sources"].(map[string]any)["music"] != false {
			t.Fatal("lost preset, unknown fields or source toggles")
		}
		for _, key := range []string{"canvas", "game", "danmaku", "components"} {
			if _, present := obs[key]; present {
				t.Fatalf("old %s overrides new preset", key)
			}
		}
	}
	editSettings(t, root, map[string]any{"preset": "custom"})
	if !reflect.DeepEqual(settingsJSON(t, settingsBytes(t, settingsFile(root))), want) {
		t.Fatal("custom layout lost after multiple saves")
	}
}

func TestSettingsLegacyLayoutSurvivesRoundTrip(t *testing.T) {
	root := t.TempDir()
	const raw = `{"obs":{"preset":"right","game":{"left":24}},"paths":{"obs":""}}`
	putSettingsFile(t, settingsFile(root), raw)
	values := readEditor(t, root)
	if values["preset"] != "custom" {
		t.Fatal("legacy named layout was not exposed as custom")
	}
	values["port"] = 9123
	editSettings(t, root, values)
	if got := settingsJSON(t, settingsBytes(t, settingsFile(root))); !reflect.DeepEqual(got["obs"], settingsJSON(t, raw)["obs"]) {
		t.Fatal("editing another field reset legacy layout")
	}
}
