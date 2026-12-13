package obs

import (
	"encoding/json"
	"math"
	"reflect"
	"regexp"
	"testing"
)

// Check what OBS would receive, independent of the Go slice and number types.
type exportedCollection struct {
	Name          string
	Current       string                  `json:"current_scene"`
	Program       string                  `json:"current_program_scene"`
	SceneOrder    []struct{ Name string } `json:"scene_order"`
	Sources       []exportedSource
	VirtualCamera map[string]any `json:"virtual-camera"`
}

type exportedSource struct {
	Name, ID, UUID string
	VersionedID    string `json:"versioned_id"`
	CanvasUUID     string `json:"canvas_uuid"`
	Mixers         int
	Monitoring     int `json:"monitoring_type"`
	Sync           int64
	Enabled        bool
	Settings       map[string]any
	Filters        []exportedSource
}

func export(t *testing.T, port int, overlay map[string]any) exportedCollection {
	t.Helper()
	collection, err := Collection(port, overlay)
	if err != nil {
		t.Fatal(err)
	}
	data, err := json.Marshal(collection)
	if err != nil {
		t.Fatal(err)
	}
	var got exportedCollection
	if err := json.Unmarshal(data, &got); err != nil {
		t.Fatal(err)
	}
	return got
}

func TestCollectionHeaderAndPort(t *testing.T) {
	for _, port := range []int{-1, 0, 65536} {
		if _, err := Collection(port, nil); err == nil {
			t.Errorf("port %d: expected error", port)
		}
	}
	got := export(t, 65535, nil)
	if got.Name != "DaFeiYu" || got.Current != "大肥鱼直播" || got.Program != got.Current ||
		len(got.SceneOrder) != 1 || got.SceneOrder[0].Name != got.Current || got.VirtualCamera != nil {
		t.Errorf("unexpected collection or active scene: %+v", got)
	}
}

func checkFields(t *testing.T, label string, got, want map[string]any) {
	t.Helper()
	for k, v := range want {
		if !reflect.DeepEqual(got[k], v) {
			t.Errorf("%s.%s = %v, want %v", label, k, got[k], v)
		}
	}
}

func checkSources(t *testing.T, sources []exportedSource, names ...string) {
	t.Helper()
	if len(sources) != len(names) {
		t.Fatalf("got %d sources, want %d (%v)", len(sources), len(names), names)
	}
	uuid := regexp.MustCompile(`^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$`)
	seen := make(map[string]bool)
	for i, s := range sources {
		if s.Name != names[i] || s.ID == "" || s.VersionedID != s.ID || !s.Enabled {
			t.Errorf("source %d: expected enabled %q, got %+v", i, names[i], s)
		}
		if !uuid.MatchString(s.UUID) || seen[s.UUID] {
			t.Errorf("%s: invalid or duplicate UUID %q", s.Name, s.UUID)
		}
		seen[s.UUID] = true
	}
}

// OBS stores scene items bottom-to-top. The first layer is the fitted game video.
func checkScene(t *testing.T, scene exportedSource, layers []exportedSource, x, y, width, height float64) {
	t.Helper()
	items, _ := scene.Settings["items"].([]any)
	if scene.ID != "scene" || scene.CanvasUUID != "6c69626f-6273-4c00-9d88-c5136d61696e" ||
		len(items) != len(layers) || scene.Settings["id_counter"] != float64(len(layers)) {
		t.Fatalf("unexpected scene: %+v", scene)
	}
	for i, layer := range layers {
		item, _ := items[i].(map[string]any)
		boundsType := 2.0
		if i > 0 {
			x, y, width, height, boundsType = 0, 0, 0, 0, 0
		}
		checkFields(t, scene.Name+"/"+layer.Name, item, map[string]any{
			"name": layer.Name, "source_uuid": layer.UUID, "id": float64(i + 1), "visible": true,
			"pos": map[string]any{"x": x, "y": y}, "scale": map[string]any{"x": 1.0, "y": 1.0},
			"bounds_type": boundsType, "bounds": map[string]any{"x": width, "y": height},
		})
	}
}

func TestDirectCaptureAndBrowserLayers(t *testing.T) {
	got := export(t, 9012, map[string]any{"game_window": "  游戏:GameClass:game.exe  ", "game_delay_seconds": 0})
	s := got.Sources
	checkSources(t, s, "游戏采集", "游戏声音", "舞台背景", "状态卡", "弹幕", "字幕", "形象（她的声音）", "点歌台", "大肥鱼直播")
	checkScene(t, s[8], s[:8], 456, 24, 1440, 810)
	if s[0].ID != "game_capture" || s[0].Mixers != 0 || s[1].ID != "wasapi_process_output_capture" || s[1].Mixers != 255 || s[1].Sync != 0 {
		t.Errorf("unexpected capture pair: %+v", s[:2])
	}
	for _, source := range s[:2] {
		checkFields(t, source.Name, source.Settings, map[string]any{"window": "游戏:GameClass:game.exe", "priority": 2.0})
	}
	checkFields(t, s[0].Name, s[0].Settings, map[string]any{"capture_mode": "window", "capture_cursor": false, "capture_audio": false})

	for i, page := range []string{"stage", "status", "danmaku", "subtitle", "avatar", "music"} {
		b := s[i+2]
		audio := page == "avatar" || page == "music"
		mixers, monitoring := 0, 0
		if audio {
			mixers, monitoring = 255, 2
		}
		if b.ID != "browser_source" || b.Mixers != mixers || b.Monitoring != monitoring {
			t.Errorf("unexpected browser routing: %+v", b)
		}
		if _, ok := b.Settings["local_file"]; ok {
			t.Errorf("%s has a local_file", page)
		}
		checkFields(t, page, b.Settings, map[string]any{
			"url": "http://127.0.0.1:9012/overlay/" + page + "/", "is_local_file": false,
			"width": 1920.0, "height": 1080.0, "reroute_audio": audio,
			"shutdown": false, "restart_when_active": false,
		})
	}
}

