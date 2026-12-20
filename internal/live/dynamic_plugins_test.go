package live

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/cv-superding/OpenLiveGo/internal/plugins"
)

func dynamicGuest(t *testing.T) []byte { return dynamicGuestFlags(t, "") }

func dynamicGuestFlags(t *testing.T, flags string) []byte {
	t.Helper()
	out := filepath.Join(t.TempDir(), "plugin.wasm")
	cmd := exec.Command("go", "build", "-trimpath", "-buildmode=c-shared", "-ldflags", flags, "-o", out, "./testdata/plugin")
	cmd.Env = append(os.Environ(), "GOOS=wasip1", "GOARCH=wasm", "CGO_ENABLED=0", "GOTOOLCHAIN=local", "GOWORK=off")
	if b, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("build real guest: %v\n%s", err, b)
	}
	b, err := os.ReadFile(out)
	if err != nil {
		t.Fatal(err)
	}
	return b
}

func installDynamic(t *testing.T, root, id string, wasm []byte) {
	t.Helper()
	data, ref := dynamicArchive(t, id, "1.0.0", wasm)
	m, err := plugins.Load(root)
	if err != nil {
		t.Fatal(err)
	}
	if err = m.InstallPackage(data, ref); err != nil {
		t.Fatal(err)
	}
	if err = m.Authorize(id, ref.SHA256, []string{"speak"}); err != nil {
		t.Fatal(err)
	}
	if err = m.Action(id, "enable"); err != nil {
		t.Fatal(err)
	}
}

func dynamicArchive(t *testing.T, id, version string, wasm []byte) ([]byte, plugins.PackageRef) {
	t.Helper()
	return dynamicArchiveCaps(t, id, version, wasm, []string{"speak"})
}

func dynamicArchiveCaps(t *testing.T, id, version string, wasm []byte, caps []string) ([]byte, plugins.PackageRef) {
	return dynamicArchiveRoleCaps(t, id, version, wasm, "interaction", caps)
}

func dynamicArchiveRoleCaps(t *testing.T, id, version string, wasm []byte, role string, caps []string) ([]byte, plugins.PackageRef) {
	t.Helper()
	manifest := map[string]any{"id": id, "name": id, "type": "wasm", "version": version, "apiVersion": 1, "goRuntime": map[string]any{"engine": "wasi", "abi": 1, "api": 1, "entry": "main.wasm", "role": role, "events": []string{"init", "danmaku"}, "capabilities": caps}}
	if role == "game" {
		manifest["game"] = map[string]any{"kind": id, "name": id}
	}
	raw, _ := json.Marshal(manifest)
	var b bytes.Buffer
	z := zip.NewWriter(&b)
	for name, data := range map[string][]byte{"plugin.json": raw, "main.wasm": wasm, "README.md": []byte("synthetic test"), "LICENSE": []byte("MIT")} {
		w, err := z.Create(name)
		if err != nil {
			t.Fatal(err)
		}
		w.Write(data)
	}
	z.Close()
	sum := sha256.Sum256(b.Bytes())
	return b.Bytes(), plugins.PackageRef{ID: id, Version: version, SHA256: hex.EncodeToString(sum[:]), Source: "local:tests"}
}

func waitPlugin(t *testing.T, s *Server, id, status string) {
	t.Helper()
	until := time.Now().Add(10 * time.Second)
	for time.Now().Before(until) {
		s.mu.Lock()
		row := s.runtimePluginStatus(id)
		s.mu.Unlock()
		if row["runtimeStatus"] == status {
			return
		}
		if row["runtimeStatus"] == "failed" && status != "failed" {
			t.Fatal(row)
		}
		time.Sleep(10 * time.Millisecond)
	}
	t.Fatal("plugin runtime state not reached", id, status)
}

func TestDynamicRuntimeLoadsUnregisteredIDsAndCancelsOnlyOwner(t *testing.T) {
	wasm := dynamicGuest(t)
	root := sandbox(t)
	installDynamic(t, root, "not-in-exe-alpha", wasm)
	installDynamic(t, root, "not-in-exe-beta", wasm)
	f := launchTest(t, root, Options{})
	s := f.app
	waitPlugin(t, s, "not-in-exe-alpha", "loaded")
	waitPlugin(t, s, "not-in-exe-beta", "loaded")
	f.json("/api/stream", `{"action":"start"}`)
	if err := s.Ingest(Event{Kind: "danmaku", ID: "message1", UID: "u1", Text: "!plugin"}); err != nil {
		t.Fatal(err)
	}
	until := time.Now().Add(4 * time.Second)
	for time.Now().Before(until) {
		s.mu.Lock()
		count := 0
		for _, j := range s.queue.jobs {
			if j.pluginID != "" {
				count++
			}
		}
		s.mu.Unlock()
		if count == 2 {
			break
		}
		time.Sleep(10 * time.Millisecond)
	}
	s.mu.Lock()
	count := 0
	for _, j := range s.queue.jobs {
		if j.pluginID != "" {
			count++
		}
	}
	if count != 2 {
		s.mu.Unlock()
		t.Fatalf("actual guest offers=%d", count)
	}
	if err := s.pluginAction("not-in-exe-alpha", "disable"); err != nil {
		s.mu.Unlock()
		t.Fatal(err)
	}
	for _, j := range s.queue.jobs {
		if j.pluginID == "not-in-exe-alpha" {
			s.mu.Unlock()
			t.Fatal("disabled owner remains queued")
		}
	}
	found := false
	for _, j := range s.queue.jobs {
		found = found || j.pluginID == "not-in-exe-beta"
	}
	s.mu.Unlock()
	if !found {
		t.Fatal("other plugin was cancelled")
	}
}

