package plugins

import "testing"

func TestFailedUpdateRecoversOnlyApprovedHealthyVersion(t *testing.T) {
	m := load(t, t.TempDir())
	one, h1 := dataPackage(t, "recoverable", "1.0.0", "one")
	ref1 := PackageRef{ID: "recoverable", Version: "1.0.0", SHA256: h1, Source: "local:test"}
	if err := m.InstallPackage(one, ref1); err != nil {
		t.Fatal(err)
	}
	action(t, m, ref1.ID, "enable")
	if err := m.MarkHealthy(ref1.ID, h1); err != nil {
		t.Fatal(err)
	}
	two, h2 := dataPackage(t, "recoverable", "1.1.0", "two")
	ref2 := PackageRef{ID: ref1.ID, Version: "1.1.0", SHA256: h2, Source: ref1.Source}
	if err := m.InstallPackage(two, ref2); err != nil {
		t.Fatal(err)
	}
	if restored, err := m.RecoverFailed(ref1.ID, h2); err != nil || !restored {
		t.Fatal(restored, err)
	}
	if m.Persona() != "one" {
		t.Fatal(m.Persona())
	}
	m = load(t, m.root)
	if m.Metadata(ref1.ID)["failedVersion"] != "1.1.0" {
		t.Fatal(m.Metadata(ref1.ID))
	}
	if restored, err := m.RecoverFailed(ref1.ID, h1); err != nil || restored {
		t.Fatal("failure loop", restored, err)
	}
	if m.Enabled(ref1.ID) {
		t.Fatal("failed fallback stayed enabled")
	}
}
