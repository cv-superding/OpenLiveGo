package live

import (
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/cv-superding/OpenLiveGo/internal/brain"
	"github.com/cv-superding/OpenLiveGo/internal/game"
	"github.com/cv-superding/OpenLiveGo/internal/media"
	"github.com/cv-superding/OpenLiveGo/internal/music"
	"github.com/cv-superding/OpenLiveGo/internal/plugins"
)

func gameNarrationRequest(t *testing.T, s *Server, body string) (int, object) {
	t.Helper()
	r := httptest.NewRequest(http.MethodPost, "http://127.0.0.1:18888/api/game/narrate", strings.NewReader(body))
	r.Header.Set("Origin", "http://127.0.0.1:18888")
	r.Header.Set("Content-Type", "application/json")
	w := httptest.NewRecorder()
	s.ServeHTTP(w, r)
	var out object
	if err := json.Unmarshal(w.Body.Bytes(), &out); err != nil {
		t.Fatalf("non-JSON narration response (%d): %s", w.Code, w.Body.String())
	}
	return w.Code, out
}

// No worker, guest or plugin loop is started. Exercise production routes and
// worker stages synchronously; all provider requests use an in-memory transport.
func gameDiagnosticsServer(t *testing.T, m *plugins.Manager) (*Server, *pluginActor) {
	t.Helper()
	s, a := gameOfferServer(t, m)
	s.online, s.mode, s.voice = true, "dry-run", "tone"
	s.peers = map[string]*peer{"avatar": {id: "avatar", role: "avatar", ready: true, out: make(chan []byte, 128), cancel: func() {}}}
	s.music = music.New(t.TempDir(), false, .5, 1, 0)
	s.media = &media.Service{}
	s.client.Transport = gameTransport(func(w http.ResponseWriter, r *http.Request) {
		t.Errorf("unexpected provider request: %s", r.URL.Host)
		w.WriteHeader(http.StatusServiceUnavailable)
	})
	s.mux = s.routes()
	return s, a
}

func readGameDiagnostics(t *testing.T, s *Server) (object, string) {
	t.Helper()
	w := httptest.NewRecorder()
	s.ServeHTTP(w, httptest.NewRequest(http.MethodGet, "http://127.0.0.1:18888/api/status", nil))
	var status object
	if err := json.Unmarshal(w.Body.Bytes(), &status); err != nil || w.Code != http.StatusOK {
		t.Fatal(w.Code, w.Body.String(), err)
	}
	d, ok := status["game_diagnostics"].(map[string]any)
	if !ok {
		t.Fatal("missing diagnostics", status)
	}
	return d, w.Body.String()
}

func requireNarrationStage(t *testing.T, s *Server, stage, reason string) object {
	t.Helper()
	d, _ := readGameDiagnostics(t, s)
	n := d["narration"].(map[string]any)
	if n["stage"] != stage || n["reason"] != reason {
		t.Fatalf("narration = %v, want %s/%s", n, stage, reason)
	}
	return n
}

func TestGameDiagnosticsInactiveAndManualEntry(t *testing.T) {
	f := setup(t)
	status := f.json("/api/status", "")
	d, ok := status["game_diagnostics"].(map[string]any)
	if !ok {
		t.Fatalf("missing game_diagnostics: %v", status)
	}
	for key, want := range (object{"supported": true, "session_active": false, "online": false, "voice_online": false, "source_status": "inactive", "context_available": false, "can_narrate": false, "block_reason": "session_inactive", "observed_at_ms": float64(0), "expires_at_ms": float64(0)}) {
		if d[key] != want {
			t.Errorf("%s = %v, want %v", key, d[key], want)
		}
	}
	code, out := gameNarrationRequest(t, f.app, `{}`)
	if code != http.StatusConflict || out["ok"] != false || out["accepted"] != false || out["reason"] != "session_inactive" {
		t.Fatal(code, out)
	}
}

