package plugins

import "testing"

func TestDynamicGameKindConflictRejected(t *testing.T) {
	m := load(t, t.TempDir())
	a := &plugin{name: "a", kind: "wasm", pkg: &Package{Manifest: Manifest{GoRuntime: &RuntimeSpec{Role: "game"}, Game: object{"kind": "shared"}}}}
	b := &plugin{name: "b", kind: "wasm", pkg: &Package{Manifest: Manifest{GoRuntime: &RuntimeSpec{Role: "game"}, Game: object{"kind": "shared"}}}}
	m.catalog["alpha"], m.catalog["beta"] = a, b
	if m.gameKindConflict("beta", b.pkg) == nil {
		t.Fatal("ambiguous game kind accepted")
	}
	b.pkg.Manifest.Game["kind"] = "distinct"
	if err := m.gameKindConflict("beta", b.pkg); err != nil {
		t.Fatal(err)
	}
}
