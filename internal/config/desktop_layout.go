package config

import (
	"encoding/json"
	"errors"
	"math"
	"net/url"
	"os"
	"strings"
	"unicode"
)

type desktopMap = map[string]any

// DesktopLayout contains only fields used by the launcher forms. In particular,
// neither the private document nor maps belonging to the active Config escape.
type DesktopLayout struct {
	Revision                    string
	HasBackup                   bool
	Server, Network, OBS, Paths desktopMap
}

var errDesktopInput = errors.New("设置参数或字段无效，请检查后重试")

// ReadDesktopLayout reads the same snapshot and revision as the web editor.
// The active configuration supplies YAML/command line defaults, not the other
// way around: a just-saved layout must be exportable before restarting the host.
func ReadDesktopLayout(root string, cfg *Config) (DesktopLayout, error) {
	r, err := os.OpenRoot(root)
	if err != nil {
		return DesktopLayout{}, errSettingsRead
	}
	defer r.Close()
	_, doc, view, err := loadSettings(r)
	if err != nil {
		return DesktopLayout{}, err
	}
	return desktopLayout(cfg, doc, view)
}

func desktopLayout(cfg *Config, doc, view desktopMap) (DesktopLayout, error) {
	if cfg == nil {
		cfg = &Config{}
	}
	server, _ := doc["server"].(desktopMap)
	network, _ := doc["network"].(desktopMap)
	paths, _ := doc["paths"].(desktopMap)
	obs, _ := doc["obs"].(desktopMap)
	d := DesktopLayout{
		Server:  desktopMap{"host": "127.0.0.1", "port": view["port"]},
		Network: desktopMap{"mode": view["mode"], "host": view["proxyHost"], "port": view["proxyPort"], "pip_source": "tsinghua", "pip_url": ""},
		Paths:   desktopMap{},
	}
	d.Revision, _ = view["revision"].(string)
	d.HasBackup, _ = view["hasBackup"].(bool)
	if cfg.Server.Host == "localhost" || cfg.Server.Host == "::1" {
		d.Server["host"] = cfg.Server.Host
	}
	if server["port"] == nil && cfg.Server.Port != 0 {
		d.Server["port"] = cfg.Server.Port
	}
	if network["mode"] == nil && cfg.Network.Mode != "" {
		d.Network["mode"] = cfg.Network.Mode
	}
	if network["host"] == nil && proxyHostPattern.MatchString(cfg.Network.Host) {
		d.Network["host"] = cfg.Network.Host
	}
	if network["port"] == nil && cfg.Network.Port > 0 && cfg.Network.Port <= 65535 {
		d.Network["port"] = cfg.Network.Port
	}
	if d.Network["mode"] == "proxy" && d.Network["port"] == d.Server["port"] {
		return DesktopLayout{}, errors.New("代理端口不能和服务端口相同")
	}
	for _, k := range []string{"pip_source", "pip_url"} {
		if value, ok := network[k]; ok {
			d.Network[k] = value
		}
	}
	if !desktopMirrorValid(d.Network) {
		return DesktopLayout{}, errors.New("pip 源或地址无效")
	}
	for _, kind := range []string{"obs", "companion"} {
		if value, ok := paths[kind]; ok {
			path, err := editorValue("obsPath", value)
			if err != nil {
				return DesktopLayout{}, errSettingsFormat
			}
			d.Paths[kind] = path
		}
	}
	var err error
	d.OBS, err = desktopOBS(cfg.Overlay, obs)
	if err != nil {
		return DesktopLayout{}, err
	}
	return d, nil
}

func desktopMirrorValid(network desktopMap) bool {
	switch network["pip_source"] {
	case "tsinghua", "aliyun", "tencent", "official", "custom":
	default:
		return false
	}
	s, ok := network["pip_url"].(string)
	if !ok || len(s) > 300 || strings.IndexFunc(s, unicode.IsSpace) >= 0 {
		return false
	}
	if s == "" {
		return network["pip_source"] != "custom"
	}
	u, err := url.Parse(s)
	return err == nil && (u.Scheme == "http" || u.Scheme == "https") && u.Hostname() != "" && u.User == nil && u.RawQuery == "" && u.Fragment == ""
}

// SaveDesktopPath is for the native folder picker, not a JS file-write API.
func SaveDesktopPath(root, kind, path, revision string) (map[string]any, error) {
	if kind != "obs" && kind != "companion" {
		return nil, errDesktopInput
	}
	if _, err := editorValue("obsPath", path); err != nil {
		return nil, err
	}
	view, err := saveSettings(root, revision, false, func(_ *os.Root, doc, _ desktopMap) (bool, error) {
		paths, _ := doc["paths"].(desktopMap)
		if paths == nil {
			paths = desktopMap{}
			doc["paths"] = paths
		}
		changed := paths[kind] != path
		paths[kind] = path
		return changed, nil
	})
	if err != nil {
		return nil, err
	}
	return desktopMap{"revision": view["revision"], "hasBackup": view["hasBackup"]}, nil
}

