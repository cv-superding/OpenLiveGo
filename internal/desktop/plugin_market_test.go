package desktop

import (
	"archive/zip"
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/cv-superding/OpenLiveGo/internal/plugins"
)

func TestLauncherSerializesBridgeCalls(t *testing.T) {
	app, _ := testLauncher(t)
	app.callMu.Lock()
	result := make(chan map[string]any, 1)
	go func() {
		result <- app.Call(context.Background(), "check", nil)
	}()
	select {
	case <-result:
		app.callMu.Unlock()
		t.Fatal("bridge request ran while another request held the call lock")
	case <-time.After(50 * time.Millisecond):
	}
	app.callMu.Unlock()
	select {
	case <-result:
	case <-time.After(time.Second):
		t.Fatal("serialized bridge request did not complete")
	}
}

func TestDesktopNativePackageImportIsOneShotAndUnprivileged(t *testing.T) {
	app, _ := testLauncher(t)
	archive := testPersonaArchive(t)
	path := filepath.Join(t.TempDir(), "plugin.zip")
	if err := os.WriteFile(path, archive, 0600); err != nil {
		t.Fatal(err)
	}
	app.pickFile = func(kind string) (string, error) {
		if kind != "plugin" {
			t.Fatalf("unexpected file-picker kind: %q", kind)
		}
		return path, nil
	}

	preview := invoke(t, app, "choose_plugin_package")
	if preview["ok"] != true {
		t.Fatal(preview)
	}
	if _, ok := preview["archive"]; ok {
		t.Fatal("archive bytes returned to the WebView")
	}
	token, ok := preview["uploadToken"].(string)
	if !ok || token == "" {
		t.Fatal("missing one-shot upload token", preview)
	}
	ref, ok := preview["ref"].(plugins.PackageRef)
	if !ok || ref.ID != "desktop-new-persona" {
		t.Fatal("missing inspected package reference", preview)
	}
	stagedData := app.pendingUpload.data
	result := invoke(t, app, "import_plugin_package", token, ref)
	if result["ok"] != true {
		t.Fatal(result)
	}
	for _, value := range stagedData {
		if value != 0 {
			t.Fatal("staged archive bytes were not cleared after import")
		}
	}
	for _, item := range app.plugins.List() {
		if item["id"] == ref.ID {
			if item["installed"] != true || item["enabled"] != false {
				t.Fatalf("import changed activation state: %#v", item)
			}
			if item["needsAuthorization"] == true {
				t.Fatal("non-WASM fixture unexpectedly requires authorization")
			}
			goto found
		}
	}
	t.Fatal("imported package missing from catalog")

found:
	if replay := invoke(t, app, "import_plugin_package", token, ref); replay["ok"] != false {
		t.Fatal("one-shot upload token was replayed", replay)
	}
}

func TestDesktopNativePackageImportRejectsCancellationMismatchAndOversize(t *testing.T) {
	app, _ := testLauncher(t)
	app.pickFile = func(string) (string, error) { return "", errFilePickerCancelled }
	if result := invoke(t, app, "choose_plugin_package"); result["cancelled"] != true {
		t.Fatal("picker cancellation was not preserved", result)
	}

	archive := testPersonaArchive(t)
	path := filepath.Join(t.TempDir(), "plugin.zip")
	if err := os.WriteFile(path, archive, 0600); err != nil {
		t.Fatal(err)
	}
	app.pickFile = func(string) (string, error) { return path, nil }
	preview := invoke(t, app, "choose_plugin_package")
	ref := preview["ref"].(plugins.PackageRef)
	token := preview["uploadToken"].(string)
	wrong := ref
	wrong.SHA256 = "0000000000000000000000000000000000000000000000000000000000000000"
	if result := invoke(t, app, "import_plugin_package", token, wrong); result["ok"] != false {
		t.Fatal("mismatched package ref was accepted", result)
	}
	if replay := invoke(t, app, "import_plugin_package", token, ref); replay["ok"] != false {
		t.Fatal("failed import retained the staged archive", replay)
	}

	oversized := filepath.Join(t.TempDir(), "oversized.zip")
	oversizedFile, err := os.Create(oversized)
	if err != nil {
		t.Fatal(err)
	}
	if err := oversizedFile.Truncate(plugins.MaxPackageBytes + 1); err != nil {
		oversizedFile.Close()
		t.Fatal(err)
	}
	if err := oversizedFile.Close(); err != nil {
		t.Fatal(err)
	}
	app.pickFile = func(string) (string, error) { return oversized, nil }
	if result := invoke(t, app, "choose_plugin_package"); result["ok"] != false {
		t.Fatal("oversized archive was accepted", result)
	}
	if _, err := readPluginArchive(oversized); err == nil {
		t.Fatal("oversized file passed the archive reader")
	}
	if _, err := readPluginArchive(path); err != nil {
		t.Fatal(err)
	}
	invalid := filepath.Join(t.TempDir(), "invalid.zip")
	if err := os.WriteFile(invalid, []byte("not a ZIP archive"), 0600); err != nil {
		t.Fatal(err)
	}
	app.pickFile = func(string) (string, error) { return invalid, nil }
	if result := invoke(t, app, "choose_plugin_package"); result["ok"] != false || app.pendingUpload != nil {
		t.Fatal("invalid ZIP was accepted or retained", result)
	}
	if _, err := readPluginArchive(filepath.Join(t.TempDir(), "missing.zip")); err == nil {
		t.Fatal("missing file passed the archive reader")
	}
}

