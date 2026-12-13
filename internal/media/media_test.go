package media

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"
)

// Synthetic container headers only; no pixel data, tracks or real media files.
const (
	pngHeader  = "\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
	jpegHeader = "\xff\xd8\xff\xc0\x00\x0b\x08\x00\x01\x00\x01\x01\x01\x11\x00\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00"
	mp4Header  = "\x00\x00\x00\x18ftypisom\x00\x00\x00\x00isommp42"
	webmHeader = "\x1a\x45\xdf\xa3\x87\x42\x82\x84webm"
)

type event struct {
	kind   string
	fields map[string]any
}

type events []event

func (e *events) emit(kind string, fields map[string]any) {
	*e = append(*e, event{kind, fields})
}

func request(method, route, body string) *http.Request {
	r := httptest.NewRequest(method, "/api/media/"+route, strings.NewReader(body))
	r.Header.Set("Content-Type", "application/json; charset=utf-8")
	return r
}

func serve(t *testing.T, s http.Handler, r *http.Request, status int) map[string]any {
	t.Helper()
	w := httptest.NewRecorder()
	s.ServeHTTP(w, r)
	var reply map[string]any
	if w.Code != status || !strings.HasPrefix(w.Header().Get("Content-Type"), "application/json") ||
		json.Unmarshal(w.Body.Bytes(), &reply) != nil || reply["ok"] != (status == 200) {
		t.Fatalf("%s %s: want %d, got %d %s", r.Method, r.URL, status, w.Code, w.Body)
	}
	if status != 200 && (reply["message"] == nil || reply["message"] == "") {
		t.Fatalf("no error message: %v", reply)
	}
	return reply
}

func fixture(t *testing.T, dir, name, data string) string {
	t.Helper()
	path := filepath.Join(dir, name)
	if err := os.WriteFile(path, []byte(data), 0600); err != nil {
		t.Fatal(err)
	}
	return path
}

func TestMissingMediaDirectoryIsReadOnly(t *testing.T) {
	dir := filepath.Join(t.TempDir(), "overlay", "media")
	var got events
	s := New(dir, nil, nil, false, got.emit)
	list := serve(t, s, request("GET", "list", ""), 200)
	if !reflect.DeepEqual(list["items"], []any{}) {
		t.Fatalf("want empty array: %v", list)
	}
	serve(t, s, request("POST", "show", `{"url":"/overlay/media/a.png"}`), 404)
	serve(t, s, request("POST", "hide", `{}`), 200)
	if len(got) != 1 || got[0].kind != "media_hide" || len(got[0].fields) != 0 {
		t.Fatalf("events: %v", got)
	}
	if _, err := os.Stat(filepath.Dir(dir)); !os.IsNotExist(err) {
		t.Fatalf("created parent on read: %v", err)
	}
}

func TestListAndReplayLocalMedia(t *testing.T) {
	dir := t.TempDir()
	var got events
	s := New(dir, nil, nil, false, got.emit)
	files := []struct{ name, kind, data string }{
		{"封 面.png", "image", pngHeader}, {"photo.jpg", "image", jpegHeader},
		{"photo.JPEG", "image", jpegHeader}, {"a.mp4", "video", mp4Header}, {"b.WEBM", "video", webmHeader},
	}
	for i, f := range files {
		path := fixture(t, dir, f.name, f.data)
		stamp := time.Unix(1700000000-int64(i), 0)
		if err := os.Chtimes(path, stamp, stamp); err != nil {
			t.Fatal(err)
		}
	}
	items := serve(t, s, request("GET", "list", ""), 200)["items"].([]any)
	if len(items) != len(files) || len(got) != 0 {
		t.Fatalf("items: %v; unexpected events: %v", items, got)
	}
	for i, f := range files {
		u := "/overlay/media/" + url.PathEscape(f.name)
		want := map[string]any{"name": f.name, "url": u, "kind": f.kind, "mtime": float64(1700000000 - i), "size": float64(len(f.data))}
		if !reflect.DeepEqual(items[i], want) {
			t.Fatalf("item %d: %v, want %v", i, items[i], want)
		}
		serve(t, s, request("POST", "show", fmt.Sprintf(`{"url":%q}`, u)), 200)
		fields := map[string]any{"url": u, "mediaKind": f.kind, "x": 0.70, "y": 0.14, "w": 0.26, "h": 0.30, "ttl": 25}
		if len(got) != i+1 || !reflect.DeepEqual(got[i], event{"media_show", fields}) {
			t.Fatalf("show %s: %v", f.name, got)
		}
	}
	serve(t, s, request("POST", "show", `{"url":"/overlay/media/a.mp4","x":0,"y":0.1,"w":1,"h":0.8,"ttl":0}`), 200)
	if !reflect.DeepEqual(got[len(files)].fields, map[string]any{"url": "/overlay/media/a.mp4", "mediaKind": "video", "x": 0.0, "y": 0.1, "w": 1.0, "h": 0.8, "ttl": 0}) {
		t.Fatalf("custom placement: %v", got)
	}
}