// SaveDesktopRuntime accepts {revision, server:{port}, network:{...}}.
func SaveDesktopRuntime(root string, cfg *Config, payload json.RawMessage) (DesktopLayout, error) {
	return saveDesktopLayout(root, cfg, payload, false)
}

// SaveDesktopOBS accepts {revision, obs:{...}}. Explicit geometry from the JS
// editor takes precedence over presets, unlike a web preset-only switch.
func SaveDesktopOBS(root string, cfg *Config, payload json.RawMessage) (DesktopLayout, error) {
	return saveDesktopLayout(root, cfg, payload, true)
}

func saveDesktopLayout(root string, cfg *Config, payload json.RawMessage, obs bool) (DesktopLayout, error) {
	patch, err := decodeSettings(payload)
	if err != nil {
		return DesktopLayout{}, errDesktopInput
	}
	revision, _ := patch["revision"].(string)
	delete(patch, "revision")
	var saved DesktopLayout
	meta, err := saveSettings(root, revision, false, func(_ *os.Root, doc, view desktopMap) (bool, error) {
		before, err := desktopLayout(cfg, doc, view)
		if err != nil {
			return false, err
		}
		allowed := desktopMap{"server": desktopMap{"port": before.Server["port"]}, "network": before.Network}
		if obs {
			allowed = desktopMap{"obs": before.OBS}
		}
		changed, err := mergeDesktop(doc, patch, allowed)
		if err != nil {
			return false, err
		}
		// Load requires explicit proxy coordinates even on a mode-only edit.
		if _, edited := patch["network"]; edited {
			n := doc["network"].(desktopMap)
			if n["mode"] == "proxy" {
				for _, key := range []string{"host", "port"} {
					if n[key] == nil {
						n[key], changed = before.Network[key], true
					}
				}
			}
		}
		// Validate the combined result before rotating the backup. Return this
		// exact snapshot, not a second read that could race a different writer.
		updated, err := settingsView(doc)
		if err != nil {
			return false, err
		}
		saved, err = desktopLayout(cfg, doc, updated)
		return changed, err
	})
	if err != nil {
		return DesktopLayout{}, err
	}
	saved.Revision = meta["revision"].(string)
	saved.HasBackup = meta["hasBackup"].(bool)
	return saved, nil
}

// The public form provides the complete, fixed key set at every level. Never
// replace an entire object: unknown siblings may belong to another editor.
func mergeDesktop(dst, patch, allowed desktopMap) (bool, error) {
	if len(patch) == 0 {
		return false, errDesktopInput
	}
	changed := false
	for k, v := range patch {
		field, ok := allowed[k]
		if !ok || v == nil {
			return false, errDesktopInput
		}
		if schema, nested := field.(desktopMap); nested {
			child, _ := v.(desktopMap)
			current, _ := dst[k].(desktopMap)
			if current == nil {
				current = desktopMap{}
				dst[k] = current
			}
			dirty, err := mergeDesktop(current, child, schema)
			if err != nil {
				return false, err
			}
			changed = changed || dirty
			continue
		}
		switch v.(type) {
		case string, bool, json.Number:
		default:
			return false, errDesktopInput
		}
		if dst[k] != v {
			dst[k], changed = v, true
		}
	}
	return changed, nil
}

type desktopRect struct{ left, top, width, height int }

func (r desktopRect) fields() desktopMap {
	return desktopMap{"left": r.left, "top": r.top, "width": r.width, "height": r.height}
}

// Retain integer coordinates from both YAML and JSON without truncating them.
func desktopCoord(fields desktopMap, key string, fallback, low, high int) int {
	value, present := fields[key]
	if !present {
		return min(high, max(low, fallback))
	}
	var n int
	switch v := value.(type) {
	case json.Number:
		i, err := v.Int64()
		if err != nil || i < int64(low) || i > int64(high) {
			return -1
		}
		n = int(i)
	case int:
		n = v
	case float64:
		n = int(v)
		if float64(n) != v {
			return -1
		}
	default:
		return -1
	}
	if n < low || n > high {
		return -1
	}
	return n
}

func (r desktopRect) read(fields desktopMap, key string, w, h int) (desktopRect, error) {
	m, ok := fields[key].(desktopMap)
	if _, present := fields[key]; present && !ok {
		return desktopRect{}, errSettingsFormat
	}
	r.width = desktopCoord(m, "width", r.width, 1, w)
	r.height = desktopCoord(m, "height", r.height, 1, h)
	r.left = desktopCoord(m, "left", r.left, 0, w-r.width)
	r.top = desktopCoord(m, "top", r.top, 0, h-r.height)
	if min(r.left, r.top, r.width, r.height) < 0 {
		return desktopRect{}, errors.New("OBS 区域须为整数、宽高大于零且不能超出画布")
	}
	return r, nil
}