func TestGameDiagnosticsFreshnessAndReadOnlyProjection(t *testing.T) {
	m := installGameProviders(t, sandbox(t), "selected-game")
	for _, tc := range []struct {
		name, source, reason string
		available            bool
		change               func(*Server, *pluginActor)
	}{
		{"fresh", "fresh", "", true, func(*Server, *pluginActor) {}},
		{"inactive", "inactive", "session_inactive", false, func(s *Server, _ *pluginActor) { s.since = nil }},
		{"loading", "waiting", "runtime_loading", false, func(_ *Server, a *pluginActor) { a.status = "loading" }},
		{"failed", "disconnected", "runtime_failed", false, func(_ *Server, a *pluginActor) { a.status = "failed" }},
		{"waiting", "waiting", "context_unavailable", false, func(s *Server, _ *pluginActor) { s.game.state.Context = nil }},
		{"legacy basic state", "waiting", "context_unavailable", false, func(s *Server, a *pluginActor) { s.game.state.Context = nil; a.lastGame = time.Now() }},
		{"disconnected", "disconnected", "context_unavailable", false, func(s *Server, a *pluginActor) { s.game.state = game.State{}; a.lastGame = time.Now() }},
		{"stale", "stale", "context_stale", false, func(s *Server, _ *pluginActor) {
			s.game.state.Context = validPluginContext(time.Now().Add(-time.Minute))
		}},
		{"demo", "fresh", "", true, func(s *Server, _ *pluginActor) {
			s.game.state.Demo = true
			s.game.state.Context.Status, s.game.state.Context.Source = "demo", "demo"
		}},
		{"demo mismatch", "stale", "demo_mismatch", false, func(s *Server, _ *pluginActor) {
			s.game.state.Context.Status, s.game.state.Context.Source = "demo", "demo"
		}},
		{"non-game actor", "waiting", "permission_denied", false, func(_ *Server, a *pluginActor) { a.descriptor.Runtime.Role = "interaction" }},
	} {
		t.Run(tc.name, func(t *testing.T) {
			s, a := gameDiagnosticsServer(t, m)
			s.game.state.Line = "private-line-must-not-leak"
			a.diagnostic = "rawerror C:\\private\\config.env api_key=private"
			a.lastFetch = time.Now().Add(time.Hour)
			tc.change(s, a)
			for range 2 {
				d, raw := readGameDiagnostics(t, s)
				if d["source_status"] != tc.source || d["block_reason"] != tc.reason || d["context_available"] != tc.available || d["can_narrate"] != (tc.reason == "") || d["online"] != true || d["voice_online"] != false {
					t.Fatal(d)
				}
				if len(d) != 17 {
					t.Fatalf("unexpected diagnostic whitelist: %v", d)
				}
				for _, secret := range []string{"private-line", "rawerror", "config.env", `"context":`, `"game_context":`, "route_hint", "projected_at_ms", "api_key="} {
					if strings.Contains(raw, secret) {
						t.Fatalf("status leaked %q: %s", secret, raw)
					}
				}
				if tc.source == "fresh" || tc.source == "stale" {
					if d["observed_at_ms"] != float64(s.game.state.Context.ObservedAtMS) || d["expires_at_ms"] != float64(s.game.state.Context.ExpiresAtMS) {
						t.Fatal("timestamps were invented", d)
					}
				} else if d["observed_at_ms"] != float64(0) || d["expires_at_ms"] != float64(0) {
					t.Fatal("unproven collection time", d)
				}
			}
			if len(s.queue.jobs) != 0 || len(s.queue.seen) != 0 || len(a.offers) != 0 || len(a.events) != 0 {
				t.Fatal("status performed work")
			}
		})
	}
}

