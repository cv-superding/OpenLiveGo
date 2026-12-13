package music

import (
	"crypto/sha1"
	"fmt"
	"net/http/httptest"
	"os"
	"path/filepath"
	"reflect"
	"testing"
	"testing/synctest"
	"time"
)

func putSongs(t *testing.T, dir string, names ...string) {
	t.Helper()
	for _, name := range names {
		path := filepath.Join(dir, name)
		if err := os.MkdirAll(filepath.Dir(path), 0755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(path, []byte("abcdef"), 0600); err != nil {
			t.Fatal(err)
		}
	}
}

func TestLibrarySnapshot(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		dir := filepath.Join(t.TempDir(), "music")
		p := New(dir, true, 1.5, 8, 0)
		want := map[string]any{
			"ok": true, "enabled": true, "ready": false, "library": 0, "folder": dir,
			"volume": 1.0, "paused": false, "current": nil,
			"queue": []map[string]any{}, "tracks": []map[string]any{},
		}
		if got := p.Snapshot(); !reflect.DeepEqual(got, want) {
			t.Fatalf("empty snapshot: %#v", got)
		}
		if _, err := os.Stat(dir); !os.IsNotExist(err) {
			t.Fatal("reading a missing library must not create it")
		}
		const song = "a+b/周 - 晴 #1.MP3"
		putSongs(t, dir, "z.ogg", song, "readme.txt", "x – y.flac", "w—v.m4a", "u -t.aac")
		time.Sleep(19 * time.Second)
		if p.Snapshot()["ready"] != false {
			t.Fatal("library cache expired too early")
		}
		time.Sleep(time.Second)
		state := p.Snapshot()
		tracks := state["tracks"].([]map[string]any)
		if state["library"] != 5 || state["ready"] != true || len(tracks) != 5 {
			t.Fatalf("refreshed library: %v", state)
		}
		first := map[string]any{
			"name": "周 - 晴 #1", "artist": "周", "title": "晴 #1",
			"id":  fmt.Sprintf("%x", sha1.Sum([]byte(song)))[:12],
			"url": "/music/a%2Bb/%E5%91%A8%20-%20%E6%99%B4%20%231.MP3",
		}
		if !reflect.DeepEqual(tracks[0], first) {
			t.Fatalf("first track: %v", tracks[0])
		}
		for i, title := range []string{"晴 #1", "t", "v", "y", "z"} {
			if tracks[i]["title"] != title {
				t.Fatalf("order or artist split: %v", tracks)
			}
		}
		tracks[0]["id"] = "overwritten"
		if p.Snapshot()["tracks"].([]map[string]any)[0]["id"] != first["id"] {
			t.Fatal("snapshot aliases live library")
		}
	})
}

func TestServeMusic(t *testing.T) {
	dir := t.TempDir()
	p := New(dir, true, .7, 2, 0)
	for ext, mime := range map[string]string{
		"MP3": "audio/mpeg", "flac": "audio/flac", "wav": "audio/wav", "ogg": "audio/ogg",
		"m4a": "audio/mp4", "aac": "audio/aac", "opus": "audio/ogg", "webm": "audio/webm",
	} {
		putSongs(t, dir, "mix/晴 +%."+ext)
		r := httptest.NewRequest("GET", "/music/mix/%E6%99%B4%20%2B%25."+ext+"?play=2", nil)
		r.Header.Set("Range", "bytes=2-4")
		w := httptest.NewRecorder()
		p.ServeHTTP(w, r)
		if w.Code != 206 || w.Body.String() != "cde" || w.Header().Get("Content-Type") != mime || w.Header().Get("Accept-Ranges") != "bytes" {
			t.Errorf("%s: %d, %v, %q", ext, w.Code, w.Header(), w.Body.String())
		}
	}
	w := httptest.NewRecorder()
	p.ServeHTTP(w, httptest.NewRequest("HEAD", "/music/mix/%E6%99%B4%20%2B%25.wav", nil))
	if w.Code != 200 || w.Body.Len() != 0 || w.Header().Get("Content-Length") != "6" {
		t.Fatalf("HEAD: %d, %v, %q", w.Code, w.Header(), w.Body.String())
	}
}

func TestAudioRouteBoundary(t *testing.T) {
	base := t.TempDir()
	putSongs(t, base, "outside.mp3", "music/ok.mp3", "music/readme.txt", "music/fake.mp3/note")
	dir := filepath.Join(base, "music")
	p := New(dir, true, .7, 2, 0)
	for _, target := range []string{
		"/ok.mp3", "/music/", "/music/readme.txt", "/music/fake.mp3", "/music/missing.mp3",
		"/music/../outside.mp3", "/music/%2e%2e%2foutside.mp3", "/music/..%5Coutside.mp3",
		"/music/a/../ok.mp3", "/music//ok.mp3", "/music/ok.mp3:stream.mp3", "/music/%00.mp3",
	} {
		w := httptest.NewRecorder()
		p.ServeHTTP(w, httptest.NewRequest("GET", target, nil))
		if w.Code != 404 {
			t.Errorf("%s: got %d, want 404", target, w.Code)
		}
	}
	w := httptest.NewRecorder()
	p.ServeHTTP(w, httptest.NewRequest("POST", "/music/ok.mp3", nil))
	if w.Code != 405 {
		t.Fatalf("POST: %d", w.Code)
	}
	t.Run("links", func(t *testing.T) {
		if err := os.Symlink("../outside.mp3", filepath.Join(dir, "link.mp3")); err != nil {
			t.Skipf("cannot create symlinks: %v", err)
		}
		if err := os.Symlink("..", filepath.Join(dir, "up")); err != nil {
			t.Fatal(err)
		}
		for _, target := range []string{"/music/link.mp3", "/music/up/outside.mp3"} {
			w := httptest.NewRecorder()
			p.ServeHTTP(w, httptest.NewRequest("GET", target, nil))
			if w.Code != 404 {
				t.Errorf("symlink %s: %d", target, w.Code)
			}
		}
		if p.Snapshot()["library"] != 1 {
			t.Fatalf("links indexed: %v", p.Snapshot())
		}
	})
}
