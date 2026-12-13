package music

import (
	"reflect"
	"strings"
	"testing"
	"testing/synctest"
	"time"
)

func songs(t *testing.T, names ...string) *Player {
	t.Helper()
	dir := t.TempDir()
	putSongs(t, dir, names...)
	return New(dir, true, .7, 8, 0)
}

func command(t *testing.T, p *Player, action, arg string) {
	t.Helper()
	if err := p.Command(action, arg, 0); err != nil {
		t.Fatalf("%s %q: %v", action, arg, err)
	}
}

func current(p *Player) map[string]any {
	item, _ := p.Snapshot()["current"].(map[string]any)
	return item
}

func queue(p *Player) []map[string]any {
	return p.Snapshot()["queue"].([]map[string]any)
}

func TestRequestMatching(t *testing.T) {
	p := songs(t, "周杰伦 - 晴天.mp3", "晴天雨.ogg", "Sea_of-Stars.mp3", "海底.wav")
	for _, tc := range []struct{ text, title string }{
		{" 点歌：晴天！ ", "晴天"}, {"点播、周杰伦", "晴天"}, {"来首周杰伦晴天", "晴天"},
		{"放首 sea OF stars", "Sea_of-Stars"}, {"来一首Seaoftars", "Sea_of-Stars"},
		{"点歌 海底吧", "海底"}, {"点歌 晴", "晴天"},
		{"点歌" + strings.Repeat("鱼", 40) + "海底", ""}, {"点歌 不存在", ""},
	} {
		if !p.Accept("甲", tc.text) {
			t.Errorf("request not handled: %s", tc.text)
		}
		if got, _ := current(p)["title"].(string); got != tc.title {
			t.Errorf("%s matched %q, want %q", tc.text, got, tc.title)
		}
		command(t, p, "next", "")
	}
	for _, text := range []string{"想点歌 晴天", "点歌 ：！", "晴天", "退歌"} {
		if p.Accept("甲", text) {
			t.Errorf("unexpectedly handled: %s", text)
		}
	}
}

func TestRequestLimitsAndCancellation(t *testing.T) {
	p := songs(t, "晴天.mp3", "海底.wav", "花火.mp3", "星空.ogg")
	var keys []string
	p.Announce = func(text, key string, priority int, ttl time.Duration) {
		keys = append(keys, key)
		if key == "music-play:甲" && (text != "甲 点了《晴天》，马上放。" || priority != 50 || ttl != 20*time.Second) {
			t.Errorf("unexpected announcement: %q, %d, %v", text, priority, ttl)
		}
	}
	for _, req := range [][2]string{{"甲", "晴天"}, {"甲", "海底"}, {"乙", "晴天"}, {"乙", "海底"}, {"甲", "花火"}, {"乙", "花火"}, {"乙", "星空"}} {
		if !p.Accept(req[0], "点歌 "+req[1]) {
			t.Fatalf("request not handled: %v", req)
		}
	}
	if len(queue(p)) != 3 || !p.Accept("乙", "退歌啦") || !p.Accept("甲", " 取消点歌") || p.Accept("甲", "退歌") {
		t.Fatalf("pending/duplicate/cancel: %v", p.Snapshot())
	}
	if len(queue(p)) != 0 || current(p)["title"] != "晴天" {
		t.Fatal("cancellation must not stop the current song")
	}
	want := []string{"music-play:甲", "music-queue:甲", "music-dup:乙", "music-dup:乙", "music-limit:甲", "music-queue:乙", "music-queue:乙", "music-cancel:乙", "music-cancel:甲"}
	if !reflect.DeepEqual(keys, want) {
		t.Errorf("feedback: %v", keys)
	}
}

func TestRequestCooldownAndDisabled(t *testing.T) {
	synctest.Test(t, func(t *testing.T) {
		dir := t.TempDir()
		p := New(dir, true, .7, 1, time.Minute)
		if !p.Accept("甲", "点歌 海底") || p.Accept("甲", "点歌 花火") {
			t.Fatal("empty library still consumes the request cooldown")
		}
		putSongs(t, dir, "花火.mp3", "海底.mp3", "晴天.mp3")
		time.Sleep(59 * time.Second)
		if p.Accept("甲", "点歌 海底") || !p.Accept("乙", "点歌 花火") {
			t.Fatal("cooldown must be per requester")
		}
		time.Sleep(time.Second)
		if !p.Accept("甲", "点歌 海底") || !p.Accept("丙", "点歌 晴天") || len(queue(p)) != 1 || queue(p)[0]["user"] != "甲" {
			t.Fatalf("cooldown boundary or full queue: %v", p.Snapshot())
		}
		if !p.Accept("甲", "退歌") || p.Accept("甲", "点歌 晴天") {
			t.Fatal("cancel bypasses but does not reset cooldown")
		}
		off := New(dir, false, .7, 2, 0)
		id := current(p)["id"].(string)
		if off.Accept("甲", "点歌 海底") || off.Command("add", "花火", 0) == nil || off.Command("play", id, 0) == nil || current(off) != nil {
			t.Fatal("disabled player accepted a song")
		}
	})
}

