package music

import (
	"reflect"
	"testing"
	"testing/synctest"
	"time"
)

func hello(p *Player, client, role string) {
	p.Handle(client, map[string]any{"type": "hello", "role": role, "ready": false})
}

func TestOverlayElectionAndReplay(t *testing.T) {
	p := songs(t, "晴天.mp3", "花火.wav")
	var activity []string
	var states []map[string]any
	var recipients []string
	p.Send = func(to string, m map[string]any) {
		if ts, ok := m["ts"].(float64); !ok || ts <= 0 || m["v"] != 1 {
			t.Errorf("packet envelope: %v", m)
		}
		switch m["type"] {
		case "music_state":
			if to == "" || m["tracks"] != nil || m["ok"] != nil {
				t.Errorf("overlay state must be targeted and omit catalog: %s %v", to, m)
			}
			states = append(states, m)
			recipients = append(recipients, to)
		case "activity":
			item := m["item"].(map[string]any)
			if to != "" || item["kind"] != "music" || item["ts"] == nil {
				t.Errorf("bad activity packet: %v", m)
			}
			activity = append(activity, item["text"].(string))
		}
	}
	p.Accept("甲", "点歌 晴天")
	first := current(p)
	if !reflect.DeepEqual(activity, []string{"正在播放：晴天", "甲 点歌：晴天（匹配度 100%）"}) {
		t.Fatalf("missing activity: %v", activity)
	}
	hello(p, "viewer", "viewer")
	hello(p, "a", "music")
	hello(p, "b", "music")
	hello(p, "b", "music")
	if len(states) != 3 || recipients[0] != "a" || !reflect.DeepEqual(states[0]["current"], first) || states[1]["current"] != nil || states[2]["current"] != nil {
		t.Fatalf("initial sync/standby: %v %v", recipients, states)
	}
	p.Accept("乙", "放首花火")
	p.Accept("乙", "退歌")
	command(t, p, "add", "花火")
	command(t, p, "pause", "")
	if len(states) != 7 || len(states[3]["queue"].([]map[string]any)) != 1 || len(states[4]["queue"].([]map[string]any)) != 0 || states[6]["paused"] != true {
		t.Fatalf("state updates: %v", states)
	}
	end := map[string]any{"type": "music_ended", "id": first["id"]}
	for _, client := range []string{"", "viewer", "unknown", "b"} {
		p.Handle(client, end)
	}
	p.Handle("a", map[string]any{"type": "music_ended", "id": "stale"})
	p.Disconnect("a")
	if !reflect.DeepEqual(recipients, []string{"a", "b", "b", "a", "a", "a", "a", "b"}) || states[7]["paused"] != true || !reflect.DeepEqual(states[7]["current"], first) {
		t.Fatalf("failover: %v %v", recipients, states)
	}
	command(t, p, "resume", "")
	p.Handle("a", end)
	if !reflect.DeepEqual(current(p), first) {
		t.Fatal("old player advanced queue")
	}
	p.Handle("b", end)
	p.Handle("b", end)
	if current(p)["title"] != "花火" || len(queue(p)) != 0 || p.Snapshot()["paused"] != false {
		t.Fatal("valid end should advance once")
	}
	hello(p, "c", "music")
	hello(p, "b", "viewer")
	n := len(states)
	if recipients[n-2] != "b" || states[n-2]["current"] != nil || recipients[n-1] != "c" || states[n-1]["current"] == nil {
		t.Fatalf("role change must silence previous overlay and promote next: %v %v", recipients, states)
	}
	p.Disconnect("c")
	p.Handle("b", map[string]any{"type": "music_ended", "id": current(p)["id"]})
	if current(p)["title"] != "花火" {
		t.Fatal("repeated hello created duplicate candidate")
	}
}

func TestSameTrackRestartsOnlyOnNewPlay(t *testing.T) {
	p := songs(t, "晴天.mp3")
	hello(p, "obs", "music")
	command(t, p, "add", "晴天")
	first := current(p)
	id := first["id"].(string)
	command(t, p, "play", id)
	second := current(p)
	if second["url"] == first["url"] || second["id"] != id {
		t.Fatalf("overlay compares both URL and id; play must restart: %v", second)
	}
	command(t, p, "add", "晴天")
	command(t, p, "pause", "")
	command(t, p, "resume", "")
	if current(p)["url"] != second["url"] {
		t.Fatal("ordinary updates should not restart playback")
	}
	command(t, p, "next", "")
	if current(p)["url"] == second["url"] || current(p)["id"] != id {
		t.Fatal("consecutive copies should restart")
	}
}

func TestWatchdog(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		p := songs(t, "晴天.mp3", "海底.mp3")
		hello(p, "obs", "music")
		command(t, p, "add", "晴天")
		command(t, p, "add", "海底")
		id := current(p)["id"]
		load := func(client string, song, duration any) {
			p.Handle(client, map[string]any{"type": "music_loaded", "id": song, "duration": duration})
		}
		load("obs", id, 1.5)
		load("obs", "old", 300)
		load("other", id, 2)
		for _, bad := range []any{nil, .9, 3601, "NaN", "bad"} {
			load("obs", id, bad)
		}
		time.Sleep(16 * time.Second)
		p.Tick()
		if current(p)["id"] != id {
			t.Fatal("fractional length or grace lost")
		}
		time.Sleep(500 * time.Millisecond)
		p.Tick()
		if current(p)["title"] != "海底" {
			t.Fatal("metadata deadline missed")
		}
		time.Sleep(899 * time.Second)
		p.Tick()
		if current(p)["title"] != "海底" {
			t.Fatal("new track inherited old duration")
		}
		time.Sleep(time.Second)
		p.Tick()
		if current(p) != nil {
			t.Fatal("900-second fallback didn't stop playback")
		}
	})
}

func TestPausedWatchdog(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		p := songs(t, "海底.mp3")
		hello(p, "obs", "music")
		command(t, p, "add", "海底")
		command(t, p, "pause", "")
		p.Handle("obs", map[string]any{"type": "music_loaded", "id": current(p)["id"], "duration": "1"})
		time.Sleep(time.Hour)
		p.Tick()
		command(t, p, "resume", "")
		time.Sleep(15 * time.Second)
		p.Tick()
		if current(p) == nil {
			t.Fatal("paused time must not count toward the deadline")
		}
		command(t, p, "resume", "")
		time.Sleep(time.Second)
		p.Tick()
		if current(p) != nil {
			t.Fatal("resume while playing should not re-arm watchdog")
		}
	})
}
