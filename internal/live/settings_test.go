package live

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestEditSettingsWithBackupAndRestart(t *testing.T) {
	root := sandbox(t)
	file := filepath.Join(root, "launcher_settings.json")
	original := `{"server":{"port":9001},"other":{"token":"unit-test-token"}}`
	if err := os.WriteFile(file, []byte(original), 0600); err != nil {
		t.Fatal(err)
	}
	f := launchTest(t, root, Options{})
	const path = "/api/runtime-config"
	first := f.json(path, "")
	if first["currentPort"] != 9001.0 || first["restartRequired"] != false {
		t.Fatal(first)
	}
	patch := func(rev any, values object, restore bool) string {
		raw, err := json.Marshal(object{"revision": rev, "values": values, "restore": restore})
		if err != nil {
			t.Fatal(err)
		}
		return string(raw)
	}
	rev := first["settings"].(object)["revision"]
	f.request(path, patch(rev, object{"port": 1}, false), 400)
	changed := f.json(path, patch(rev, object{"port": 9010, "mode": "direct", "preset": "portrait"}, false))
	cfg := changed["settings"].(object)
	if cfg["port"] != 9010.0 || cfg["hasBackup"] != true || changed["currentPort"] != 9001.0 || changed["restartRequired"] != true {
		t.Fatal(changed)
	}
	f.request(path, patch(rev, object{"port": 9020}, false), 409)
	restarted := launchTest(t, root, Options{})
	if restarted.json(path, "")["restartRequired"] != false || restarted.json("/api/status", "")["layout"].(object)["canvas"].(object)["height"] != 1920.0 {
		t.Fatal("new host did not use saved settings")
	}
	f.json(path, patch(cfg["revision"], nil, true))
	b, err := os.ReadFile(file)
	if err != nil || string(b) != original {
		t.Fatal("original configuration was not restored", err)
	}
}

func TestLocalChecksNeverReturnProviderDetails(t *testing.T) {
	root := sandbox(t)
	env := "DEEPSEEK_HOST_API_KEY=unit-test-token\nDEEPSEEK_HOST_MODEL=test\nDEEPSEEK_BASE_URL=http://127.0.0.1:10000/private\n"
	if err := os.WriteFile(filepath.Join(root, "dafeiyu-vtuber", ".env"), []byte(env), 0600); err != nil {
		t.Fatal(err)
	}
	f := launchTest(t, root, Options{})
	v := f.json("/api/preflight", "")
	raw, _ := json.Marshal(v)
	if v["modelConfigured"] != true || v["tts"] != "tone" || strings.Contains(string(raw), "private") {
		t.Fatal("incorrect configuration summary")
	}
	f.request("/api/update-check", `{"confirm":true}`, 403)
}

func TestReleaseCheckNeedsExplicitConfirmation(t *testing.T) {
	f := launchTest(t, sandbox(t), Options{AllowUpdateCheck: true})
	calls := 0
	f.app.releaseTag = func(ctx context.Context) (string, error) { calls++; return "v1.10.0", nil }
	f.request("/api/update-check", `{}`, 400)
	if calls != 0 {
		t.Fatal("unconfirmed lookup")
	}
	result := f.json("/api/update-check", `{"confirm":true}`)
	if result["newer"] != true || result["latest"] != "v1.10.0" || calls != 1 {
		t.Fatal(result, calls)
	}
	for _, tag := range []string{"v1.7.8", "v1.7.7", "v1.7.8-rc1", "other"} {
		f.app.releaseTag = func(context.Context) (string, error) { return tag, nil }
		if strings.Contains(tag, "-") || tag == "other" {
			f.request("/api/update-check", `{"confirm":true}`, 502)
			continue
		}
		if f.json("/api/update-check", `{"confirm":true}`)["newer"] != false {
			t.Fatal(tag)
		}
	}
}
