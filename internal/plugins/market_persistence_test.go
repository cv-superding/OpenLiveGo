package plugins

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func TestSigningTrustSurvivesReload(t *testing.T) {
	root := t.TempDir()
	m := load(t, root)
	source := "https://example.org/catalog-go.json"
	key := base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{1}, 32))
	if err := m.TrustKey(source, "test-key", key); err != nil {
		t.Fatal(err)
	}
	m = load(t, root)
	if len(m.trusted[source]["test-key"]) != 32 {
		t.Fatal("trusted key lost on restart")
	}
	if m.verifySignature(Candidate{PackageRef: PackageRef{Source: source}}) == nil {
		t.Fatal("trusted source downgraded to unsigned")
	}
}

func TestCopyMarketFromOnlyCopiesBrowseCandidates(t *testing.T) {
	root := t.TempDir()
	oldSource, newSource := filepath.Join(t.TempDir(), "old"), filepath.Join(t.TempDir(), "new")
	writeCatalog := func(dir, id string) {
		t.Helper()
		if err := os.MkdirAll(dir, 0700); err != nil {
			t.Fatal(err)
		}
		catalog := map[string]any{"schema": 1, "plugins": []any{map[string]any{
			"id": id, "name": id, "type": "persona", "apiVersion": 1, "version": "1.0.0",
			"sha256":  "0000000000000000000000000000000000000000000000000000000000000000",
			"package": "dist/0000000000000000000000000000000000000000000000000000000000000000.zip",
		}}}
		data, err := json.Marshal(catalog)
		if err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(dir, "catalog-go.json"), data, 0600); err != nil {
			t.Fatal(err)
		}
	}
	writeCatalog(oldSource, "old-candidate")
	writeCatalog(newSource, "new-candidate")

	m := load(t, root)
	if _, err := m.Browse(context.Background(), oldSource); err != nil {
		t.Fatal(err)
	}
	if err := m.TrustKey(oldSource, "old-key", base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{1}, 32))); err != nil {
		t.Fatal(err)
	}
	stale := load(t, root)
	stale.CopyMarketFrom(m)

	latest := load(t, root)
	if _, err := latest.Browse(context.Background(), newSource); err != nil {
		t.Fatal(err)
	}
	if err := latest.TrustKey(newSource, "new-key", base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{2}, 32))); err != nil {
		t.Fatal(err)
	}
	current := load(t, root)
	current.CopyMarketFrom(stale)
	if current.Source() != newSource {
		t.Fatalf("stale source replaced latest source: got %q", current.Source())
	}
	if len(current.trusted[oldSource]["old-key"]) != 32 || len(current.trusted[newSource]["new-key"]) != 32 {
		t.Fatal("stale manager replaced persisted trusted keys")
	}
	if _, ok := current.candidates["old-candidate"]; !ok {
		t.Fatal("Browse candidate cache was not copied")
	}
	if persisted := load(t, root); persisted.Source() != newSource || len(persisted.trusted[newSource]["new-key"]) != 32 {
		t.Fatal("persisted market state was changed by cache synchronization")
	}
}
