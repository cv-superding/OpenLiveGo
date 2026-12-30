package live

import (
	"encoding/json"
	"fmt"
	"io"
	"mime"
	"net/http"
	"slices"
	"strings"
	"time"

	"github.com/cv-superding/OpenLiveGo/internal/brain"
	"github.com/cv-superding/OpenLiveGo/sdk/plugin"
)

// One bounded slot, owned by mu. The identity is never part of the public view.
// Epoch/source generation also reject callbacks when the same provider is reselected.
type gameNarration struct {
	provider                      string
	generation, source, epoch, id uint64
	stage, reason, text           string
	at                            int64
}

func (s *Server) gameNarrationMatches(n gameNarration) bool {
	if n.provider != s.game.provider || n.source != s.game.sourceGeneration || n.epoch != s.pluginEpoch {
		return false
	}
	if n.generation != 0 {
		a := s.runtimePlugins[n.provider]
		return a != nil && a.generation == n.generation
	}
	return true
}

func (s *Server) queueGameNarration(j *job) {
	if j.topic.Kind != "game" || j.pluginID == "" || j.pluginID != s.game.provider {
		return
	}
	s.game.narrationSequence++
	j.gameNarrationID = s.game.narrationSequence
	s.game.narration = gameNarration{provider: j.pluginID, generation: j.pluginGeneration,
		source: s.game.sourceGeneration, epoch: s.pluginEpoch, id: j.gameNarrationID,
		stage: "queued", reason: "queued", at: time.Now().UnixMilli()}
}

