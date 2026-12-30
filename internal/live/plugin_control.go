package live

import (
	"context"
	"encoding/json"
	"errors"
	"mime"
	"net/http"
	"path/filepath"
	"time"

	"github.com/cv-superding/OpenLiveGo/internal/plugins"
)

func (s *Server) pluginSnapshot() object {
	items := s.plugins.MarketRows()
	visible := make([]map[string]any, 0, len(items))
	for _, row := range items {
		if row["id"] == plugins.LiveGoID {
			continue
		}
		for k, v := range s.runtimePluginStatus(row["id"].(string)) {
			row[k] = v
		}
		visible = append(visible, row)
	}
	return object{"ok": true, "items": visible, "theme": s.plugins.Theme(), "preset": s.plugins.Preset(), "demo": s.demoPlugin, "gameLocked": s.game.reader != nil, "runtimeKnown": true, "restartRequired": false, "source": s.plugins.Source()}
}

// SyncPlugins observes a committed revision, not another process's untrusted
// claims about runtime status. Callers can report loading separately from loaded.
func (s *Server) SyncPlugins() map[string]any {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.plugins == nil {
		return object{"ok": false, "message": "插件记录不可用"}
	}
	if _, err := s.plugins.Refresh(); err != nil {
		return object{"ok": false, "message": err.Error()}
	}
	s.reconcilePlugins()
	return s.pluginSnapshot()
}

func (s *Server) PluginRuntimeSnapshot() map[string]any {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.plugins == nil {
		return object{"ok": false, "message": "插件记录不可用"}
	}
	return s.pluginSnapshot()
}

// Disk/network work uses an isolated manager outside mu. The state revision
// check rejects a concurrent mutation instead of holding the server lock on I/O.
func (s *Server) PluginControl(ctx context.Context, req plugins.ControlRequest) map[string]any {
	if req.Action == "game-source" {
		s.mu.Lock()
		defer s.mu.Unlock()
		if s.plugins == nil || !s.plugins.Enabled(req.ID) || s.game.reader != nil {
			return object{"ok": false, "message": "请启用游戏插件并停用固定命令行来源"}
		}
		found := false
		for _, d := range s.plugins.Descriptors() {
			found = found || d.ID == req.ID && d.Runtime.Role == "game"
		}
		if !found || req.Endpoint != "demo" && !validPluginEndpoint(req.Endpoint) {
			return object{"ok": false, "message": "需要游戏 provider 和本机 HTTP 完整地址或 demo"}
		}
		if s.game.provider != "" {
			s.cancelPlugin(s.game.provider, 0)
		}
		s.game.provider, s.game.endpoint = req.ID, req.Endpoint
		s.game.sourceGeneration++
		s.clearGameDiagnostics()
		if a := s.runtimePlugins[req.ID]; a != nil {
			a.nextFetch, a.lastFetch, a.lastGame = time.Time{}, time.Time{}, time.Time{}
		}
		snapshot := s.pluginSnapshot()
		snapshot["message"], snapshot["pluginId"] = "游戏数据源已选择；开始彩排后读取，demo 不是在线游戏", req.ID
		return snapshot
	}
	if req.ID == plugins.LiveGoID {
		return object{"ok": false, "message": "请在桌面管理 LiveGo"}
	}
	m, err := plugins.Load(filepath.Dir(s.cfg.Dir))
	if err != nil {
		return object{"ok": false, "message": "插件记录不可读"}
	}
	s.mu.Lock()
	if s.plugins == nil {
		s.mu.Unlock()
		return object{"ok": false, "message": "插件记录不可用"}
	}
	m.CopyMarketFrom(s.plugins)
	s.mu.Unlock()
	result, err := m.Control(ctx, req, false)
	if err != nil {
		return object{"ok": false, "message": err.Error()}
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if _, err := s.plugins.Refresh(); err != nil {
		return object{"ok": false, "message": err.Error()}
	}
	s.plugins.CopyMarketFrom(m)
	if req.Action == "reload" {
		if a := s.runtimePlugins[req.ID]; a != nil {
			delete(s.runtimePlugins, req.ID)
			a.cancel()
			s.cancelPlugin(req.ID, a.generation)
		}
	}
	if req.Action == "disable" || req.Action == "remove" {
		s.cancelPlugin(req.ID, 0)
	}
	s.reconcilePlugins()
	if req.Action == "inspect-upload" {
		return result
	}
	snapshot := s.pluginSnapshot()
	snapshot["message"], snapshot["pluginId"] = result["message"], req.ID
	return snapshot
}

func (s *Server) pluginControlHTTP(w http.ResponseWriter, r *http.Request) {
	typ, _, _ := mime.ParseMediaType(r.Header.Get("Content-Type"))
	if typ != "application/json" {
		reject(w, 415, "需要 JSON 请求")
		return
	}
	var req plugins.ControlRequest
	dec := json.NewDecoder(http.MaxBytesReader(w, r.Body, int64((plugins.MaxPackageBytes*4/3)+16384)))
	dec.DisallowUnknownFields()
	if dec.Decode(&req) != nil {
		reject(w, 400, "插件请求无效或过大")
		return
	}
	if req.Action == "" {
		reject(w, 400, errors.New("缺少插件操作").Error())
		return
	}
	result := s.PluginControl(r.Context(), req)
	if result["ok"] != true {
		reject(w, 400, result["message"].(string))
		return
	}
	respond(w, 200, result)
}
