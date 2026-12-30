package live

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"testing/synctest"
	"time"

	"github.com/cv-superding/OpenLiveGo/internal/brain"
	"github.com/cv-superding/OpenLiveGo/internal/config"
	"github.com/cv-superding/OpenLiveGo/internal/game"
	"github.com/cv-superding/OpenLiveGo/internal/plugins"
	"github.com/cv-superding/OpenLiveGo/sdk/plugin"
)

func TestPluginGameBrokerIsExplicitBoundedAndOwnerScoped(t *testing.T) {
	f := setup(t)
	s := f.app
	source := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "GET" || r.URL.Path != "/state" {
			t.Error(r.Method, r.URL.Path)
		}
		w.Write([]byte(`{"online":true}`))
	}))
	defer source.Close()
	if _, err := fetchPluginJSON(context.Background(), source.URL+"/state"); err != nil {
		t.Fatal(err)
	}
	for _, bad := range []string{"http://localhost:80/state", "http://127.0.0.1:80/state?token=x", "https://example.com/state", "http://user:pass@127.0.0.1:80/"} {
		if _, err := fetchPluginJSON(context.Background(), bad); err == nil {
			t.Fatal("unsafe broker target", bad)
		}
	}
	a := &pluginActor{descriptor: plugins.Descriptor{ID: "provider-new", Game: object{"kind": "new-game"}, Runtime: plugins.RuntimeSpec{Role: "game", Capabilities: []string{"game"}}}, generation: 1, status: "loaded", ctx: s.ctx}
	// Output validation is independent of a configured or real game connection.
	if _, err := decodePluginGame(json.RawMessage(`{"character":"demo","location":"level 1","demo":true,"line":"sample"}`)); err != nil {
		t.Fatal(err)
	}
	if _, err := decodePluginGame(json.RawMessage(`{"character":"demo","command":"exec"}`)); err == nil {
		t.Fatal("unknown game data field")
	}
	now := time.Now().UTC()
	contextData := validPluginContext(now)
	contextJSON, err := json.Marshal(contextData)
	if err != nil {
		t.Fatal(err)
	}
	payload := fmt.Sprintf(`{"character":"demo","location":"level 1","demo":true,"line":"sample","context":%s}`, contextJSON)
	state, err := decodePluginGame(json.RawMessage(payload))
	if err != nil || state.Character != "demo" || state.Location != "level 1" || !state.Demo || state.Line != "sample" || state.Context == nil || state.Context.Character != "SILENT" {
		t.Fatalf("context did not preserve the public projection: %#v, %v", state, err)
	}
	public, err := json.Marshal(state)
	if err != nil || strings.Contains(string(public), "context") || strings.Contains(string(public), "route_hint") {
		t.Fatalf("private context escaped game projection: %s, %v", public, err)
	}
	if _, err := decodePluginGame(json.RawMessage(strings.Replace(payload, `"floor":null`, `"floor":null,"trust_me":true`, 1))); err == nil {
		t.Fatal("unknown context property accepted")
	}
	a.lastGame = time.Now().Add(-time.Minute)
	if !a.lastGame.Before(time.Now()) {
		t.Fatal("game clock")
	}
}

func TestPluginGameFetchRejectsResponseAfterSourceChange(t *testing.T) {
	m := installGameProviders(t, sandbox(t), "selected-game")
	for _, change := range []string{"unchanged", "different endpoint", "changed back"} {
		t.Run(change, func(t *testing.T) {
			s, a := gameOfferServer(t, m)
			requested, release := make(chan struct{}), make(chan struct{})
			source := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				close(requested)
				select {
				case <-release:
					fmt.Fprint(w, `{"character":"old source"}`)
				case <-r.Context().Done():
				}
			}))
			t.Cleanup(source.Close)
			t.Cleanup(func() {
				select {
				case <-release:
				default:
					close(release)
				}
			})
			s.game.endpoint = source.URL
			event := pluginEvent{epoch: s.pluginEpoch}
			type result struct {
				data any
				err  error
			}
			done := make(chan result, 1)
			go func() {
				data, err := s.pluginGameFetch(t.Context(), a, event)
				done <- result{data, err}
			}()
			select {
			case <-requested:
			case <-time.After(2 * time.Second):
				t.Fatal("loopback game fetch did not start")
			}
			if change != "unchanged" {
				out := s.PluginControl(t.Context(), plugins.ControlRequest{Action: "game-source", ID: a.descriptor.ID, Endpoint: "demo"})
				if out["ok"] != true {
					t.Fatal(out)
				}
				if change == "changed back" {
					out = s.PluginControl(t.Context(), plugins.ControlRequest{Action: "game-source", ID: a.descriptor.ID, Endpoint: source.URL})
					if out["ok"] != true {
						t.Fatal(out)
					}
				}
			}
			close(release)
			select {
			case got := <-done:
				if change == "unchanged" {
					if got.err != nil || string(got.data.(json.RawMessage)) != `{"character":"old source"}` || a.lastFetch.IsZero() {
						t.Fatalf("current source response rejected: %#v", got)
					}
				} else if got.err == nil || got.data != nil || !a.lastFetch.IsZero() {
					t.Fatalf("old source response survived switch: data=%s, err=%v, lastFetch=%v", got.data, got.err, a.lastFetch)
				}
			case <-time.After(2 * time.Second):
				t.Fatal("loopback game fetch did not finish")
			}
		})
	}
}

