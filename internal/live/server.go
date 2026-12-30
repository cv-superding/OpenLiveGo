// Package live coordinates the single speech worker and the OBS browser sources.
package live

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"fmt"
	"maps"
	"net/http"
	"os"
	"path/filepath"
	"runtime"
	"slices"
	"strings"
	"sync"
	"time"

	"github.com/cv-superding/OpenLiveGo/internal/brain"
	"github.com/cv-superding/OpenLiveGo/internal/config"
	"github.com/cv-superding/OpenLiveGo/internal/media"
	"github.com/cv-superding/OpenLiveGo/internal/memory"
	"github.com/cv-superding/OpenLiveGo/internal/music"
	"github.com/cv-superding/OpenLiveGo/internal/platform"
	"github.com/cv-superding/OpenLiveGo/internal/plugins"
	"github.com/cv-superding/OpenLiveGo/sdk/plugin"
)

type object = map[string]any

type Options struct {
	Memory           bool
	PaidMedia        bool
	AllowUpdateCheck bool
	Online           bool // dry run with real providers, never start a platform connection implicitly
	TTS              string
	MaxSpeeches      int
	Platform, Bridge string
	Game, GameURL    string
}

type Server struct {
	cfg         *config.Config
	ctx         context.Context
	stop        context.CancelFunc
	wg          sync.WaitGroup
	client      *http.Client
	brain       *brain.Brain
	media       *media.Service
	mode, voice string
	online      bool // Actual model mode selected at construction; diagnostics never toggles it.
	mux         *http.ServeMux
	releaseTag  func(context.Context) (string, error)

	// Serialize in-memory state and outbound event order. Network requests, socket
	// writes and synthesis run without the lock. Only the worker calls brain.Reply.
	mu                          sync.Mutex
	source, bridge              string
	game                        gameSession
	memory                      *memory.Store
	plugins                     *plugins.Manager
	runtimePlugins              map[string]*pluginActor
	pluginSequence, pluginEpoch uint64
	nextPluginTick              time.Time
	demoPlugin                  string
	peers                       map[string]*peer
	sequence                    uint64
	player                      string
	pending                     *playback
	history, activity           []object
	dialogue                    []brain.Turn // Only confirmed playback from the current session.
	since                       *time.Time
	music                       *music.Player
	queue                       scheduler
	wake                        chan struct{}
	cache                       []clip
	cacheBytes                  int
}

