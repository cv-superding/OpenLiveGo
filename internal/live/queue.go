package live

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"hash/crc32"
	"slices"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/cv-superding/OpenLiveGo/internal/brain"
	"github.com/cv-superding/OpenLiveGo/internal/platform"
	"github.com/cv-superding/OpenLiveGo/sdk/plugin"
)

type Event = platform.Event

type job struct {
	pluginID         string
	pluginGeneration uint64
	gameNarrationID  uint64
	gate             *gate
	topic            brain.Topic
	viewer           string // Source-qualified UID for rate limits; not sent to the model.
	sources          []string
	priority         int
	expires, ready   time.Time
}
type request struct {
	when time.Time
	user string
	chat bool
}
type scheduler struct {
	jobs       []job
	seen       map[string]time.Time
	requests   []request
	max, count int
	next       time.Time
	generating *job
	cancel     context.CancelFunc
}

func (q *scheduler) duplicate(key string, now time.Time, gap time.Duration) bool {
	if gap <= 0 {
		return false
	}
	if now.Before(q.seen[key]) {
		return true
	}
	q.remember(key, now, now.Add(gap))
	return false
}

func (q *scheduler) remember(key string, now, expires time.Time) {
	if len(q.seen) >= 2000 {
		for k, until := range q.seen {
			if !until.After(now) {
				delete(q.seen, k)
			}
		}
		if len(q.seen) >= 2000 {
			for k := range q.seen {
				delete(q.seen, k)
				break
			}
		}
	}
	q.seen[key] = expires
}
func (s *Server) Ingest(ev Event) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.ctx.Err() != nil {
		return s.ctx.Err()
	}
	if ev.Source != "" && ev.Source != "bilibili" && ev.Source != "douyin" {
		return errors.New("未知来源")
	}
	qualify := func(v string) string {
		if ev.Source != "" {
			return ev.Source + ":" + v
		}
		return v
	}
	switch ev.Kind {
	case "live", "offline":
		return s.stream(ev.Kind == "live")
	case "delete":
		ids := make([]string, 0, len(ev.IDs))
		for _, v := range ev.IDs {
			if v != "" && !strings.HasPrefix(v, "bilibili:") && !strings.HasPrefix(v, "douyin:") {
				ids = append(ids, qualify(v))
			}
		}
		s.remove(ids)
		return nil
	case "danmaku", "sc", "gift", "like", "enter", "follow":
	default:
		return errors.New("未知的观众事件")
	}
	ev.Text = brain.Normalize(ev.Text)
	ev.Name = brain.Normalize(ev.Name)
	if ev.Text == "" || !s.brain.Safe(ev.Text) || utf8.RuneCountInString(ev.Text) > 1000 {
		return errors.New("内容为空、过长或已过滤")
	}
	if ev.Name == "" || !s.brain.Safe(ev.Name) {
		ev.Name = "观众"
	}
	ev.Name = brain.Limit(ev.Name, 24)
	ev.Text = brain.Limit(ev.Text, 200)
	if ev.ID == "" {
		ev.ID = id()
	}
	if strings.HasPrefix(ev.ID, "bilibili:") || strings.HasPrefix(ev.ID, "douyin:") {
		return errors.New("请使用未加前缀的事件编号")
	}
	ev.ID = qualify(ev.ID)
	if len(ev.ID) > 80 || !s.brain.Safe(ev.ID) {
		return errors.New("事件编号无效")
	}
	if ev.UID == "" || len(ev.UID) > 40 || !s.brain.Safe(ev.UID) {
		ev.UID = fmt.Sprint(crc32.ChecksumIEEE([]byte(ev.Name))%100000000 + 1)
	}
	ev.UID = qualify(ev.UID)
	now := time.Now()
	q := &s.queue
	if q.duplicate("id:"+ev.ID, now, 30*time.Second) {
		return nil
	}
	gap := 0
	key := ev.Kind + ":" + ev.UID
	priority := 50
	switch ev.Kind {
	case "gift":
		gap = s.cfg.Social.Gift
		key += ":" + ev.Text
		priority = 35
	case "follow":
		gap = s.cfg.Social.Follow
	case "enter":
		gap = s.cfg.Social.Enter
	case "like":
		gap = 3
	case "sc":
		priority = 10
	case "danmaku":
		priority = 25
	}
	if q.duplicate(key, now, time.Duration(gap)*time.Second) {
		return nil
	}
	visits := 0
	if s.memory != nil && s.since != nil {
		visits = s.memory.Visit(ev.UID, ev.Name, ev.ID)
		if visits == 0 {
			return nil
		}
	}
	item := object{"id": ev.ID, "name": ev.Name, "kind": ev.Kind, "uid": ev.UID, "text": ev.Text, "time": timestamp(), "avatar": "", "medal": object{"name": "", "level": 0}}
	s.history = append(s.history, item)
	if len(s.history) > 30 {
		s.history = s.history[1:]
	}
	s.broadcast("danmaku", object{"item": item})
	if s.since != nil && ev.Kind == "danmaku" {
		s.emitPluginEvent(plugin.Event{Kind: "danmaku", ID: ev.ID, Text: ev.Text}, []string{ev.ID})
	}
	s.note("danmaku", ev.Name+"："+ev.Text, object{"name": ev.Name, "danmaku_kind": ev.Kind, "danmaku_id": ev.ID})
	if ev.Kind == "danmaku" {
		s.addAdvice(ev, now)
	}
	if ev.Kind == "danmaku" && (s.music.Accept(ev.Name, ev.Text) || s.pluginChat(now, ev)) {
		return nil
	}
	topic := brain.Topic{Kind: ev.Kind, Name: ev.Name, Text: ev.Text, Visits: visits}
	if ev.Kind == "danmaku" {
		topic.Kind = "chat"
	}
	j := job{topic: topic, viewer: ev.UID, sources: []string{ev.ID}, priority: priority}
	b := s.cfg.Brain
	if !b.ReplyAll && topic.Kind == "chat" {
		if q.duplicate("text:"+ev.UID+":"+ev.Text, now, seconds(b.Dedupe)) {
			return nil
		}
		for i := range q.jobs {
			other := &q.jobs[i]
			if other.topic.Kind == "chat" && now.Before(other.ready) && len(other.sources) < 8 {
				other.topic.Text += "；" + ev.Name + "：" + ev.Text
				other.sources = append(other.sources, ev.ID)
				return nil
			}
		}
		j.ready = now.Add(seconds(b.Batch))
	}
	s.enqueue(j)
	return nil
}
func (s *Server) remove(ids []string) {
	if len(ids) == 0 {
		return
	}
	remove := map[string]bool{}
	var visible []string
	for _, v := range ids {
		if v != "" && len(v) <= 80 {
			remove[v] = true
		}
	}
	matches := func(sources []string) bool {
		return slices.ContainsFunc(sources, func(id string) bool { return remove[id] })
	}
	if s.memory != nil {
		s.memory.Retract(ids)
	}
	previous := len(s.dialogue)
	s.dialogue = slices.DeleteFunc(s.dialogue, func(turn brain.Turn) bool { return matches(turn.Sources) })
	// The worker has already copied this history. Cancel that request before
	// failover or synthesis; queued topics will use the corrected history.
	if len(s.dialogue) != previous && s.queue.cancel != nil {
		s.cancelGeneration("deleted")
	}
	s.removeAdvice(remove)
	s.history = slices.DeleteFunc(s.history, func(o object) bool {
		id, _ := o["id"].(string)
		if remove[id] {
			visible = append(visible, id)
		}
		return remove[id]
	})
	s.activity = slices.DeleteFunc(s.activity, func(o object) bool {
		id, _ := o["danmaku_id"].(string)
		sources, _ := o["source_ids"].([]string)
		return remove[id] || matches(sources)
	})
	s.cancelJobs(func(j job) bool { return matches(j.sources) }, "deleted")
	if s.pending != nil && matches(s.pending.sources) {
		s.finish("deleted")
	}
	if len(visible) > 0 {
		s.broadcast("danmaku_delete", object{"ids": visible})
		raw, _ := json.Marshal(ids)
		s.emitPluginEvent(plugin.Event{Kind: "delete", Data: raw}, nil)
	}
}

