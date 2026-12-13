package media

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/cookiejar"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"reflect"
	"regexp"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

// No proxy, name resolution or outgoing connection outside these test servers.
type localOnly struct {
	t         *testing.T
	allowed   map[string]bool
	transport http.RoundTripper
}

func (l localOnly) RoundTrip(r *http.Request) (*http.Response, error) {
	if !net.ParseIP(r.URL.Hostname()).IsLoopback() || !l.allowed[r.URL.Host] {
		l.t.Errorf("unexpected outgoing request: %s", r.URL)
		return nil, errors.New("non-test endpoint")
	}
	return l.transport.RoundTrip(r)
}

func localServer(t *testing.T, h http.HandlerFunc) *httptest.Server {
	t.Helper()
	srv := httptest.NewServer(h)
	t.Cleanup(srv.Close)
	return srv
}

func localClient(t *testing.T, servers ...*httptest.Server) *http.Client {
	t.Helper()
	tr := &http.Transport{}
	t.Cleanup(tr.CloseIdleConnections)
	allowed := make(map[string]bool)
	for _, srv := range servers {
		allowed[srv.Listener.Addr().String()] = true
	}
	return &http.Client{Transport: localOnly{t, allowed, tr}, Timeout: 2 * time.Second}
}

func testEnv(srv *httptest.Server) map[string]string {
	return map[string]string{"AGNES_API_KEY": "test-only", "AGNES_BASE_URL": srv.URL + "/"}
}

func expectPost(t *testing.T, r *http.Request, path string, expected map[string]any) {
	t.Helper()
	var body map[string]any
	if r.Method != "POST" || r.URL.RequestURI() != path || r.Header.Get("Content-Type") != "application/json" ||
		r.Header.Get("Authorization") != "Bearer test-only" || json.NewDecoder(r.Body).Decode(&body) != nil || !reflect.DeepEqual(body, expected) {
		t.Errorf("unexpected Agnes request: %s %s %v %v", r.Method, r.URL, r.Header, body)
	}
}

func noFiles(t *testing.T, dir string) {
	t.Helper()
	files, err := os.ReadDir(dir)
	if len(files) != 0 || err != nil && !os.IsNotExist(err) {
		t.Fatalf("unexpected files: %v (%v)", files, err)
	}
}

const imageRequest = `{"kind":"image","prompt":"test"}`
const videoRequest = `{"kind":"video","prompt":"test"}`

func TestRejectUnsafeResponsesWithoutPublishingOrLeakingDetails(t *testing.T) {
	for _, tc := range []struct{ name, response, contentType, data string }{
		{"redirect API", "redirect", "", ""}, {"upstream error", "error", "", ""},
		{"invalid JSON", "test-only", "", ""}, {"missing URL", `{}`, "", ""},
		{"file URL", `{"url":"file:///test-only"}`, "", ""},
		{"private address", `{"url":"https://192.168.1.1/test-only"}`, "", ""},
		{"userinfo", `{"url":"http://test-only@%s/file"}`, "", ""},
		{"protocol relative", `{"url":"//%s/file"}`, "", ""},
		{"redirect download", `{"url":"http://%s/file"}`, "redirect", ""},
		{"wrong kind", `{"url":"http://%s/file"}`, "video/mp4", mp4Header},
		{"mismatched MIME", `{"url":"http://%s/file"}`, "text/html", pngHeader},
		{"mismatched data", `{"url":"http://%s/file"}`, "image/png", "<html>test-only"},
		{"invalid image", `{"url":"http://%s/file"}`, "image/png", pngHeader[:9]},
		{"too large", `{"url":"http://%s/file"}`, "image/png", "oversize"},
		{"truncated", `{"url":"http://%s/file"}`, "image/png", "truncated"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			dir := t.TempDir()
			var got events
			var posts atomic.Int32
			api := localServer(t, func(w http.ResponseWriter, r *http.Request) {
				switch r.URL.Path {
				case "/v1/images/generations":
					posts.Add(1)
					switch tc.response {
					case "redirect":
						http.Redirect(w, r, "/forbidden", http.StatusTemporaryRedirect)
					case "error":
						http.Error(w, "test-only", 502)
					default:
						io.WriteString(w, strings.ReplaceAll(tc.response, "%s", r.Host))
					}
				case "/file":
					if tc.contentType == "" {
						t.Error("download of rejected URL")
					}
					if tc.contentType == "redirect" {
						http.Redirect(w, r, "/forbidden", http.StatusFound)
						return
					}
					w.Header().Set("Content-Type", tc.contentType)
					switch tc.data {
					case "oversize":
						w.Header().Set("Content-Length", "20971521")
					case "truncated":
						w.Header().Set("Content-Length", "120")
						io.WriteString(w, pngHeader)
					default:
						io.WriteString(w, tc.data)
					}
				default:
					t.Errorf("unexpected request: %v", r.URL)
				}
			})
			s := New(dir, testEnv(api), localClient(t, api), true, got.emit)
			reply := serve(t, s, request("POST", "generate", imageRequest), 502)
			serve(t, s, request("POST", "generate", imageRequest), 429)
			if strings.Contains(fmt.Sprint(reply), "test-only") || len(got) != 0 || posts.Load() != 1 {
				t.Fatalf("leak, broadcast or retry: %v %v %d", reply, got, posts.Load())
			}
			noFiles(t, dir)
		})
	}
}