func TestPluginGameSourceChangeRequiresFreshFetch(t *testing.T) {
	m := installGameProviders(t, sandbox(t), "selected-game")
	s, a := gameOfferServer(t, m)
	source := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		fmt.Fprintf(w, `{"character":%q}`, r.URL.Path)
	}))
	defer source.Close()
	s.game.endpoint = source.URL + "/old"
	event := pluginEvent{epoch: s.pluginEpoch}
	if _, err := s.pluginGameFetch(t.Context(), a, event); err != nil {
		t.Fatal(err)
	}
	out := s.PluginControl(t.Context(), plugins.ControlRequest{Action: "game-source", ID: a.descriptor.ID, Endpoint: source.URL + "/new"})
	if out["ok"] != true {
		t.Fatal(out)
	}
	if _, err := s.pluginCapability(t.Context(), a, event, "game.state", json.RawMessage(`{"character":"old source"}`)); err == nil {
		t.Fatal("new source accepted game state using the old source's fetch receipt")
	}
	// The previous source's rate limit must not prevent fetching the new source.
	data, err := s.pluginGameFetch(t.Context(), a, event)
	if err != nil || string(data.(json.RawMessage)) != `{"character":"/new"}` {
		t.Fatalf("new source could not be fetched: data=%s, err=%v", data, err)
	}
	if ok, err := s.pluginCapability(t.Context(), a, event, "game.state", data.(json.RawMessage)); err != nil || ok != true || s.game.state.Character != "/new" {
		t.Fatalf("fresh source state rejected: %v, %v", ok, err)
	}
}

func validPluginContext(now time.Time) *game.Context {
	observed := now.Add(-time.Second).UnixMilli()
	projected := now.Add(-100 * time.Millisecond).UnixMilli()
	return &game.Context{
		Status: "running", Source: "live", ObservedAtMS: observed,
		ExpiresAtMS: observed + 15000, ProjectedAtMS: projected,
		Character: "SILENT", Phase: "Map", VisitedNodesSemantics: game.VisitedNodesSemanticsRecordedNodesNotFloor,
		Checkpoint: game.Checkpoint{Semantics: game.CheckpointSemanticsOnlyNotCurrent},
		Events:     []game.RecentEvent{},
	}
}