func TestGameNarrationGuardsAndSharedOfferLimits(t *testing.T) {
	m := installGameProviders(t, sandbox(t), "selected-game")
	for _, tc := range []struct {
		name, reason, body string
		change             func(*Server, *pluginActor)
	}{
		{"unconfirmed model", "online_confirmation_required", `{}`, func(*Server, *pluginActor) {}},
		{"explicitly unconfirmed", "online_confirmation_required", `{"confirm_online":false}`, func(*Server, *pluginActor) {}},
		{"no player", "player_unavailable", `{"confirm_online":true}`, func(s *Server, _ *pluginActor) { s.player = "" }},
		{"missing player", "player_unavailable", `{"confirm_online":true}`, func(s *Server, _ *pluginActor) { delete(s.peers, s.player) }},
		{"offline", "offline_mode", `{"confirm_online":true}`, func(s *Server, _ *pluginActor) { s.online = false }},
		{"no model", "model_unavailable", `{"confirm_online":true}`, func(s *Server, _ *pluginActor) {
			s.cfg.Env = map[string]string{}
			s.brain = brain.New(s.cfg, s.client, true)
		}},
		{"disabled rpm", "game_rate_disabled", `{"confirm_online":true}`, func(s *Server, _ *pluginActor) { s.cfg.Brain.GameRPM = 0 }},
		{"missing speak", "permission_denied", `{"confirm_online":true}`, func(_ *Server, a *pluginActor) { a.descriptor.Runtime.Capabilities = []string{"game"} }},
		{"offer budget", "offer_budget_exceeded", `{"confirm_online":true}`, func(_ *Server, a *pluginActor) {
			a.offers = make([]time.Time, 12)
			for i := range a.offers {
				a.offers[i] = time.Now()
			}
		}},
		{"play budget", "budget_exhausted", `{"confirm_online":true}`, func(s *Server, _ *pluginActor) { s.queue.max, s.queue.count = 1, 1 }},
		{"game quota", "game_rate_limited", `{"confirm_online":true}`, func(s *Server, _ *pluginActor) { s.cfg.Brain.GameRPM = 1; s.game.lines = []time.Time{time.Now()} }},
		{"full queue", "queue_full", `{"confirm_online":true}`, func(s *Server, _ *pluginActor) { s.cfg.Brain.Queue = 0 }},
	} {
		t.Run(tc.name, func(t *testing.T) {
			s, a := gameDiagnosticsServer(t, m)
			tc.change(s, a)
			code, out := gameNarrationRequest(t, s, tc.body)
			if code != http.StatusConflict || out["ok"] != false || out["accepted"] != false || out["reason"] != tc.reason {
				t.Fatal(code, out)
			}
			if len(s.queue.jobs) != 0 || s.queue.generating != nil || s.pending != nil {
				t.Fatal("guard enqueued or played work")
			}
			requireNarrationStage(t, s, "blocked", tc.reason)
		})
	}
	t.Run("manual and guest share throttle and dedup", func(t *testing.T) {
		s, a := gameDiagnosticsServer(t, m)
		code, out := gameNarrationRequest(t, s, `{"confirm_online":true}`)
		if code != 200 || out["ok"] != true || out["accepted"] != true || out["reason"] != "queued" || len(s.queue.jobs) != 1 {
			t.Fatal(code, out)
		}
		j := s.queue.jobs[0]
		if j.pluginID != "selected-game" || j.pluginGeneration != a.generation || j.topic.Kind != "game" || j.topic.GameContext != s.game.state.Context || j.gameNarrationID == 0 {
			t.Fatal("not bound to real game pipeline", j)
		}
		if requireNarrationStage(t, s, "queued", "queued")["text"] != nil {
			t.Fatal("candidate text published as model output")
		}
		if _, out = gameNarrationRequest(t, s, `{"confirm_online":true}`); out["reason"] != "offer_throttled" {
			t.Fatal(out)
		}
		if submitGameOffer(t, s, a) {
			t.Fatal("guest bypassed manual throttle")
		}
		a.nextOffer = time.Time{}
		if _, out = gameNarrationRequest(t, s, `{"confirm_online":true}`); out["reason"] != "duplicate_offer" || len(s.queue.jobs) != 1 {
			t.Fatal(out)
		}
	})
	t.Run("guest throttles manual", func(t *testing.T) {
		s, a := gameDiagnosticsServer(t, m)
		if !submitGameOffer(t, s, a) {
			t.Fatal("guest offer rejected")
		}
		if _, out := gameNarrationRequest(t, s, `{"confirm_online":true}`); out["reason"] != "offer_throttled" || len(s.queue.jobs) != 1 {
			t.Fatal(out)
		}
	})
}

func TestGameNarrationPipelineAndReceipts(t *testing.T) {
	m := installGameProviders(t, sandbox(t), "selected-game")
	for _, outcome := range []string{"played", "generation_failed", "tts_failed"} {
		t.Run(outcome, func(t *testing.T) {
			s, _ := gameDiagnosticsServer(t, m)
			calls := 0
			s.client.Transport = gameTransport(func(w http.ResponseWriter, r *http.Request) {
				calls++
				if strings.Contains(r.URL.Path, "chat/completions") {
					requireNarrationStage(t, s, "generating", "generating")
					if outcome == "generation_failed" {
						w.WriteHeader(503)
						io.WriteString(w, "rawerror C:\\private\\key.env")
						return
					}
					io.WriteString(w, `{"choices":[{"message":{"content":"{\"text\":\"沿地图继续探索。\",\"emotion\":\"neutral\"}"}}]}`)
					return
				}
				requireNarrationStage(t, s, "synthesizing", "synthesizing")
				w.WriteHeader(503)
				io.WriteString(w, "rawerror C:\\private\\tts.env")
			})
			if outcome == "tts_failed" {
				s.voice = "elevenlabs"
			}
			if _, out := gameNarrationRequest(t, s, `{"confirm_online":true}`); out["accepted"] != true {
				t.Fatal(out)
			}
			j, ok := s.take(time.Now())
			if !ok {
				t.Fatal("queued game job unavailable")
			}
			s.queue.generating = &j
			s.generate(&j)
			if outcome != "played" {
				requireNarrationStage(t, s, "failed", outcome)
				_, raw := readGameDiagnostics(t, s)
				if strings.Contains(raw, "rawerror") || strings.Contains(raw, ".env") || s.pending != nil {
					t.Fatal("failure leaked or played", raw)
				}
				return
			}
			n := requireNarrationStage(t, s, "waiting_player", "waiting_player")
			if n["text"] != "沿地图继续探索。" || calls != 1 || s.pending == nil {
				t.Fatal(n, calls)
			}
			play := s.pending
			s.receive(&peer{id: "intruder"}, object{"type": "speech_done", "id": play.id, "status": "ended"})
			s.receive(s.peers["avatar"], object{"type": "speech_done", "id": "old", "status": "ended"})
			requireNarrationStage(t, s, "waiting_player", "waiting_player")
			s.receive(s.peers["avatar"], object{"type": "audio_started", "id": play.id})
			requireNarrationStage(t, s, "playing", "playing")
			s.receive(s.peers["avatar"], object{"type": "speech_done", "id": play.id, "status": "ended"})
			requireNarrationStage(t, s, "played", "played")
			if s.pending != nil {
				t.Fatal("receipt did not release worker")
			}
			if err := s.stream(false); err != nil {
				t.Fatal(err)
			}
			requireNarrationStage(t, s, "idle", "")
		})
	}
}