func TestCanceledDownloadLeavesNothingAndBlocksConcurrentCharge(t *testing.T) {
	ready := make(chan struct{})
	api := localServer(t, func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/v1/images/generations":
			fmt.Fprintf(w, `{"url":"http://%s/file"}`, r.Host)
		case "/file":
			w.Header().Set("Content-Type", "image/png")
			io.WriteString(w, pngHeader+strings.Repeat(".", 512))
			w.(http.Flusher).Flush()
			close(ready)
			<-r.Context().Done()
		default:
			t.Errorf("unexpected request: %v", r.URL)
		}
	})
	var got events
	dir := t.TempDir()
	s := New(dir, testEnv(api), localClient(t, api), true, got.emit)
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	done := make(chan int, 1)
	go func() {
		w := httptest.NewRecorder()
		s.ServeHTTP(w, request("POST", "generate", imageRequest).WithContext(ctx))
		done <- w.Code
	}()
	select {
	case <-ready:
	case <-time.After(3 * time.Second):
		t.Fatal("download never started")
	}
	serve(t, s, request("POST", "generate", videoRequest), 429)
	if len(serve(t, s, request("GET", "list", ""), 200)["items"].([]any)) != 0 {
		t.Fatal("unfinished download is visible")
	}
	cancel()
	select {
	case status := <-done:
		if status != 408 || len(got) != 0 {
			t.Fatalf("canceled download: %d %v", status, got)
		}
	case <-time.After(time.Second):
		t.Fatal("download not canceled")
	}
	noFiles(t, dir)
}

func TestAgnesClientTimeout(t *testing.T) {
	api := localServer(t, func(w http.ResponseWriter, r *http.Request) {
		io.Copy(io.Discard, r.Body)
		<-r.Context().Done()
	})
	client := localClient(t, api)
	client.Timeout = 60 * time.Millisecond
	dir := t.TempDir()
	s := New(dir, testEnv(api), client, true, nil)
	serve(t, s, request("POST", "generate", imageRequest), 504)
	noFiles(t, dir)
}

func TestGenerationNeedsExplicitPaidAndValidInput(t *testing.T) {
	dir := filepath.Join(t.TempDir(), "overlay", "media")
	var got events
	client := localClient(t)
	for _, tc := range []struct {
		paid      bool
		base, key string
	}{
		{false, "https://example.invalid", "test-only"}, {true, "https://example.invalid", "  "},
		{true, "http://example.invalid", "test-only"}, {true, "https://example.invalid/?x=y", "test-only"},
		{true, "https://user@example.invalid", "test-only"}, {true, "file:///tmp", "test-only"},
	} {
		env := map[string]string{"AGNES_API_KEY": tc.key, "AGNES_BASE_URL": tc.base}
		s := New(dir, env, client, tc.paid, got.emit)
		serve(t, s, request("POST", "generate", imageRequest), 403)
	}
	s := New(dir, map[string]string{"AGNES_API_KEY": "test-only"}, client, true, got.emit)
	for _, body := range []string{
		`{}`, `{"kind":"video","prompt":"   "}`, `{"kind":"other","prompt":"x"}`, `{"prompt":"x","size":"-1x1024"}`,
		`{"prompt":"x","size":"9999x9999"}`, `{"prompt":"x","ttl":-1}`, `{"prompt":"x","url":"http://example.invalid"}`,
		`{"prompt":"x","width":"720"}`, `{"prompt":"` + strings.Repeat("a", 2001) + `"}`, imageRequest + `{}`,
	} {
		serve(t, s, request("POST", "generate", body), 400)
	}
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	serve(t, s, request("POST", "generate", imageRequest).WithContext(ctx), 408)
	if _, err := os.Stat(dir); !os.IsNotExist(err) || len(got) != 0 {
		t.Fatalf("invalid request had side effects: %v, %v", err, got)
	}
}

