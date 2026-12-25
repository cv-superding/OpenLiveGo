package live

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"strings"
	"time"

	"github.com/cv-superding/OpenLiveGo/internal/brain"
	"github.com/cv-superding/OpenLiveGo/internal/game"
	"github.com/cv-superding/OpenLiveGo/internal/pluginruntime"
	"github.com/cv-superding/OpenLiveGo/internal/plugins"
	"github.com/cv-superding/OpenLiveGo/sdk/plugin"
)

type pluginEvent struct {
	event   plugin.Event
	epoch   uint64
	sources []string
}

type pluginActor struct {
	descriptor                     plugins.Descriptor
	key                            string
	generation                     uint64
	ctx                            context.Context
	cancel                         context.CancelFunc
	events                         chan pluginEvent
	status, diagnostic             string
	dropped                        uint64
	nextOffer, nextWrite, nextLog  time.Time
	offers                         []time.Time
	nextFetch, lastFetch, lastGame time.Time
}

func descriptorKey(d plugins.Descriptor) string {
	config, _ := json.Marshal(d.Config)
	sum := sha256.Sum256(config)
	return d.SHA256 + ":" + hex.EncodeToString(sum[:])
}

// Called with mu held. Creating an actor never runs a guest under the lock.
func (s *Server) reconcilePlugins() {
	if s.runtimePlugins == nil {
		s.runtimePlugins = map[string]*pluginActor{}
	}
	desired := map[string]plugins.Descriptor{}
	if s.plugins != nil {
		for _, d := range s.plugins.Descriptors() {
			desired[d.ID] = d
		}
	}
	for id, a := range s.runtimePlugins {
		d, ok := desired[id]
		if !ok || a.key != descriptorKey(d) || a.status == "failed" {
			delete(s.runtimePlugins, id)
			a.cancel()
			s.cancelPlugin(id, a.generation)
		}
	}
	for id, d := range desired {
		if s.runtimePlugins[id] != nil {
			continue
		}
		if len(s.runtimePlugins) >= 16 {
			continue
		}
		s.pluginSequence++
		ctx, cancel := context.WithCancel(s.ctx)
		a := &pluginActor{descriptor: d, key: descriptorKey(d), generation: s.pluginSequence, ctx: ctx, cancel: cancel, events: make(chan pluginEvent, 32), status: "loading"}
		s.runtimePlugins[id] = a
		s.wg.Go(func() { s.runPlugin(a) })
	}
}

func (s *Server) runtimePluginStatus(id string) object {
	if a := s.runtimePlugins[id]; a != nil {
		row := object{"runtimeStatus": a.status, "runtimeError": a.diagnostic, "runtimeGeneration": a.generation, "droppedEvents": a.dropped}
		if a.status == "loaded" {
			row["loadedVersion"] = a.descriptor.Version
		}
		return row
	}
	if s.plugins == nil {
		return object{"runtimeStatus": "unavailable"}
	}
	for _, row := range s.plugins.List() {
		if row["id"] == id {
			switch {
			case row["error"] != nil:
				return object{"runtimeStatus": "failed", "runtimeError": row["error"]}
			case row["installed"] != true:
				return object{"runtimeStatus": "not-installed"}
			case row["enabled"] != true:
				return object{"runtimeStatus": "disabled"}
			case row["type"] == "wasm":
				return object{"runtimeStatus": "limited", "runtimeError": "活动插件数量达到上限"}
			default:
				return object{"runtimeStatus": "host"}
			}
		}
	}
	return object{"runtimeStatus": "not-installed"}
}

func (s *Server) actorCurrent(a *pluginActor) bool {
	return s.ctx.Err() == nil && a.ctx.Err() == nil && s.runtimePlugins[a.descriptor.ID] == a && s.plugins != nil && s.plugins.Enabled(a.descriptor.ID)
}

