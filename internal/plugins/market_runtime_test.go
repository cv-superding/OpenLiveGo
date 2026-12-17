package plugins

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func TestInstallCandidateRejectsManifestRuntimeMismatch(t *testing.T) {
	root, source := t.TempDir(), t.TempDir()
	data, hash := dataPackage(t, "runtime-mismatch", "1.0.0", "text")
	if err := os.Mkdir(filepath.Join(source, "dist"), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(source, "dist", hash+".zip"), data, 0600); err != nil {
		t.Fatal(err)
	}
	catalog := map[string]any{"schema": 2, "plugins": []any{map[string]any{
		"id": "runtime-mismatch", "name": "Mismatch", "type": "persona", "apiVersion": 1,
		"version": "1.0.0", "sha256": hash, "package": "dist/" + hash + ".zip",
		"goRuntime": map[string]any{"engine": "wasi", "abi": 1, "api": 1, "entry": "main.wasm", "role": "interaction", "events": []string{"danmaku"}, "capabilities": []string{}},
	}}}
	b, _ := json.Marshal(catalog)
	if err := os.WriteFile(filepath.Join(source, "catalog-go.json"), b, 0600); err != nil {
		t.Fatal(err)
	}
	m := load(t, root)
	if _, err := m.Browse(context.Background(), source); err != nil {
		t.Fatal(err)
	}
	if err := m.InstallCandidate(context.Background(), "runtime-mismatch"); err == nil {
		t.Fatal("catalog runtime mismatch accepted")
	}
}
