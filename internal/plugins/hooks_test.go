package plugins

import (
	"fmt"
	"strconv"
	"strings"
	"testing"
	"time"
)

var start = time.Date(2026, 12, 13, 9, 15, 0, 0, time.FixedZone("test", 8*3600))

func liveManager(t *testing.T, id string) *Manager {
	t.Helper()
	m := load(t, project(t, id))
	action(t, m, id, "install", "enable")
	m.Start(start)
	return m
}

type offers struct {
	reject bool
	calls  []string
}

func (o *offers) offer(line string, priority int, ttl time.Duration) bool {
	o.calls = append(o.calls, fmt.Sprintf("%d/%s %s", priority, ttl, line))
	return !o.reject
}

func (o *offers) check(t *testing.T, parts ...string) {
	t.Helper()
	if len(o.calls) != len(parts) {
		t.Fatalf("offers: %v, want %v", o.calls, parts)
	}
	for i, part := range parts {
		for _, field := range strings.Fields(part) {
			if !strings.Contains(o.calls[i], field) {
				t.Fatalf("offer %q missing %q", o.calls[i], field)
			}
		}
	}
	o.calls = nil
}

func TestOnlyEnabledWhileLive(t *testing.T) {
	ids := []string{"stream-welcome", "keyword-checkin", "chat-milestones", "break-reminder", "hourly-chime"}
	m := load(t, project(t, ids...))
	var o offers
	probe := func() {
		for i := range 25 {
			m.Chat(start, strconv.Itoa(i), "a", "鱼", "打卡", o.offer)
		}
		m.Tick(start.Add(time.Minute), o.offer)
		m.Tick(start.Add(45*time.Minute), o.offer)
		o.check(t)
	}
	m.Start(start)
	probe()
	for _, id := range ids {
		action(t, m, id, "install")
	}
	probe()
	m.End()
	for _, id := range ids {
		action(t, m, id, "enable")
	}
	probe()
	m.Start(start)
	m.Chat(start, "0", "a", "鱼", "打卡", o.offer)
	m.Tick(start.Add(time.Minute), o.offer)
	m.Tick(start.Add(45*time.Minute), o.offer)
	o.check(t, "鱼", "欢迎", "10点", "活动")
	for _, id := range ids {
		action(t, m, id, "disable")
	}
	m.End()
	m.Start(start.Add(time.Hour))
	m.Chat(start.Add(time.Hour), "1", "b", "菠萝", "来了", o.offer)
	m.Tick(start.Add(61*time.Minute), o.offer)
	m.Tick(start.Add(105*time.Minute), o.offer)
	o.check(t)
}

func TestWelcomeWindow(t *testing.T) {
	m := liveManager(t, "stream-welcome")
	o := offers{reject: true}
	tick := func(s int) { m.Tick(start.Add(time.Duration(s)*time.Second), o.offer) }
	m.Start(start.Add(25 * time.Second))
	tick(29)
	o.check(t)
	tick(30)
	o.reject = false
	tick(59)
	o.check(t, "65/45s 欢迎")
	tick(60)
	tick(150)
	o.check(t, "65/45s 欢迎")
	m.End()
	m.Start(start.Add(200 * time.Second))
	tick(359)
	o.check(t)
	tick(360)
	o.check(t, "65/20s 欢迎")
	m.End()
	m.Start(start.Add(700 * time.Second))
	tick(880)
	o.check(t)
}

func TestBreakOnlyCurrentSlot(t *testing.T) {
	m := liveManager(t, "break-reminder")
	o := offers{reject: true}
	tick := func(s int) { m.Tick(start.Add(time.Duration(s)*time.Second), o.offer) }
	tick(2699)
	o.check(t)
	tick(2700)
	o.reject = false
	tick(2729)
	o.check(t, "70/1m0s 活动")
	tick(2730)
	tick(2780)
	tick(5400 + 180)
	o.check(t, "70/1m0s 活动")
	tick(4*2700 + 170)
	o.check(t, "70/10s 活动")
}