// Keep the highest-priority work, preserving arrival order among peers.
func (s *Server) enqueue(j job) bool {
	q := &s.queue
	if q.max > 0 && q.count >= q.max {
		return false
	}
	if j.expires.IsZero() {
		j.expires = time.Now().Add(seconds(s.cfg.Brain.TTL))
	}
	idx := len(q.jobs)
	for idx > 0 && q.jobs[idx-1].priority > j.priority {
		idx--
	}
	if idx >= s.cfg.Brain.Queue {
		return false
	}
	s.queueGameNarration(&j)
	q.jobs = slices.Insert(q.jobs, idx, j)
	if len(q.jobs) > s.cfg.Brain.Queue {
		s.gameNarrationStage(&q.jobs[s.cfg.Brain.Queue], "canceled", "queue_replaced", "")
		q.jobs[s.cfg.Brain.Queue].gate.resolve("skipped")
		q.jobs = q.jobs[:s.cfg.Brain.Queue]
	}
	s.signal()
	return true
}
func (s *Server) take(now time.Time) (job, bool) {
	q := &s.queue
	b := s.cfg.Brain
	q.jobs = slices.DeleteFunc(q.jobs, func(j job) bool {
		if !now.Before(j.expires) {
			s.gameNarrationStage(&j, "canceled", "job_expired", "")
			return true
		}
		if !s.gameJobCurrent(&j, now) {
			s.gameNarrationStage(&j, "canceled", "context_stale", "")
			return true
		}
		return false
	})
	if s.player == "" || s.pending != nil || len(q.jobs) == 0 || now.Before(q.next) || q.max > 0 && q.count >= q.max {
		return job{}, false
	}
	// Offline test tones do not consume provider quota.
	online := s.mode != "offline"
	minute, chat := 0, 0
	users := map[string]int{}
	if online {
		for len(q.requests) > 0 && now.Sub(q.requests[0].when) >= time.Hour {
			q.requests = q.requests[1:]
		}
		for i := len(q.requests) - 1; i >= 0; i-- {
			r := q.requests[i]
			if now.Sub(r.when) >= time.Minute {
				break
			}
			minute++
			if r.chat {
				chat++
				users[r.user]++
			}
		}
		if minute >= b.RPM || len(q.requests) >= b.RPH {
			return job{}, false
		}
	}
	for i, j := range q.jobs {
		if now.Before(j.ready) {
			continue
		}
		if j.topic.Kind == "game" {
			g := &s.game
			g.lines = slices.DeleteFunc(g.lines, func(at time.Time) bool { return now.Sub(at) >= time.Minute })
			if len(g.lines) >= b.GameRPM {
				continue
			}
			g.lines = append(g.lines, now)
		}
		isChat := j.topic.Kind == "chat" || j.topic.Kind == "sc"
		if online && isChat && (chat >= b.ChatRPM || users[j.viewer] >= b.UserRPM) {
			continue
		}
		q.jobs = slices.Delete(q.jobs, i, i+1)
		if online {
			q.requests = append(q.requests, request{now, j.viewer, isChat})
		}
		s.gameNarrationStage(&j, "generating", "generating", "")
		return j, true
	}
	return job{}, false
}

func manual(kind, name, text string) (Event, error) {
	name = strings.TrimSpace(name)
	if name == "" {
		name = "测试观众"
	}
	switch kind {
	case "enter":
		text = "来到直播间"
	case "gift":
		if text == "" {
			text = "小花花"
		}
		text = "送出 " + text + " × 1"
	case "like":
		text = "点赞了直播间"
	case "follow":
		text = "关注了主播"
	case "sc":
		if text == "" {
			text = "醒目留言支持一下"
		}
	case "danmaku":
	default:
		return Event{}, errors.New("不支持的模拟事件")
	}
	return Event{Name: name, Text: text, Kind: kind}, nil
}
