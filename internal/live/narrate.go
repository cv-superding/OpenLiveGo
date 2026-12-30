package live

import (
	"context"
	"encoding/json"
	"io"
	"mime"
	"net/http"
	"slices"
	"strings"
	"time"

	"github.com/cv-superding/OpenLiveGo/internal/brain"
)

// A gate belongs to a single request. Only the elected player can release it.
// All state changes (including timeout callbacks) run under Server.mu.
type gate struct {
	action, run   string
	overlap, done bool
	deadline      time.Time
	budget        time.Duration
	timer         *time.Timer
	result        chan object
}

func (g *gate) expired() bool { return !time.Now().Before(g.deadline) }
func (g *gate) arm() {
	if t := time.Now().Add(g.budget); t.Before(g.deadline) {
		g.deadline = t
		g.timer.Reset(time.Until(t))
	}
}
func (g *gate) resolve(status string) {
	if g == nil || g.done {
		return
	}
	g.done = true
	g.timer.Stop()
	out := object{"ok": true, "said": status == "ended"}
	if g.overlap {
		if status == "ended" {
			status = "skipped"
		}
		out = object{"ok": true, "action_id": g.action, "status": status}
		if status == "started" {
			out["audio_start_utc_ms"] = time.Now().UnixMilli()
		}
	}
	g.result <- out
}
func (s *Server) cancelJobs(match func(job) bool, reason string) {
	q := &s.queue
	q.jobs = slices.DeleteFunc(q.jobs, func(j job) bool {
		if !match(j) {
			return false
		}
		code := "job_canceled"
		if reason == "stale" {
			code = "context_stale"
		}
		s.gameNarrationStage(&j, "canceled", code, "")
		j.gate.resolve(reason)
		return true
	})
	if j := q.generating; j != nil && match(*j) {
		s.cancelGeneration(reason)
	}
}

func (q *scheduler) cancelGeneration(reason string) {
	if q.generating == nil {
		return
	}
	q.generating.gate.resolve(reason)
	q.generating = nil
	if q.cancel != nil {
		q.cancel()
		q.cancel = nil
	}
}
func (s *Server) abortGate(g *gate, status string) {
	if g == nil || g.done {
		return
	}
	g.resolve(status)
	s.cancelJobs(func(j job) bool { return j.gate == g }, status)
	if s.pending != nil && s.pending.gate == g {
		s.finish("stale")
	}
}
func decodeJSON(w http.ResponseWriter, r *http.Request, value any) bool {
	typ, _, _ := mime.ParseMediaType(r.Header.Get("Content-Type"))
	if typ != "application/json" {
		reject(w, 415, "需要 JSON 请求")
		return false
	}
	dec := json.NewDecoder(http.MaxBytesReader(w, r.Body, 16<<10))
	if dec.Decode(value) != nil || dec.Decode(new(any)) != io.EOF {
		reject(w, 400, "JSON 正文无效")
		return false
	}
	return true
}

type narration struct {
	Mode, Action string
	ID           string `json:"action_id"`
	Run          string `json:"run_id"`
	Budget       int64  `json:"start_budget_ms"`
	Until        int64  `json:"expires_at_utc_ms"`
}

func (s *Server) narrate(w http.ResponseWriter, r *http.Request) {
	var m narration
	if !decodeJSON(w, r, &m) {
		return
	}
	m.Action = brain.Normalize(m.Action)
	if (m.Mode != "" && m.Mode != "overlap" && m.Mode != "cancel") || (m.Mode != "" && (m.ID == "" || m.Run == "" || len(m.ID) > 100 || len(m.Run) > 100)) || m.Mode != "cancel" && (strings.TrimSpace(m.Action) == "" || len(m.Action) > 1000 || !s.brain.Safe(m.Action)) {
		reject(w, 400, "解说参数无效")
		return
	}
	out := s.waitNarration(r.Context(), m)
	respond(w, 200, out)
}
func (s *Server) waitNarration(ctx context.Context, m narration) object {
	s.mu.Lock()
	g := s.game.current
	if m.Mode == "cancel" {
		status := "skipped"
		if g != nil && !g.done && g.action == m.ID && g.run == m.Run {
			s.abortGate(g, "cancelled")
			status = "cancelled"
		}
		s.mu.Unlock()
		return object{"ok": true, "status": status, "action_id": m.ID}
	}
	deadline := time.Now().Add(time.Duration(s.cfg.Game.TTL) * time.Second)
	if m.Until > 0 && time.UnixMilli(m.Until).Before(deadline) {
		deadline = time.UnixMilli(m.Until)
	}
	overlap := m.Mode == "overlap"
	if s.game.state.Character == "" || s.player == "" || s.cfg.Brain.GameRPM == 0 || g != nil && !g.done || !deadline.After(time.Now()) || overlap && (m.Budget <= 0 || m.Budget > 300000) {
		s.mu.Unlock()
		if overlap {
			return object{"ok": true, "action_id": m.ID, "status": "skipped"}
		}
		return object{"ok": true, "said": false}
	}
	g = &gate{action: m.ID, run: m.Run, overlap: overlap, budget: time.Duration(m.Budget) * time.Millisecond, deadline: deadline, result: make(chan object, 1)}
	s.game.current = g
	g.timer = time.AfterFunc(time.Until(deadline), func() { s.mu.Lock(); defer s.mu.Unlock(); s.abortGate(g, "expired") })
	if !s.enqueue(job{gate: g, topic: brain.Topic{Kind: "game", Text: m.Action}, priority: 5, expires: deadline}) {
		g.resolve("skipped")
	}
	s.mu.Unlock()
	select {
	case out := <-g.result:
		return out
	case <-ctx.Done():
	case <-s.ctx.Done():
	}
	s.mu.Lock()
	s.abortGate(g, "cancelled")
	s.mu.Unlock()
	return <-g.result
}