func desktopOBS(overlay, saved desktopMap) (desktopMap, error) {
	// Read the original preset, not settingsView's reduced landscape/custom
	// names. The old launcher normally wrote full rectangles alongside it.
	raw := saved
	preset, _ := saved["preset"].(string)
	if preset == "" && saved["canvas"] == nil && saved["game"] == nil && saved["danmaku"] == nil && saved["components"] == nil {
		raw = overlay
		preset, _ = overlay["preset"].(string)
	}
	if preset == "" {
		preset = "standard"
		for _, key := range layoutKeys {
			if raw[key] != nil {
				preset = "custom"
			}
		}
	}
	if preset == "landscape" {
		preset = "standard"
	}
	w, h := 1920, 1080
	game, chat := desktopRect{456, 24, 1440, 810}, desktopRect{24, 300, 408, 756}
	flags := desktopMap{"stage": true, "status": true, "danmaku": true, "subtitle": true, "avatar": true, "music": true}
	switch preset {
	case "standard", "custom":
	case "portrait":
		w, h = 1080, 1920
		game, chat = desktopRect{24, 270, 1032, 581}, desktopRect{590, 870, 466, 750}
	case "right":
		game.left, chat = 24, desktopRect{1488, 24, 408, 330}
		flags["status"] = false
	case "fullscreen":
		game, chat = desktopRect{0, 0, 1920, 1080}, desktopRect{24, 330, 408, 510}
		flags["stage"] = false
	case "minimal":
		flags["status"], flags["danmaku"], flags["music"] = false, false, false
	default:
		return nil, errSettingsFormat
	}
	canvas, _ := raw["canvas"].(desktopMap)
	w = desktopCoord(canvas, "width", w, 320, 3840)
	h = desktopCoord(canvas, "height", h, 320, 3840)
	if w < 0 || h < 0 {
		return nil, errors.New("OBS 画布宽高须为 320–3840 的整数")
	}
	game, err := game.read(raw, "game", w, h)
	if err != nil {
		return nil, err
	}
	chat, err = chat.read(raw, "danmaku", w, h)
	if err != nil {
		return nil, err
	}
	parts, _ := raw["components"].(desktopMap)
	components := desktopMap{}
	for key, fallback := range desktopComponents(preset, w, h, game, chat) {
		r, err := fallback.read(parts, key, w, h)
		if err != nil {
			return nil, err
		}
		components[key] = r.fields()
	}
	sources, present := saved["sources"]
	if !present {
		sources = overlay["sources"]
	}
	switches, ok := sources.(desktopMap)
	if !ok && (present || sources != nil) {
		return nil, errSettingsFormat
	}
	for key := range flags {
		if v, ok := switches[key]; ok {
			if _, valid := v.(bool); !valid {
				return nil, errors.New("OBS 来源开关须为布尔值")
			}
			flags[key] = v
		}
	}
	delay := saved["delay"]
	if delay == nil {
		delay = overlay["game_delay_seconds"]
	}
	if delay == nil {
		delay = 0.0
	}
	delay, err = editorValue("delay", delay)
	if err != nil {
		return nil, err
	}
	return desktopMap{
		"preset": preset, "canvas": desktopMap{"width": w, "height": h}, "game": game.fields(), "danmaku": chat.fields(),
		"components": components, "delay": delay, "sources": flags,
	}, nil
}

// Match the JS presets and launcher_paths._auto_obs_components for older
// documents with no component coordinates, including small custom canvases.
func desktopComponents(preset string, w, h int, game, chat desktopRect) map[string]desktopRect {
	if preset == "portrait" {
		return map[string]desktopRect{"status": {24, 24, 520, 220}, "subtitle": {24, 1750, 1032, 140}, "avatar": {0, 860, 540, 870}, "music": {568, 24, 488, 220}}
	}
	round := func(v float64) int { return int(math.RoundToEven(v)) }
	if w <= h {
		left, width := round(float64(w)*.022), round(float64(w)*.48)
		statusH := max(160, min(240, round(float64(h)*.115)))
		subH, avatarH := max(90, round(float64(h)*.075)), round(float64(h)*.453)
		return map[string]desktopRect{
			"status": {left, 24, width, statusH}, "music": {left + width + 24, 24, w - left - width - 48, statusH},
			"subtitle": {24, h - 24 - subH, w - 48, subH}, "avatar": {0, h - 44 - subH - avatarH, round(float64(w) * .5), avatarH},
		}
	}
	scale := min(float64(w)/1920, float64(h)/1080)
	aw, ah := round(600*scale), round(720*scale)
	top := min(game.top+game.height+22, h-190)
	parts := map[string]desktopRect{
		"status": {chat.left, 24, chat.width, max(120, chat.top-42)}, "avatar": {w - aw, h - ah, aw, ah},
		"subtitle": {game.left, top, max(480, game.width-400), max(110, h-24-top)}, "music": {max(0, w/2-300), 24, 600, 220},
	}
	if preset == "right" {
		parts["status"], parts["music"] = desktopRect{1488, 24, 408, 258}, desktopRect{24, 24, 600, 220}
	}
	return parts
}
