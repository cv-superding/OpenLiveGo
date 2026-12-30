package live

import (
	"bytes"
	"embed"
	"encoding/json"
	"errors"
	"io/fs"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/cv-superding/OpenLiveGo/internal/obs"
)

//go:embed ui/*
var ui embed.FS

func respond(w http.ResponseWriter, status int, body any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(body)
}
func reject(w http.ResponseWriter, status int, message string) {
	respond(w, status, object{"ok": false, "error": message, "message": message})
}
func (s *Server) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	host, _, err := net.SplitHostPort(r.Host)
	if err != nil {
		host = r.Host
	}
	if host != "127.0.0.1" && host != "localhost" && host != "::1" {
		if r.URL.Path == "/api/game/narrate" {
			rejectGameNarration(w, http.StatusForbidden, "invalid_origin")
		} else {
			reject(w, 403, "仅允许本机访问")
		}
		return
	}
	origin := r.Header.Get("Origin")
	if (origin != "" || r.Method == http.MethodPost) && origin != "http://"+r.Host {
		if r.URL.Path == "/api/game/narrate" {
			rejectGameNarration(w, http.StatusForbidden, "invalid_origin")
		} else {
			reject(w, 403, "仅允许同源请求")
		}
		return
	}
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.Header().Set("Referrer-Policy", "no-referrer")
	w.Header().Set("Content-Security-Policy", "frame-ancestors 'self'")
	w.Header().Set("Cache-Control", "no-store")
	s.mux.ServeHTTP(w, r)
}
func (s *Server) routes() *http.ServeMux {
	m := http.NewServeMux()
	m.HandleFunc("GET /ws", s.socket)
	m.HandleFunc("GET /api/guidance", s.guidanceHTTP)
	m.HandleFunc("GET /api/runtime-config", s.runtimeConfig)
	m.HandleFunc("POST /api/runtime-config", s.runtimeConfig)
	m.HandleFunc("GET /api/preflight", s.preflight)
	m.HandleFunc("POST /api/update-check", s.updateCheck)
	m.HandleFunc("GET /api/plugins", s.pluginsHTTP)
	m.HandleFunc("POST /api/plugins/action", s.pluginsHTTP)
	m.HandleFunc("POST /api/plugins/control", s.pluginControlHTTP)
	m.HandleFunc("POST /api/narrate", s.narrate)
	m.HandleFunc("POST /api/game/narrate", s.gameNarrateHTTP)
	m.HandleFunc("POST /api/memory/clear", s.clearMemory)
	m.HandleFunc("GET /health", func(w http.ResponseWriter, r *http.Request) {
		s.mu.Lock()
		ready := s.player != ""
		s.mu.Unlock()
		respond(w, 200, object{"ok": true, "service": "xiaojingyu-host", "protocol": 1, "mode": s.mode, "avatar_ready": ready})
	})
	m.HandleFunc("GET /api/status", func(w http.ResponseWriter, r *http.Request) {
		s.mu.Lock()
		data := s.snapshot()
		s.mu.Unlock()
		respond(w, 200, data)
	})
	m.HandleFunc("GET /api/music/state", func(w http.ResponseWriter, r *http.Request) {
		s.mu.Lock()
		data := s.music.Snapshot()
		s.mu.Unlock()
		respond(w, 200, data)
	})
	m.HandleFunc("GET /api/obs/collection", func(w http.ResponseWriter, r *http.Request) {
		collection, err := obs.Collection(s.cfg.Server.Port, s.cfg.Overlay)
		if err != nil {
			reject(w, 400, "无法生成场景，请检查画布设置")
			return
		}
		w.Header().Set("Content-Disposition", `attachment; filename="OpenLive.json"`)
		respond(w, 200, collection)
	})
	for _, route := range []string{"stream", "test-chat", "music/action", "avatar/action"} {
		m.HandleFunc("POST /api/"+route, s.control)
	}
	m.HandleFunc("GET /audio/{name}", s.audio)
	m.Handle("GET /music/", s.music)
	m.Handle("/api/media/", s.media)
	m.HandleFunc("GET /overlay/media/", s.media.ServeFile)
	m.HandleFunc("GET /overlay/", s.overlay)
	m.HandleFunc("GET /shared/", s.overlay)
	for path, name := range map[string]string{"/{$}": "index.html", "/console.css": "console.css", "/console.js": "console.js", "/studio.js": "studio.js", "/studio.css": "studio.css"} {
		m.HandleFunc("GET "+path, func(w http.ResponseWriter, r *http.Request) { http.ServeFileFS(w, r, ui, "ui/"+name) })
	}
	for path, file := range map[string]string{"/mark.png": "launcher_ui/mark.png", "/icon.png": "app-icon.png", "/favicon.ico": "app-icon.ico"} {
		m.HandleFunc("GET "+path, func(w http.ResponseWriter, r *http.Request) {
			http.ServeFile(w, r, filepath.Join(filepath.Dir(s.cfg.Dir), file))
		})
	}
	return m
}
func (s *Server) overlay(w http.ResponseWriter, r *http.Request) {
	path := strings.TrimPrefix(strings.TrimPrefix(r.URL.Path, "/overlay/"), "/")
	page, rest, slash := strings.Cut(path, "/")
	switch page {
	case "stage", "status", "preview", "avatar", "avatar-placeholder", "subtitle", "danmaku", "music", "shared":
	default:
		http.NotFound(w, r)
		return
	}
	if !slash {
		http.Redirect(w, r, "/overlay/"+page+"/", http.StatusTemporaryRedirect)
		return
	}
	if rest == "" {
		path += "index.html"
	}
	if !fs.ValidPath(path) || strings.ContainsAny(path, `\:`) {
		http.NotFound(w, r)
		return
	}
	switch strings.ToLower(filepath.Ext(path)) {
	case ".html", ".css", ".js", ".json", ".webp", ".png", ".jpg", ".jpeg", ".svg", ".gif", ".mp4", ".webm", ".woff", ".woff2", ".ttf":
	default:
		http.NotFound(w, r)
		return
	}
	f, err := os.OpenInRoot(filepath.Join(s.cfg.Dir, "overlay"), path)
	if err != nil {
		http.NotFound(w, r)
		return
	}
	defer f.Close()
	info, err := f.Stat()
	if err != nil || !info.Mode().IsRegular() {
		http.NotFound(w, r)
		return
	}
	http.ServeContent(w, r, path, info.ModTime(), f)
}
func (s *Server) audio(w http.ResponseWriter, r *http.Request) {
	name := r.PathValue("name")
	var data []byte
	s.mu.Lock()
	for _, clip := range s.cache {
		if clip.name == name && time.Now().Before(clip.expires) {
			data = clip.data
			break
		}
	}
	s.mu.Unlock()
	if data == nil {
		http.NotFound(w, r)
		return
	}
	if strings.HasSuffix(name, ".wav") {
		w.Header().Set("Content-Type", "audio/wav")
	} else {
		w.Header().Set("Content-Type", "audio/mpeg")
	}
	http.ServeContent(w, r, name, time.Time{}, bytes.NewReader(data))
}
func (s *Server) control(w http.ResponseWriter, r *http.Request) {
	var msg struct {
		Kind, Name, Text, Action, Query, ID string
		Volume                              float64
	}
	if !decodeJSON(w, r, &msg) {
		return
	}
	var err error
	switch r.URL.Path {
	case "/api/test-chat":
		var ev Event
		ev, err = manual(msg.Kind, msg.Name, msg.Text)
		if err == nil {
			err = s.Ingest(ev)
		}
	case "/api/stream":
		if msg.Action != "start" && msg.Action != "end" {
			err = errors.New("请选择开始或结束彩排")
			break
		}
		s.mu.Lock()
		err = s.stream(msg.Action == "start")
		s.mu.Unlock()
	case "/api/music/action":
		if msg.Action == "add" {
			msg.ID = msg.Query
		}
		s.mu.Lock()
		result := s.music.Action(msg.Action, msg.ID, msg.Volume)
		s.mu.Unlock()
		respond(w, 200, result)
		return
	case "/api/avatar/action":
		if msg.Action == "" || len(msg.Action) > 80 || !s.brain.Safe(msg.Action) {
			err = errors.New("动作名称无效")
			break
		}
		s.mu.Lock()
		s.broadcast("action", object{"action": msg.Action})
		s.note("avatar", "触发形象动作："+msg.Action, nil)
		s.mu.Unlock()
	}
	if err != nil {
		reject(w, 400, err.Error())
		return
	}
	respond(w, 200, object{"ok": true})
}