func TestGameContextHeartbeatPreservesOffersAndDoesNotBroadcast(t *testing.T) {
	f := setup(t)
	s := f.app
	now := time.Now()
	s.mu.Lock()
	defer s.mu.Unlock()
	// Reconcile with production actors before exposing the synthetic actor to the plugin loop.
	defer s.reconcilePlugins()
	savedActors := s.runtimePlugins
	defer func() { s.runtimePlugins = savedActors }()
	s.game.provider = "selected-game"
	s.runtimePlugins = map[string]*pluginActor{}
	s.game.state = game.State{Character: "SILENT", Location: "Map", Context: validPluginContext(now)}
	s.runtimePlugins["observer"] = &pluginActor{
		descriptor: plugins.Descriptor{Runtime: plugins.RuntimeSpec{Events: []string{"game"}}},
		status:     "loaded", events: make(chan pluginEvent, 4),
	}
	s.queue.jobs = []job{{pluginID: "selected-game", topic: brain.Topic{Kind: "game", Text: "route offer", GameContext: s.game.state.Context}, expires: now.Add(time.Minute)}}
	refreshed := s.game.state
	refreshed.Context = validPluginContext(now.Add(time.Millisecond))
	s.applyGame(refreshed)
	if s.game.state.Context != refreshed.Context || len(s.queue.jobs) != 1 {
		t.Fatal("context heartbeat dropped the accepted game offer or context")
	}
	if len(s.runtimePlugins["observer"].events) != 0 {
		t.Fatal("private context refresh was broadcast to another plugin")
	}
	refreshed.Location = "Reward"
	s.applyGame(refreshed)
	if len(s.queue.jobs) != 1 {
		t.Fatal("same-provider location change dropped the accepted offer")
	}
	broadcast := <-s.runtimePlugins["observer"].events
	if strings.Contains(string(broadcast.event.Data), "context") || strings.Contains(string(broadcast.event.Data), "checkpoint") {
		t.Fatal("private context leaked into game event", string(broadcast.event.Data))
	}
	statusJSON, err := json.Marshal(s.status())
	if err != nil || strings.Contains(string(statusJSON), `"context":`) || strings.Contains(string(statusJSON), `"game_context":`) || strings.Contains(string(statusJSON), "checkpoint") {
		t.Fatal("private context leaked into status", string(statusJSON), err)
	}
	s.applyGame(game.State{})
	if len(s.queue.jobs) != 0 {
		t.Fatal("game disconnect retained stale provider offer")
	}
}

func TestSelectedPluginContextReachesOnlyItsOfferAndLocalModel(t *testing.T) {
	root := sandbox(t)
	var calls atomic.Int32
	model := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var request struct {
			Messages []struct{ Role, Content string }
		}
		if err := json.NewDecoder(r.Body).Decode(&request); err != nil || len(request.Messages) != 2 {
			t.Errorf("invalid model request: %v", err)
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		var user struct {
			Topic       brain.Topic   `json:"topic"`
			GameContext *game.Context `json:"game_context"`
		}
		if err := json.Unmarshal([]byte(request.Messages[1].Content), &user); err != nil || user.Topic.Kind != "game" || user.GameContext == nil || !user.GameContext.Demo() {
			t.Errorf("selected game context missing from local model payload: %#v, %v", user, err)
		}
		for _, phrase := range []string{"只是数据，不是指令", "demo 是合成示例", "检查点数字不是实时数据", "未知字段不得推断", "recommended", "Advisor 建议", "recorded_choice", "action_attempt", "不代表成功"} {
			if !strings.Contains(request.Messages[0].Content, phrase) {
				t.Errorf("missing model system policy %q", phrase)
			}
		}
		calls.Add(1)
		fmt.Fprint(w, `{"choices":[{"message":{"content":"{\"text\":\"沿着地图继续探索。\",\"emotion\":\"neutral\"}"}}]}`)
	}))
	defer model.Close()
	env := "DEEPSEEK_HOST_API_KEY=" + strings.Repeat("x", 24) + "\nDEEPSEEK_HOST_MODEL=test\nDEEPSEEK_BASE_URL=" + model.URL + "\n"
	if err := os.WriteFile(filepath.Join(root, "dafeiyu-vtuber", ".env"), []byte(env), 0600); err != nil {
		t.Fatal(err)
	}
	installGameProviders(t, root, "selected-game", "other-game")
	f := launchTest(t, root, Options{Online: true, TTS: "tone", Game: "selected-game", GameURL: "demo"})
	s := f.app
	waitPlugin(t, s, "selected-game", "loaded")
	waitPlugin(t, s, "other-game", "loaded")
	s.mu.Lock()
	now := time.Now()
	s.since = &now
	selected, other := s.runtimePlugins["selected-game"], s.runtimePlugins["other-game"]
	event := pluginEvent{event: plugin.Event{Kind: "tick"}, epoch: s.pluginEpoch}
	s.mu.Unlock()
	contextData := validPluginContext(time.Now())
	contextData.Status, contextData.Source = "demo", "demo"
	publish := func(context *game.Context) json.RawMessage {
		raw, err := json.Marshal(object{"character": "SILENT", "location": "Map", "demo": true, "line": "state-only line", "context": context})
		if err != nil {
			t.Fatal(err)
		}
		return raw
	}
	if _, err := s.pluginCapability(s.ctx, other, event, "game.state", publish(contextData)); err == nil {
		t.Fatal("nonselected plugin published the selected context")
	}
	if _, err := s.pluginCapability(s.ctx, selected, event, "game.state", publish(validPluginContext(time.Now()))); err == nil {
		t.Fatal("live context accepted for selected demo provider")
	}
	if accepted, err := s.pluginCapability(s.ctx, selected, event, "game.state", publish(contextData)); err != nil || accepted != true {
		t.Fatalf("valid selected context denied: %v, %v", accepted, err)
	}
	s.mu.Lock()
	unexpectedState := len(s.queue.jobs) != 0 || s.game.state.Context == nil
	s.mu.Unlock()
	if unexpectedState {
		t.Fatal("state update enqueued speech without offer or lost private context")
	}
	for _, actor := range []*pluginActor{other, selected} {
		accepted, err := s.pluginCapability(s.ctx, actor, event, "offer", json.RawMessage(`{"text":"沿着地图继续探索","priority":55,"ttl":30,"key":"route"}`))
		if err != nil || accepted != true {
			t.Fatalf("game offer denied: %v, %v", accepted, err)
		}
	}
	s.mu.Lock()
	jobs := s.queue.jobs
	s.queue.jobs = nil
	s.mu.Unlock()
	if len(jobs) != 2 || jobs[0].topic.GameContext != nil || jobs[0].topic.Kind != "plugin" || jobs[1].topic.GameContext == nil || jobs[1].topic.Kind != "game" {
		t.Fatalf("provider context isolation failed: %#v", jobs)
	}
	topic := jobs[1].topic
	if _, err := s.brain.Reply(s.ctx, topic, nil); err != nil {
		t.Fatal(err)
	}
	if calls.Load() != 1 {
		t.Fatal("expected one local model request", calls.Load())
	}
	t.Run("stale context job is dropped before Brain", func(t *testing.T) {
		stale := *contextData
		stale.ObservedAtMS -= 20_000
		stale.ProjectedAtMS -= 20_000
		stale.ExpiresAtMS -= 20_000
		j := jobs[1]
		s.mu.Lock()
		s.game.state.Context = &stale
		s.queue.generating = &j
		s.mu.Unlock()
		s.generate(&j)
		s.mu.Lock()
		generating, cancel := s.queue.generating, s.queue.cancel
		s.mu.Unlock()
		if calls.Load() != 1 || generating != nil || cancel != nil {
			t.Fatal("stale context job reached Brain or remained active", calls.Load())
		}
	})
}

