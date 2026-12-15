package relay

import (
	"bytes"
	"context"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestMissingAndCorruptReleaseCannotRun(t *testing.T) {
	dir := t.TempDir()
	r := New(dir)
	defer r.Stop()
	if r.Prepared() || r.Start(t.Context()) == nil || r.Status(t.Context()).Running {
		t.Fatal("unexpected start without the official package")
	}
	if files, _ := os.ReadDir(dir); len(files) != 0 {
		t.Fatal("read-only probe wrote files")
	}
	if err := savePackage(dir, bytes.NewReader([]byte("not LiveGo"))); err == nil {
		t.Fatal("accepted bad download")
	}
	if err := os.MkdirAll(filepath.Join(dir, cache), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, cache, archive), []byte("changed"), 0600); err != nil {
		t.Fatal(err)
	}
	if r.Prepared() || r.Start(t.Context()) == nil {
		t.Fatal("accepted modified cache")
	}
}

func TestBusyPortIsNotAdoptedOrStopped(t *testing.T) {
	ln, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer ln.Close()
	r := New(t.TempDir())
	r.rtmp = ln.Addr().String()
	if _, err := r.reserve(); err == nil || !strings.Contains(err.Error(), r.rtmp) {
		t.Fatal("missing occupied port diagnostic", err)
	}
	r.Stop()
	conn, err := net.DialTimeout("tcp4", r.rtmp, time.Second)
	if err != nil {
		t.Fatal("external listener stopped")
	}
	conn.Close()
}

func TestManagementDoesNotFollowRedirects(t *testing.T) {
	target := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { t.Error("followed redirect") }))
	defer target.Close()
	src := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		http.Redirect(w, req, target.URL, http.StatusFound)
	}))
	defer src.Close()
	if err := request(t.Context(), src.URL, "test", new(any)); err == nil {
		t.Fatal("accepted redirect")
	}
}

// Opt-in: use only the pinned upstream release and synthetic audio/video.
func TestLiveGoLoopback(t *testing.T) {
	path := os.Getenv("OPENLIVE_TEST_LIVEGO")
	if path == "" {
		t.Skip("set OPENLIVE_TEST_LIVEGO to the 0.0.20 Windows archive")
	}
	f, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	root := filepath.Join(t.TempDir(), "本机 中转")
	if err := os.Mkdir(root, 0700); err != nil {
		t.Fatal(err)
	}
	if err := savePackage(root, f); err != nil {
		t.Fatal(err)
	}
	r := New(root)
	defer r.Stop()
	if !r.Prepared() {
		t.Fatal("official package not recognized")
	}
	r.rtmp, r.flv, r.hls = "127.0.0.1:0", "127.0.0.1:0", "127.0.0.1:0"
	t.Setenv("RTMP_ADDR", "invalid")
	t.Setenv("SERVER", "invalid")
	ctx, cancel := context.WithTimeout(t.Context(), 45*time.Second)
	defer cancel()
	if err := r.Start(ctx); err != nil {
		t.Fatal(err)
	}
	s := r.Status(ctx)
	if !s.Running || s.Receiving || s.Key == "" || !strings.HasPrefix(s.Server, "rtmp://127.0.0.1:") {
		t.Fatal("incorrect initial state")
	}
	if r.Start(ctx) == nil {
		t.Fatal("started twice")
	}
	res, err := localClient.Get("http://" + r.api + "/stat/livestat")
	if err != nil {
		t.Fatal(err)
	}
	res.Body.Close()
	if res.StatusCode != 403 {
		t.Fatal("unprotected control API")
	}
	cmd := exec.CommandContext(ctx, "ffmpeg", "-nostdin", "-v", "error", "-re", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=20", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100", "-t", "25", "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", "-g", "20", "-c:a", "aac", "-f", "flv", s.Server+"/"+s.Key)
	if err := cmd.Start(); err != nil {
		t.Fatal("FFmpeg start failed")
	}
	defer func() { cmd.Process.Kill(); cmd.Wait() }()
	until := time.Now().Add(18 * time.Second)
	for !r.Status(ctx).Receiving && time.Now().Before(until) {
		time.Sleep(200 * time.Millisecond)
	}
	if !r.Status(ctx).Receiving {
		t.Fatal("no RTMP publisher reported")
	}
	t.Log("RTMP publisher detected")
	for _, address := range []string{s.FLV, s.HLS} {
		if !strings.HasPrefix(address, "http://127.0.0.1:") {
			t.Fatal("non-local playback")
		}
		for {
			resp, err := localClient.Get(address)
			if err == nil {
				b, _ := io.ReadAll(io.LimitReader(resp.Body, 512))
				resp.Body.Close()
				if resp.StatusCode == 200 && (address == s.FLV && bytes.HasPrefix(b, []byte("FLV")) || address == s.HLS && bytes.Contains(b, []byte("#EXTINF:"))) {
					break
				}
			}
			if time.Now().After(until) {
				t.Fatal("no playable data", filepath.Ext(address))
			}
			time.Sleep(300 * time.Millisecond)
		}
		probe := exec.CommandContext(ctx, "ffprobe", "-v", "error", "-analyzeduration", "1000000", "-show_entries", "stream=codec_name", "-of", "csv=p=0", address)
		data, err := probe.Output()
		if err != nil || !bytes.Contains(data, []byte("h264")) || !bytes.Contains(data, []byte("aac")) {
			t.Fatal("missing H.264/AAC", filepath.Ext(address), err)
		}
		t.Log(filepath.Ext(address), "H.264 and AAC verified")
	}
	cmd.Process.Kill()
	until = time.Now().Add(12 * time.Second)
	for r.Status(ctx).Receiving && time.Now().Before(until) {
		time.Sleep(250 * time.Millisecond)
	}
	if state := r.Status(ctx); !state.Running || state.Receiving {
		t.Fatal("publisher status stale after disconnect")
	}
	r.Stop()
	if after := r.Status(ctx); after.Running || after.Key != "" {
		t.Fatal("stale state after stop")
	}
	if err := r.Start(ctx); err != nil {
		t.Fatal(err)
	}
	if r.Status(ctx).Key == s.Key {
		t.Fatal("reused previous stream key")
	}
	if err := r.cmd.Process.Kill(); err != nil {
		t.Fatal(err)
	}
	select {
	case <-r.done:
	case <-time.After(3 * time.Second):
		t.Fatal("process not reaped")
	}
	if state := r.Status(ctx); state.Running || state.Message == "" || state.Key != "" {
		t.Fatal("child exit not surfaced")
	}
}
