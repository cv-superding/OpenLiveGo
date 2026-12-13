// Package music manages a local music library and its browser player.
package music

import (
	"errors"
	"fmt"
	"math"
	"slices"
	"strings"
	"time"
)

type entry struct {
	track
	user string
}

func (e entry) public() map[string]any {
	item := e.metadata()
	item["user"] = e.user
	return item
}

// Player's caller serializes state changes and snapshots. ServeHTTP uses only
// the immutable library path and can stream independently of that lock.
type Player struct {
	// Send delivers a complete websocket packet synchronously; "" broadcasts.
	Send func(to string, event map[string]any)
	// Announce optionally offers a chat response to the host's scheduler.
	Announce func(text, key string, priority int, ttl time.Duration)

	dir      string
	enabled  bool
	volume   float64
	maxQueue int
	userGap  time.Duration
	tracks   []track
	scanAt   time.Time
	users    map[string]time.Time
	current  *entry
	queue    []entry
	paused   bool
	overlays []string // first music hello owns playback until it leaves
	duration time.Duration
	deadline time.Time
	replay   uint64
}

func New(dir string, enabled bool, volume float64, maxQueue int, userGap time.Duration) *Player {
	if math.IsNaN(volume) {
		volume = .7
	}
	return &Player{
		dir: dir, enabled: enabled, volume: min(1, max(0, volume)),
		maxQueue: min(50, max(1, maxQueue)), userGap: max(0, userGap),
		users: make(map[string]time.Time),
	}
}

func (p *Player) state() map[string]any {
	queue := make([]map[string]any, len(p.queue))
	for i, e := range p.queue {
		queue[i] = e.public()
	}
	state := map[string]any{
		"enabled": p.enabled, "ready": len(p.tracks) > 0, "library": len(p.tracks),
		"folder": p.dir, "volume": p.volume, "paused": p.paused,
		"current": nil, "queue": queue,
	}
	if p.current != nil {
		item := p.current.public()
		item["url"] = p.current.url
		state["current"] = item
	}
	return state
}

// Snapshot returns the /api/music/state response, including the catalog.
func (p *Player) Snapshot() map[string]any {
	p.refresh(false)
	state := p.state()
	tracks := make([]map[string]any, len(p.tracks))
	for i, song := range p.tracks {
		tracks[i] = song.metadata()
		tracks[i]["url"] = song.url
	}
	state["ok"], state["tracks"] = true, tracks
	return state
}

func (p *Player) start(e *entry) {
	// The browser only reloads when the ID or URL changes. Keep the library
	// ID stable for commands but distinguish consecutive plays of one song.
	if e != nil && p.current != nil && p.current.id == e.id {
		p.replay++
		e.url += fmt.Sprintf("?play=%d", p.replay)
	}
	p.current, p.paused, p.duration = e, false, 0
	p.arm()
}

func (p *Player) advance() {
	if len(p.queue) == 0 {
		p.start(nil)
		return
	}
	next := p.queue[0]
	p.queue = p.queue[1:]
	p.start(&next)
	p.activity("正在播放：" + next.title)
}

func (p *Player) enqueue(s track, name string) {
	p.queue = append(p.queue, entry{s, name})
	if p.current == nil {
		p.advance()
	}
}

func (p *Player) add(query string) (string, error) {
	query = shortQuery(strings.TrimSpace(query))
	if query == "" {
		return "", errors.New("先写歌名")
	}
	p.refresh(len(p.tracks) == 0)
	if len(p.tracks) == 0 {
		return "", fmt.Errorf("曲库是空的，先把歌放进 %s", p.dir)
	}
	if len(p.queue) >= p.maxQueue {
		return "", errors.New("点歌队列满了")
	}
	s, score := p.find(query)
	if s.id == "" {
		p.refresh(true) // Newly copied songs should be available immediately.
		s, score = p.find(query)
	}
	if s.id == "" {
		return "", fmt.Errorf("没找到「%s」", query)
	}
	p.enqueue(s, "控制台")
	p.activity("控制台 点歌：" + s.title)
	return fmt.Sprintf("已加入队列：%s（匹配度 %.0f%%）", s.title, score*100), nil
}

// Command applies an operator action. For add, pass the query instead of an ID.
func (p *Player) Command(action, id string, volume float64) error {
	_, err := p.command(action, id, volume)
	return err
}

// Action applies the same command and returns the /api/music/action response.
func (p *Player) Action(action, id string, volume float64) map[string]any {
	message, err := p.command(action, id, volume)
	if err != nil {
		return map[string]any{"ok": false, "message": err.Error()}
	}
	state := p.state()
	state["ok"], state["message"] = true, message
	return state
}

func (p *Player) command(action, id string, volume float64) (string, error) {
	if !p.enabled && (action == "add" || action == "play") {
		return "", errors.New("点歌台未启用")
	}
	var message string
	switch action {
	case "add":
		var err error
		message, err = p.add(id)
		if err != nil {
			return "", err
		}
	case "play":
		p.refresh(false)
		i := slices.IndexFunc(p.tracks, func(s track) bool { return s.id == id })
		if i == -1 {
			return "", errors.New("曲库里没有这首歌")
		}
		p.start(&entry{p.tracks[i], "控制台"})
		message = "正在播放：" + p.current.title
	case "next":
		p.advance()
		message = "已切到下一首"
	case "pause", "resume":
		if p.current == nil {
			return "当前没有播放中的歌", nil
		}
		if p.paused != (action == "pause") {
			p.paused = action == "pause"
			p.arm()
		}
		message = "已继续"
		if p.paused {
			message = "已暂停"
		}
	case "volume":
		if !math.IsNaN(volume) {
			p.volume = min(1, max(0, volume))
		}
		message = fmt.Sprintf("音量已调到 %.0f%%", p.volume*100)
	case "clear":
		p.queue = nil
		message = "已清空点歌队列"
	case "remove":
		n := len(p.queue)
		p.queue = slices.DeleteFunc(p.queue, func(e entry) bool { return e.id == id })
		message = "队列里没有这首歌"
		if len(p.queue) < n {
			message = "已移除"
		}
	case "rescan":
		p.refresh(true)
		message = fmt.Sprintf("曲库已刷新：%d 首", len(p.tracks))
	default:
		return "", errors.New("未知操作")
	}
	p.emit()
	return message, nil
}
