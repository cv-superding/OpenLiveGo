package music

import (
	"fmt"
	"slices"
	"strconv"
	"strings"
	"time"
)

func (p *Player) activity(text string) {
	if p.Send != nil {
		now := float64(time.Now().UnixNano()) / 1e9
		item := map[string]any{"kind": "music", "text": text, "ts": now}
		p.Send("", map[string]any{"type": "activity", "v": 1, "ts": now, "item": item})
	}
}

func (p *Player) sync(id string, active bool) {
	if p.Send == nil {
		return
	}
	state := p.state()
	// The existing overlay plays every non-null current; it has no active flag.
	if !active {
		state["current"] = nil
	}
	state["type"], state["v"], state["ts"] = "music_state", 1, float64(time.Now().UnixNano())/1e9
	p.Send(id, state)
}

func (p *Player) emit() {
	if len(p.overlays) > 0 {
		p.sync(p.overlays[0], true)
	}
}

// Handle receives hello (including role changes), music_loaded and music_ended.
// Unlike an avatar, the music overlay sends ready:false even when playable.
func (p *Player) Handle(clientID string, msg map[string]any) {
	if clientID == "" {
		return
	}
	if msg["type"] == "hello" {
		if msg["role"] != "music" {
			if len(p.overlays) > 0 && p.overlays[0] == clientID {
				p.sync(clientID, false)
			}
			p.Disconnect(clientID)
			return
		}
		if !slices.Contains(p.overlays, clientID) {
			p.overlays = append(p.overlays, clientID)
		}
		p.refresh(false)
		p.sync(clientID, p.overlays[0] == clientID)
		return
	}
	if len(p.overlays) == 0 || p.overlays[0] != clientID || p.current == nil || msg["id"] != p.current.id {
		return
	}
	switch msg["type"] {
	case "music_loaded":
		seconds, err := strconv.ParseFloat(strings.TrimSpace(fmt.Sprint(msg["duration"])), 64)
		if err == nil && seconds >= 1 && seconds <= 3600 {
			p.duration = time.Duration(seconds * float64(time.Second))
			p.arm()
		}
	case "music_ended":
		p.advance()
		p.emit()
	}
}

// Disconnect promotes the oldest remaining music overlay and replays state.
func (p *Player) Disconnect(clientID string) {
	i := slices.Index(p.overlays, clientID)
	if i >= 0 {
		p.overlays = slices.Delete(p.overlays, i, i+1)
		if i == 0 {
			p.emit()
		}
	}
}

func (p *Player) arm() {
	if p.current == nil || p.paused {
		p.deadline = time.Time{}
		return
	}
	limit := 15 * time.Minute
	if p.duration > 0 {
		limit = p.duration + 15*time.Second
	}
	p.deadline = time.Now().Add(limit)
}

// Tick advances a track whose overlay failed to report playback ending.
func (p *Player) Tick() {
	if !p.deadline.IsZero() && !time.Now().Before(p.deadline) {
		p.advance()
		p.emit()
	}
}
