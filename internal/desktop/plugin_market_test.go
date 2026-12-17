package desktop

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"testing"
)

func TestDesktopDynamicImportAndRuntimeSync(t *testing.T) {
	app, _ := testLauncher(t)
	var b bytes.Buffer
	z := zip.NewWriter(&b)
	for n, s := range map[string]string{"plugin.json": `{"id":"desktop-new-persona","name":"New persona","version":"1.0.0","type":"persona","apiVersion":1,"file":"persona.md"}`, "persona.md": "Synthetic desktop persona", "README.md": "Test only", "LICENSE": "MIT"} {
		w, e := z.Create(n)
		if e != nil {
			t.Fatal(e)
		}
		w.Write([]byte(s))
	}
	z.Close()
	sum := sha256.Sum256(b.Bytes())
	hash := hex.EncodeToString(sum[:])
	encoded := base64.StdEncoding.EncodeToString(b.Bytes())
	inspect := invoke(t, app, "plugin_control", map[string]any{"action": "inspect-upload", "archive": encoded})
	if inspect["ok"] != true {
		t.Fatal(inspect)
	}
	result := invoke(t, app, "plugin_control", map[string]any{"action": "import", "archive": encoded, "ref": map[string]any{"id": "desktop-new-persona", "version": "1.0.0", "sha256": hash}})
	if result["ok"] != true {
		t.Fatal(result)
	}
	if result = invoke(t, app, "start_host", "preview"); result["ok"] != true {
		t.Fatal(result)
	}
	if result = invoke(t, app, "set_plugin_enabled", "desktop-new-persona", true); result["ok"] != true || result["restartRequired"] != false {
		t.Fatal(result)
	}
	if got := app.host.app.PluginRuntimeSnapshot()["items"].([]map[string]any); len(got) != 1 || got[0]["enabled"] != true {
		t.Fatal(got)
	}
	snapshot := invoke(t, app, "list_plugins")
	if snapshot["runtimeKnown"] != true {
		t.Fatal(snapshot)
	}
	for _, v := range snapshot["items"].([]map[string]any) {
		if v["id"] == "desktop-new-persona" && (v["builtin"] != false || v["source"] == "builtin") {
			t.Fatal(v)
		}
	}
}