func TestDynamicFailedInitializationRestoresLoadedVersion(t *testing.T) {
	root := sandbox(t)
	installDynamic(t, root, "recover-guest", dynamicGuest(t))
	f := launchTest(t, root, Options{})
	waitPlugin(t, f.app, "recover-guest", "loaded")
	m, err := plugins.Load(root)
	if err != nil {
		t.Fatal(err)
	}
	data, ref := dynamicArchive(t, "recover-guest", "1.1.0", dynamicGuestFlags(t, "-X main.failInit=yes"))
	if err := m.InstallPackage(data, ref); err != nil {
		t.Fatal(err)
	}
	if result := f.app.SyncPlugins(); result["ok"] != true {
		t.Fatal(result)
	}
	until := time.Now().Add(10 * time.Second)
	for time.Now().Before(until) {
		snapshot := f.app.PluginRuntimeSnapshot()
		for _, row := range snapshot["items"].([]map[string]any) {
			if row["id"] == "recover-guest" && row["runtimeStatus"] == "loaded" && row["loadedVersion"] == "1.0.0" && row["failedVersion"] == "1.1.0" {
				return
			}
		}
		time.Sleep(10 * time.Millisecond)
	}
	t.Fatal("healthy predecessor was not restored", f.app.PluginRuntimeSnapshot())
}

func TestDynamicFailedInitializationReconcilesFreshActorOnReenable(t *testing.T) {
	root := sandbox(t)
	const id = "failed-no-predecessor"
	data, ref := dynamicArchive(t, id, "1.0.0", dynamicGuestFlags(t, "-X main.failInit=yes"))
	m, err := plugins.Load(root)
	if err != nil {
		t.Fatal(err)
	}
	if err := m.InstallPackage(data, ref); err != nil {
		t.Fatal(err)
	}
	if err := m.Authorize(id, ref.SHA256, []string{"speak"}); err != nil {
		t.Fatal(err)
	}
	if err := m.Action(id, "enable"); err != nil {
		t.Fatal(err)
	}
	f := launchTest(t, root, Options{})
	s := f.app
	until := time.Now().Add(10 * time.Second)
	var previousSequence uint64
	for time.Now().Before(until) {
		s.mu.Lock()
		previousSequence = s.pluginSequence
		_, actorPresent := s.runtimePlugins[id]
		disabled := !s.plugins.Enabled(id)
		s.mu.Unlock()
		if disabled && actorPresent {
			break
		}
		time.Sleep(10 * time.Millisecond)
	}
	s.mu.Lock()
	disabled := !s.plugins.Enabled(id)
	_, actorPresent := s.runtimePlugins[id]
	s.mu.Unlock()
	if !disabled {
		t.Fatal("failed plugin was not disabled")
	}
	if !actorPresent {
		t.Fatal("failed actor was not retained for runtime diagnostics")
	}

	result := f.plugin(id, "enable")
	items, ok := result["items"].([]any)
	if !ok {
		t.Fatal(result)
	}
	var generation float64
	for _, raw := range items {
		row := raw.(object)
		if row["id"] == id {
			generation, ok = row["runtimeGeneration"].(float64)
			break
		}
	}
	if !ok || uint64(generation) <= previousSequence {
		t.Fatalf("re-enable did not create a fresh actor: generation=%v previous=%d response=%v", generation, previousSequence, result)
	}

	until = time.Now().Add(10 * time.Second)
	for time.Now().Before(until) {
		s.mu.Lock()
		disabled = !s.plugins.Enabled(id)
		a := s.runtimePlugins[id]
		freshFailed := a != nil && a.generation > previousSequence && a.status == "failed"
		s.mu.Unlock()
		if disabled && freshFailed {
			return
		}
		time.Sleep(10 * time.Millisecond)
	}
	t.Fatal("re-enabled actor did not fail as a fresh actor")
}

func TestDynamicInitCanUseDeclaredCapability(t *testing.T) {
	root := sandbox(t)
	data, ref := dynamicArchiveCaps(t, "init-capability", "1.0.0", dynamicGuestFlags(t, "-X main.failInit=log"), []string{"speak", "log"})
	m, err := plugins.Load(root)
	if err != nil {
		t.Fatal(err)
	}
	if err := m.InstallPackage(data, ref); err != nil {
		t.Fatal(err)
	}
	if err := m.Authorize(ref.ID, ref.SHA256, []string{"speak", "log"}); err != nil {
		t.Fatal(err)
	}
	if err := m.Action(ref.ID, "enable"); err != nil {
		t.Fatal(err)
	}
	f := launchTest(t, root, Options{})
	waitPlugin(t, f.app, "init-capability", "loaded")
}

func TestDynamicRuntimeFaultDoesNotBlockHostOrOtherPlugin(t *testing.T) {
	wasm := dynamicGuest(t)
	root := sandbox(t)
	installDynamic(t, root, "loop-plugin", wasm)
	f := launchTest(t, root, Options{})
	waitPlugin(t, f.app, "loop-plugin", "loaded")
	f.json("/api/stream", `{"action":"start"}`)
	if err := f.app.Ingest(Event{Kind: "danmaku", ID: "m1", Text: "!loop"}); err != nil {
		t.Fatal(err)
	}
	start := time.Now()
	f.json("/health", "")
	if time.Since(start) > 300*time.Millisecond {
		t.Fatal("guest held server lock")
	}
	waitPlugin(t, f.app, "loop-plugin", "failed")
	data := f.json("/api/plugins", "")
	raw, _ := json.Marshal(data)
	if strings.Contains(string(raw), "unit-test-token") {
		t.Fatal("secret exposed")
	}
}
