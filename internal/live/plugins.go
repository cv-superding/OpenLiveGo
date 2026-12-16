package live

import (
	"errors"
	"net/http"
	"path/filepath"
	"slices"
	"strings"
	"time"

	"github.com/cv-superding/OpenLiveGo/internal/brain"
	"github.com/cv-superding/OpenLiveGo/internal/game"
	"github.com/cv-superding/OpenLiveGo/internal/plugins"
)

func (s *Server) pluginOffer(sources []string) func(string, int, time.Duration) bool {
	return func(text string, priority int, ttl time.Duration) bool {
		if !s.brain.Safe(text) || ttl <= 0 {
			return false
		}
		return s.enqueue(job{topic: brain.Topic{Kind: "plugin", Text: text}, sources: sources, priority: priority, expires: time.Now().Add(ttl)})
	}
}

// An accepted check-in replaces the generic chat reply. It can still be retracted.
func (s *Server) pluginChat(now time.Time, ev Event) bool {
	if s.plugins == nil || s.since == nil {
		return false
	}
	offered := false
	s.plugins.Chat(now, ev.ID, ev.UID, ev.Name, ev.Text, func(text string, priority int, ttl time.Duration) bool {
		offered = s.pluginOffer([]string{ev.ID})(text, priority, ttl)
		return offered
	})
	return offered
}

func (s *Server) StartupPreset() object {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.plugins == nil {
		return nil
	}
	return s.plugins.Preset()
}

func (s *Server) pluginAction(id, action string) error {
	if action == "demo" {
		if s.game.reader != nil || !s.plugins.Enabled(id) || !strings.HasPrefix(id, "game-") {
			return errors.New("请先启用游戏插件，并停用命令行游戏来源")
		}
		reader, err := game.New(filepath.Dir(s.cfg.Dir), strings.TrimPrefix(id, "game-"), "demo")
		if err != nil {
			return err
		}
		state, err := reader.Poll(s.ctx)
		if err != nil {
			return errors.New("无法读取本地游戏样例")
		}
		s.demoPlugin = id
		s.applyGame(state)
		return nil
	}
	if action == "stop-demo" && id == s.demoPlugin && id != "" {
		s.demoPlugin = ""
		s.applyGame(game.State{})
		return nil
	}
	if err := s.plugins.Action(id, action); err != nil {
		return errors.New("插件操作未完成，请检查安装状态、版本或本地记录是否变化")
	}
	if s.demoPlugin == id && !s.plugins.Enabled(id) {
		s.demoPlugin = ""
		s.applyGame(game.State{})
	}
	if action == "disable" || action == "remove" {
		if id == "keyword-checkin" {
			s.cancelJobs(func(j job) bool { return j.topic.Kind == "plugin" && len(j.sources) > 0 }, "stale")
		}
	}
	return nil
}

func (s *Server) pluginsHTTP(w http.ResponseWriter, r *http.Request) {
	var req struct{ ID, Action string }
	if r.Method == http.MethodPost {
		if !decodeJSON(w, r, &req) {
			return
		}
		// Only the desktop owns the relay process and its enablement state.
		if req.ID == plugins.LiveGoID {
			reject(w, http.StatusForbidden, "请在桌面启动器中管理 LiveGo 本机中转")
			return
		}
	}
	if s.plugins == nil {
		reject(w, 503, "插件记录不可用，已停用插件。请检查 runtime/go-plugins.json 后重启")
		return
	}
	s.mu.Lock()
	var err error
	if r.Method == http.MethodPost {
		err = s.pluginAction(req.ID, req.Action)
	}
	items := slices.DeleteFunc(s.plugins.List(), func(row object) bool { return row["id"] == plugins.LiveGoID })
	data := object{"ok": true, "items": items, "theme": s.plugins.Theme(), "preset": s.plugins.Preset(), "demo": s.demoPlugin, "gameLocked": s.game.reader != nil}
	s.mu.Unlock()
	if err != nil {
		reject(w, 400, err.Error())
		return
	}
	respond(w, 200, data)
}