func TestListReturnsNewestFortyValidFiles(t *testing.T) {
	dir := t.TempDir()
	for i := 0; i < 42; i++ {
		path := fixture(t, dir, fmt.Sprintf("%02d.png", i), pngHeader)
		stamp := time.Unix(1700000000+int64(i), 0)
		if err := os.Chtimes(path, stamp, stamp); err != nil {
			t.Fatal(err)
		}
	}
	fixture(t, dir, "newest.png", "not an image")
	s := New(dir, nil, nil, false, nil)
	items := serve(t, s, request("GET", "list", ""), 200)["items"].([]any)
	if len(items) != 40 || items[0].(map[string]any)["name"] != "41.png" || items[39].(map[string]any)["name"] != "02.png" {
		t.Fatalf("unexpected history: %v", items)
	}
}

func TestShowRejectsNonLocalAndNonMedia(t *testing.T) {
	dir := t.TempDir()
	var got events
	s := New(dir, nil, nil, false, got.emit)
	for name, data := range map[string]string{
		"bad.png": "<html>", "empty.jpg": "", "wrong.mp4": pngHeader, "wrong.jpeg": pngHeader,
		"script.js": pngHeader, ".hidden.png": pngHeader, "encoded%20.png": pngHeader,
	} {
		fixture(t, dir, name, data)
	}
	if err := os.Mkdir(filepath.Join(dir, "folder.png"), 0700); err != nil {
		t.Fatal(err)
	}
	items := serve(t, s, request("GET", "list", ""), 200)["items"].([]any)
	if len(items) != 0 {
		t.Fatalf("invalid items listed: %v", items)
	}
	fixture(t, dir, "ok.png", pngHeader)
	for _, address := range []string{
		"https://example.invalid/ok.png", "//example.invalid/ok.png", "file:///ok.png", "ok.png", "/overlay/media/",
		"/overlay/media/../ok.png", "/overlay/media/%2e%2e%2fok.png", "/overlay/media/%252e%252e%252fok.png",
		"/overlay/media//ok.png", `/overlay/media/..\ok.png`, "/overlay/media/a:ok.png", "/overlay/media/ok.png?x=2",
		"/overlay/media/ok.png#frag", "/overlay/media/ok%00.png", "/overlay/media/.hidden.png", "/overlay/media/script.js",
	} {
		serve(t, s, request("POST", "show", fmt.Sprintf(`{"url":%q}`, address)), 400)
	}
	for _, name := range []string{"bad.png", "wrong.mp4", "wrong.jpeg", "empty.jpg", "folder.png", "missing.png"} {
		serve(t, s, request("POST", "show", fmt.Sprintf(`{"url":"/overlay/media/%s"}`, name)), 404)
	}
	for _, extra := range []string{`"x":-0.1`, `"y":1.1`, `"w":0`, `"h":2`, `"ttl":-1`, `"ttl":86401`, `"x":"0"`} {
		serve(t, s, request("POST", "show", `{"url":"/overlay/media/ok.png",`+extra+`}`), 400)
	}
	if len(got) != 0 {
		t.Fatalf("invalid show broadcast: %v", got)
	}
}

