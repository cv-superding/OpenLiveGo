package plugins

import (
	"os"
	"os/exec"
	"path/filepath"
	"testing"
)

func realWASM(t *testing.T) []byte {
	t.Helper()
	out := filepath.Join(t.TempDir(), "guest.wasm")
	cmd := exec.Command("go", "build", "-trimpath", "-buildmode=c-shared", "-o", out, "../pluginruntime/testdata/guest")
	cmd.Env = append(os.Environ(), "GOOS=wasip1", "GOARCH=wasm", "CGO_ENABLED=0", "GOTOOLCHAIN=local", "GOWORK=off")
	if b, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("compile fixture: %v\n%s", err, b)
	}
	b, err := os.ReadFile(out)
	if err != nil {
		t.Fatal(err)
	}
	return b
}

func TestInstallRejectsWASMWithoutABI(t *testing.T) {
	m := load(t, t.TempDir())
	original, _ := dataPackage(t, "broken-wasm", "1.0.0", "test")
	b, h := repack(t, original, map[string][]byte{
		"plugin.json": []byte(`{"id":"broken-wasm","name":"Broken","type":"wasm","version":"1.0.0","apiVersion":1,"goRuntime":{"engine":"wasi","abi":1,"api":1,"role":"interaction","entry":"main.wasm","events":["danmaku"],"capabilities":[]}}`),
		"main.wasm":   {0, 97, 115, 109, 1, 0, 0, 0},
	})
	ref := PackageRef{ID: "broken-wasm", Version: "1.0.0", SHA256: h, Source: "local:test"}
	if err := m.InstallPackage(b, ref); err == nil {
		t.Fatal("invalid ABI committed")
	}
	if len(m.List()) != 0 {
		t.Fatal("invalid package became installed")
	}
}
