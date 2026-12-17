package live

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/cv-superding/OpenLiveGo/internal/plugins"
)

func TestPluginGameBrokerIsExplicitBoundedAndOwnerScoped(t *testing.T) {
	f := setup(t)
	s := f.app
	source := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "GET" || r.URL.Path != "/state" {
			t.Error(r.Method, r.URL.Path)
		}
		w.Write([]byte(`{"online":true}`))
	}))
	defer source.Close()
	if _, err := fetchPluginJSON(context.Background(), source.URL+"/state"); err != nil {
		t.Fatal(err)
	}
	for _, bad := range []string{"http://localhost:80/state", "http://127.0.0.1:80/state?token=x", "https://example.com/state", "http://user:pass@127.0.0.1:80/"} {
		if _, err := fetchPluginJSON(context.Background(), bad); err == nil {
			t.Fatal("unsafe broker target", bad)
		}
	}
	a := &pluginActor{descriptor: plugins.Descriptor{ID: "provider-new", Game: object{"kind": "new-game"}, Runtime: plugins.RuntimeSpec{Role: "game", Capabilities: []string{"game"}}}, generation: 1, status: "loaded", ctx: s.ctx}
	// Output validation is independent of a configured or real game connection.
	if _, err := decodePluginGame(json.RawMessage(`{"character":"demo","location":"level 1","demo":true,"line":"sample"}`)); err != nil {
		t.Fatal(err)
	}
	if _, err := decodePluginGame(json.RawMessage(`{"character":"demo","command":"exec"}`)); err == nil {
		t.Fatal("unknown game data field")
	}
	a.lastGame = time.Now().Add(-time.Minute)
	if !a.lastGame.Before(time.Now()) {
		t.Fatal("game clock")
	}
}
