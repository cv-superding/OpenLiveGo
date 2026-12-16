package plugins

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func TestLocalCatalogCandidateIsNotInstalled(t *testing.T) {
	root, source := t.TempDir(), t.TempDir()
	data, hash := dataPackage(t, "local-unique", "1.0.0", "Local plugin")
	if err := os.Mkdir(filepath.Join(source, "dist"), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(source, "dist", hash+".zip"), data, 0600); err != nil {
		t.Fatal(err)
	}
	catalog := map[string]any{"schema": 2, "plugins": []any{map[string]any{"id": "local-unique", "name": "Local", "type": "persona", "apiVersion": 1, "version": "1.0.0", "sha256": hash, "package": "dist/" + hash + ".zip"}}}
	b, _ := json.Marshal(catalog)
	os.WriteFile(filepath.Join(source, "catalog-go.json"), b, 0600)
	m := load(t, root)
	rows, err := m.Browse(context.Background(), source)
	if err != nil || len(rows) != 1 {
		t.Fatal(rows, err)
	}
	if len(m.List()) != 0 {
		t.Fatal("catalog discovery installed package")
	}
	if err := m.InstallCandidate(context.Background(), "local-unique"); err != nil {
		t.Fatal(err)
	}
	if m.Enabled("local-unique") {
		t.Fatal("candidate install enabled")
	}
	action(t, m, "local-unique", "enable")
	if m.Persona() != "Local plugin" {
		t.Fatal(m.List())
	}
}

func TestMarketRejectsUnsafeOriginsAndUnverifiedIndex(t *testing.T) {
	m := load(t, t.TempDir())
	for _, source := range []string{"http://example.com/catalog.json", "https://user:pass@example.com/catalog.json", "https://127.0.0.1/catalog.json", "https://localhost/catalog.json", "https://example.com/catalog.json#fragment"} {
		if _, err := m.Browse(context.Background(), source); err == nil {
			t.Fatal("unsafe source", source)
		}
	}
	if err := m.InstallCandidate(context.Background(), "not-refreshed"); err == nil {
		t.Fatal("uncached candidate installed")
	}
}
