package plugins

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"slices"
	"testing"
)

func installRuntimeVersion(t *testing.T, m *Manager, wasm []byte, version string, capabilities []string) PackageRef {
	t.Helper()
	manifest, err := json.Marshal(Manifest{
		ID: "new-wasm", Name: "WASM test", Type: "wasm", Version: version, APIVersion: 1,
		GoRuntime:    &RuntimeSpec{Engine: "wasi", ABI: 1, API: 1, Role: "interaction", Entry: "main.wasm", Events: []string{"danmaku"}, Capabilities: capabilities},
		ConfigSchema: object{"greeting": object{"type": "string", "default": "hello"}},
	})
	if err != nil {
		t.Fatal(err)
	}
	var b bytes.Buffer
	z := zip.NewWriter(&b)
	for name, data := range map[string][]byte{
		"plugin.json": manifest, "main.wasm": wasm, "README.md": []byte("test"), "LICENSE": []byte("MIT"),
	} {
		w, err := z.Create(name)
		if err != nil {
			t.Fatal(err)
		}
		if _, err := w.Write(data); err != nil {
			t.Fatal(err)
		}
	}
	if err := z.Close(); err != nil {
		t.Fatal(err)
	}
	sum := sha256.Sum256(b.Bytes())
	ref := PackageRef{ID: "new-wasm", Version: version, SHA256: hex.EncodeToString(sum[:]), Source: "local:test"}
	if err := m.InstallPackage(b.Bytes(), ref); err != nil {
		t.Fatal(err)
	}
	return ref
}

func TestRuntimeGrantsBoundToPackage(t *testing.T) {
	m := load(t, t.TempDir())
	ref := installRuntimeVersion(t, m, realWASM(t), "1.0.0", []string{"speak", "kv", "config"})
	if m.Action(ref.ID, "enable") == nil {
		t.Fatal("ungranted code enabled")
	}
	if m.Authorize(ref.ID, "wrong", []string{"speak"}) == nil {
		t.Fatal("stale authorization")
	}
	if err := m.Authorize(ref.ID, ref.SHA256, []string{"speak", "kv", "config"}); err != nil {
		t.Fatal(err)
	}
	action(t, m, ref.ID, "enable")
	d := m.Descriptors()
	if len(d) != 1 || len(d[0].WASM) == 0 {
		t.Fatal(d)
	}
	if err := m.SaveConfig(ref.ID, object{"greeting": "new"}); err != nil {
		t.Fatal(err)
	}
	if err := m.SaveConfig(ref.ID, object{"secret": "x"}); err == nil {
		t.Fatal("unknown config")
	}
	if err := m.PutKV(ref.ID, "cooldown", json.RawMessage(`123`)); err != nil {
		t.Fatal(err)
	}
	if string(m.GetKV(ref.ID, "cooldown")) != "123" {
		t.Fatal("KV lost")
	}
	action(t, m, ref.ID, "disable")
	if len(m.Descriptors()) != 0 {
		t.Fatal("disabled descriptor active")
	}
}

func TestRuntimeUpgradeRequiresFreshGrantForRemovedCapability(t *testing.T) {
	m := load(t, t.TempDir())
	wasm := realWASM(t)
	full, reduced := []string{"status", "kv"}, []string{"status"}
	first := installRuntimeVersion(t, m, wasm, "1.0.0", full)
	id := first.ID
	if err := m.Authorize(id, first.SHA256, full); err != nil {
		t.Fatal(err)
	}
	action(t, m, id, "enable")
	if err := m.PutKV(id, "counter", json.RawMessage(`123`)); err != nil {
		t.Fatal(err)
	}

	installRuntimeVersion(t, m, wasm, "1.0.1", []string{"kv", "status"})
	if !m.Enabled(id) || string(m.GetKV(id, "counter")) != "123" {
		t.Fatal("reordering the same capabilities lost activation or KV")
	}
	installRuntimeVersion(t, m, wasm, "1.1.0", reduced)
	if grants := m.Metadata(id)["grants"].([]string); !m.Enabled(id) || !slices.Equal(grants, reduced) {
		t.Errorf("after reduction: enabled=%v grants=%v", m.Enabled(id), grants)
	}
	if got := m.GetKV(id, "counter"); string(got) != "null" {
		t.Errorf("removed KV capability still allowed reads: %s", got)
	}
	if m.PutKV(id, "other", json.RawMessage(`1`)) == nil {
		t.Error("removed KV capability still allowed writes")
	}

	m = load(t, m.root)
	latest := installRuntimeVersion(t, m, wasm, "1.2.0", full)
	if row := m.Metadata(id); m.Enabled(id) || row["needsAuthorization"] != true || len(row["grants"].([]string)) != 0 {
		t.Fatalf("after expansion: enabled=%v needsAuthorization=%v grants=%v", m.Enabled(id), row["needsAuthorization"], row["grants"])
	}
	if m.Action(id, "enable") == nil || m.Authorize(id, first.SHA256, full) == nil {
		t.Fatal("restored capability without confirming the new digest")
	}
	if err := m.Authorize(id, latest.SHA256, full); err != nil {
		t.Fatal(err)
	}
	if m.Enabled(id) {
		t.Fatal("authorization also enabled the update")
	}
	action(t, m, id, "enable")
	if got := m.GetKV(id, "counter"); string(got) != "123" {
		t.Fatalf("lost stored KV after reauthorization: %s", got)
	}
}

