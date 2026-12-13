// Package obs generates portable OBS scene collections for OpenLive.
package obs

import (
	"crypto/sha1"
	"fmt"
	"math"
	"strconv"
	"strings"
)

const (
	stageName  = "大肥鱼直播"
	rawName    = "游戏原画"
	mainCanvas = "6c69626f-6273-4c00-9d88-c5136d61696e"
)

type object = map[string]any

type rect struct {
	left, top, width, height float64
}

// Collection builds a JSON-ready scene collection from the overlay section of config.yaml.
func Collection(port int, overlay map[string]any) (map[string]any, error) {
	if port < 1 || port > 65535 {
		return nil, fmt.Errorf("invalid overlay port: %d", port)
	}
	canvas, _ := overlay["canvas"].(object)
	width, height := canvasSize(canvas)
	game, _ := overlay["game"].(object)
	frame, err := gameFrame(game)
	if err != nil {
		return nil, err
	}
	delay, ok := number(overlay["game_delay_seconds"], 0)
	if !ok || delay < 0 || delay > 30 {
		return nil, fmt.Errorf("overlay.game_delay_seconds must be between 0 and 30")
	}
	window, _ := overlay["game_window"].(string)
	window = strings.TrimSpace(window)
	capture := source("game_capture", "游戏采集", object{
		"capture_mode": "window", "window": window, "priority": 2,
		"capture_cursor": false, "capture_audio": false,
	}, 0)
	sound := source("wasapi_process_output_capture", "游戏声音", object{"window": window, "priority": 2}, 255)

	collection := object{
		"name": "DaFeiYu", "groups": []object{}, "current_scene": stageName, "current_program_scene": stageName,
		"current_transition": "淡入淡出", "transition_duration": 300, "transitions": []object{}, "modules": object{},
	}
	order := []object{{"name": stageName}}
	var sources []object
	video := capture
	if delay > 0 {
		// Only the raw scene feeds the virtual camera; the main scene consumes it.
		raw := scene(rawName, rect{width: float64(width), height: float64(height)}, capture)
		sources = append(sources, capture, raw)
		order = append(order, object{"name": rawName})
		collection["virtual-camera"] = object{"type2": 1, "scene": rawName}
		video = source("dshow_input", "游戏画面（延迟）", object{
			"video_device_id": "OBS Virtual Camera:", "res_type": 0,
			"active": true, "deactivate_when_not_showing": false,
		}, 0)
		video["filters"] = []object{source("async_delay_filter", "视频延迟（异步）", object{"delay_ms": int(delay * 1000)}, 0)}
		sound["sync"] = int64(delay * 1e9) // OBS audio sync is in nanoseconds.
	}
	flags, _ := overlay["sources"].(object)
	layers := append([]object{video, sound}, browserSources(port, width, height, flags)...)
	sources = append(sources, layers...)
	collection["sources"] = append(sources, scene(stageName, frame, layers...))
	collection["scene_order"] = order
	return collection, nil
}

func browserSources(port, width, height int, flags object) []object {
	var pages []object
	// Each page positions its own components, including danmaku, on the full canvas.
	for _, page := range []struct {
		key, name string
		audio     bool
	}{
		{"stage", "舞台背景", false},
		{"status", "状态卡", false},
		{"danmaku", "弹幕", false},
		{"subtitle", "字幕", false},
		{"avatar", "形象（她的声音）", true},
		{"music", "点歌台", true},
	} {
		if flags[page.key] == false {
			continue
		}
		browser := source("browser_source", page.name, object{
			"is_local_file": false, "url": fmt.Sprintf("http://127.0.0.1:%d/overlay/%s/", port, page.key),
			"width": width, "height": height, "fps_custom": false,
			"reroute_audio": page.audio, "shutdown": false, "restart_when_active": false,
		}, 0)
		if page.audio {
			browser["mixers"], browser["monitoring_type"] = 255, 2
		}
		pages = append(pages, browser)
	}
	return pages
}

// YAML scalars may be integral, fractional or quoted. Never emit NaN or infinity.
func number(value any, fallback float64) (float64, bool) {
	var n float64
	switch v := value.(type) {
	case nil:
		return fallback, true
	case int:
		n = float64(v)
	case int64:
		n = float64(v)
	case uint64:
		n = float64(v)
	case float64:
		n = v
	case string:
		parsed, err := strconv.ParseFloat(strings.TrimSpace(v), 64)
		if err != nil {
			return 0, false
		}
		n = parsed
	default:
		return 0, false
	}
	return n, !math.IsNaN(n) && !math.IsInf(n, 0)
}

func canvasSize(canvas object) (int, int) {
	width, wOK := number(canvas["width"], 1920)
	height, hOK := number(canvas["height"], 1080)
	if !wOK || !hOK {
		return 1920, 1080
	}
	if width == 0 {
		width = 1920
	}
	if height == 0 {
		height = 1080
	}
	return int(max(320, min(width, 3840))), int(max(320, min(height, 3840)))
}

func gameFrame(game object) (rect, error) {
	left, xOK := number(game["left"], 456)
	top, yOK := number(game["top"], 24)
	width, wOK := number(game["width"], 1440)
	height, hOK := number(game["height"], 810)
	if !xOK || !yOK || !wOK || !hOK || width <= 0 || height <= 0 {
		return rect{}, fmt.Errorf("overlay.game requires numeric coordinates and positive dimensions")
	}
	return rect{left, top, width, height}, nil
}

// Use name-based UUIDs so repeated downloads need neither randomness nor saved state.
func sourceUUID(name string) string {
	// UUIDv5 with a fixed 16-byte namespace for this collection.
	id := sha1.Sum([]byte("OpenLive/OBS/v1/" + name))
	id[6] = id[6]&0x0f | 0x50
	id[8] = id[8]&0x3f | 0x80
	return fmt.Sprintf("%x-%x-%x-%x-%x", id[:4], id[4:6], id[6:8], id[8:10], id[10:16])
}

func source(kind, name string, settings object, mixers int) object {
	return object{
		"name": name, "uuid": sourceUUID(name), "id": kind, "versioned_id": kind, "settings": settings,
		"mixers": mixers, "sync": 0, "flags": 0, "volume": 1.0, "balance": 0.5, "enabled": true,
		"muted": false, "hotkeys": object{}, "monitoring_type": 0, "private_settings": object{},
	}
}

// The first layer is the game video, fitted proportionally inside frame.
func scene(name string, frame rect, layers ...object) object {
	items := make([]object, len(layers))
	for i, layer := range layers {
		box, boundsType := rect{}, 0
		if i == 0 {
			box, boundsType = frame, 2 // OBS_BOUNDS_SCALE_INNER
		}
		items[i] = object{
			"name": layer["name"], "source_uuid": layer["uuid"], "id": i + 1, "visible": true, "locked": false,
			"rot": 0.0, "align": 5, "bounds_type": boundsType, "bounds_align": 0, "bounds_crop": false,
			"crop_left": 0, "crop_top": 0, "crop_right": 0, "crop_bottom": 0, "group_item_backup": false,
			"pos": object{"x": box.left, "y": box.top}, "scale": object{"x": 1.0, "y": 1.0},
			"bounds":       object{"x": box.width, "y": box.height},
			"scale_filter": "disable", "blend_method": "default", "blend_type": "normal",
			"show_transition": object{"duration": 0}, "hide_transition": object{"duration": 0}, "private_settings": object{},
		}
	}
	s := source("scene", name, object{"id_counter": len(items), "custom_size": false, "items": items}, 0)
	s["canvas_uuid"] = mainCanvas
	return s
}
