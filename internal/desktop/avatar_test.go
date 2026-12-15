package desktop

import (
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
)

func avatarProject(t *testing.T, files map[string]string) (root, dir string) {
	t.Helper()
	root, host := prefProject(t)
	dir = filepath.Join(host, "overlay", "avatar")
	for name, text := range files {
		if err := os.MkdirAll(filepath.Dir(filepath.Join(dir, name)), 0700); err != nil {
			t.Fatal(err)
		}
		prefPut(t, dir, name, text)
	}
	return root, dir
}

func TestAvatarPacksLauncherContract(t *testing.T) {
	root, _ := avatarProject(t, map[string]string{
		"avatar.json":          `{"pack":"packs/half/pack.json","private":123}`,
		"packs/视频/pack.json":   `{"name":"女仆鲸鱼娘（dsh-pet）","commercialUse":false,"layers":{},"video":{"height":360},"clips":{"emotions":{"sad":[]}}}`,
		"packs/half/pack.json": `{"name":"大肥鱼（原创 · 半身分层）","commercialUse":true,"layers":{"base":"a.png"},"video":{"height":360},"actions":{"wave":{},"dance":{}},"emotions":{"sad":{},"angry":{}}}`,
		"packs/mesh/pack.json": `{"name":"","version":1}`,
		"packs/other/rig.json": `{"name":"not a pack.json"}`,
	})
	// Check the actual webview payload, including [] rather than null for empty lists.
	data, err := json.Marshal(invoke(t, &Launcher{root: root}, "get_avatar_packs"))
	if err != nil {
		t.Fatal(err)
	}
	const expected = `{"ok":true,"current":"packs/half/pack.json","items":[
		{"id":"half","pack":"packs/half/pack.json","name":"大肥鱼（原创 · 半身分层）","commercial":true,"renderer":"layers","actions":["dance","wave"],"emotions":["angry","sad"],"current":true},
		{"id":"mesh","pack":"packs/mesh/pack.json","name":"mesh","commercial":false,"renderer":"rig","actions":[],"emotions":[],"current":false},
		{"id":"视频","pack":"packs/视频/pack.json","name":"女仆鲸鱼娘（dsh-pet）","commercial":false,"renderer":"video","actions":[],"emotions":[],"current":false}
	]}`
	var got, want any
	if json.Unmarshal(data, &got) != nil || json.Unmarshal([]byte(expected), &want) != nil || !reflect.DeepEqual(got, want) {
		t.Fatalf("unexpected launcher payload: %s", data)
	}
}

func TestSwitchAvatarPreservesConfigAndRequestsRefresh(t *testing.T) {
	const old = `{"pack":"packs/old/pack.json","renderer":"layers","display":{"flip":true},"_说明":"保留","extra":[null,9007199254740993]}`
	const pack = "packs/whale/pack.json"
	root, dir := avatarProject(t, map[string]string{
		"avatar.json": old,
		pack:          `{"name":"鲸鱼娘","commercialUse":false,"video":{"height":360}}`,
	})
	// A same-directory replacement must leave other links to the old file intact.
	if err := os.Link(filepath.Join(dir, "avatar.json"), filepath.Join(root, "before.json")); err != nil {
		t.Fatal(err)
	}
	out := invoke(t, &Launcher{root: root}, "switch_avatar_pack", pack)
	message, _ := out["message"].(string)
	if out["ok"] != true || out["renderer"] != "video" || !strings.Contains(message, "鲸鱼娘") || !strings.Contains(message, "手动刷新") {
		t.Fatalf("switch without a running host: %v", out)
	}
	var cfg map[string]any
	dec := json.NewDecoder(strings.NewReader(prefBytes(t, dir, "avatar.json")))
	dec.UseNumber()
	if err := dec.Decode(&cfg); err != nil {
		t.Fatal(err)
	}
	want := map[string]any{
		"pack": pack, "renderer": "video", "display": map[string]any{"flip": true},
		"_说明": "保留", "extra": []any{nil, json.Number("9007199254740993")},
	}
	if !reflect.DeepEqual(cfg, want) || avatarPacks(root)["current"] != pack {
		t.Fatalf("unexpected saved configuration: %v", cfg)
	}
	if files, err := os.ReadDir(dir); err != nil || len(files) != 2 || prefBytes(t, root, "before.json") != old {
		t.Fatalf("in-place write or leftover temporary file: %v, %v", files, err)
	}
}