func (s *Server) runPlugin(a *pluginActor) {
	instance, err := pluginruntime.Open(a.ctx, a.descriptor.WASM, pluginruntime.Options{Call: func(ctx context.Context, method string, raw json.RawMessage) (any, error) {
		return nil, errors.New("plugin event not active")
	}})
	if err != nil {
		s.failPlugin(a)
		return
	}
	defer instance.Close(context.Background())
	s.mu.Lock()
	if !s.actorCurrent(a) {
		s.mu.Unlock()
		return
	}
	initEvent := pluginEvent{event: plugin.Event{Kind: "init", Now: time.Now().UnixMilli()}, epoch: s.pluginEpoch}
	s.mu.Unlock()
	raw, _ := json.Marshal(initEvent.event)
	result, err := instance.EventWithCall(a.ctx, raw, func(ctx context.Context, method string, payload json.RawMessage) (any, error) {
		return s.pluginCapability(ctx, a, initEvent, method, payload)
	})
	if err != nil {
		s.failPlugin(a)
		return
	}
	var output struct {
		Error string `json:"error"`
	}
	if json.Unmarshal(result, &output) == nil && output.Error != "" {
		s.failPlugin(a)
		return
	}
	s.mu.Lock()
	if !s.actorCurrent(a) {
		s.mu.Unlock()
		return
	}
	if s.plugins != nil {
		if err := s.plugins.MarkHealthy(a.descriptor.ID, a.descriptor.SHA256); err != nil {
			s.mu.Unlock()
			s.failPlugin(a)
			return
		}
	}
	a.status = "loaded"
	if s.since != nil {
		s.queuePluginEvent(a, pluginEvent{event: plugin.Event{Kind: "start", Now: time.Now().UnixMilli()}, epoch: s.pluginEpoch})
	}
	s.mu.Unlock()
	for {
		select {
		case <-a.ctx.Done():
			return
		case e := <-a.events:
			s.mu.Lock()
			valid := s.actorCurrent(a) && e.epoch == s.pluginEpoch
			s.mu.Unlock()
			if !valid {
				continue
			}
			raw, _ := json.Marshal(e.event)
			// The callback is scoped to this event. No guest-supplied ID can select a
			// different plugin's grants, storage, tasks or event sources.
			result, err := instance.EventWithCall(a.ctx, raw, func(ctx context.Context, method string, payload json.RawMessage) (any, error) {
				return s.pluginCapability(ctx, a, e, method, payload)
			})
			if err != nil {
				s.failPlugin(a)
				return
			}
			var output struct {
				Error string `json:"error"`
			}
			if json.Unmarshal(result, &output) == nil && output.Error != "" {
				s.failPlugin(a)
				return
			}
		}
	}
}

func (s *Server) failPlugin(a *pluginActor) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if !s.actorCurrent(a) {
		return
	}
	a.status, a.diagnostic = "failed", "插件初始化、执行或输出失败；可停用后重新启用"
	s.cancelPlugin(a.descriptor.ID, a.generation)
	if s.plugins != nil {
		if restored, err := s.plugins.RecoverFailed(a.descriptor.ID, a.descriptor.SHA256); err == nil && restored {
			delete(s.runtimePlugins, a.descriptor.ID)
			a.cancel()
			s.reconcilePlugins()
			return
		}
	}
	s.note("plugin", a.descriptor.ID+"："+a.diagnostic, nil)
}

func (s *Server) queuePluginEvent(a *pluginActor, e pluginEvent) {
	if a.status == "failed" || !slices.Contains(a.descriptor.Runtime.Events, e.event.Kind) {
		return
	}
	select {
	case a.events <- e:
	default:
		a.dropped++
	}
}
func (s *Server) emitPluginEvent(event plugin.Event, sources []string) {
	if event.Now == 0 {
		event.Now = time.Now().UnixMilli()
	}
	e := pluginEvent{event: event, epoch: s.pluginEpoch, sources: slices.Clone(sources)}
	for _, a := range s.runtimePlugins {
		s.queuePluginEvent(a, e)
	}
}

func (s *Server) pluginLoop() {
	ticker := time.NewTicker(time.Second)
	defer ticker.Stop()
	s.mu.Lock()
	s.reconcilePlugins()
	s.mu.Unlock()
	for {
		select {
		case <-s.ctx.Done():
			return
		case now := <-ticker.C:
			s.mu.Lock()
			if s.plugins != nil {
				if changed, err := s.plugins.Refresh(); err == nil && changed {
					s.reconcilePlugins()
				}
				if s.since != nil {
					if !now.Before(s.nextPluginTick) {
						s.nextPluginTick = now.Add(30 * time.Second)
						s.plugins.TickOwned(now, func(id, text string, priority int, ttl time.Duration) bool {
							if !s.brain.Safe(text) || ttl <= 0 {
								return false
							}
							return s.enqueue(job{pluginID: id, topic: brain.Topic{Kind: "plugin", Text: text}, priority: priority, expires: now.Add(ttl)})
						})
					}
					s.emitPluginEvent(plugin.Event{Kind: "tick", Now: now.UnixMilli()}, nil)
				}
				if a := s.runtimePlugins[s.game.provider]; a != nil && !a.lastGame.IsZero() && now.Sub(a.lastGame) > 10*time.Second {
					s.applyGame(game.State{})
				}
			}
			s.mu.Unlock()
		}
	}
}

func (s *Server) cancelPlugin(id string, generation uint64) {
	s.cancelJobs(func(j job) bool { return j.pluginID == id && (generation == 0 || j.pluginGeneration == generation) }, "plugin-disabled")
	if s.game.provider == id {
		s.applyGame(game.State{})
	}
	if p := s.pending; p != nil && p.pluginID == id && (generation == 0 || p.pluginGeneration == generation) {
		s.finish("stale")
	}
}

func decodePluginPayload(raw []byte, out any) error {
	d := json.NewDecoder(bytes.NewReader(raw))
	d.DisallowUnknownFields()
	return d.Decode(out)
}

