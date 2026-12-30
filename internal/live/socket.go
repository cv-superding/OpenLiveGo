package live

import (
	"context"
	"encoding/json"
	"math"
	"net/http"
	"time"

	"github.com/coder/websocket"
	"github.com/coder/websocket/wsjson"
	"github.com/cv-superding/OpenLiveGo/internal/brain"
	"github.com/cv-superding/OpenLiveGo/sdk/plugin"
)

type peer struct {
	id, role string
	order    uint64
	ready    bool
	timeouts int
	retry    time.Time
	out      chan []byte
	cancel   context.CancelFunc
}

type playback struct {
	pluginID                 string
	pluginGeneration         uint64
	gameNarrationID          uint64
	gate                     *gate
	topic                    brain.Topic
	id, owner, text, emotion string
	sources                  []string
	deadline                 time.Time
	started                  bool
}

func packet(kind string, fields object) object {
	fields["type"], fields["v"], fields["ts"] = kind, 1, timestamp()
	return fields
}

// ReloadAvatar asks connected overlays to reread the saved avatar pack.
func (s *Server) ReloadAvatar() {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.broadcast("avatar_reload", object{})
}

func (s *Server) broadcast(kind string, fields object) { s.send("", packet(kind, fields)) }
func (s *Server) send(to string, event object) {
	raw, err := json.Marshal(event)
	if err != nil {
		return
	}
	for _, p := range s.peers {
		if to != "" && p.id != to {
			continue
		}
		select {
		case p.out <- raw:
		default:
			p.cancel()
		} // A stalled overlay must never block the others.
	}
}
func (s *Server) socket(w http.ResponseWriter, r *http.Request) {
	ws, err := websocket.Accept(w, r, nil)
	if err != nil {
		return
	}
	defer ws.CloseNow()
	ws.SetReadLimit(16 << 10)
	ctx, cancel := context.WithCancel(s.ctx)
	defer cancel()
	s.mu.Lock()
	if ctx.Err() != nil || len(s.peers) >= 64 {
		s.mu.Unlock()
		return
	}
	s.sequence++
	p := &peer{id: id(), role: "viewer", order: s.sequence, out: make(chan []byte, 64), cancel: cancel}
	s.peers[p.id] = p
	s.send(p.id, packet("hello", object{"client_id": p.id}))
	s.send(p.id, packet("status", s.status()))
	s.send(p.id, packet("history", object{"items": append([]object{}, s.history...)}))
	s.wg.Add(1)
	s.mu.Unlock()
	defer s.wg.Done()
	writerDone := make(chan struct{})
	go func() { defer close(writerDone); defer cancel(); writePump(ctx, ws, p.out) }()
	for ctx.Err() == nil {
		var m object
		if wsjson.Read(ctx, ws, &m) != nil {
			break
		}
		s.mu.Lock()
		s.receive(p, m)
		s.mu.Unlock()
	}
	cancel()
	<-writerDone
	s.mu.Lock()
	defer s.mu.Unlock()
	delete(s.peers, p.id)
	s.music.Disconnect(p.id)
	if s.pending != nil && s.pending.owner == p.id {
		s.finish("disconnect")
	}
	s.elect()
}
func writePump(ctx context.Context, ws *websocket.Conn, out <-chan []byte) {
	ticker := time.NewTicker(20 * time.Second)
	defer ticker.Stop()
	for {
		var raw []byte
		select {
		case <-ctx.Done():
			return
		case raw = <-out:
		case <-ticker.C:
		}
		deadline, cancel := context.WithTimeout(ctx, 4*time.Second)
		var err error
		if raw == nil {
			err = ws.Ping(deadline)
		} else {
			err = ws.Write(deadline, websocket.MessageText, raw)
		}
		cancel()
		if err != nil {
			return
		}
	}
}
func (s *Server) elect() {
	old := s.player
	if p := s.peers[old]; p == nil || !p.ready {
		s.player = ""
		first := uint64(math.MaxUint64)
		for id, p := range s.peers {
			if p.ready && p.order < first {
				first = p.order
				s.player = id
			}
		}
	}
	for id, p := range s.peers {
		if p.role == "avatar" {
			s.send(id, packet("player", object{"active": id == s.player, "client_id": id}))
		}
	}
	if old != s.player {
		s.broadcast("status", s.status())
		s.signal()
	}
}
func (s *Server) reset(p *peer) {
	var delay any
	if p.timeouts < 3 {
		delay = max(1, int(math.Round(time.Until(p.retry).Seconds())))
	}
	s.send(p.id, packet("ready_reset", object{"reason": "ack_timeout", "retry_after_s": delay, "manual_required": p.timeouts >= 3}))
}
func (s *Server) receive(p *peer, m object) {
	switch m["type"] {
	case "hello":
		p.role, _ = m["role"].(string)
		if p.role != "avatar" && p.role != "music" {
			p.role = "viewer"
		}
		wants := p.role == "avatar" && m["ready"] == true
		if wants && m["recovery"] == "manual" {
			p.timeouts = 0
			p.retry = time.Time{}
		}
		p.ready = wants && p.timeouts < 3 && !time.Now().Before(p.retry)
		if wants && !p.ready {
			s.reset(p)
		}
		if !p.ready && s.pending != nil && s.pending.owner == p.id {
			s.finish("not_ready")
		}
		s.elect()
		s.music.Handle(p.id, m)
	case "music_loaded", "music_ended":
		s.music.Handle(p.id, m)
	case "audio_started", "speech_done":
		play := s.pending
		if play == nil || play.owner != p.id || m["id"] != play.id {
			return
		}
		if m["type"] == "audio_started" {
			if !play.started {
				if play.gate != nil && play.gate.overlap {
					if play.gate.expired() {
						s.finish("stale")
						return
					}
					play.gate.resolve("started")
				}
				play.started = true
				s.gamePlaybackStage(play, "playing", "playing")
				s.broadcast("subtitle_go", object{"id": play.id})
			}
		} else if state, _ := m["status"].(string); state == "ended" || state == "error" {
			s.finish(state)
		}
	}
}
func (s *Server) finish(reason string) {
	play := s.pending
	s.pending = nil
	stage, code := "canceled", "job_canceled"
	switch reason {
	case "ended":
		stage, code = "played", "played"
	case "error":
		stage, code = "failed", "playback_failed"
	case "timeout":
		stage, code = "failed", "playback_timeout"
	case "stale":
		code = "context_stale"
	case "skipped":
		code = "playback_skipped"
	}
	s.gamePlaybackStage(play, stage, code)
	play.gate.resolve(reason)
	p := s.peers[play.owner]
	if reason == "ended" {
		if p != nil {
			p.timeouts = 0
			p.retry = time.Time{}
		}
		if limit := s.cfg.Brain.Turns; limit > 0 && s.mode != "offline" {
			topic := play.topic
			topic.Persona = ""
			topic.Text = brain.Limit(topic.Text, s.cfg.Brain.Input)
			s.dialogue = append(s.dialogue, brain.Turn{Topic: topic, Reply: play.text, Sources: play.sources})
			if len(s.dialogue) > limit {
				s.dialogue = s.dialogue[1:]
			}
		}
		s.note("speech", play.text, object{"emotion": play.emotion, "speech_id": play.id, "source_ids": play.sources})
		s.broadcast("speech_receipt", object{"speech_id": play.id, "topic_kind": play.topic.Kind, "source_ids": play.sources, "text": play.text})
		meta, _ := json.Marshal(object{"kind": play.topic.Kind})
		s.emitPluginEvent(plugin.Event{Kind: "speech", ID: play.id, Text: play.text, Data: meta}, play.sources)
	} else {
		s.broadcast("speech_cancel", object{"id": play.id, "reason": reason})
		if p != nil && reason != "deleted" && reason != "session" && reason != "stale" {
			p.ready = false
			if reason == "timeout" {
				p.timeouts++
				p.retry = time.Now().Add(time.Duration(30*p.timeouts) * time.Second)
				s.reset(p)
			}
		}
		s.elect()
	}
	s.queue.next = time.Now().Add(seconds(s.cfg.Brain.MinGap))
	s.broadcast("status", s.status())
	s.broadcast("emotion", object{"speech_id": play.id, "emotion": "neutral"})
	s.broadcast("idle", object{"last_speech_id": play.id, "reason": reason, "emotion": "neutral"})
	s.signal()
}
