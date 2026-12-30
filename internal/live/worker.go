package live

import (
	"context"
	"errors"
	"maps"
	"slices"
	"time"

	"github.com/cv-superding/OpenLiveGo/internal/brain"
	"github.com/cv-superding/OpenLiveGo/internal/speech"
	"github.com/cv-superding/OpenLiveGo/internal/winvoice"
)

type clip struct {
	name    string
	data    []byte
	expires time.Time
}

func (s *Server) prune(now time.Time) {
	limits := s.cfg.Audio
	for len(s.cache) > 0 {
		oldest := s.cache[0]
		if len(s.cache) <= limits.MaxFiles && s.cacheBytes <= limits.MaxBytes && now.Before(oldest.expires) {
			break
		}
		s.cacheBytes -= len(oldest.data)
		s.cache[0] = clip{}
		s.cache = s.cache[1:]
	}
}
func (s *Server) run() {
	tick := time.NewTicker(200 * time.Millisecond)
	defer tick.Stop()
	for {
		select {
		case <-s.ctx.Done():
			return
		case <-s.wake:
		case <-tick.C:
		}
		now := time.Now()
		s.mu.Lock()
		s.music.Tick()
		s.prune(now)
		if play := s.pending; play != nil && !now.Before(play.deadline) {
			s.finish("timeout")
		}
		j, ok := s.take(time.Now())
		if ok {
			s.queue.generating = &j
		}
		s.mu.Unlock()
		if ok {
			s.generate(&j)
		}
	}
}
func (s *Server) synthesize(ctx context.Context, text string) (speech.Audio, error) {
	limit := s.cfg.Audio.MaxSeconds
	if s.voice == "windows" {
		return winvoice.Synthesize(ctx, text, limit)
	}
	env := maps.Clone(s.cfg.Env)
	env["TTS_PROVIDER"] = s.voice
	return speech.Synthesize(ctx, s.client, env, text, s.voice == "tone", limit)
}

// Under mu, queued offers follow the selected provider's latest heartbeat.
func (s *Server) gameJobCurrent(j *job, now time.Time) bool {
	if j.topic.GameContext == nil {
		return true
	}
	provider := s.runtimePlugins[j.pluginID]
	current := s.game.state.Context
	return j.pluginID != "" && j.pluginID == s.game.provider && provider != nil && provider.status == "loaded" &&
		provider.generation == j.pluginGeneration && s.actorCurrent(provider) && provider.descriptor.Runtime.Role == "game" &&
		current != nil && current.Demo() == s.game.state.Demo && current.Validate(now) == nil
}

// Once dispatched, a heartbeat cannot renew the snapshot sent to the model.
func (s *Server) generationCurrent(j *job) bool {
	if s.queue.generating != j {
		return false
	}
	if used := j.topic.GameContext; used != nil {
		now := time.Now()
		if !s.gameJobCurrent(j, now) || used != s.game.state.Context && used.Validate(now) != nil {
			s.cancelGeneration("stale")
			return false
		}
	}
	return true
}

func (s *Server) generate(j *job) {
	ctx, cancel := context.WithDeadline(s.ctx, j.expires)
	defer cancel()
	s.mu.Lock()
	if s.queue.generating != j {
		s.mu.Unlock()
		return
	}
	s.queue.cancel = cancel
	if s.plugins != nil {
		j.topic.Persona = s.plugins.Persona()
	}
	if !s.gameJobCurrent(j, time.Now()) {
		s.cancelGeneration("stale")
		s.mu.Unlock()
		return
	}
	if j.topic.GameContext != nil {
		j.topic.GameContext = s.game.state.Context
	}
	s.gameNarrationStage(j, "generating", "generating", "")
	history := slices.Clone(s.dialogue)
	s.mu.Unlock()
	failureReason := "generation_failed"
	line, err := s.brain.Reply(ctx, j.topic, history)
	var audio speech.Audio
	if err == nil {
		s.mu.Lock()
		if !s.generationCurrent(j) {
			s.mu.Unlock()
			return
		}
		valid := s.player != ""
		if valid {
			s.gameNarrationStage(j, "synthesizing", "synthesizing", line.Text)
		}
		if valid && j.gate != nil && j.gate.overlap {
			j.gate.arm()
		}
		s.mu.Unlock()
		if valid {
			failureReason = "tts_failed"
			audio, err = s.synthesize(ctx, line.Text)
		} else {
			failureReason = "player_unavailable"
			err = errors.New("播放端已断开")
		}
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if !s.generationCurrent(j) {
		return
	}
	s.queue.generating = nil
	s.queue.cancel = nil
	defer func() {
		if s.pending == nil {
			j.gate.resolve("skipped")
		}
	}()
	if s.ctx.Err() != nil {
		s.gameNarrationStage(j, "canceled", "job_canceled", "")
		return
	}
	if ctx.Err() != nil {
		if j.gameNarrationID != 0 {
			s.gameNarrationStage(j, "canceled", "job_expired", "")
			return
		}
		err = errors.New("话题已过期")
	}
	if j.gate != nil && j.gate.expired() {
		s.gameNarrationStage(j, "canceled", "job_expired", "")
		j.gate.resolve("expired")
		return
	}
	if err != nil {
		stage := "failed"
		if failureReason == "player_unavailable" {
			stage = "blocked"
		}
		s.gameNarrationStage(j, stage, failureReason, "")
		j.gate.resolve("error")
		if j.gameNarrationID != 0 {
			s.note("error", "游戏解说未完成，请查看游戏联动面板。", nil)
		} else {
			s.note("error", err.Error(), nil)
		}
		return
	}
	if s.player == "" {
		s.gameNarrationStage(j, "blocked", "player_unavailable", "")
		return
	}
	if len(audio.Data) == 0 || len(audio.Data) > s.cfg.Audio.MaxBytes {
		s.gameNarrationStage(j, "failed", "tts_failed", "")
		s.note("error", "合成音频为空或超过缓存上限", nil)
		return
	}
	s.play(j, line, audio)
}
func (s *Server) play(j *job, line brain.Line, audio speech.Audio) {
	token := id()
	name := token + audio.Ext
	timeout := audio.Duration + s.cfg.Audio.Grace
	now := time.Now()
	keep := max(seconds(timeout), time.Duration(s.cfg.Audio.Retention)*time.Second)
	s.cache = append(s.cache, clip{name, audio.Data, now.Add(keep)})
	s.cacheBytes += len(audio.Data)
	s.prune(now)
	play := &playback{
		pluginID: j.pluginID, pluginGeneration: j.pluginGeneration, gameNarrationID: j.gameNarrationID,
		id: token, owner: s.player, text: line.Text, emotion: line.Emotion,
		topic: j.topic, sources: append([]string{}, j.sources...), gate: j.gate,
		deadline: now.Add(seconds(timeout)),
	}
	s.pending = play
	s.gameNarrationStage(j, "waiting_player", "waiting_player", "")
	s.queue.count++
	if s.queue.max > 0 && s.queue.count >= s.queue.max {
		s.cancelJobs(func(job) bool { return true }, "skipped")
	}
	s.broadcast("status", s.status())
	s.broadcast("emotion", object{"emotion": line.Emotion, "speech_id": token})
	s.broadcast("speech", object{"id": token, "player_id": play.owner, "text": line.Text, "emotion": line.Emotion, "audio_url": "/audio/" + name, "duration_s": audio.Duration, "timeout_s": timeout, "visemes": audio.Visemes, "source_ids": play.sources, "topic_kind": play.topic.Kind})
}