func TestAvatarOnlyAcceptsVisibleValidPacks(t *testing.T) {
	const old = `{"pack":"packs/ok/pack.json"}`
	const valid = `{"layers":{"base":"a.png"}}`
	root, dir := avatarProject(t, map[string]string{
		"avatar.json":                old,
		"packs/ok/pack.json":         valid,
		"packs/.hidden/pack.json":    valid,
		"packs/a/sub/pack.json":      valid,
		"packs/other/rig.json":       valid,
		"packs/bad/pack.json":        "{",
		"packs/null/pack.json":       "null",
		"packs/array/pack.json":      "[]",
		"packs/actions/pack.json":    `{"actions":["dance"]}`,
		"packs/escaped%2F/pack.json": valid,
	})
	data, err := json.Marshal(avatarPacks(root))
	var list struct {
		OK    bool
		Items []struct{ ID string }
	}
	if err != nil || json.Unmarshal(data, &list) != nil || !list.OK || len(list.Items) != 1 || list.Items[0].ID != "ok" {
		t.Fatalf("invalid pack visible in %s: %v", data, err)
	}
	for _, name := range []string{
		"", "ok", "packs/.hidden/pack.json", "packs/a/sub/pack.json", "packs/other/rig.json",
		"packs/bad/pack.json", "packs/null/pack.json", "packs/array/pack.json", "packs/actions/pack.json",
		"packs/escaped%2F/pack.json", "packs/missing/pack.json", "packs/OK/pack.json", `packs\ok\pack.json`,
		"packs/../packs/ok/pack.json", "packs//ok/pack.json", "packs/ok/./pack.json", "packs/ok/pack.json ",
	} {
		if out := switchAvatar(root, name); out["ok"] != false || out["message"] == nil {
			t.Errorf("accepted %q: %v", name, out)
		}
	}
	prefPut(t, dir, "packs/ok/pack.json", "{")
	if switchAvatar(root, "packs/ok/pack.json")["ok"] != false || prefBytes(t, dir, "avatar.json") != old {
		t.Fatal("stale selection or rejected input changed avatar.json")
	}
}

func TestAvatarMissingAndMalformedConfig(t *testing.T) {
	const pack = "packs/mesh/pack.json"
	root, dir := avatarProject(t, map[string]string{pack: `{"name":"mesh"}`})
	if out := avatarPacks(root); out["ok"] != true || out["current"] != "" {
		t.Fatal(out)
	}
	if _, err := os.Stat(filepath.Join(dir, "avatar.json")); !os.IsNotExist(err) {
		t.Fatal("listing should not create avatar.json")
	}
	if out := switchAvatar(root, pack); out["ok"] != true || out["renderer"] != "rig" || avatarPacks(root)["current"] != pack {
		t.Fatal(out)
	}
	for _, broken := range []string{"", "null", "[]", `{"extra":1`, `{} {}`, "\xff"} {
		prefPut(t, dir, "avatar.json", broken)
		if out := switchAvatar(root, pack); out["ok"] != false || prefBytes(t, dir, "avatar.json") != broken {
			t.Fatalf("overwrote damaged config %q: %v", broken, out)
		}
	}
}

func TestAvatarRejectsLinkedPaths(t *testing.T) {
	const pack = "packs/ok/pack.json"
	root, dir := avatarProject(t, map[string]string{pack: `{"name":"ok"}`})
	link := func(target, name string) {
		t.Helper()
		if err := os.Symlink(target, name); err != nil {
			t.Skipf("symlinks unavailable: %v", err)
		}
	}
	link("ok", filepath.Join(dir, "packs", "alias"))
	if err := os.Mkdir(filepath.Join(dir, "packs", "linked"), 0700); err != nil {
		t.Fatal(err)
	}
	link("../ok/pack.json", filepath.Join(dir, "packs", "linked", "pack.json"))
	for _, path := range []string{"packs/alias/pack.json", "packs/linked/pack.json"} {
		if switchAvatar(root, path)["ok"] != false {
			t.Fatalf("accepted linked pack %q", path)
		}
	}
	outside := t.TempDir()
	prefPut(t, outside, "private.json", `{"keep":true}`)
	link(filepath.Join(outside, "private.json"), filepath.Join(dir, "avatar.json"))
	if switchAvatar(root, pack)["ok"] != false || prefBytes(t, outside, "private.json") != `{"keep":true}` {
		t.Fatal("accepted linked configuration")
	}
	other := t.TempDir()
	link(filepath.Join(root, "dafeiyu-vtuber"), filepath.Join(other, "dafeiyu-vtuber"))
	if avatarPacks(other)["ok"] != false || switchAvatar(other, pack)["ok"] != false {
		t.Fatal("followed linked project subdirectory")
	}
}