func New(c *config.Config, opt Options) (*Server, error) {
	client := c.Client()
	model := brain.New(c, client, !opt.Online)
	if !model.Ready() {
		return nil, errors.New("彩排需要可用模型，请检查 dafeiyu-vtuber/.env 中的 DEEPSEEK 配置")
	}
	if opt.MaxSpeeches < 0 {
		return nil, errors.New("max-speeches 不能为负数")
	}
	if info, err := os.Stat(filepath.Join(c.Dir, "overlay", "avatar", "index.html")); err != nil || !info.Mode().IsRegular() {
		return nil, errors.New("未找到形象叠层，请用 -root 指向 OpenLive 根目录")
	}
	mode, voice := "offline", strings.ToLower(opt.TTS)
	if opt.Online {
		mode = "dry-run"
		if voice == "" {
			voice = strings.ToLower(c.Env["TTS_PROVIDER"])
			if voice == "" {
				voice = "elevenlabs"
			}
		}
	} else if voice == "" {
		voice = "tone"
	}
	switch voice {
	case "windows":
		if runtime.GOOS != "windows" {
			return nil, errors.New("Windows 语音仅在 Windows 上可用")
		}
	case "edge":
		if !opt.Online {
			return nil, errors.New("离线模式禁止调用在线语音服务")
		}
	case "elevenlabs":
		if !opt.Online {
			return nil, errors.New("离线模式禁止调用在线语音服务")
		}
		if c.Env["ELEVENLABS_API_KEY"] == "" || c.Env["ELEVENLABS_VOICE_ID"] == "" {
			return nil, errors.New("请设置 ElevenLabs 密钥和音色 ID")
		}
	case "tone":
	default:
		return nil, errors.New("不支持该语音引擎，请通过 -tts 选择 tone、windows、edge 或 elevenlabs")
	}
	ctx, cancel := context.WithCancel(context.Background())
	s := &Server{cfg: c, client: client, ctx: ctx, stop: cancel, brain: model, mode: mode, voice: voice, online: opt.Online, peers: map[string]*peer{}, wake: make(chan struct{}, 1)}
	if opt.AllowUpdateCheck {
		s.releaseTag = githubRelease
	}
	s.queue = scheduler{max: opt.MaxSpeeches, seen: map[string]time.Time{}}
	m := c.Music
	s.music = music.New(filepath.Join(c.Dir, m.Dir), m.Enabled, m.Volume, m.MaxQueue, seconds(m.UserGap))
	s.music.Send = s.send
	s.music.Announce = func(text, key string, priority int, ttl time.Duration) {
		if s.brain.Safe(text) {
			s.enqueue(job{topic: brain.Topic{Kind: "music", Text: text}, priority: priority, expires: time.Now().Add(ttl)})
		}
	}
	s.media = media.New(filepath.Join(c.Dir, "overlay", "media"), c.Env, client, opt.Online && opt.PaidMedia, func(kind string, fields object) {
		s.mu.Lock()
		defer s.mu.Unlock()
		if s.ctx.Err() == nil {
			s.broadcast(kind, fields)
		}
	})
	s.media.AllowPrompt = s.brain.Safe
	if opt.PaidMedia && !s.media.Enabled() {
		cancel()
		return nil, errors.New("付费素材需要 -dry-run 和有效的 Agnes 配置")
	}
	// A damaged plugin record disables extensions, not the host.
	s.plugins, _ = plugins.Load(filepath.Dir(c.Dir))
	if err := s.prepareGame(opt); err != nil {
		cancel()
		return nil, err
	}
	if opt.Memory {
		store, err := memory.Open(filepath.Join(c.Dir, "runtime", "go-memory"), c.Diary.MinMinutes)
		if err != nil {
			cancel()
			return nil, errors.New("无法打开本地记忆，请检查 runtime/go-memory 的完整性与权限")
		}
		s.memory = store
	}
	if opt.Platform != "" || opt.Bridge != "" {
		if err := platform.Validate(opt.Platform, opt.Bridge); err != nil {
			cancel()
			return nil, err
		}
		s.source = opt.Platform
		s.wg.Go(func() {
			_ = platform.Run(ctx, opt.Platform, opt.Bridge, s.Ingest, func(state string) {
				s.mu.Lock()
				defer s.mu.Unlock()
				s.bridge = state
				s.broadcast("status", s.status())
			})
		})
	}
	s.mux = s.routes()
	if s.game.reader != nil {
		s.wg.Go(s.monitorGame)
	}
	s.wg.Go(s.pluginLoop)
	s.wg.Go(s.run)
	return s, nil
}
func (s *Server) Close() {
	s.mu.Lock()
	s.stop()
	for _, p := range s.peers {
		p.cancel()
	}
	s.mu.Unlock()
	s.wg.Wait()
	s.client.CloseIdleConnections()
}
func id() string                      { var b [16]byte; rand.Read(b[:]); return hex.EncodeToString(b[:]) }
func timestamp() float64              { return float64(time.Now().UnixMilli()) / 1000 }
func seconds(s float64) time.Duration { return time.Duration(s * float64(time.Second)) }
func (s *Server) status() object {
	return object{"banner": s.cfg.Server.Banner, "mode": s.mode, "tts": s.voice, "manual_chat": true, "avatar_ready": s.player != "", "speaking": s.pending != nil, "queue_size": len(s.queue.jobs), "platform": s.source, "bridge": s.bridge, "bilibili": "disabled", "viewers": 0, "game_online": s.game.online(), "game_stream": false, "game_demo": s.game.state.Demo, "game": s.game.state, "game_diagnostics": s.gameDiagnostics(time.Now()), "layout": s.cfg.Overlay, "stream": object{"live": s.since != nil, "since": s.since, "diary": nil, "dynamic": nil}}
}
func (s *Server) snapshot() object {
	status := s.status()
	status["ok"] = true
	status["activity"] = slices.Clone(s.activity)
	blockers := []string{"obs", "platform"}
	if s.player == "" {
		blockers = append(blockers, "avatar")
	}
	status["link"] = object{"obs": false, "platform": false, "avatar": s.player != "", "game": s.game.online()}
	status["blockers"] = blockers
	status["link_ready"] = false
	status["guidance"] = s.guidance()
	status["memory"] = s.memoryState()
	status["media_enabled"] = s.media.Enabled()
	return status
}
func (s *Server) note(kind, text string, extra object) {
	item := object{"kind": kind, "text": brain.Limit(text, 300), "ts": timestamp()}
	maps.Copy(item, extra)
	s.activity = append(s.activity, item)
	if len(s.activity) > 60 {
		s.activity = s.activity[1:]
	}
	s.broadcast("activity", object{"item": item})
}
func (s *Server) stream(start bool) error {
	if start == (s.since != nil) {
		return nil
	}
	now := time.Now()
	if s.memory != nil {
		if start {
			s.memory.Start(now)
		} else if err := s.memory.End(now); err != nil {
			// Keep this session active until the operator can retry the write.
			msg := "场次记忆未保存，请检查本地文件是否变更或被占用，再重试结束彩排"
			s.note("error", msg, nil)
			return errors.New(msg)
		}
	}
	if s.plugins != nil {
		if start {
			s.plugins.Start(now)
			s.nextPluginTick = now
		} else {
			s.plugins.End()
		}
	}
	s.pluginEpoch++
	s.clearGameDiagnostics()
	// A new session must receive its own provider snapshot before manual narration.
	s.game.state.Context = nil
	s.dialogue = nil
	s.cancelJobs(func(job) bool { return true }, "session")
	if s.pending != nil {
		s.finish("session")
	}
	s.game.clearAdvice()
	kind, text := "start", "本地彩排开始，向大家打个招呼。"
	if start {
		s.since = &now
	} else {
		s.since = nil
		kind, text = "end", "本地彩排结束，向大家道别。"
		s.queue.jobs = nil
	}
	s.emitPluginEvent(plugin.Event{Kind: kind, Now: now.UnixMilli()}, nil)
	s.note("stream", text, nil)
	s.enqueue(job{topic: brain.Topic{Kind: kind, Text: text}, priority: 1})
	s.broadcast("status", s.status())
	return nil
}
func (s *Server) signal() {
	select {
	case s.wake <- struct{}{}:
	default:
	}
}
func (s *Server) Mode() string { return fmt.Sprintf("%s / %s", s.mode, s.voice) }
