package media

import (
	"context"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"sync/atomic"
	"testing"
	"testing/synctest"
	"time"
)

func TestVideoTaskPolling(t *testing.T) {
	var posts, polls atomic.Int32
	var got events
	api := localServer(t, func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/v1/videos":
			posts.Add(1)
			expectPost(t, r, "/v1/videos", map[string]any{
				"model": "custom +&", "prompt": "test", "width": 720.0, "height": 1920.0, "num_frames": 121.0, "frame_rate": 24.0,
			})
			io.WriteString(w, `{"status":"queued","task_id":"x&z=?# a"}`)
		case "/agnesapi":
			want := url.Values{"video_id": {"x&z=?# a"}, "model_name": {"custom +&"}}
			if r.Method != "GET" || !reflect.DeepEqual(r.URL.Query(), want) || r.Header.Get("Authorization") != "Bearer test-only" {
				t.Errorf("poll: %s %s %v", r.Method, r.URL, r.Header)
			}
			switch polls.Add(1) {
			case 1:
				http.Error(w, "transient", 503)
			case 2:
				io.WriteString(w, `{"status":"processing"}`)
			case 3:
				fmt.Fprintf(w, `{"status":"completed","remixed_from_video_id":"http://%s/asset"}`, r.Host)
			default:
				t.Error("polled after completion")
			}
		case "/asset":
			if r.Header.Get("Authorization") != "" {
				t.Error("download has authorization")
			}
			w.Header().Set("Content-Type", "video/webm")
			io.WriteString(w, webmHeader)
		default:
			t.Errorf("unexpected endpoint: %s", r.URL)
		}
	})
	env := testEnv(api)
	env["AGNES_VIDEO_MODEL"] = "custom +&"
	dir := t.TempDir()
	s := New(dir, env, localClient(t, api), true, got.emit)
	s.agnes.pollEvery, s.agnes.pollTimeout = time.Millisecond, 2*time.Second
	reply := serve(t, s, request("POST", "generate", `{"kind":"video","prompt":"test","width":721,"height":2000,"ttl":7}`), 200)
	data, err := os.ReadFile(filepath.Join(dir, reply["name"].(string)))
	if err != nil || string(data) != webmHeader || !strings.HasSuffix(reply["url"].(string), ".webm") || posts.Load() != 1 || polls.Load() != 3 || len(got) != 1 || got[0].fields["ttl"] != 7 || got[0].fields["mediaKind"] != "video" {
		t.Fatalf("polling: %v, %v, %v, posts %d polls %d", reply, err, got, posts.Load(), polls.Load())
	}
}

func TestVideoTaskStopsOnFailureDeadlineAndCancellation(t *testing.T) {
	for _, tc := range []struct {
		name   string
		status int
	}{
		{"failed", 502}, {"redirect", 502}, {"timeout", 504}, {"cancel", 408},
	} {
		t.Run(tc.name, func(t *testing.T) {
			ctx, cancel := context.WithCancel(t.Context())
			defer cancel()
			var polls atomic.Int32
			var got events
			api := localServer(t, func(w http.ResponseWriter, r *http.Request) {
				switch r.URL.Path {
				case "/v1/videos":
					io.WriteString(w, `{"status":"queued","video_id":1234567890123456789}`)
				case "/agnesapi":
					polls.Add(1)
					if r.URL.Query().Get("video_id") != "1234567890123456789" || r.URL.Query().Get("model_name") != "agnes-video-v2.0" {
						t.Errorf("wrong query: %s", r.URL)
					}
					switch tc.name {
					case "failed":
						fmt.Fprintf(w, `{"status":"failed","error":"test-only","url":"http://%s/bad"}`, r.Host)
					case "redirect":
						http.Redirect(w, r, "/bad", http.StatusFound)
					case "cancel":
						cancel()
					case "timeout":
						io.WriteString(w, `{"status":"pending"}`)
					}
				default:
					t.Errorf("unexpected request: %s", r.URL)
				}
			})
			dir := t.TempDir()
			s := New(dir, testEnv(api), localClient(t, api), true, got.emit)
			s.agnes.pollEvery, s.agnes.pollTimeout = 5*time.Millisecond, 200*time.Millisecond
			reply := serve(t, s, request("POST", "generate", videoRequest).WithContext(ctx), tc.status)
			if strings.Contains(fmt.Sprint(reply), "test-only") || polls.Load() < 1 || tc.name != "timeout" && polls.Load() != 1 || len(got) != 0 {
				t.Fatalf("reply: %v events: %v polls: %d", reply, got, polls.Load())
			}
			noFiles(t, dir)
		})
	}
}

func TestCooldownExpiryBoundaries(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		var c cooldown
		for _, tc := range []struct {
			kind string
			gap  time.Duration
		}{{"image", 150 * time.Second}, {"video", 300 * time.Second}} {
			if !c.begin(tc.kind) {
				t.Fatal("initial request refused")
			}
			c.end()
			time.Sleep(tc.gap - time.Nanosecond)
			if c.begin(tc.kind) {
				t.Fatal("cooldown ended early")
			}
			time.Sleep(time.Nanosecond)
			if !c.begin(tc.kind) {
				t.Fatal("cooldown did not expire")
			}
			c.end()
		}
	})
}
