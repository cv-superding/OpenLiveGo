package game

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"strings"
	"testing"
)

func TestScenes(t *testing.T) {
	for kind, expected := range map[string]string{"ats": "64", "ets2": "64", "minecraft": "3"} {
		r, err := New(filepath.Join("..", ".."), kind, "demo")
		if err != nil {
			t.Fatal(err)
		}
		state, err := r.Poll(t.Context())
		if err != nil || !state.Demo || !strings.Contains(state.Location, expected) || strings.Contains(state.Location, "Not-exported") || state.Line == "" {
			t.Fatal(kind, state, err)
		}
	}
}
func TestReadOnly(t *testing.T) {
	for _, u := range []string{"https://other.invalid/", "http://127.0.0.1:7777/status?secret=xxx", "file:///test"} {
		if _, err := New("", "ats", u); err == nil {
			t.Fatal("non-local source accepted")
		}
	}
	for _, raw := range []string{`{"game":{"connected":false}}`, `{"game":{"connected":true,"gameName":"ATS"},"truck":{"speed":20}}`, `{"game":{"connected":true,"gameName":"ETS2"},"truck":{"speed":20}}`} {
		srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.Method != "GET" {
				t.Error(r.Method)
			}
			io.WriteString(w, raw)
		}))
		defer srv.Close()
		r, err := New("", "ets2", srv.URL)
		if err != nil {
			t.Fatal(err)
		}
		s, err := r.Poll(t.Context())
		if strings.Contains(raw, "ETS2") != (err == nil) || s.Demo {
			t.Fatal(raw, s, err)
		}
		ctx, cancel := context.WithCancel(t.Context())
		cancel()
		if _, err = r.Poll(ctx); err == nil {
			t.Fatal("did not cancel")
		}
	}
}