func TestDesktopNativePackageImportExpiresAndCancelsStagedArchive(t *testing.T) {
	app, _ := testLauncher(t)
	path := filepath.Join(t.TempDir(), "plugin.zip")
	if err := os.WriteFile(path, testPersonaArchive(t), 0600); err != nil {
		t.Fatal(err)
	}
	app.pickFile = func(string) (string, error) { return path, nil }
	preview := invoke(t, app, "choose_plugin_package")
	token := preview["uploadToken"].(string)
	if result := invoke(t, app, "cancel_plugin_package", token); result["ok"] != true || app.pendingUpload != nil {
		t.Fatal("cancel did not clear the staged archive", result)
	}
	preview = invoke(t, app, "choose_plugin_package")
	token, ref := preview["uploadToken"].(string), preview["ref"].(plugins.PackageRef)
	app.pendingUpload.expiresAt = time.Now().Add(-time.Second)
	if result := invoke(t, app, "import_plugin_package", token, ref); result["ok"] != false || app.pendingUpload != nil {
		t.Fatal("expired package remained importable", result)
	}
}

func TestDesktopNativePackageSelectionDoesNotStageAfterCancellationOrClose(t *testing.T) {
	for _, closeLauncher := range []bool{false, true} {
		name := "cancel"
		if closeLauncher {
			name = "close"
		}
		t.Run(name, func(t *testing.T) {
			app, _ := testLauncher(t)
			path := filepath.Join(t.TempDir(), "plugin.zip")
			if err := os.WriteFile(path, testPersonaArchive(t), 0600); err != nil {
				t.Fatal(err)
			}
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			var closeDone chan struct{}
			app.pickFile = func(string) (string, error) {
				if closeLauncher {
					closeDone = make(chan struct{})
					go func() {
						app.Close()
						close(closeDone)
					}()
					deadline := time.Now().Add(5 * time.Second)
					for {
						app.mu.Lock()
						closed := app.closed
						app.mu.Unlock()
						if closed || time.Now().After(deadline) {
							if !closed {
								t.Error("launcher close did not mark the app closed")
							}
							break
						}
						time.Sleep(time.Millisecond)
					}
				} else {
					cancel()
				}
				return path, nil
			}
			if result := app.Call(ctx, "choose_plugin_package", nil); result["ok"] != false || app.pendingUpload != nil {
				t.Fatal("cancelled selection retained an archive", result)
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

func TestDesktopNativePackageStagingIsReplacedExpiredAndClosed(t *testing.T) {
	app, _ := testLauncher(t)
	path := filepath.Join(t.TempDir(), "plugin.zip")
	if err := os.WriteFile(path, testPersonaArchive(t), 0600); err != nil {
		t.Fatal(err)
	}
	app.pickFile = func(string) (string, error) { return path, nil }
	if result := invoke(t, app, "choose_plugin_package"); result["ok"] != true {
		t.Fatal(result)
	}
	previousData := app.pendingUpload.data
	if result := invoke(t, app, "choose_plugin_package"); result["ok"] != true {
		t.Fatal(result)
	}
	if !bytes.Equal(previousData, make([]byte, len(previousData))) {
		t.Fatal("replacement did not clear the previous archive")
	}

	stagedData := app.pendingUpload.data
	app.mu.Lock()
	app.pendingUpload.timer.Reset(0)
	app.mu.Unlock()
	deadline := time.Now().Add(5 * time.Second)
	for {
		app.mu.Lock()
		cleared := app.pendingUpload == nil
		if cleared && !bytes.Equal(stagedData, make([]byte, len(stagedData))) {
			app.mu.Unlock()
			t.Fatal("expiry did not clear staged archive bytes")
		}
		app.mu.Unlock()
		if cleared {
			break
		}
		if time.Now().After(deadline) {
			t.Fatal("expiry timer did not clear the staged archive")
		}
		time.Sleep(time.Millisecond)
	}
	if result := invoke(t, app, "choose_plugin_package"); result["ok"] != true {
		t.Fatal(result)
	}
	stagedData = app.pendingUpload.data
	app.Close()
	if app.pendingUpload != nil || !bytes.Equal(stagedData, make([]byte, len(stagedData))) {
		t.Fatal("launcher close did not clear the staged archive")
	}
}

func testPersonaArchive(t *testing.T) []byte {
	t.Helper()
	var b bytes.Buffer
	z := zip.NewWriter(&b)
	for name, value := range map[string]string{
		"plugin.json": `{"id":"desktop-new-persona","name":"New persona","version":"1.0.0","type":"persona","apiVersion":1,"file":"persona.md"}`,
		"persona.md":  "Synthetic desktop persona",
		"README.md":   "Test only",
		"LICENSE":     "MIT",
	} {
		w, err := z.Create(name)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := w.Write([]byte(value)); err != nil {
			t.Fatal(err)
		}
	}
	if err := z.Close(); err != nil {
		t.Fatal(err)
	}
	return b.Bytes()
}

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