func (s *Server) gameNarrationStage(j *job, stage, reason, text string) {
	n := &s.game.narration
	if j == nil || j.gameNarrationID == 0 || n.id != j.gameNarrationID || n.provider != j.pluginID || n.generation != j.pluginGeneration || !s.gameNarrationMatches(*n) {
		return
	}
	n.stage, n.reason, n.at = stage, reason, time.Now().UnixMilli()
	// Never publish candidate offers, prompts, private Context/Line, or raw errors.
	// Text is optional; omit path-like or unsafe model output even if it was spoken.
	if text != "" && s.online && !strings.ContainsAny(text, `/\`) && s.brain.Safe(text) {
		n.text = brain.Limit(text, 160)
	}
}

func (s *Server) gamePlaybackStage(p *playback, stage, reason string) {
	s.gameNarrationStage(&job{pluginID: p.pluginID, pluginGeneration: p.pluginGeneration, gameNarrationID: p.gameNarrationID}, stage, reason, "")
}

func (s *Server) clearGameDiagnostics() {
	s.game.narration = gameNarration{}
	s.game.observedAt, s.game.expiresAt = 0, 0
}

func (s *Server) cancelGeneration(reason string) {
	code := "job_canceled"
	if reason == "stale" {
		code = "context_stale"
	}
	s.gameNarrationStage(s.queue.generating, "canceled", code, "")
	s.queue.cancelGeneration(reason)
}

func (s *Server) blockGameNarration(reason string) {
	n := s.game.narration
	if s.gameNarrationMatches(n) && slices.Contains([]string{"queued", "generating", "synthesizing", "waiting_player", "playing"}, n.stage) {
		return // A rejected click cannot overwrite an in-flight receipt.
	}
	generation := uint64(0)
	if a := s.runtimePlugins[s.game.provider]; a != nil {
		generation = a.generation
	}
	s.game.narration = gameNarration{provider: s.game.provider, generation: generation,
		source: s.game.sourceGeneration, epoch: s.pluginEpoch,
		stage: "blocked", reason: reason, at: time.Now().UnixMilli()}
}

// Read-only: no fetch, tick, guest execution, filesystem access or model calls.
func (s *Server) gameDiagnostics(now time.Time) object {
	active := s.since != nil && s.ctx.Err() == nil
	id, name, runtimeStatus := s.game.provider, s.game.provider, "unavailable"
	a := s.runtimePlugins[id]
	if a != nil {
		switch a.status {
		case "loading", "loaded", "failed":
			runtimeStatus = a.status
		}
		if v, ok := a.descriptor.Game["name"].(string); ok && v != "" {
			name = v
		}
	}
	sourceStatus := "waiting"
	var observed, expires int64
	available := false
	if !active {
		sourceStatus = "inactive"
	} else if a != nil && a.status == "failed" {
		sourceStatus = "disconnected"
	} else if s.gameProviderReady(a) {
		c := s.game.state.Context
		if c != nil && c.Validate(time.UnixMilli(c.ProjectedAtMS)) == nil {
			observed, expires = c.ObservedAtMS, c.ExpiresAtMS
			sourceStatus = "stale"
			available = c.Validate(now) == nil && c.Demo() == s.game.state.Demo
			if available {
				sourceStatus = "fresh"
			}
		} else if s.game.observedAt != 0 {
			observed, expires = s.game.observedAt, s.game.expiresAt
			sourceStatus = "disconnected"
			if now.UnixMilli() >= expires {
				sourceStatus = "stale"
			}
		} else if !a.lastGame.IsZero() && s.game.state.Character == "" && s.game.state.Location == "" {
			sourceStatus = "disconnected"
		}
	}
	reason := s.gameNarrationBlock(now)
	narration := object{"stage": "idle", "reason": "", "at_ms": int64(0)}
	if n := s.game.narration; n.stage != "" && s.gameNarrationMatches(n) {
		narration = object{"stage": n.stage, "reason": n.reason, "at_ms": n.at}
		if n.text != "" {
			narration["text"] = n.text
		}
	}
	return object{"supported": true, "session_active": active, "online": s.online,
		"voice_online": s.voice == "edge" || s.voice == "elevenlabs", "provider_id": id, "provider_name": name,
		"runtime_status": runtimeStatus, "source_status": sourceStatus, "demo": s.game.state.Demo,
		"observed_at_ms": observed, "expires_at_ms": expires, "character": s.game.state.Character, "location": s.game.state.Location,
		"context_available": available, "can_narrate": reason == "", "block_reason": reason, "narration": narration}
}

func (s *Server) gameProviderReady(a *pluginActor) bool {
	return a != nil && s.plugins != nil && s.plugins.Enabled(s.game.provider) && s.actorCurrent(a) &&
		a.status == "loaded" && a.descriptor.Runtime.Role == "game" && slices.Contains(a.descriptor.Runtime.Capabilities, "game")
}

func (s *Server) gameNarrationBlock(now time.Time) string {
	if s.since == nil || s.ctx.Err() != nil {
		return "session_inactive"
	}
	a := s.runtimePlugins[s.game.provider]
	if s.game.provider == "" || s.plugins == nil || !s.plugins.Enabled(s.game.provider) || a == nil || !s.actorCurrent(a) {
		return "provider_unavailable"
	}
	switch a.status {
	case "loading":
		return "runtime_loading"
	case "failed":
		return "runtime_failed"
	case "loaded":
	default:
		return "runtime_unavailable"
	}
	if a.descriptor.Runtime.Role != "game" || !slices.Contains(a.descriptor.Runtime.Capabilities, "game") || !slices.Contains(a.descriptor.Runtime.Capabilities, "speak") {
		return "permission_denied"
	}
	c := s.game.state.Context
	if c == nil {
		return "context_unavailable"
	}
	if c.Validate(now) != nil {
		return "context_stale"
	}
	if c.Demo() != s.game.state.Demo {
		return "demo_mismatch"
	}
	if s.player == "" || s.peers[s.player] == nil {
		return "player_unavailable"
	}
	if s.cfg.Brain.GameRPM <= 0 {
		return "game_rate_disabled"
	}
	if !s.online {
		return "offline_mode"
	}
	if s.brain == nil || !s.brain.Configured() {
		return "model_unavailable"
	}
	if s.voice != "tone" && s.voice != "windows" && s.voice != "edge" && s.voice != "elevenlabs" {
		return "voice_unavailable"
	}
	return s.pluginOfferBlock(a, manualGameOffer(), now)
}

func manualGameOffer() plugin.Offer {
	return plugin.Offer{Text: "请根据当前游戏快照简短解说已观察到的局面；演示数据请说明是演示，不推测未知信息。", Key: "host-game-narration", TTL: 15, Priority: 45}
}

// Both host-owned clicks and guest offers use the same limits and dedup namespace.
// Called under mu; this helper never invokes a guest, model or voice provider.
func (s *Server) pluginOfferBlock(a *pluginActor, offer plugin.Offer, now time.Time) string {
	if now.Before(a.nextOffer) {
		return "offer_throttled"
	}
	count := 0
	for _, at := range a.offers {
		if now.Sub(at) <= time.Minute {
			count++
		}
	}
	if count >= 12 {
		return "offer_budget_exceeded"
	}
	if offer.Key != "" && now.Before(s.queue.seen[pluginOfferKey(a, offer.Key)]) {
		return "duplicate_offer"
	}
	if s.queue.max > 0 && s.queue.count+len(s.queue.jobs) >= s.queue.max {
		return "budget_exhausted"
	}
	if s.game.provider == a.descriptor.ID && s.game.state.Context != nil {
		if s.cfg.Brain.GameRPM <= 0 {
			return "game_rate_disabled"
		}
		used := 0
		for _, at := range s.game.lines {
			if now.Sub(at) <= time.Minute {
				used++
			}
		}
		for _, j := range s.queue.jobs {
			if j.topic.Kind == "game" && now.Before(j.expires) {
				used++
			}
		}
		if used >= s.cfg.Brain.GameRPM {
			return "game_rate_limited"
		}
	}
	idx := 0
	for _, j := range s.queue.jobs {
		if j.priority <= offer.Priority {
			idx++
		}
	}
	if idx >= s.cfg.Brain.Queue {
		return "queue_full"
	}
	return ""
}

func pluginOfferKey(a *pluginActor, key string) string {
	return fmt.Sprintf("wasm:%s:%d:%s", a.descriptor.ID, a.generation, key)
}

func (s *Server) enqueuePluginOffer(a *pluginActor, sources []string, offer plugin.Offer, now time.Time) (bool, string) {
	if s.since == nil || s.ctx.Err() != nil || !s.actorCurrent(a) || a.status != "loaded" {
		return false, "session_inactive"
	}
	for _, source := range sources {
		if !slices.ContainsFunc(s.history, func(item object) bool { return item["id"] == source }) {
			return false, "job_canceled"
		}
	}
	topic := s.pluginOfferTopic(a, offer.Text, now)
	if s.game.provider == a.descriptor.ID && s.game.state.Context != nil && topic.GameContext == nil {
		return false, "context_stale"
	}
	if reason := s.pluginOfferBlock(a, offer, now); reason != "" {
		return false, reason
	}
	expires := now.Add(time.Duration(offer.TTL) * time.Second)
	if !s.enqueue(job{pluginID: a.descriptor.ID, pluginGeneration: a.generation, topic: topic, sources: sources, priority: offer.Priority, expires: expires}) {
		return false, "queue_full"
	}
	a.nextOffer = now.Add(time.Second)
	a.offers = slices.DeleteFunc(a.offers, func(at time.Time) bool { return now.Sub(at) > time.Minute })
	a.offers = append(a.offers, now)
	if offer.Key != "" {
		s.queue.remember(pluginOfferKey(a, offer.Key), now, expires)
	}
	return true, "queued"
}

// Decode tokens rather than a struct: reject null, duplicate keys and trailing JSON too.
func decodeGameNarration(w http.ResponseWriter, r *http.Request) (bool, bool) {
	kind, _, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
	if err != nil || kind != "application/json" {
		return false, false
	}
	d := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1024))
	token, err := d.Token()
	if err != nil || token != json.Delim('{') {
		return false, false
	}
	confirm, seen := false, false
	for d.More() {
		key, err := d.Token()
		if err != nil || key != "confirm_online" || seen {
			return false, false
		}
		value, err := d.Token()
		var ok bool
		confirm, ok = value.(bool)
		if err != nil || !ok {
			return false, false
		}
		seen = true
	}
	if token, err = d.Token(); err != nil || token != json.Delim('}') {
		return false, false
	}
	if _, err = d.Token(); err != io.EOF {
		return false, false
	}
	return confirm, true
}

func rejectGameNarration(w http.ResponseWriter, status int, reason string) {
	message := "当前条件不允许游戏解说，请查看游戏联动面板。"
	switch reason {
	case "invalid_request":
		message = "请求仅允许空对象或布尔值 confirm_online。"
	case "invalid_origin":
		message = "仅允许本机同源请求。"
	case "online_confirmation_required":
		message = "请确认使用在线模型或语音服务后再解说。"
	case "offline_mode":
		message = "离线预览不能生成 AI 游戏解说，请显式启动在线彩排。"
	}
	respond(w, status, object{"ok": false, "accepted": false, "reason": reason, "error": message})
}

func (s *Server) gameNarrateHTTP(w http.ResponseWriter, r *http.Request) {
	confirm, valid := decodeGameNarration(w, r)
	if !valid {
		rejectGameNarration(w, http.StatusBadRequest, "invalid_request")
		return
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	reason := s.gameNarrationBlock(time.Now())
	if reason == "" && (s.online || s.voice == "edge" || s.voice == "elevenlabs") && !confirm {
		reason = "online_confirmation_required"
	}
	if reason == "" {
		_, reason = s.enqueuePluginOffer(s.runtimePlugins[s.game.provider], nil, manualGameOffer(), time.Now())
	}
	if reason != "queued" {
		s.blockGameNarration(reason)
		rejectGameNarration(w, http.StatusConflict, reason)
		return
	}
	respond(w, http.StatusOK, object{"ok": true, "accepted": true, "reason": "queued"})
}
