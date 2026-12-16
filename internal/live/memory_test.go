package live

import (
	"github.com/cv-superding/OpenLiveGo/internal/config"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"
)

// Keep writes away from the developer's settings, attendance records and media.
func sandbox(t *testing.T) string {
	t.Helper()
	root := t.TempDir()
	dir := filepath.Join(root, "dafeiyu-vtuber")
	if err := os.MkdirAll(filepath.Join(dir, "overlay", "avatar"), 0700); err != nil {
		t.Fatal(err)
	}
	for name, text := range map[string]string{"config.yaml": "diary: {min_minutes: 0}\n", "overlay/avatar/index.html": "<!doctype html>"} {
		if err := os.WriteFile(filepath.Join(dir, name), []byte(text), 0600); err != nil {
			t.Fatal(err)
		}
	}
	return root
}
func launchTest(t *testing.T, root string, opt Options) *fixture {
	t.Helper()
	cfg, err := config.Load(root, "", 0)
	if err != nil {
		t.Fatal(err)
	}
	app, err := New(cfg, opt)
	if err != nil {
		t.Fatal(err)
	}
	srv := httptest.NewServer(app)
	t.Cleanup(srv.Close)
	t.Cleanup(app.Close)
	return &fixture{t, srv.URL, app}
}
func TestMemoryOptInAndRetraction(t *testing.T) {
	root := sandbox(t)
	f := launchTest(t, root, Options{})
	f.json("/api/stream", `{"action":"start"}`)
	f.json("/api/stream", `{"action":"end"}`)
	if f.json("/api/status", "")["memory"].(object)["enabled"] != false {
		t.Fatal("default tracks viewers")
	}
	if _, err := os.Stat(filepath.Join(root, "dafeiyu-vtuber", "runtime", "go-memory")); !os.IsNotExist(err) {
		t.Fatal("unexpected data")
	}
	f = launchTest(t, root, Options{Memory: true})
	f.json("/api/stream", `{"action":"start"}`)
	for _, v := range []Event{{ID: "m", Kind: "danmaku", UID: "11", Text: "早"}, {ID: "n", Kind: "danmaku", UID: "12", Text: "晚上好"}, {Kind: "delete", IDs: []string{"n"}}} {
		if err := f.app.Ingest(v); err != nil {
			t.Fatal(err)
		}
	}
	f.json("/api/stream", `{"action":"end"}`)
	f.json("/api/stream", `{"action":"end"}`)
	f = launchTest(t, root, Options{Memory: true})
	m := f.json("/api/status", "")["memory"].(object)
	if m["sessions"] != 1.0 || m["viewers"] != 1.0 || m["last_diary"] == nil {
		t.Fatal(m)
	}
	f.json("/api/stream", `{"action":"start"}`)
	f.request("/api/memory/clear", `{"confirm":true}`, 409)
	if err := f.app.Ingest(Event{Kind: "enter", UID: "11", Name: "蓝", Text: "来到直播间"}); err != nil {
		t.Fatal(err)
	}
	f.app.mu.Lock()
	visits := f.app.queue.jobs[1].topic.Visits
	f.app.mu.Unlock()
	if visits != 2 {
		t.Fatal("previous visit missing", visits)
	}
	f.json("/api/stream", `{"action":"end"}`)
	f.request("/api/memory/clear", `{}`, 400)
	if f.json("/api/memory/clear", `{"confirm":true}`)["ok"] != true || f.json("/api/status", "")["memory"].(object)["sessions"] != 0.0 {
		t.Fatal("clear failed")
	}
}
