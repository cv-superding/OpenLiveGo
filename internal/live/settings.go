package live

import (
	"io"
	"net/http"
	"os"
	"path/filepath"
	"runtime"

	"github.com/cv-superding/OpenLiveGo/internal/config"
)

func (s *Server) runtimeConfig(w http.ResponseWriter, r *http.Request) {
	root := filepath.Dir(s.cfg.Dir)
	var view object
	var err error
	if r.Method == http.MethodPost {
		var patch struct {
			Revision string `json:"revision"`
			Values   object `json:"values"`
			Restore  bool   `json:"restore"`
		}
		if !decodeJSON(w, r, &patch) {
			return
		}
		if patch.Revision == "" || (patch.Restore && len(patch.Values) > 0) || (!patch.Restore && patch.Values == nil) {
			reject(w, 400, "需要当前版本以及保存内容或恢复指令")
			return
		}
		view, err = config.SaveSettings(root, patch.Values, patch.Revision, patch.Restore)
	} else {
		view, err = config.ReadSettings(root)
	}
	if err != nil {
		status := http.StatusBadRequest
		if config.SettingsConflict(err) {
			status = http.StatusConflict
		}
		reject(w, status, err.Error())
		return
	}
	// Compare the same bytes that were loaded at startup. CLI overrides alone
	// must not appear as a pending restart. Never return private launcher fields.
	respond(w, 200, object{
		"ok": true, "settings": view, "currentPort": s.cfg.Server.Port, "currentMode": s.cfg.Network.Mode,
		"restartRequired": view["revision"] != s.cfg.LauncherRevision,
		"server":          object{"host": s.cfg.Server.Host, "port": view["port"]},
		"network":         object{"mode": view["mode"], "host": view["proxyHost"], "port": view["proxyPort"]},
	})
}

func localFile(dir, path string) bool {
	if path == "" {
		return false
	}
	f, err := os.OpenInRoot(dir, path)
	if err != nil {
		return false
	}
	defer f.Close()
	stat, err := f.Stat()
	if err != nil || !stat.Mode().IsRegular() {
		return false
	}
	_, err = io.ReadFull(f, make([]byte, 1))
	return err == nil
}

func (s *Server) preflight(w http.ResponseWriter, r *http.Request) {
	c := s.cfg
	s.mu.Lock()
	ready, online, bridge := s.player != "", s.game.online(), s.bridge
	s.mu.Unlock()
	respond(w, 200, object{
		"ok": true, "go": runtime.Version(), "os": runtime.GOOS, "arch": runtime.GOARCH,
		"modelConfigured": s.brain.Configured(), "tts": s.voice, "mode": s.mode,
		"personaCard": localFile(c.Dir, c.Persona.Card), "avatarConfig": localFile(c.Dir, "overlay/avatar/avatar.json"),
		"avatarReady": ready, "gameOnline": online, "bridge": bridge, "pluginsAvailable": s.plugins != nil,
		"elevenLabsConfigured": c.Env["ELEVENLABS_API_KEY"] != "" && c.Env["ELEVENLABS_VOICE_ID"] != "",
		"mediaEnabled":         s.media.Enabled(), "baseTag": baseTag, "allowUpdateCheck": s.releaseTag != nil,
	})
}
