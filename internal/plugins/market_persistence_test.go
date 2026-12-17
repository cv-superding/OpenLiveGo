package plugins

import (
	"bytes"
	"encoding/base64"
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