func TestImagePostPreservesBytesWithoutCredentialsOnDownload(t *testing.T) {
	dir := filepath.Join(t.TempDir(), "overlay", "media")
	var got events
	var calls atomic.Int32
	const data = pngHeader + "\x00synthetic-trailer"
	download := localServer(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "GET" || r.URL.RequestURI() != "/file.jpg?sig=abc" || r.Header.Get("Authorization") != "" || r.Header.Get("Cookie") != "" || r.Header.Get("Referer") != "" {
			t.Errorf("download: %s %s %v", r.Method, r.URL, r.Header)
		}
		w.Header().Set("Content-Type", "image/png")
		io.WriteString(w, data)
	})
	api := localServer(t, func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		expectPost(t, r, "/v1/images/generations", map[string]any{
			"model": "agnes-image-2.1-flash", "prompt": "test", "size": "1024x768", "extra_body": map[string]any{"response_format": "url"},
		})
		w.Header().Set("Set-Cookie", "session=private; Path=/")
		fmt.Fprintf(w, `{"data":[{}, {"url":"%s/file.jpg?sig=abc"}]}`, download.URL)
	})
	client := localClient(t, api, download)
	jar, _ := cookiejar.New(nil)
	u, _ := url.Parse(download.URL)
	jar.SetCookies(u, []*http.Cookie{{Name: "caller", Value: "private"}})
	client.Jar = jar
	env := testEnv(api)
	env["AGNES_WATERMARK_CROP"] = "0.1,0.1"
	s := New(dir, env, client, true, got.emit)
	if _, err := os.Stat(dir); !os.IsNotExist(err) || calls.Load() != 0 {
		t.Fatal("initialization has side effects")
	}
	reply := serve(t, s, request("POST", "generate", `{"prompt":" test ","x":0,"ttl":0}`), 200)
	name := reply["name"].(string)
	if !regexp.MustCompile(`^image-[0-9a-f]{12}\.png$`).MatchString(name) || reply["kind"] != "image" || reply["url"] != "/overlay/media/"+name || reply["message"] == nil || len(reply) != 5 {
		t.Fatalf("reply: %v", reply)
	}
	if stored, err := os.ReadFile(filepath.Join(dir, name)); err != nil || string(stored) != data {
		t.Fatalf("download altered: %x (%v)", stored, err)
	}
	want := events{{"media_show", map[string]any{"url": reply["url"], "mediaKind": "image", "x": 0.0, "y": 0.14, "w": 0.26, "h": 0.30, "ttl": 0}}}
	if !reflect.DeepEqual(got, want) || client.Jar != jar || client.CheckRedirect != nil {
		t.Fatalf("broadcast or client changed: %v, %v", got, client)
	}
	serve(t, s, request("POST", "generate", imageRequest), 429)
	items := serve(t, s, request("GET", "list", ""), 200)["items"].([]any)
	if calls.Load() != 1 || len(got) != 1 || len(items) != 1 || items[0].(map[string]any)["url"] != reply["url"] {
		t.Fatalf("cooldown or publication: %v, %v, %d", got, items, calls.Load())
	}
}

func TestCustomModelSizeAndImmediateVideo(t *testing.T) {
	var got events
	api := localServer(t, func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/base/v1/images/generations":
			expectPost(t, r, "/base/v1/images/generations", map[string]any{
				"model": "my-image", "prompt": "test", "size": "768x1024", "extra_body": map[string]any{"response_format": "url"},
			})
			fmt.Fprintf(w, `{"url":"http://%s/1"}`, r.Host)
		case "/base/v1/videos":
			expectPost(t, r, "/base/v1/videos", map[string]any{
				"model": "agnes-video-v2.0", "prompt": "test", "width": 1280.0, "height": 720.0, "num_frames": 121.0, "frame_rate": 24.0,
			})
			fmt.Fprintf(w, `{"video_id":"no-poll","video_url":"http://%s/2"}`, r.Host)
		case "/1", "/2":
			if r.Header.Get("Authorization") != "" {
				t.Error("credentials on same-origin download")
			}
			w.Header().Set("Content-Type", "application/octet-stream")
			if r.URL.Path == "/1" {
				io.WriteString(w, jpegHeader)
			} else {
				io.WriteString(w, mp4Header)
			}
		default:
			t.Errorf("unexpected endpoint %v", r.URL)
		}
	})
	env := testEnv(api)
	env["AGNES_BASE_URL"] += "base/"
	env["AGNES_IMAGE_MODEL"] = "my-image"
	s := New(t.TempDir(), env, localClient(t, api), true, got.emit)
	image := serve(t, s, request("POST", "generate", `{"kind":"image","prompt":"test","size":"768x1024"}`), 200)
	video := serve(t, s, request("POST", "generate", videoRequest), 200)
	serve(t, s, request("POST", "generate", videoRequest), 429)
	if !strings.HasSuffix(image["name"].(string), ".jpg") || !strings.HasSuffix(video["name"].(string), ".mp4") || video["kind"] != "video" || len(got) != 2 || got[1].fields["mediaKind"] != "video" {
		t.Fatalf("image %v, video %v, events %v", image, video, got)
	}
}
