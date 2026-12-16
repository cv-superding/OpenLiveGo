package plugins

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"testing"
)

func TestRuntimeGrantsBoundToPackage(t *testing.T) {
	var b bytes.Buffer
	z := zip.NewWriter(&b)
	for name, data := range map[string][]byte{
		"plugin.json": []byte(`{"id":"new-wasm","name":"WASM test","type":"wasm","version":"1.0.0","apiVersion":1,"goRuntime":{"engine":"wasi","abi":1,"api":1,"role":"interaction","entry":"main.wasm","events":["danmaku"],"capabilities":["speak","kv","config"]},"configSchema":{"greeting":{"type":"string","default":"hello"}}}`),
		"main.wasm":   {0, 97, 115, 109, 1, 0, 0, 0}, "README.md": []byte("test"), "LICENSE": []byte("MIT"),
	} {
		w, _ := z.Create(name)
		w.Write(data)
	}
	z.Close()
	sum := sha256.Sum256(b.Bytes())
	ref := PackageRef{ID: "new-wasm", Version: "1.0.0", SHA256: hex.EncodeToString(sum[:]), Source: "local:test"}
	m := load(t, t.TempDir())
	if err := m.InstallPackage(b.Bytes(), ref); err != nil {
		t.Fatal(err)
	}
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