func TestBoundedStreamDoesNotPublishExcessByte(t *testing.T) {
	dir := t.TempDir()
	root, err := os.OpenRoot(dir)
	if err != nil {
		t.Fatal(err)
	}
	defer root.Close()
	limit := int64(len(pngHeader))
	if _, err := save(t.Context(), root, "image", ".png", strings.NewReader(pngHeader+"!"), limit); err == nil {
		t.Fatal("oversized stream accepted")
	}
	noFiles(t, dir)
	name, err := save(t.Context(), root, "image", ".png", strings.NewReader(pngHeader), limit)
	if err != nil {
		t.Fatal(err)
	}
	if b, err := os.ReadFile(filepath.Join(dir, name)); err != nil || string(b) != pngHeader {
		t.Fatalf("exact limit: %q %v", b, err)
	}
}

func TestRejectUnusableDirectoryBeforePaidRequest(t *testing.T) {
	for _, dir := range []string{"relative", fixture(t, t.TempDir(), "media", "not a directory")} {
		s := New(dir, map[string]string{"AGNES_API_KEY": "test-only"}, localClient(t), true, nil)
		serve(t, s, request("POST", "generate", imageRequest), 500)
	}
}

func TestRejectAmbiguousManualInput(t *testing.T) {
	for _, body := range []string{
		`{"kind":null,"prompt":"test"}`, `{"prompt":"test","prompt":"changed"}`, `{"prompt":"test","Prompt":"changed"}`,
		`{"kind":"video","kind":"image","prompt":"test"}`, `{"prompt":"test","ttl":null}`,
	} {
		s := New(t.TempDir(), map[string]string{"AGNES_API_KEY": "test-only"}, localClient(t), true, nil)
		serve(t, s, request("POST", "generate", body), 400)
	}
}

func TestNoSymlinks(t *testing.T) {
	dir := t.TempDir()
	outside := fixture(t, t.TempDir(), "outside.png", pngHeader)
	if err := os.Symlink(outside, filepath.Join(dir, "link.png")); err != nil {
		t.Skipf("symlinks unavailable: %v", err)
	}
	s := New(dir, nil, nil, false, nil)
	serve(t, s, request("POST", "show", `{"url":"/overlay/media/link.png"}`), 404)
	if len(serve(t, s, request("GET", "list", ""), 200)["items"].([]any)) != 0 {
		t.Fatal("symlink listed")
	}
	link := filepath.Join(t.TempDir(), "media")
	if err := os.Symlink(filepath.Dir(outside), link); err != nil {
		t.Fatal(err)
	}
	serve(t, New(link, nil, nil, false, nil), request("POST", "show", `{"url":"/overlay/media/outside.png"}`), 404)
}

func TestOnlyExplicitRoutesAndJSON(t *testing.T) {
	var got events
	s := New(t.TempDir(), nil, nil, false, got.emit)
	for _, route := range []string{"generate", "show", "hide"} {
		serve(t, s, request("GET", route, ""), 405)
	}
	serve(t, s, request("POST", "list", `{}`), 405)
	serve(t, s, request("GET", "unknown", ""), 404)
	for _, body := range []string{`{"url":`, `{} {}`, `null`, `[]`, `{"action":"generate"}`} {
		serve(t, s, request("POST", "hide", body), 400)
	}
	serve(t, s, request("POST", "show", `{`+strings.Repeat(" ", 16384)+`}`), 413)
	r := request("POST", "hide", `{}`)
	r.Header.Set("Content-Type", "text/plain")
	serve(t, s, r, 415)
	if len(got) != 0 {
		t.Fatalf("unexpected broadcast: %v", got)
	}
}
