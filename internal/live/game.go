package live

import (
	"encoding/json"
	"errors"
	"net/http"
	"path/filepath"
	"slices"
	"strings"
	"time"

	"github.com/cv-superding/OpenLiveGo/internal/brain"
	"github.com/cv-superding/OpenLiveGo/internal/game"
	"github.com/cv-superding/OpenLiveGo/sdk/plugin"
)

type gameSession struct {
	provider, endpoint    string
	sourceGeneration      uint64
	reader                *game.Reader
	state                 game.State
	advice                []advice
	version               int
	nextAdvice            time.Time
	lines                 []time.Time
	current               *gate
	narration             gameNarration
	narrationSequence     uint64
	observedAt, expiresAt int64 // Last validated capture times, never HTTP fetch times.
}
type advice struct {
	id, name, text string
	at, expires    time.Time
}

func (g *gameSession) online() bool { return g.state.Character != "" && !g.state.Demo }
func (s *Server) prepareGame(opt Options) error {
	if opt.Game == "" && opt.GameURL == "" {
		return nil
	}
	if s.plugins != nil {
		if id, ok := s.plugins.GameProvider(opt.Game); ok && s.plugins.IsDynamic(id) {
			if opt.GameURL != "demo" && !validPluginEndpoint(opt.GameURL) {
				return errors.New("游戏端点必须由用户配置为回环 HTTP 或 demo")
			}
			s.game.provider, s.game.endpoint = id, opt.GameURL
			return nil
		}
	}
	r, err := game.New(filepath.Dir(s.cfg.Dir), opt.Game, opt.GameURL)
	if err != nil {
		return err
	}
	s.game.reader = r
	return nil
}
func (s *Server) monitorGame() {
	timer := time.NewTicker(time.Duration(s.cfg.Game.Interval) * time.Second)
	defer timer.Stop()
	for s.ctx.Err() == nil {
		state, err := s.game.reader.Poll(s.ctx)
		if err != nil {
			state = game.State{}
		}
		s.updateGame(state)
		select {
		case <-s.ctx.Done():
			return
		case <-timer.C:
		}
	}
}
func (s *Server) updateGame(state game.State) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.applyGame(state)
}

func (s *Server) applyGame(state game.State) {
	g := &s.game
	if s.ctx.Err() != nil {
		return
	}
	publicUnchanged := state.Character == g.state.Character && state.Location == g.state.Location && state.Demo == g.state.Demo && state.Line == g.state.Line
	changed := state.Character != g.state.Character || state.Demo != g.state.Demo
	g.state = state
	if c := state.Context; s.since != nil && s.gameProviderReady(s.runtimePlugins[g.provider]) && c != nil && c.Demo() == state.Demo && c.Validate(time.Now()) == nil {
		g.observedAt, g.expiresAt = c.ObservedAtMS, c.ExpiresAtMS
	}
	// A heartbeat can refresh a snapshot, but withdrawing it invalidates even
	// pending commentary when the public projection hasn't changed.
	stale := func(topic brain.Topic, owner string, gate *gate) bool {
		if topic.Kind != "game" {
			return false
		}
		return changed || owner != "" && owner != g.provider ||
			topic.GameContext != nil && state.Context == nil ||
			!publicUnchanged && owner == "" && gate == nil
	}
	s.cancelJobs(func(j job) bool { return stale(j.topic, j.pluginID, j.gate) }, "stale")
	if p := s.pending; p != nil && stale(p.topic, p.pluginID, p.gate) {
		s.finish("stale")
	}
	if publicUnchanged {
		return
	}
	if changed {
		g.clearAdvice()
	}
	if (s.game.provider == "" || state.Context == nil) && state.Character != "" && state.Line != "" && s.brain.Safe(state.Line) {
		generation := uint64(0)
		if a := s.runtimePlugins[s.game.provider]; a != nil {
			generation = a.generation
		}
		s.enqueue(job{pluginID: s.game.provider, pluginGeneration: generation, topic: brain.Topic{Kind: "game", Text: state.Line}, priority: 45, expires: time.Now().Add(time.Duration(s.cfg.Game.TTL) * time.Second)})
	}
	if raw, err := json.Marshal(state); err == nil && s.brain.Safe(state.Character+state.Location+state.Line) {
		s.emitPluginEvent(plugin.Event{Kind: "game", Data: raw}, nil)
	}
	s.broadcast("status", s.status())
}
func (g *gameSession) clearAdvice() {
	if len(g.advice) > 0 {
		g.version++
	}
	g.advice = nil
	g.nextAdvice = time.Time{}
}
func (s *Server) addAdvice(ev Event, now time.Time) {
	g, b := &s.game, s.cfg.Brain
	if g.state.Character == "" || b.AdviceMax == 0 || b.AdviceTTL == 0 || now.Before(g.nextAdvice) {
		return
	}
	text, ok := strings.CutPrefix(ev.Text, "建议:")
	text = strings.TrimSpace(text)
	if !ok || text == "" || !s.brain.Safe(text) {
		return
	}
	if s.queue.duplicate("advice:"+ev.UID, now, time.Duration(b.AdviceUser)*time.Second) {
		return
	}
	g.nextAdvice = now.Add(time.Duration(b.AdviceGap) * time.Second)
	g.advice = append(g.advice, advice{ev.ID, ev.Name, brain.Limit(text, 80), now, now.Add(time.Duration(b.AdviceTTL) * time.Second)})
	if len(g.advice) > b.AdviceMax {
		g.advice = g.advice[1:]
	}
	g.version++
}
func (s *Server) removeAdvice(ids map[string]bool) {
	g := &s.game
	now := time.Now()
	n := len(g.advice)
	g.advice = slices.DeleteFunc(g.advice, func(a advice) bool { return ids[a.id] || !now.Before(a.expires) })
	if n != len(g.advice) {
		g.version++
	}
}
func (s *Server) guidance() object {
	s.removeAdvice(nil)
	items := []object{}
	for _, a := range s.game.advice {
		items = append(items, object{"name": a.name, "text": a.text, "age": int(time.Since(a.at).Seconds())})
	}
	return object{"ok": true, "version": s.game.version, "items": items}
}
func (s *Server) guidanceHTTP(w http.ResponseWriter, r *http.Request) {
	s.mu.Lock()
	snapshot := s.guidance()
	s.mu.Unlock()
	respond(w, 200, snapshot)
}
