// Package media implements the manual media controls. The caller enforces
// same-origin, operator access and prompt policy, and serves /overlay/media/.
package media

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"net/http"
	"net/url"
	"strings"
)

type Service struct {
	// Set once by the host before serving requests.
	AllowPrompt func(string) bool
	dir         string
	broadcast   func(string, map[string]any)
	agnes       *agnes
}

// New does not access the filesystem or start background work.
func New(dir string, env map[string]string, client *http.Client, paid bool, broadcast func(kind string, fields map[string]any)) *Service {
	s := &Service{dir: dir, broadcast: broadcast}
	if paid {
		s.agnes = newAgnes(env, client)
	}
	return s
}

func (s *Service) Enabled() bool { return s.agnes != nil }

type placement struct {
	X   float64 `json:"x"`
	Y   float64 `json:"y"`
	W   float64 `json:"w"`
	H   float64 `json:"h"`
	TTL int     `json:"ttl"`
}

func defaultPlacement() placement {
	return placement{X: .70, Y: .14, W: .26, H: .30, TTL: 25}
}

func (p placement) valid() bool {
	return p.X >= 0 && p.X <= 1 && p.Y >= 0 && p.Y <= 1 &&
		p.W > 0 && p.W <= 1 && p.H > 0 && p.H <= 1 && p.TTL >= 0 && p.TTL <= 86400
}

func (s *Service) show(u, kind string, p placement) {
	if s.broadcast != nil {
		s.broadcast("media_show", map[string]any{
			"url": u, "mediaKind": kind, "x": p.X, "y": p.Y, "w": p.W, "h": p.H, "ttl": p.TTL,
		})
	}
}

func reply(w http.ResponseWriter, status int, body map[string]any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(body)
}

func reject(w http.ResponseWriter, status int, message string) {
	reply(w, status, map[string]any{"ok": false, "error": message, "message": message})
}

// All requests are flat JSON objects. encoding/json normally accepts duplicate
// and case-insensitive keys and treats null as an omitted scalar. Do not let a
// different interpretation of a paid request slip past the caller's checks.
func unambiguous(data []byte) bool {
	d := json.NewDecoder(bytes.NewReader(data))
	if start, err := d.Token(); err != nil || start != json.Delim('{') {
		return false
	}
	seen := make(map[string]bool)
	for d.More() {
		token, err := d.Token()
		key, ok := token.(string)
		if err != nil || !ok || seen[key] || strings.Trim(key, "abcdefghijklmnopqrstuvwxyz") != "" {
			return false
		}
		seen[key] = true
		if value, err := d.Token(); err != nil || value == nil {
			return false
		} else if _, nested := value.(json.Delim); nested {
			return false
		}
	}
	return true // The typed decoder below checks syntax and trailing data.
}

func decode(w http.ResponseWriter, r *http.Request, dst any) bool {
	content, _, _ := mime.ParseMediaType(r.Header.Get("Content-Type"))
	if content != "application/json" {
		reject(w, 415, "需要 JSON 请求")
		return false
	}
	data, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 16<<10))
	var tooLarge *http.MaxBytesError
	if errors.As(err, &tooLarge) {
		reject(w, 413, "请求过大")
		return false
	}
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.DisallowUnknownFields()
	if err != nil || !unambiguous(data) || dec.Decode(dst) != nil || dec.Decode(new(any)) != io.EOF {
		reject(w, 400, "JSON 正文无效")
		return false
	}
	return true
}

func (s *Service) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	method := http.MethodPost
	switch r.URL.Path {
	case "/api/media/list":
		method = http.MethodGet
	case "/api/media/show", "/api/media/hide", "/api/media/generate":
	default:
		reject(w, 404, "未知素材接口")
		return
	}
	if r.Method != method {
		w.Header().Set("Allow", method)
		reject(w, 405, "请求方法不支持")
		return
	}
	switch r.URL.Path {
	case "/api/media/list":
		items, err := s.list(r.Context())
		if err != nil {
			reject(w, 500, "无法读取素材目录")
			return
		}
		reply(w, 200, map[string]any{"ok": true, "items": items})
	case "/api/media/show":
		body := struct {
			placement
			URL string `json:"url"`
		}{placement: defaultPlacement()}
		if !decode(w, r, &body) {
			return
		}
		raw, local := strings.CutPrefix(body.URL, prefix)
		name, err := url.PathUnescape(raw)
		if !local || err != nil || !validName(name) || !body.valid() {
			reject(w, 400, "素材地址或显示参数不合法")
			return
		}
		item, ok := s.lookup(name)
		if !ok {
			reject(w, 404, "素材不存在或格式不受支持")
			return
		}
		s.show(item.URL, item.Kind, body.placement)
		reply(w, 200, map[string]any{"ok": true, "message": "已贴上画面"})
	case "/api/media/hide":
		if r.ContentLength != 0 && !decode(w, r, &struct{}{}) {
			return
		}
		if s.broadcast != nil {
			s.broadcast("media_hide", map[string]any{})
		}
		reply(w, 200, map[string]any{"ok": true})
	case "/api/media/generate":
		s.generate(w, r)
	}
}
