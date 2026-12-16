package plugins

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"os"
	"testing"
)

func TestArchiveRejectsCrossPlatformAmbiguity(t *testing.T) {
	for _, names := range [][]string{{"A", "a"}, {"file", "file/child"}, {"file/child", "file"}, {"CON.txt"}, {"x\\y"}, {"C:/x"}, {".. /x"}, {"x. "}, {".env"}} {
		t.Run(names[0], func(t *testing.T) {
			var b bytes.Buffer
			z := zip.NewWriter(&b)
			original, _ := dataPackage(t, "alpha", "1.0.0", "Test")
			baseline, _ := zip.NewReader(bytes.NewReader(original), int64(len(original)))
			for _, f := range baseline.File {
				if err := z.Copy(f); err != nil {
					t.Fatal(err)
				}
			}
			for _, n := range names {
				w, _ := z.Create(n)
				w.Write([]byte("test"))
			}
			z.Close()
			h := sha256.Sum256(b.Bytes())
			if _, err := InspectPackage(b.Bytes(), PackageRef{ID: "alpha", Version: "1.0.0", SHA256: hex.EncodeToString(h[:]), Source: "local:test"}); err == nil {
				t.Fatal("ambiguous archive accepted")
			}
		})
	}
}

func TestArchiveRejectsSymlinkAndImmutablePartialWrite(t *testing.T) {
	var b bytes.Buffer
	z := zip.NewWriter(&b)
	h := &zip.FileHeader{Name: "plugin.json"}
	h.SetMode(os.ModeSymlink | 0777)
	w, _ := z.CreateHeader(h)
	w.Write([]byte("../outside"))
	z.Close()
	sum := sha256.Sum256(b.Bytes())
	if _, err := InspectPackage(b.Bytes(), PackageRef{ID: "alpha", Version: "1.0.0", SHA256: hex.EncodeToString(sum[:]), Source: "local:test"}); err == nil {
		t.Fatal("link accepted")
	}
}

func TestSemverPrecedence(t *testing.T) {
	versions := []string{"1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta", "1.0.0-beta.2", "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0", "2.0.0", "999999999999999999999999.0.0"}
	for n := 1; n < len(versions); n++ {
		if compareVersion(versions[n-1], versions[n]) >= 0 {
			t.Fatal(versions[n-1 : n+1])
		}
	}
	if compareVersion("1.2.3+build", "1.2.3") != 0 {
		t.Fatal("build metadata affects precedence")
	}
}
