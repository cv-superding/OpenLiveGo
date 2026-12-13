package live

import (
	"encoding/json"
	"testing"
)

func TestMixedNumericRetraction(t *testing.T) {
	f := setup(t)
	for _, raw := range []string{
		`{"source":"douyin","kind":"danmaku","name":"小雨","id":9007199254740993,"text":"早上好"}`,
		`{"source":"douyin","kind":"danmaku","name":"小雨","id":"0022","text":"你好"}`,
		`{"source":"douyin","kind":"delete","ids":[9007199254740993,"0022"]}`,
	} {
		var ev Event
		if err := json.Unmarshal([]byte(raw), &ev); err != nil {
			t.Fatal(err)
		}
		if err := f.app.Ingest(ev); err != nil {
			t.Fatal(err)
		}
	}
	if snap := f.json("/api/status", ""); snap["queue_size"] != 0.0 || len(snap["activity"].([]any)) != 0 {
		t.Fatal(snap)
	}
}

func TestSourceScopedRetraction(t *testing.T) {
	f := setup(t)
	e := Event{Source: "douyin", ID: "22", UID: "1", Name: "墨", Kind: "danmaku", Text: "你好"}
	for _, src := range []string{"douyin", "bilibili", "douyin"} {
		e.Source = src
		if err := f.app.Ingest(e); err != nil {
			t.Fatal(err)
		}
	}
	if f.json("/api/status", "")["queue_size"] != 2.0 {
		t.Fatal("cross platform collision")
	}
	f.app.Ingest(Event{Kind: "delete", Source: "bilibili", IDs: []string{"22"}})
	snap := f.json("/api/status", "")
	if snap["queue_size"] != 1.0 || snap["activity"].([]any)[0].(map[string]any)["danmaku_id"] != "douyin:22" {
		t.Fatal(snap)
	}
}
func TestRetractionDoesNotDisablePlayer(t *testing.T) {
	f := setup(t)
	c, _ := f.dial()
	f.ready(c, true)
	f.app.Ingest(Event{ID: "22", Kind: "danmaku", Text: "早"})
	f.read(c, "speech")
	f.app.Ingest(Event{Kind: "delete", IDs: []string{"22"}})
	cancel := f.read(c, "speech_cancel")
	if idle := f.read(c, "idle"); idle["last_speech_id"] != cancel["id"] || idle["reason"] != "deleted" || idle["emotion"] != "neutral" {
		t.Fatal("missing idle after withdrawal", idle)
	}
	if f.json("/health", "")["avatar_ready"] != true {
		t.Fatal("lost healthy player")
	}
}