func (s *Server) pluginOfferTopic(a *pluginActor, text string, now time.Time) brain.Topic {
	topic := brain.Topic{Kind: "plugin", Text: text}
	if a == nil || a.status != "loaded" || a.descriptor.Runtime.Role != "game" || s.game.provider != a.descriptor.ID || s.game.state.Context == nil {
		return topic
	}
	context := s.game.state.Context
	if context.Validate(now) == nil && context.Demo() == s.game.state.Demo {
		topic.Kind = "game"
		topic.GameContext = context
	}
	return topic
}

func (s *Server) pluginCapability(ctx context.Context, a *pluginActor, e pluginEvent, method string, raw json.RawMessage) (any, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	denied := errors.New("plugin capability denied")
	initializing := e.event.Kind == "init" && a.status == "loading"
	if ctx.Err() != nil || !s.actorCurrent(a) || a.status != "loaded" && !initializing || e.epoch != s.pluginEpoch {
		return nil, denied
	}
	required := map[string]string{"offer": "speak", "status": "status", "config": "config", "kv.get": "kv", "kv.set": "kv", "log": "log", "game.state": "game", "http.get": "http"}[method]
	if required == "" || !slices.Contains(a.descriptor.Runtime.Capabilities, required) {
		return nil, denied
	}
	if method == "http.get" {
		s.mu.Unlock()
		result, err := s.pluginGameFetch(ctx, a, e)
		s.mu.Lock()
		return result, err
	}
	now := time.Now()
	switch method {
	case "offer":
		var offer plugin.Offer
		if decodePluginPayload(raw, &offer) != nil || s.since == nil || len(offer.Text) > 1000 || strings.TrimSpace(offer.Text) == "" || !s.brain.Safe(offer.Text) || offer.TTL < 1 || offer.TTL > 120 || offer.Priority < 40 || offer.Priority > 80 || len(offer.Key) > 80 {
			return false, nil
		}
		for _, source := range e.sources {
			if !slices.ContainsFunc(s.history, func(item object) bool { return item["id"] == source }) {
				return false, nil
			}
		}
		a.offers = slices.DeleteFunc(a.offers, func(at time.Time) bool { return now.Sub(at) > time.Minute })
		if now.Before(a.nextOffer) || len(a.offers) >= 12 {
			return false, nil
		}
		topic := s.pluginOfferTopic(a, offer.Text, now)
		// A rejected snapshot is not a legacy offer without context.
		if s.game.provider == a.descriptor.ID && s.game.state.Context != nil && topic.GameContext == nil {
			return false, nil
		}
		a.nextOffer = now.Add(time.Second)
		var key string
		if offer.Key != "" {
			key = fmt.Sprintf("wasm:%s:%d:%s", a.descriptor.ID, a.generation, offer.Key)
			if now.Before(s.queue.seen[key]) {
				return false, nil
			}
		}
		expires := now.Add(time.Duration(offer.TTL) * time.Second)
		if !s.enqueue(job{pluginID: a.descriptor.ID, pluginGeneration: a.generation, topic: topic, sources: e.sources, priority: offer.Priority, expires: expires}) {
			return false, nil
		}
		if key != "" {
			s.queue.remember(key, now, expires)
		}
		a.offers = append(a.offers, now)
		return true, nil
	case "game.state":
		if s.since == nil || a.descriptor.Runtime.Role != "game" || s.game.provider != a.descriptor.ID {
			return nil, denied
		}
		state, err := decodePluginGame(raw)
		if err != nil || !s.brain.Safe(state.Character+state.Location+state.Line) || state.Context != nil && !s.brain.Safe(state.Context.SafeText()) {
			return nil, denied
		}
		if s.game.endpoint == "demo" {
			state.Demo = true
		} else if a.lastFetch.IsZero() || now.Sub(a.lastFetch) > 5*time.Second {
			return nil, denied
		}
		if state.Context != nil && state.Context.Demo() != state.Demo {
			return nil, denied
		}
		a.lastGame = now
		s.applyGame(state)
		return true, nil
	case "status":
		return object{"active": s.since != nil, "mode": s.mode, "playerReady": s.player != "", "gameDemo": s.game.state.Demo}, nil
	case "config":
		return a.descriptor.Config, nil
	case "kv.get":
		var p struct {
			Key string `json:"key"`
		}
		if decodePluginPayload(raw, &p) != nil {
			return nil, denied
		}
		return s.plugins.GetKV(a.descriptor.ID, p.Key), nil
	case "kv.set":
		var p struct {
			Key   string          `json:"key"`
			Value json.RawMessage `json:"value"`
		}
		if decodePluginPayload(raw, &p) != nil || now.Before(a.nextWrite) {
			return nil, denied
		}
		a.nextWrite = now.Add(time.Second)
		return true, s.plugins.PutKV(a.descriptor.ID, p.Key, p.Value)
	case "log":
		var p struct {
			Text string `json:"text"`
		}
		if decodePluginPayload(raw, &p) != nil || len(p.Text) > 256 || !s.brain.Safe(p.Text) || now.Before(a.nextLog) {
			return nil, denied
		}
		a.nextLog = now.Add(6 * time.Second)
		s.note("plugin", a.descriptor.ID+"："+brain.Normalize(p.Text), nil)
		return true, nil
	}
	return nil, denied
}
