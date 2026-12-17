package plugins

import (
	"fmt"
	"strings"
	"time"
	"unicode/utf8"
)

type offerFunc = func(string, int, time.Duration) bool

type hooks struct {
	active                   bool
	started                  time.Time
	hour                     string
	welcomed                 bool
	breakSlot                time.Duration
	welcome, rest, milestone window
	users, checkins          recent
	chat                     milestones
}

// A refusal delays retries, but only acceptance starts the cross-stream cooldown.
type window struct {
	retry, cooldown time.Time
}

func (w *window) try(now time.Time, remaining, ttl, cooldown time.Duration, offer offerFunc, priority int, line string) bool {
	if remaining <= 0 || now.Before(w.retry) || now.Before(w.cooldown) {
		return false
	}
	w.retry = now.Add(30 * time.Second)
	if !offer(line, priority, min(ttl, remaining)) {
		return false
	}
	w.cooldown = now.Add(cooldown)
	return true
}

func (m *Manager) Start(now time.Time) {
	h := &m.hooks
	if h.active {
		return
	}
	h.active, h.started = true, now
	h.hour, h.welcomed, h.breakSlot = "", false, 0
	h.welcome.retry, h.rest.retry, h.milestone.retry = time.Time{}, time.Time{}, time.Time{}
}

func (m *Manager) End() {
	m.hooks.active = false
	m.hooks.chat = milestones{}
}

func (m *Manager) Tick(now time.Time, offer offerFunc) {
	if offer != nil {
		m.TickOwned(now, func(_ string, text string, priority int, ttl time.Duration) bool { return offer(text, priority, ttl) })
	}
}

func (m *Manager) TickOwned(now time.Time, submit func(string, string, int, time.Duration) bool) {
	if submit == nil {
		return
	}
	owned := func(id string) offerFunc {
		return func(text string, priority int, ttl time.Duration) bool { return submit(id, text, priority, ttl) }
	}
	h := &m.hooks
	if !h.active || now.Before(h.started) {
		return
	}
	age := now.Sub(h.started)
	if m.Enabled("hourly-chime") && now.Minute() == 0 {
		if hour := now.Format("2006-01-02-15"); hour != h.hour {
			h.hour = hour
			owned("hourly-chime")(fmt.Sprintf("现在是%d点整，大家记得喝口水，放松一下。", now.Hour()), 60, 90*time.Second)
		}
	}
	if m.Enabled("stream-welcome") && !h.welcomed && age >= 30*time.Second {
		h.welcomed = h.welcome.try(now, 3*time.Minute-age, 45*time.Second, 5*time.Minute, owned("stream-welcome"), 65,
			"欢迎刚进直播间的朋友，找个舒服的位置，一起聊聊吧！")
	}
	const interval = 45 * time.Minute
	if slot := age / interval; m.Enabled("break-reminder") && slot > h.breakSlot {
		if h.rest.try(now, 3*time.Minute-age%interval, time.Minute, 30*time.Minute, owned("break-reminder"), 70,
			"咱们聊了好一会儿了，喝口水，看看远处，活动一下吧。") {
			h.breakSlot = slot
		}
	}
	if c := &h.chat; m.Enabled("chat-milestones") && c.pending != 0 {
		remaining := c.expires.Sub(now)
		if remaining <= 0 || h.milestone.try(now, remaining, time.Minute, 5*time.Minute, owned("chat-milestones"), 75,
			fmt.Sprintf("这场直播已经收到%d条弹幕啦，谢谢大家陪我聊天！", c.pending)) {
			c.pending = 0
		}
	}
}

// All entries in one cache have the same lifetime. Keep insertion order so
// pruning and capacity eviction never need a full scan on the chat path.
type recent struct {
	until map[string]time.Time
	keys  []string
}

func (r *recent) seen(now time.Time, key string) bool {
	for len(r.keys) > 0 && !now.Before(r.until[r.keys[0]]) {
		r.drop()
	}
	_, ok := r.until[key]
	return ok
}

func (r *recent) drop() {
	delete(r.until, r.keys[0])
	r.keys[0] = ""
	r.keys = r.keys[1:]
}

func (r *recent) add(key string, until time.Time) {
	if r.until == nil {
		r.until = make(map[string]time.Time)
	}
	if len(r.keys) == 4096 {
		r.drop()
	}
	r.until[key] = until
	r.keys = append(r.keys, key)
}

type milestones struct {
	messages          recent
	received, pending int
	expires           time.Time
}

func (c *milestones) count(now time.Time, id string) {
	if c.received >= 1000 || id == "" || utf8.RuneCountInString(id) > 256 || c.messages.seen(now, id) {
		return
	}
	c.messages.add(id, now.Add(10*time.Minute))
	c.received++
	switch c.received {
	case 25, 100, 250, 500, 1000:
		c.pending, c.expires = c.received, now.Add(2*time.Minute)
	}
}

// Chat accepts one danmaku event. Only the nickname, not the chat text, is spoken.
func (m *Manager) Chat(now time.Time, id, uid, name, text string, offer offerFunc) {
	h := &m.hooks
	if !h.active || now.Before(h.started) || strings.TrimSpace(text) == "" {
		return
	}
	id = strings.TrimSpace(id)
	if m.Enabled("chat-milestones") {
		h.chat.count(now, id)
	}
	if !m.Enabled("keyword-checkin") || offer == nil || !(strings.Contains(text, "打卡") || strings.Contains(text, "签到") || strings.Contains(text, "报到") || strings.Contains(text, "来了")) {
		return
	}
	name = strings.TrimSpace(name)
	if name == "" {
		name = "观众"
	}
	user := "name:" + name
	if uid = strings.TrimSpace(uid); uid != "" {
		user = "uid:" + uid
	}
	if h.users.seen(now, user) || id != "" && h.checkins.seen(now, id) {
		return
	}
	if offer(name+"，打卡成功，欢迎来玩！", 30, 30*time.Second) {
		h.users.add(user, now.Add(time.Minute))
		if id != "" {
			h.checkins.add(id, now.Add(5*time.Minute))
		}
	}
}