func TestManualCommands(t *testing.T) {
	p := songs(t, "海底.mp3", "晴天.ogg")
	for _, item := range [][2]string{{"add", "  "}, {"add", "没这首"}, {"play", "missing"}, {"bad", ""}} {
		if p.Command(item[0], item[1], 0) == nil {
			t.Errorf("expected error for %v", item)
		}
	}
	command(t, p, "pause", "")
	if p.Snapshot()["paused"] != false {
		t.Fatal("paused without current song")
	}
	command(t, p, "add", "海底")
	command(t, p, "add", "晴天")
	command(t, p, "add", "晴天")
	q := queue(p)
	if len(q) != 2 || q[0]["user"] != "控制台" || len(q[0]) != 5 || q[0]["url"] != nil {
		t.Fatalf("public queue: %#v", q)
	}
	id := q[0]["id"].(string)
	q[0]["title"] = "mutated"
	command(t, p, "pause", "")
	if p.Snapshot()["paused"] != true || queue(p)[0]["title"] != "晴天" {
		t.Fatal("pause or detached queue snapshot")
	}
	command(t, p, "play", id)
	if current(p)["title"] != "晴天" || len(queue(p)) != 2 || p.Snapshot()["paused"] != false {
		t.Fatalf("play should replace current but retain queue: %v", p.Snapshot())
	}
	command(t, p, "remove", id)
	if len(queue(p)) != 0 || current(p)["id"] != id {
		t.Fatal("remove should delete all waiting copies, never current")
	}
	for v, want := range map[float64]float64{-1: 0, .35: .35, 2: 1} {
		if err := p.Command("volume", "", v); err != nil || p.Snapshot()["volume"] != want {
			t.Errorf("set volume %v: %v, %v", v, err, p.Snapshot())
		}
	}
	command(t, p, "add", "海底")
	command(t, p, "clear", "")
	if len(queue(p)) != 0 || current(p)["id"] != id {
		t.Fatal("clear should affect only queue")
	}
	command(t, p, "next", "")
	if current(p) != nil {
		t.Fatal("next with empty queue must stop")
	}
}

func TestActionResponse(t *testing.T) {
	p := songs(t, "A - 海底.mp3", "晴天.wav")
	check := func(action, id, message string) {
		t.Helper()
		got := p.Action(action, id, .125)
		if got["ok"] != true || got["tracks"] != nil || got["queue"] == nil || got["message"] != message || !reflect.DeepEqual(got["current"], p.Snapshot()["current"]) {
			t.Fatalf("%s: %v", action, got)
		}
	}
	var notes []any
	p.Send = func(to string, event map[string]any) {
		if event["type"] == "activity" {
			notes = append(notes, event["item"].(map[string]any)["text"])
		}
	}
	check("pause", "", "当前没有播放中的歌")
	check("add", "海底", "已加入队列：海底（匹配度 100%）")
	id := current(p)["id"].(string)
	check("add", "海", "已加入队列：海底（匹配度 82%）")
	check("play", id, "正在播放：海底")
	if !reflect.DeepEqual(notes, []any{"正在播放：海底", "控制台 点歌：海底", "控制台 点歌：海底"}) {
		t.Errorf("manual activity: %v", notes)
	}
	check("remove", id, "已移除")
	check("remove", id, "队列里没有这首歌")
	check("volume", "", "音量已调到 12%")
	check("rescan", "", "曲库已刷新：2 首")
	if got := p.Action("add", "", 0); !reflect.DeepEqual(got, map[string]any{"ok": false, "message": "先写歌名"}) {
		t.Fatalf("failed action: %v", got)
	}
}

func TestManualRescanAndCapacity(t *testing.T) {
	dir := t.TempDir()
	p := New(dir, true, .7, 0, time.Hour)
	if p.Command("add", "海底", 0) == nil {
		t.Fatal("empty library")
	}
	putSongs(t, dir, "海底.ogg")
	command(t, p, "add", "海底")
	putSongs(t, dir, "花火.wav")
	command(t, p, "add", "花火")
	if p.Command("add", "海底", 0) == nil || len(queue(p)) != 1 {
		t.Fatal("manual add should obey minimum queue limit, excluding current")
	}
	putSongs(t, dir, "晴天.mp3")
	command(t, p, "rescan", "")
	if p.Snapshot()["library"] != 3 {
		t.Fatal("rescan must bypass cache")
	}
	p = New(dir, true, .7, 999, time.Hour)
	for range 51 {
		command(t, p, "add", "海底")
	}
	if p.Command("add", "海底", 0) == nil || len(queue(p)) != 50 {
		t.Fatal("max queue must be clamped to 50")
	}
}
