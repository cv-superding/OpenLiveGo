package platform

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/coder/websocket"
)

func TestMixedEventIdentifiers(t *testing.T) {
	var event Event
	if err := json.Unmarshal([]byte(`{"id":9007199254740993,"uid":"0005","ids":[9007199254740993,"0005",0]}`), &event); err != nil {
		t.Fatal(err)
	}
	if event.ID != "9007199254740993" || event.UID != "0005" || !slices.Equal(event.IDs, []string{"9007199254740993", "0005", "0"}) {
		t.Fatal(event)
	}
	for _, raw := range []string{`{"ids":[true]}`, `{"ids":[{}]}`, `{"ids":[1.5]}`, `{"id":1e3}`} {
		if json.Unmarshal([]byte(raw), &event) == nil {
			t.Errorf("invalid ID accepted: %s", raw)
		}
	}
}

func TestBridgeReconnectAndStop(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		ws, err := websocket.Accept(w, r, nil)
		if err != nil {
			return
		}
		defer ws.CloseNow()
		ws.Write(r.Context(), websocket.MessageText, []byte(`{"kind":"danmaku","name":"晴","uid":123456789012345678,"id":"m","text":"早"}`))
		ws.Close(websocket.StatusNormalClosure, "")
	}))
	defer srv.Close()
	ctx, cancel := context.WithTimeout(t.Context(), 4*time.Second)
	defer cancel()
	var got []Event
	var states []string
	err := Run(ctx, "douyin", "ws"+strings.TrimPrefix(srv.URL, "http"), func(e Event) error {
		got = append(got, e)
		if len(got) == 2 {
			cancel()
		}
		return nil
	}, func(s string) { states = append(states, s) })
	if err != nil || len(got) != 2 || got[0].Source != "douyin" || got[0].UID != "123456789012345678" || !strings.Contains(strings.Join(states, ","), "connected,reconnecting") {
		t.Fatal(err, got, states)
	}
}
func TestBridgeURLRequiresUsablePortAndNoQuery(t *testing.T) {
	for _, address := range []string{
		"ws://127.0.0.1:0/ws",
		"ws://127.0.0.1:65536/ws",
		"ws://127.0.0.1:999999999999999999999999/ws",
		"ws://127.0.0.1:8765/ws?",
	} {
		if err := Validate("douyin", address); err == nil {
			t.Errorf("accepted invalid bridge URL: %s", address)
		}
	}
	for _, address := range []string{"ws://127.0.0.1:1/ws", "ws://[::1]:65535/events"} {
		if err := Validate("bilibili", address); err != nil {
			t.Errorf("rejected valid bridge URL %s: %v", address, err)
		}
	}
}

func TestOnlyExplicitLoopback(t *testing.T) {
	for _, u := range []string{"ws://example.com/ws", "ws://user@127.0.0.1/ws", "http://127.0.0.1/", "ws://127.0.0.1/ws?key=x"} {
		if Validate("bilibili", u) == nil {
			t.Error(u)
		}
	}
	if Validate("invalid", "ws://127.0.0.1/") == nil {
		t.Fatal("unknown source")
	}
}