func TestGameNarrationExpiryAndSourceChangeDiscardOldCallbacks(t *testing.T) {
	m := installGameProviders(t, sandbox(t), "selected-game")
	t.Run("queued context expires", func(t *testing.T) {
		s, _ := gameDiagnosticsServer(t, m)
		gameNarrationRequest(t, s, `{"confirm_online":true}`)
		if _, ok := s.take(time.UnixMilli(s.game.state.Context.ExpiresAtMS)); ok {
			t.Fatal("expired game job dispatched")
		}
		requireNarrationStage(t, s, "canceled", "context_stale")
	})
	t.Run("withdraw generation", func(t *testing.T) {
		s, _ := gameDiagnosticsServer(t, m)
		gameNarrationRequest(t, s, `{"confirm_online":true}`)
		j, ok := s.take(time.Now())
		if !ok {
			t.Fatal("queued job unavailable")
		}
		s.queue.generating = &j
		s.cancelJobs(func(job) bool { return true }, "deleted")
		requireNarrationStage(t, s, "canceled", "job_canceled")
		if s.queue.generating != nil {
			t.Fatal("generation still active")
		}
	})
	t.Run("clear retains reliable timestamps only", func(t *testing.T) {
		s, _ := gameDiagnosticsServer(t, m)
		state := s.game.state
		s.applyGame(state)
		s.applyGame(game.State{})
		d, _ := readGameDiagnostics(t, s)
		if d["source_status"] != "disconnected" || d["context_available"] != false || d["can_narrate"] != false || d["observed_at_ms"] != float64(state.Context.ObservedAtMS) || d["expires_at_ms"] != float64(state.Context.ExpiresAtMS) {
			t.Fatal(d)
		}
		if expired := s.gameDiagnostics(time.UnixMilli(state.Context.ExpiresAtMS)); expired["source_status"] != "stale" {
			t.Fatal(expired)
		}
	})
	t.Run("source reselected", func(t *testing.T) {
		s, _ := gameDiagnosticsServer(t, m)
		gameNarrationRequest(t, s, `{"confirm_online":true}`)
		old := s.queue.jobs[0]
		out := s.PluginControl(t.Context(), plugins.ControlRequest{Action: "game-source", ID: "selected-game", Endpoint: "demo"})
		if out["ok"] != true {
			t.Fatal(out)
		}
		s.gameNarrationStage(&old, "played", "played", "旧台词不能出现。")
		requireNarrationStage(t, s, "idle", "")
		d, _ := readGameDiagnostics(t, s)
		if d["context_available"] != false || d["source_status"] != "waiting" {
			t.Fatal(d)
		}
	})
}

func TestGameNarrationRejectsUntrustedInputBeforeState(t *testing.T) {
	f := setup(t)
	for _, body := range []string{
		``, `null`, `[]`, `true`, `{} {}`, `{"topic":"injected"}`, `{"text":"injected"}`, `{"context":{}}`, `{"provider":"other-game"}`, `{"action":"inject"}`,
		`{"confirm_online":null}`, `{"confirm_online":1}`, `{"confirm_online":"true"}`, `{"confirm_online":true,"confirm_online":false}`, `{"confirm_online":true,"extra":true}`, strings.Repeat(" ", 1025) + `{}`,
	} {
		t.Run(body[:min(len(body), 70)], func(t *testing.T) {
			code, out := gameNarrationRequest(t, f.app, body)
			if code != http.StatusBadRequest || out["ok"] != false || out["accepted"] != false || out["reason"] != "invalid_request" || out["error"] == "" {
				t.Fatal(code, out)
			}
		})
	}
}