func TestChimeByLocalHour(t *testing.T) {
	m := liveManager(t, "hourly-chime")
	var o offers
	at := start.Add(45 * time.Minute)
	m.Tick(at.Add(-time.Second), o.offer)
	m.Tick(at, o.offer)
	m.Tick(at.Add(59*time.Second), o.offer)
	m.Tick(at.Add(24*time.Hour), o.offer)
	o.check(t, "60/1m30s 10点整", "60/1m30s 10点整")
}

func TestCheckinSuccessOnly(t *testing.T) {
	m := liveManager(t, "keyword-checkin")
	o := offers{reject: true}
	chat := func(s int, id, uid, name, text string) {
		m.Chat(start.Add(time.Duration(s)*time.Second), id, uid, name, text, o.offer)
	}
	chat(0, "1", "a", "鱼", "无关消息")
	chat(0, "1", "a", "鱼", "我来打卡了")
	o.check(t, "30/30s 鱼")
	o.reject = false
	chat(1, "1", "a", "鱼", "报到")
	chat(2, "1", "b", "重复", "签到")
	chat(60, "2", "a", "改名", "签到")
	chat(61, "2", "a", "改名", "签到")
	chat(62, "", "", " ", "来了")
	chat(63, "", "", "观众", "来了")
	chat(300, "1", "a", "鱼", "打卡")
	o.check(t, "鱼", "改名", "观众")
	chat(301, "1", "a", "鱼", "打卡")
	o.check(t, "鱼")
}

func TestMilestones(t *testing.T) {
	m := liveManager(t, "chat-milestones")
	o := offers{reject: true}
	batch := func(at time.Time, first, last int) {
		for i := first; i <= last; i++ {
			m.Chat(at, strconv.Itoa(i), "a", "昵称", "普通弹幕", o.offer)
		}
	}
	batch(start, 1, 24)
	batch(start, 1, 24)
	m.Chat(start, "", "", "", "缺编号", o.offer)
	m.Chat(start, "25", "", "", "  ", o.offer)
	m.Tick(start, o.offer)
	o.check(t)
	batch(start, 25, 25)
	o.check(t)
	m.Tick(start, o.offer)
	o.check(t, "75/1m0s 25条")
	o.reject = false
	batch(start, 26, 250)
	m.Tick(start.Add(29*time.Second), o.offer)
	o.check(t)
	m.Tick(start.Add(30*time.Second), o.offer)
	o.check(t, "75/1m0s 250条")
	batch(start.Add(time.Minute), 251, 500)
	m.Tick(start.Add(90*time.Second), o.offer)
	m.Tick(start.Add(330*time.Second), o.offer)
	o.check(t)
	batch(start.Add(10*time.Minute), 1, 500) // Only IDs 1..250 have expired.
	m.Tick(start.Add(10*time.Minute), o.offer)
	o.check(t)
	batch(start.Add(11*time.Minute), 251, 500)
	m.Tick(start.Add(770*time.Second), o.offer)
	m.Tick(start.Add(771*time.Second), o.offer)
	o.check(t, "75/10s 1000条")
}

func TestTimedOffersHavePluginOwners(t *testing.T) {
	m := liveManager(t, "stream-welcome")
	var owners []string
	m.TickOwned(start.Add(time.Minute), func(id, text string, priority int, ttl time.Duration) bool {
		owners = append(owners, id)
		return true
	})
	if len(owners) != 1 || owners[0] != "stream-welcome" {
		t.Fatal(owners)
	}
}

func TestMilestonesDiscardedOnDisableAndEnd(t *testing.T) {
	m := liveManager(t, "chat-milestones")
	var o offers
	for i := range 25 {
		m.Chat(start, strconv.Itoa(i), "", "", "聊天", o.offer)
	}
	action(t, m, "chat-milestones", "disable", "enable")
	m.Tick(start, o.offer)
	o.check(t)
	for i := range 25 {
		m.Chat(start, strconv.Itoa(i), "", "", "聊天", o.offer)
	}
	m.End()
	m.Start(start)
	m.Tick(start, o.offer)
	o.check(t)
}