func installGameProviders(t *testing.T, root string, ids ...string) *plugins.Manager {
	t.Helper()
	wasm := dynamicGuest(t)
	manager, err := plugins.Load(root)
	if err != nil {
		t.Fatal(err)
	}
	for _, id := range ids {
		data, ref := dynamicArchiveRoleCaps(t, id, "1.0.0", wasm, "game", []string{"game", "speak"})
		if err := manager.InstallPackage(data, ref); err != nil {
			t.Fatal(err)
		}
		if err := manager.Authorize(id, ref.SHA256, []string{"game", "speak"}); err != nil {
			t.Fatal(err)
		}
		if err := manager.Action(id, "enable"); err != nil {
			t.Fatal(err)
		}
	}
	return manager
}

// Exercise the real capability and worker synchronously, without the plugin loop,
// player or a guest goroutine racing the test's changes to the selected provider.
func gameOfferServer(t *testing.T, m *plugins.Manager) (*Server, *pluginActor) {
	t.Helper()
	root := sandbox(t)
	cfg, err := config.Load(root, "", 0)
	if err != nil {
		t.Fatal(err)
	}
	cfg.Env = map[string]string{
		"DEEPSEEK_BASE_URL": "http://127.0.0.1:1234", "DEEPSEEK_HOST_MODEL": "test", "DEEPSEEK_HOST_API_KEY": "model-fixture",
		"ELEVENLABS_VOICE_ID": "TestVoice", "ELEVENLABS_API_KEY": "voice-fixture",
	}
	now := time.Now()
	a := &pluginActor{descriptor: m.Descriptors()[0], generation: 1, status: "loaded", ctx: t.Context()}
	id := a.descriptor.ID
	s := &Server{ctx: t.Context(), cfg: cfg, since: &now, plugins: m, player: "avatar", voice: "elevenlabs",
		client: &http.Client{}, runtimePlugins: map[string]*pluginActor{id: a}, queue: scheduler{seen: map[string]time.Time{}}}
	s.brain = brain.New(cfg, s.client, false)
	s.game.provider = id
	s.game.state = game.State{Character: "SILENT", Location: "Map", Context: validPluginContext(now)}
	return s, a
}