func TestPortraitLayoutWithSelectedPages(t *testing.T) {
	got := export(t, 8765, map[string]any{
		"canvas":     map[string]any{"width": 1080, "height": 1920},
		"game":       map[string]any{"left": 24, "top": 270.5, "width": 1032, "height": 581},
		"danmaku":    map[string]any{"left": 590, "top": 870, "width": 466, "height": 750},
		"components": map[string]any{"avatar": map[string]any{"left": 0, "top": 860, "width": 540, "height": 870}},
		"sources":    map[string]any{"stage": false, "status": false, "subtitle": false, "avatar": true},
	})
	s := got.Sources
	checkSources(t, s, "游戏采集", "游戏声音", "弹幕", "形象（她的声音）", "点歌台", "大肥鱼直播")
	checkScene(t, s[5], s[:5], 24, 270.5, 1032, 581)
	if s[0].Settings["window"] != "" || s[1].Settings["window"] != "" {
		t.Error("unset window should be left blank for OBS selection")
	}
	for _, b := range s[2:5] {
		checkFields(t, b.Name, b.Settings, map[string]any{"width": 1080.0, "height": 1920.0})
	}
}

func TestCanvasLimitsAndFallback(t *testing.T) {
	for _, tc := range []struct {
		width, height         any
		wantWidth, wantHeight float64
	}{
		{100, 4000, 320, 3840},
		{"1280", 720.0, 1280, 720},
		{"bad", 720, 1920, 1080},
	} {
		got := export(t, 8765, map[string]any{"canvas": map[string]any{"width": tc.width, "height": tc.height}})
		checkFields(t, "stage", got.Sources[2].Settings, map[string]any{"width": tc.wantWidth, "height": tc.wantHeight})
	}
}

func TestDelayedGameUsesRawSceneAndSynchronizedAudio(t *testing.T) {
	got := export(t, 8765, map[string]any{
		"canvas":             map[string]any{"width": 1280, "height": 720},
		"game":               map[string]any{"left": 0, "top": 40, "width": 960, "height": 540},
		"game_delay_seconds": 3.1255,
		"sources":            map[string]any{"stage": false, "status": false, "danmaku": false, "music": false},
	})
	s := got.Sources
	checkSources(t, s, "游戏采集", "游戏原画", "游戏画面（延迟）", "游戏声音", "字幕", "形象（她的声音）", "大肥鱼直播")
	if len(got.SceneOrder) != 2 || got.SceneOrder[0].Name != "大肥鱼直播" || got.SceneOrder[1].Name != "游戏原画" ||
		got.Current != "大肥鱼直播" || got.Program != got.Current {
		t.Errorf("wrong delayed scene selection/order: %s, %s, %v", got.Current, got.Program, got.SceneOrder)
	}
	checkFields(t, "virtual-camera", got.VirtualCamera, map[string]any{"type2": 1.0, "scene": "游戏原画"})
	checkScene(t, s[1], s[:1], 0, 0, 1280, 720)
	checkScene(t, s[6], s[2:6], 0, 40, 960, 540)
	video := s[2]
	if video.ID != "dshow_input" || video.Mixers != 0 || len(video.Filters) != 1 {
		t.Fatalf("unexpected delayed video: %+v", video)
	}
	checkFields(t, video.Name, video.Settings, map[string]any{
		"video_device_id": "OBS Virtual Camera:", "res_type": 0.0, "active": true, "deactivate_when_not_showing": false,
	})
	filter := video.Filters[0]
	if filter.ID != "async_delay_filter" || filter.Name != "视频延迟（异步）" || !filter.Enabled || filter.Settings["delay_ms"] != 3125.0 {
		t.Errorf("wrong video delay filter: %+v", filter)
	}
	if s[3].Sync != 3_125_500_000 || s[4].Sync != 0 || s[5].Sync != 0 {
		t.Errorf("expected 3125500000 ns offset only on game audio, got %d, %d, %d", s[3].Sync, s[4].Sync, s[5].Sync)
	}
}

func TestInvalidDelay(t *testing.T) {
	for _, delay := range []any{-1, 31, "bad", math.NaN(), math.Inf(1)} {
		if _, err := Collection(8765, map[string]any{"game_delay_seconds": delay}); err == nil {
			t.Errorf("expected invalid delay error for %v", delay)
		}
	}
}

func TestInvalidGameFrame(t *testing.T) {
	for _, game := range []map[string]any{{"width": 0}, {"height": -1}, {"left": math.NaN()}, {"top": "bad"}} {
		if _, err := Collection(8765, map[string]any{"game": game}); err == nil {
			t.Errorf("expected invalid game frame error for %v", game)
		}
	}
}