func TestKVPreservesJSONNumbers(t *testing.T) {
	wasm := realWASM(t)
	values := []struct{ key, value string }{
		{"integer", `9007199254740993`},
		{"nested", `[9007199254740993,{"id":9223372036854775807}]`},
	}
	for _, stage := range []string{"writes", "reload"} {
		t.Run(stage, func(t *testing.T) {
			m := load(t, t.TempDir())
			ref := installRuntimeVersion(t, m, wasm, "1.0.0", []string{"kv"})
			if err := m.Authorize(ref.ID, ref.SHA256, []string{"kv"}); err != nil {
				t.Fatal(err)
			}
			action(t, m, ref.ID, "enable")
			if stage == "writes" {
				for _, value := range values {
					if err := m.PutKV(ref.ID, value.key, json.RawMessage(value.value)); err != nil {
						t.Fatal(err)
					}
				}
			} else {
				// Seed exact JSON independently of PutKV to exercise state decoding.
				rec := m.packages[ref.ID]
				rec.KV = object{}
				for _, value := range values {
					rec.KV[value.key] = json.RawMessage(value.value)
				}
				m.packages[ref.ID] = rec
				if err := m.commit(m.installed, m.packages); err != nil {
					t.Fatal(err)
				}
				m = load(t, m.root)
			}
			for cycle := 0; cycle < 2; cycle++ {
				// Writing another key clones the entire KV object.
				if err := m.PutKV(ref.ID, "other", json.RawMessage(`true`)); err != nil {
					t.Fatal(err)
				}
				for _, value := range values {
					if got := string(m.GetKV(ref.ID, value.key)); got != value.value {
						t.Errorf("cycle %d key %s: got %s, want %s", cycle, value.key, got, value.value)
					}
				}
				m = load(t, m.root)
			}
		})
	}
}

func TestRuntimeLegacyGrantsOnLoadAndRollback(t *testing.T) {
	m := load(t, t.TempDir())
	wasm := realWASM(t)
	caps := []string{"status"}
	first := installRuntimeVersion(t, m, wasm, "1.0.0", caps)
	id := first.ID
	if err := m.Authorize(id, first.SHA256, caps); err != nil {
		t.Fatal(err)
	}
	action(t, m, id, "enable")
	installRuntimeVersion(t, m, wasm, "1.1.0", []string{})

	// Older releases retained removed capabilities in both activation records.
	rec := m.packages[id]
	rec.Grants = []string{"status", "kv"}
	rec.PreviousActivation.Grants = slices.Clone(rec.Grants)
	if err := m.commit(m.installed, map[string]PackageRecord{id: rec}); err != nil {
		t.Fatal(err)
	}
	m = load(t, m.root)
	if grants := m.Metadata(id)["grants"].([]string); !m.Enabled(id) || len(grants) != 0 {
		t.Errorf("legacy load: enabled=%v grants=%v", m.Enabled(id), grants)
	}
	if err := m.Rollback(id); err != nil {
		t.Fatal(err)
	}
	if row := m.Metadata(id); !m.Enabled(id) || row["sha256"] != first.SHA256 || !slices.Equal(row["grants"].([]string), caps) {
		t.Errorf("rollback: enabled=%v sha256=%v grants=%v", m.Enabled(id), row["sha256"], row["grants"])
	}
	installRuntimeVersion(t, m, wasm, "1.2.0", []string{"status", "kv"})
	if m.Enabled(id) || m.Metadata(id)["needsAuthorization"] != true {
		t.Fatal("update reused a legacy grant absent from the restored manifest")
	}
}
