package live

import (
	"context"
	"encoding/json"
	"github.com/cv-superding/OpenLiveGo/internal/game"
	"net/http"
	"strings"
	"testing"
	"time"
)

func TestGameLossWithdrawsSpeechAndAdvice(t *testing.T) {
	f := setup(t)
	s := f.app
	s.updateGame(game.State{Character: "卡车", Location: "行驶中", Line: "时速六十四。"})
	if err := s.Ingest(Event{Kind: "danmaku", ID: "a", Name: "小明", Text: "建议：下个路口休息"}); err != nil {
		t.Fatal(err)
	}
	if len(f.json("/api/guidance", "")["items"].([]any)) != 1 {
		t.Fatal("missing advice")
	}
	s.Ingest(Event{Kind: "delete", IDs: []string{"a"}})
	if len(f.json("/api/guidance", "")["items"].([]any)) != 0 {
		t.Fatal("stale advice")
	}
	a, _ := f.dial()
	f.ready(a, true)
	pkt := f.read(a, "speech")
	if pkt["topic_kind"] != "game" || pkt["text"] != "时速六十四。" {
		t.Fatal(pkt)
	}
	s.updateGame(game.State{})
	if f.read(a, "speech_cancel")["reason"] != "stale" || f.json("/api/status", "")["game_online"] != false {
		t.Fatal("stale game")
	}
}
func TestOverlapWaitsForOwnerAudio(t *testing.T) {
	f := setup(t)
	s := f.app
	s.updateGame(game.State{Character: "卡车", Location: "行驶中"})
	a, _ := f.dial()
	f.ready(a, true)
	ctx, cancel := context.WithTimeout(t.Context(), 4*time.Second)
	defer cancel()
	out := make(chan map[string]any, 1)
	go func() {
		r, _ := http.NewRequestWithContext(ctx, "POST", f.url+"/api/narrate", strings.NewReader(`{"mode":"overlap","action":"进入休息区","action_id":"x","run_id":"r","start_budget_ms":2000}`))
		r.Header.Set("Content-Type", "application/json")
		r.Header.Set("Origin", f.url)
		res, err := http.DefaultClient.Do(r)
		if err != nil {
			return
		}
		defer res.Body.Close()
		var v map[string]any
		json.NewDecoder(res.Body).Decode(&v)
		out <- v
	}()
	pkt := f.read(a, "speech")
	select {
	case v := <-out:
		t.Fatal("early receipt", v)
	default:
	}
	f.send(a, object{"type": "audio_started", "id": pkt["id"]})
	select {
	case v := <-out:
		if v["status"] != "started" || v["action_id"] != "x" || v["audio_start_utc_ms"] == nil {
			t.Fatal(v)
		}
	case <-ctx.Done():
		t.Fatal("missing receipt")
	}
}
func TestDemoNotShownAsLive(t *testing.T) {
	f := setup(t)
	f.app.updateGame(game.State{Character: "示例", Demo: true})
	v := f.json("/api/status", "")
	if v["game_online"] != false || v["game_demo"] != true {
		t.Fatal(v)
	}
}
