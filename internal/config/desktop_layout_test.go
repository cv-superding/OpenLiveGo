package config

import (
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
)

func TestDesktopLegacyPresetsKeepTheirNamesAndFillMissingRects(t *testing.T) {
	root := t.TempDir()
	for _, tc := range []struct {
		preset, want string
		w, x         int
		status       bool
	}{
		{"standard", "standard", 1920, 456, true},
		{"landscape", "standard", 1920, 456, true},
		{"right", "right", 1920, 24, false},
		{"fullscreen", "fullscreen", 1920, 0, true},
		{"minimal", "minimal", 1920, 456, false},
		{"portrait", "portrait", 1080, 24, true},
		{"custom", "custom", 1920, 456, true},
	} {
		t.Run(tc.preset, func(t *testing.T) {
			raw := `{"obs":{"preset":"` + tc.preset + `","delay":1.5,"components":{"avatar":{"left":10}},"sources":{"music":false}}}`
			putSettingsFile(t, settingsFile(root), raw)
			view, err := ReadDesktopLayout(root, &Config{})
			if err != nil {
				t.Fatal(err)
			}
			o := view.OBS
			c := o["components"].(map[string]any)
			s := o["sources"].(map[string]any)
			if o["preset"] != tc.want || o["canvas"].(map[string]any)["width"] != tc.w || o["game"].(map[string]any)["left"] != tc.x ||
				o["delay"] != 1.5 || len(c) != 4 || c["avatar"].(map[string]any)["left"] != 10 || len(s) != 6 || s["music"] != false || s["status"] != tc.status {
				t.Fatalf("lost legacy preset or explicit overrides: %#v", o)
			}
			if settingsBytes(t, settingsFile(root)) != raw || view.Revision != readEditor(t, root)["revision"] {
				t.Fatal("read changed the document or used a different revision")
			}
		})
	}
}

func TestDesktopLayoutNestedPatchSharesBackupAndRevisionWithEditor(t *testing.T) {
	root := t.TempDir()
	const before = `{"obs":{"preset":"right","canvas":{"extra":"hidden"},"game":{"other":9007199254740993},
		"components":{"avatar":{"private":"hidden"},"extra":{"id":7}},"sources":{"music":false,"other":"hidden"},"extra":9},
		"paths":{"game":"hidden"},"other":[null,9007199254740993]}`
	putSettingsFile(t, settingsFile(root), before)
	view, err := ReadDesktopLayout(root, &Config{})
	if err != nil {
		t.Fatal(err)
	}
	public, _ := json.Marshal(view)
	if strings.Contains(string(public), "hidden") || strings.Contains(string(public), "9007199254740993") {
		t.Fatalf("leaked private fields: %s", public)
	}
	view.OBS["preset"] = "custom"
	view.OBS["components"].(map[string]any)["avatar"].(map[string]any)["left"] = 41
	view.OBS["sources"].(map[string]any)["stage"] = false
	data, err := json.Marshal(map[string]any{"obs": view.OBS, "revision": view.Revision})
	if err != nil {
		t.Fatal(err)
	}
	saved, err := SaveDesktopOBS(root, &Config{}, data)
	if err != nil || saved.Revision == view.Revision || !saved.HasBackup || !reflect.DeepEqual(saved.OBS, view.OBS) {
		t.Fatalf("saved = %#v, err = %v", saved, err)
	}
	file := settingsBytes(t, settingsFile(root))
	doc := settingsJSON(t, file)
	o := doc["obs"].(map[string]any)
	components := o["components"].(map[string]any)
	if o["extra"] != json.Number("9") || o["canvas"].(map[string]any)["extra"] != "hidden" ||
		o["game"].(map[string]any)["other"] != json.Number("9007199254740993") ||
		components["extra"].(map[string]any)["id"] != json.Number("7") || components["avatar"].(map[string]any)["private"] != "hidden" ||
		o["sources"].(map[string]any)["other"] != "hidden" || doc["paths"].(map[string]any)["game"] != "hidden" ||
		doc["other"].([]any)[1] != json.Number("9007199254740993") || len(doc) != 3 {
		t.Fatalf("lost unknown data or wrote metadata: %s", file)
	}
	if _, err := SaveSettings(root, map[string]any{"port": 9000}, view.Revision, false); !SettingsConflict(err) {
		t.Fatal("web editor overwrote the desktop save", err)
	}
	if _, err := SaveDesktopOBS(root, &Config{}, data); !SettingsConflict(err) {
		t.Fatal("accepted stale OBS edit", err)
	}
	data = []byte(strings.Replace(string(data), view.Revision, saved.Revision, 1))
	if _, err := SaveDesktopOBS(root, &Config{}, data); err != nil {
		t.Fatal(err)
	}
	if settingsBytes(t, filepath.Join(root, backupFile)) != before || settingsBytes(t, settingsFile(root)) != file {
		t.Fatal("stale or unchanged save rotated backup")
	}
	if _, err := SaveSettings(root, nil, saved.Revision, true); err != nil || settingsBytes(t, settingsFile(root)) != before {
		t.Fatal("editor could not restore exact pre-save bytes", err)
	}
}

func TestDesktopPathOnlyUpdatesSelectedTargetUnderSettingsLock(t *testing.T) {
	root := t.TempDir()
	putSettingsFile(t, settingsFile(root), settingsFixture)
	rev := readEditor(t, root)["revision"].(string)
	for _, bad := range [][2]string{{"game", "foo"}, {"obs", "file\x00name"}, {"companion", "https://invalid/"}} {
		if _, err := SaveDesktopPath(root, bad[0], bad[1], rev); err == nil {
			t.Fatal("accepted invalid path change", bad)
		}
	}
	if err := os.MkdirAll(filepath.Join(root, settingsLock), 0700); err != nil {
		t.Fatal(err)
	}
	if _, err := SaveDesktopPath(root, "obs", "other", rev); !SettingsConflict(err) {
		t.Fatal("ignored active settings lock", err)
	}
	if err := os.Remove(filepath.Join(root, settingsLock)); err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(root, "直播伴侣")
	result, err := SaveDesktopPath(root, "companion", path, rev)
	if err != nil || result["revision"] == rev || result["hasBackup"] != true {
		t.Fatal("path not saved", result, err)
	}
	want := settingsJSON(t, settingsFixture)
	want["paths"].(map[string]any)["companion"] = path
	if !reflect.DeepEqual(settingsJSON(t, settingsBytes(t, settingsFile(root))), want) || settingsBytes(t, filepath.Join(root, backupFile)) != settingsFixture {
		t.Fatal("path update modified unrelated settings or missed backup")
	}
	if _, err := SaveDesktopPath(root, "obs", root, rev); !SettingsConflict(err) {
		t.Fatal("accepted stale path selection", err)
	}
	if _, err := SaveDesktopPath(root, "obs", root, result["revision"].(string)); err != nil || readEditor(t, root)["obsPath"] != root {
		t.Fatal("OBS path not shared with the web editor", err)
	}
}