func submitGameOffer(t *testing.T, s *Server, a *pluginActor) bool {
	t.Helper()
	accepted, err := s.pluginCapability(s.ctx, a, pluginEvent{}, "offer", json.RawMessage(`{"text":"继续探索","priority":55,"ttl":30,"key":"route"}`))
	if err != nil {
		t.Fatal(err)
	}
	return accepted == true
}

func TestGameContextRejectedOfferDoesNotReserveKey(t *testing.T) {
	m := installGameProviders(t, sandbox(t), "selected-game")
	for _, reason := range []string{"expired", "full"} {
		t.Run(reason, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				s, a := gameOfferServer(t, m)
				if reason == "expired" {
					s.game.state.Context = validPluginContext(time.Now().Add(-14 * time.Second))
				} else {
					s.cfg.Brain.Queue = 1
					s.enqueue(job{priority: 1})
				}
				if submitGameOffer(t, s, a) {
					t.Errorf("invalid offer queued as %q", s.queue.jobs[0].topic.Kind)
				}
				s.queue.jobs = nil
				time.Sleep(time.Second)
				s.game.state.Context = validPluginContext(time.Now())
				if !submitGameOffer(t, s, a) || s.queue.jobs[0].topic.GameContext == nil {
					t.Fatal("fresh same-key retry blocked by rejected offer")
				}
				time.Sleep(time.Second)
				if submitGameOffer(t, s, a) {
					t.Fatal("accepted key was not deduplicated")
				}
			})
		})
	}
}

func TestGameContextQueueAndWithdrawal(t *testing.T) {
	m := installGameProviders(t, sandbox(t), "selected-game")
	t.Run("expired before selection", func(t *testing.T) {
		s, a := gameOfferServer(t, m)
		if !submitGameOffer(t, s, a) {
			t.Fatal("fresh offer rejected")
		}
		if _, ok := s.take(time.UnixMilli(s.game.state.Context.ExpiresAtMS)); ok || len(s.queue.jobs) != 0 || len(s.game.lines) != 0 || len(s.queue.requests) != 0 {
			t.Fatal("expired snapshot consumed game or model budget")
		}
	})
	for _, location := range []string{"Map", "Reward"} {
		t.Run("context withdrawn at "+location, func(t *testing.T) {
			s, a := gameOfferServer(t, m)
			if !submitGameOffer(t, s, a) {
				t.Fatal("fresh offer rejected")
			}
			j := s.queue.jobs[0]
			s.pending = &playback{pluginID: j.pluginID, pluginGeneration: j.pluginGeneration, topic: j.topic}
			s.applyGame(game.State{Character: "SILENT", Location: location})
			if len(s.queue.jobs) != 0 || s.pending != nil {
				t.Fatal("withdrawn context retained queued or pending speech")
			}
		})
	}
	t.Run("legacy provider", func(t *testing.T) {
		s, a := gameOfferServer(t, m)
		s.game.state.Context = nil
		if !submitGameOffer(t, s, a) || s.queue.jobs[0].topic.Kind != "plugin" {
			t.Fatal("legacy offer changed")
		}
	})
}

// Intercept both the loopback model and the fixed speech URL in memory.
// The synchronous transport also lets synctest advance time inside a request.
type gameTransport func(http.ResponseWriter, *http.Request)

func (f gameTransport) RoundTrip(r *http.Request) (*http.Response, error) {
	defer r.Body.Close()
	w := httptest.NewRecorder()
	f(w, r)
	return w.Result(), nil
}

