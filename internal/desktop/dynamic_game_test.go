package desktop

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"os"
	"os/exec"
	"path/filepath"
	"testing"

	"github.com/cv-superding/OpenLiveGo/internal/plugins"
)

func desktopRealWASM(t *testing.T) []byte {
	t.Helper()
	out := filepath.Join(t.TempDir(), "guest.wasm")
	cmd := exec.Command("go", "build", "-trimpath", "-buildmode=c-shared", "-o", out, "../pluginruntime/testdata/guest")
	cmd.Env = append(os.Environ(), "GOOS=wasip1", "GOARCH=wasm", "CGO_ENABLED=0", "GOTOOLCHAIN=local", "GOWORK=off")
	if b, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("compile fixture: %v\n%s", err, b)
	}
	data, err := os.ReadFile(out)
	if err != nil {
		t.Fatal(err)
	}
	return data
}

func TestDynamicGamePluginCanBeSelected(t *testing.T) {
	root, manager := extensionProject(t, "game-ats")
	var b bytes.Buffer
	z := zip.NewWriter(&b)
	for name, data := range map[string][]byte{
		"plugin.json": []byte(`{"id":"new-game-provider","name":"New game","type":"wasm","version":"1.0.0","apiVersion":1,"game":{"kind":"new-kind","name":"New Kind"},"goRuntime":{"engine":"wasi","abi":1,"api":1,"role":"game","entry":"main.wasm","events":["init"],"capabilities":["game"]}}`),
		"main.wasm":   desktopRealWASM(t),
		"README.md":   []byte("readme"),
		"LICENSE":     []byte("MIT"),
	} {
		w, _ := z.Create(name)
		w.Write(data)
	}
	z.Close()
	sum := sha256.Sum256(b.Bytes())
	if err := manager.InstallPackage(b.Bytes(), plugins.PackageRef{ID: "new-game-provider", Version: "1.0.0", SHA256: hex.EncodeToString(sum[:]), Source: "local:test"}); err != nil {
		t.Fatal(err)
	}
	data := extensionRequest(t, root, manager, false, true, "get_games")
	gameKinds := data["gameKinds"].(map[string]any)
	entry, _ := gameKinds["new-kind"].(map[string]any)
	if entry == nil || entry["pluginId"] != "new-game-provider" {
		t.Fatal(data)
	}
	payload := map[string]any{"active": "g", "games": []any{map[string]any{"id": "g", "kind": "new-kind", "baseUrl": "demo", "enabled": true}}}
	if got := extensionRequest(t, root, manager, false, true, "save_games", payload); got["ok"] != true {
		t.Fatal(got)
	}
	if kind, address := selectedGame(root, manager); kind != "" || address != "" {
		t.Fatal("disabled dynamic game was selected", kind, address)
	}
}
