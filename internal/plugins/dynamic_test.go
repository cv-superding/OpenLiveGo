package plugins

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func dataPackage(t *testing.T, id, version, text string) ([]byte, string) {
	t.Helper()
	var b bytes.Buffer
	z := zip.NewWriter(&b)
	for name, data := range map[string]string{
		"plugin.json": `{"id":"` + id + `","name":"Test persona","type":"persona","version":"` + version + `","apiVersion":1,"license":"MIT","file":"persona.md"}`,
		"persona.md":  text,
		"README.md":   "Synthetic test package",
		"LICENSE":     "MIT License\nPermission is hereby granted, free of charge",
	} {
		w, err := z.Create(name)
		if err != nil {
			t.Fatal(err)
		}
		w.Write([]byte(data))
	}
	if err := z.Close(); err != nil {
		t.Fatal(err)
	}
	sum := sha256.Sum256(b.Bytes())
	return b.Bytes(), hex.EncodeToString(sum[:])
}

func TestDynamicDataInstallUpdateRollbackAndSource(t *testing.T) {
	root := t.TempDir()
	m := load(t, root)
	one, hash := dataPackage(t, "brand-new-persona", "1.0.0", "Test one")
	if err := m.InstallPackage(one, PackageRef{ID: "brand-new-persona", Version: "1.0.0", SHA256: hash, Source: "local:test"}); err != nil {
		t.Fatal(err)
	}
	if m.Enabled("brand-new-persona") {
		t.Fatal("installation enabled plugin")
	}
	action(t, m, "brand-new-persona", "enable")
	if m.Persona() != "Test one" {
		t.Fatal(m.Persona())
	}
	two, hash2 := dataPackage(t, "brand-new-persona", "1.1.0", "Test two")
	if err := m.InstallPackage(two, PackageRef{ID: "brand-new-persona", Version: "1.1.0", SHA256: hash2, Source: "local:other"}); err == nil {
		t.Fatal("source takeover")
	}
	if err := m.InstallPackage(two, PackageRef{ID: "brand-new-persona", Version: "1.1.0", SHA256: hash2, Source: "local:test"}); err != nil {
		t.Fatal(err)
	}
	if m.Persona() != "Test two" {
		t.Fatal(m.Persona())
	}
	if err := m.Rollback("brand-new-persona"); err != nil {
		t.Fatal(err)
	}
	if m.Persona() != "Test one" {
		t.Fatal(m.Persona())
	}
	m = load(t, root)
	if m.Persona() != "Test one" {
		t.Fatal("reload lost active version")
	}
	if err := m.Rollback("brand-new-persona"); err != nil {
		t.Fatal(err)
	}
	if m.Persona() != "Test two" {
		t.Fatal("rollback did not preserve newer version")
	}
	action(t, m, "brand-new-persona", "remove")
	if load(t, root).Enabled("brand-new-persona") {
		t.Fatal("removed package enabled")
	}
}

func TestPackageRejectsBadHashPathsAndBuiltinTakeover(t *testing.T) {
	m := load(t, t.TempDir())
	data, hash := dataPackage(t, "third-party", "1.0.0", "safe")
	for _, ref := range []PackageRef{
		{ID: "third-party", Version: "1.0.0", SHA256: "wrong", Source: "local:test"},
		{ID: "not-the-same", Version: "1.0.0", SHA256: hash, Source: "local:test"},
		{ID: "../escape", Version: "1.0.0", SHA256: hash, Source: "local:test"},
	} {
		if m.InstallPackage(data, ref) == nil {
			t.Fatal("invalid package accepted", ref)
		}
	}
	data, hash = dataPackage(t, "theme-default", "1.0.0", "override")
	if m.InstallPackage(data, PackageRef{ID: "theme-default", Version: "1.0.0", SHA256: hash, Source: "local:test"}) == nil {
		t.Fatal("builtin takeover")
	}
	var b bytes.Buffer
	z := zip.NewWriter(&b)
	w, _ := z.Create("../escape")
	w.Write([]byte("x"))
	z.Close()
	sum := sha256.Sum256(b.Bytes())
	if m.InstallPackage(b.Bytes(), PackageRef{ID: "third-party", Version: "1.0.0", SHA256: hex.EncodeToString(sum[:]), Source: "local:test"}) == nil {
		t.Fatal("zip traversal")
	}
}

func TestMissingUnknownPluginDoesNotBreakExistingState(t *testing.T) {
	root := project(t, "hourly-chime")
	put(t, filepath.Join(root, record), `{"schema":1,"installed":{"hourly-chime":true,"removed-package":true}}`)
	m := load(t, root)
	if !m.Enabled("hourly-chime") || m.Enabled("removed-package") {
		t.Fatal("unknown entry disabled healthy plugin")
	}
	if len(m.List()) != 2 || m.List()[1]["error"] == nil {
		t.Fatal(m.List())
	}
}

func TestPackageStateConcurrentConflict(t *testing.T) {
	root := t.TempDir()
	a, b := load(t, root), load(t, root)
	data, hash := dataPackage(t, "alpha", "1.0.0", "a")
	if err := a.InstallPackage(data, PackageRef{ID: "alpha", Version: "1.0.0", SHA256: hash, Source: "local:test"}); err != nil {
		t.Fatal(err)
	}
	data, hash = dataPackage(t, "beta", "1.0.0", "b")
	if b.InstallPackage(data, PackageRef{ID: "beta", Version: "1.0.0", SHA256: hash, Source: "local:test"}) == nil {
		t.Fatal("stale manager committed over revision")
	}
	m := load(t, root)
	if len(m.List()) != 1 || m.List()[0]["id"] != "alpha" {
		t.Fatal(m.List())
	}
	data, err := os.ReadFile(filepath.Join(root, record))
	if err != nil || !json.Valid(data) {
		t.Fatal(err)
	}
}