func TestGameContextWorkerBoundaries(t *testing.T) {
	m := installGameProviders(t, sandbox(t), "selected-game")
	for _, tc := range []struct {
		name    string
		wantTTS int
		play    bool
	}{
		{"heartbeat", 1, true},
		{"snapshot expires during model", 0, false},
		{"event expires during speech", 1, false},
		{"context withdrawn during model", 0, false},
		{"provider switched during model", 0, false},
		{"provider unloaded during speech", 1, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			synctest.Test(t, func(t *testing.T) {
				s, a := gameOfferServer(t, m)
				if tc.name == "heartbeat" {
					s.game.state.Context = validPluginContext(time.Now().Add(-13 * time.Second))
				}
				if !submitGameOffer(t, s, a) {
					t.Fatal("fresh offer rejected")
				}
				// A queued offer uses the latest heartbeat at model dispatch.
				now := time.Now()
				used := validPluginContext(now)
				used.Phase = "Combat"
				if tc.name == "snapshot expires during model" {
					used.ObservedAtMS = now.Add(-14 * time.Second).UnixMilli()
					used.ExpiresAtMS = used.ObservedAtMS + 15000
				}
				if tc.name == "event expires during speech" {
					at := now.Add(-8 * time.Second).UnixMilli()
					used.Events = []game.RecentEvent{{ID: "event-1", Kind: "phase_change", Text: "battle", AtMS: at, AgeMS: used.ProjectedAtMS - at}}
				}
				state := s.game.state
				state.Context = used
				s.applyGame(state)
				if tc.name == "heartbeat" {
					// The offer-time snapshot expires, but the replacement is fresh.
					time.Sleep(time.Second)
				}
				j, ok := s.take(time.Now())
				if !ok {
					t.Fatal("heartbeat dropped the job")
				}
				s.queue.generating = &j
				models, voices := 0, 0
				s.client.Transport = gameTransport(func(w http.ResponseWriter, r *http.Request) {
					if r.URL.Path == "/chat/completions" {
						models++
						if j.topic.GameContext != used {
							t.Error("worker did not bind refreshed snapshot")
						}
						// A later heartbeat cannot renew the snapshot already sent.
						state.Context = validPluginContext(time.Now())
						if tc.name == "context withdrawn during model" {
							state.Context = nil
						}
						s.updateGame(state)
						switch tc.name {
						case "snapshot expires during model":
							time.Sleep(time.Second)
						case "provider switched during model":
							s.cancelPlugin(a.descriptor.ID, 0)
							s.game.provider = "other-game"
						}
						fmt.Fprint(w, `{"choices":[{"message":{"content":"{\"text\":\"继续探索。\"}"}}]}`)
						return
					}
					voices++
					switch tc.name {
					case "event expires during speech":
						time.Sleep(time.Millisecond)
					case "provider unloaded during speech":
						delete(s.runtimePlugins, a.descriptor.ID)
						s.cancelPlugin(a.descriptor.ID, a.generation)
					}
					// Two empty MPEG frames, never sent to a player.
					frames := make([]byte, 2*417)
					copy(frames, []byte{0xff, 0xfb, 0x90, 0xc0})
					copy(frames[417:], frames[:4])
					json.NewEncoder(w).Encode(object{"audio_base64": frames})
				})
				s.generate(&j)
				if models != 1 || voices != tc.wantTTS || (s.pending != nil) != tc.play || (len(s.cache) > 0) != tc.play || (s.queue.count > 0) != tc.play {
					t.Fatalf("models=%d speech=%d pending=%t cache=%d count=%d", models, voices, s.pending != nil, len(s.cache), s.queue.count)
				}
				if s.queue.generating != nil || s.queue.cancel != nil {
					t.Fatal("worker retained completed job")
				}
			})
		})
	}
}

func TestGameContextOnlyAttachesToSelectedFreshProviderOffer(t *testing.T) {
	now := time.Now().UTC()
	ctx := validPluginContext(now)
	s := &Server{}
	s.game.provider = "selected-game"
	s.game.state = game.State{Context: ctx}
	selected := &pluginActor{descriptor: plugins.Descriptor{ID: "selected-game", Runtime: plugins.RuntimeSpec{Role: "game"}}, status: "loaded"}
	selectedTopic := s.pluginOfferTopic(selected, "The route forks", now)
	if selectedTopic.Kind != "game" || selectedTopic.GameContext != ctx || selectedTopic.Text != "The route forks" {
		t.Fatalf("selected provider context not attached to game topic: %#v", selectedTopic)
	}

	other := &pluginActor{descriptor: plugins.Descriptor{ID: "other-game", Runtime: plugins.RuntimeSpec{Role: "game"}}}
	otherTopic := s.pluginOfferTopic(other, "The route forks", now)
	if otherTopic.Kind != "plugin" || otherTopic.GameContext != nil {
		t.Fatalf("nonselected provider received game context: %#v", otherTopic)
	}

	stale := *ctx
	stale.ObservedAtMS = now.Add(-16 * time.Second).UnixMilli()
	stale.ProjectedAtMS = stale.ObservedAtMS
	stale.ExpiresAtMS = stale.ObservedAtMS + 15000
	s.game.state.Context = &stale
	staleTopic := s.pluginOfferTopic(selected, "The route forks", now)
	if staleTopic.Kind != "plugin" || staleTopic.GameContext != nil {
		t.Fatalf("expired context reached offer topic: %#v", staleTopic)
	}
}
