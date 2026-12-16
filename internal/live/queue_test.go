package live

import (
	"testing"
	"time"

	"github.com/cv-superding/OpenLiveGo/internal/brain"
	"github.com/cv-superding/OpenLiveGo/internal/config"
)

func TestPriorityAndBudgets(t *testing.T) {
	c := &config.Config{}
	c.Brain.Queue = 2
	c.Brain.TTL = 300
	c.Brain.RPH = 3
	c.Brain.RPM = 2
	c.Brain.ChatRPM = 2
	c.Brain.UserRPM = 1
	s := &Server{cfg: c, player: "a"}
	now := time.Now()
	s.enqueue(job{topic: brain.Topic{Kind: "chat", Name: "墨"}, priority: 30})
	s.enqueue(job{topic: brain.Topic{Kind: "enter"}, priority: 60})
	s.enqueue(job{topic: brain.Topic{Kind: "start"}, priority: 1})
	if len(s.queue.jobs) != 2 {
		t.Fatal("not bounded")
	}
	if j, ok := s.take(now); !ok || j.topic.Kind != "start" {
		t.Fatal("did not prioritize start")
	}
	if j, ok := s.take(now); !ok || j.topic.Kind != "chat" {
		t.Fatal("evicted wrong job")
	}
	s.enqueue(job{topic: brain.Topic{Kind: "chat", Name: "墨"}})
	if _, ok := s.take(now); ok {
		t.Fatal("exceeded per-minute quota")
	}
	if _, ok := s.take(now.Add(61 * time.Second)); !ok {
		t.Fatal("quota failed to reset")
	}
	s.enqueue(job{topic: brain.Topic{Kind: "chat", Name: "墨"}})
	if _, ok := s.take(now.Add(122 * time.Second)); ok {
		t.Fatal("exceeded hourly quota")
	}
}
func TestChatBudgetFollowsSourceAndUIDNotNickname(t *testing.T) {
	f := setup(t)
	s := f.app
	for _, event := range []Event{
		{Source: "douyin", UID: "1", ID: "first", Name: "小蓝"},
		{Source: "douyin", UID: "1", ID: "renamed", Name: "新名字"},
		{Source: "douyin", UID: "2", ID: "other", Name: "小蓝"},
		{Source: "bilibili", UID: "1", ID: "other", Name: "小蓝"},
	} {
		event.Kind, event.Text = "danmaku", "晚上好"
		if err := s.Ingest(event); err != nil {
			t.Fatal(err)
		}
	}
	// Exercise the scheduler without starting a real player or a provider.
	s.mu.Lock()
	defer s.mu.Unlock()
	s.mode, s.player, s.cfg.Brain.UserRPM = "dry-run", "test", 1
	defer func() { s.mode, s.player = "offline", "" }()
	now := time.Now()
	for _, want := range []string{"douyin:first", "douyin:other", "bilibili:other"} {
		if j, ok := s.take(now); !ok || j.sources[0] != want {
			t.Fatalf("want %s, got %+v", want, j.sources)
		}
	}
	if _, ok := s.take(now); ok {
		t.Fatal("name change reset the user budget")
	}
}

func TestBridgeDeduplicatesAndRemovesEvents(t *testing.T) {
	f := setup(t)
	ev := Event{Kind: "danmaku", UID: "123", Name: "阿明", Text: "你好", ID: "m1"}
	if err := f.app.Ingest(ev); err != nil {
		t.Fatal(err)
	}
	f.app.Ingest(ev)
	if f.json("/api/status", "")["queue_size"] != 1.0 {
		t.Fatal("duplicate event was queued")
	}
	if err := f.app.Ingest(Event{Kind: "delete", IDs: []string{"m1"}}); err != nil {
		t.Fatal(err)
	}
	status := f.json("/api/status", "")
	if status["queue_size"] != 0.0 || len(status["activity"].([]any)) != 0 {
		t.Fatal("deleted event still visible")
	}
}
