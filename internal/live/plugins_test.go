package live

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func pluginRoot(t *testing.T) string {
	t.Helper()
	root := sandbox(t)
	if err := os.CopyFS(filepath.Join(root, "plugins", "builtin"), os.DirFS(filepath.Join("..", "..", "plugins", "builtin"))); err != nil {
		t.Fatal(err)
	}
	return root
}
func (f *fixture) plugin(id, action string) object {
	f.t.Helper()
	return f.json("/api/plugins/action", `{"id":"`+id+`","action":"`+action+`"}`)
}
func TestBuiltinsOnlySelectedPluginsApply(t *testing.T) {
	root := pluginRoot(t)
	f := launchTest(t, root, Options{})
	info := f.json("/api/plugins", "")
	items := info["items"].([]any)
	if len(items) != 17 || info["theme"] != nil || info["preset"] != nil {
		t.Fatal(info)
	}
	for _, item := range items {
		m := item.(object)
		if m["enabled"] != false || m["error"] != nil {
			t.Fatal(m)
		}
	}
	f.request("/api/plugins/action", `{"id":"theme-dark","action":"enable"}`, 400)
	for _, id := range []string{"theme-dark", "startup-live-preview", "keyword-checkin", "persona-deepsea", "game-ats"} {
		f.plugin(id, "install")
		f.plugin(id, "enable")
	}
	f = launchTest(t, root, Options{})
	info = f.json("/api/plugins", "")
	if info["theme"].(object)["tokens"].(object)["bg"] != "#111318" || info["preset"].(object)["openPreview"] != true || f.json("/health", "")["mode"] != "offline" {
		t.Fatal(info)
	}
	f.plugin("game-ats", "demo")
	if f.json("/api/status", "")["game_demo"] != true {
		t.Fatal("missing demo")
	}
	f.plugin("game-ats", "disable")
	if f.json("/api/status", "")["game_demo"] != false {
		t.Fatal("stale demo")
	}
	f.json("/api/stream", `{"action":"start"}`)
	s := f.app
	if err := s.Ingest(Event{ID: "a", Name: "小蓝", Kind: "danmaku", Text: "签到"}); err != nil {
		t.Fatal(err)
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if len(s.queue.jobs) != 2 || s.queue.jobs[1].topic.Kind != "plugin" || !strings.Contains(s.queue.jobs[1].topic.Text, "小蓝") || s.queue.jobs[1].sources[0] != "a" {
		t.Fatal(s.queue.jobs)
	}
	s.remove([]string{"a"})
	if len(s.queue.jobs) != 1 {
		t.Fatal("retracted greeting left behind")
	}
}
func TestControlPanelAssets(t *testing.T) {
	f := setup(t)
	for _, path := range []string{"/studio.js", "/studio.css"} {
		f.request(path, "", 200)
	}
}

func TestDamagedPluginStateDoesNotBlockRehearsal(t *testing.T) {
	root := pluginRoot(t)
	dir := filepath.Join(root, "dafeiyu-vtuber", "runtime")
	if err := os.MkdirAll(dir, 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "go-plugins.json"), []byte("{broken"), 0600); err != nil {
		t.Fatal(err)
	}
	f := launchTest(t, root, Options{})
	f.request("/api/plugins", "", 503)
	f.json("/api/stream", `{"action":"start"}`)
}
