package plugins

import (
	"context"
	"encoding/base64"
	"testing"
)

func TestControlUploadKeepsInstallationSeparateFromActivation(t *testing.T) {
	m := load(t, t.TempDir())
	data, hash := dataPackage(t, "new-control", "1.0.0", "control test")
	request := ControlRequest{Action: "import", Ref: PackageRef{ID: "new-control", Version: "1.0.0", SHA256: hash}, Archive: base64.StdEncoding.EncodeToString(data)}
	if _, err := m.Control(context.Background(), request, false); err != nil {
		t.Fatal(err)
	}
	if m.Enabled("new-control") {
		t.Fatal("import activated plugin")
	}
	if _, err := m.Control(context.Background(), ControlRequest{ID: "new-control", Action: "enable"}, false); err != nil {
		t.Fatal(err)
	}
	if m.Persona() != "control test" {
		t.Fatal(m.Persona())
	}
	if _, err := m.Control(context.Background(), ControlRequest{ID: "new-control", Action: "remove"}, false); err != nil {
		t.Fatal(err)
	}
	for _, row := range m.List() {
		if row["id"] == "new-control" {
			t.Fatal("uninstalled dynamic became builtin", row)
		}
	}
}

func TestWebControlCannotOpenLocalPathsOrTrustRemoteKeys(t *testing.T) {
	m := load(t, t.TempDir())
	for _, r := range []ControlRequest{{Action: "browse", Source: t.TempDir()}, {Action: "trust", Source: "https://example.org/catalog-go.json", KeyID: "test", PublicKey: "invalid"}, {ID: LiveGoID, Action: "enable"}} {
		if _, err := m.Control(context.Background(), r, false); err == nil {
			t.Fatal("web native operation accepted", r.Action)
		}
	}
}
