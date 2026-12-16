package plugins

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"strings"
	"testing"
)

func repack(t *testing.T, original []byte, replace map[string][]byte) ([]byte, string) {
	t.Helper()
	var b bytes.Buffer
	z := zip.NewWriter(&b)
	r, err := zip.NewReader(bytes.NewReader(original), int64(len(original)))
	if err != nil {
		t.Fatal(err)
	}
	for _, f := range r.File {
		if _, ok := replace[f.Name]; !ok {
			if err := z.Copy(f); err != nil {
				t.Fatal(err)
			}
		}
	}
	for name, data := range replace {
		w, err := z.Create(name)
		if err != nil {
			t.Fatal(err)
		}
		if _, err = w.Write(data); err != nil {
			t.Fatal(err)
		}
	}
	if err := z.Close(); err != nil {
		t.Fatal(err)
	}
	sum := sha256.Sum256(b.Bytes())
	return b.Bytes(), hex.EncodeToString(sum[:])
}

func TestPackageValidationUsesCompleteArchiveAndSemver(t *testing.T) {
	data, hash := dataPackage(t, "alpha", "1.0.0-rc.1+test", "text")
	ref := PackageRef{ID: "alpha", Version: "1.0.0-rc.1+test", SHA256: hash, Source: "local:test"}
	if _, err := InspectPackage(data, ref); err != nil {
		t.Fatal("valid SemVer rejected", err)
	}
	for _, files := range []map[string][]byte{
		{"File/child": []byte("a"), "file": []byte("b")},
		{".env": []byte("not-a-secret")},
		{"persona.md": []byte("  ")},
		{"plugin.json": []byte(strings.Repeat(" ", 32769))},
	} {
		b, h := repack(t, data, files)
		ref.SHA256 = h
		if _, err := InspectPackage(b, ref); err == nil {
			t.Fatal("unsafe archive accepted", files)
		}
	}
}

func TestSchemaTwoStateSurvivesConfigKVAndRepeatedLoad(t *testing.T) {
	m := load(t, t.TempDir())
	data, h := dataPackage(t, "alpha", "1.0.0", "test")
	if err := m.InstallPackage(data, PackageRef{ID: "alpha", Version: "1.0.0", SHA256: h, Source: "local:test"}); err != nil {
		t.Fatal(err)
	}
	for range 3 {
		m = load(t, m.root)
		action(t, m, "alpha", "enable")
		if m.Persona() != "test" {
			t.Fatal(m.List())
		}
	}
}
