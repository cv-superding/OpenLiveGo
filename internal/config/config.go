// Package config reads the same project files as the Python host. Only an
// explicit settings save changes the shared launcher file.
package config

import (
	"bufio"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	"gopkg.in/yaml.v3"
)

type Config struct {
	LauncherRevision string            `yaml:"-" json:"-"`
	Dir              string            `yaml:"-"`
	Env              map[string]string `yaml:"-" json:"-"`
	Server           struct {
		Host, Banner string
		Port         int
	}
	Network struct {
		Mode, Host string
		Port       int
		System     bool `yaml:"use_system_proxy"`
	}
	Persona struct{ Name, Card, Description, Style string }
	Overlay map[string]any
	Diary   struct {
		MinMinutes int `yaml:"min_minutes"`
	}
	Game struct {
		TTL      int `yaml:"topic_ttl_seconds"`
		Interval int `yaml:"snapshot_seconds"`
	}
	Brain struct {
		GameText    int `yaml:"game_text_chars"`
		GameRPM     int `yaml:"game_lines_per_minute"`
		AdviceTTL   int `yaml:"guidance_seconds"`
		AdviceMax   int `yaml:"guidance_max_items"`
		AdviceGap   int `yaml:"guidance_gap_seconds"`
		AdviceUser  int `yaml:"guidance_user_seconds"`
		MaxTokens   int `yaml:"max_tokens"`
		MaxText     int `yaml:"max_text_chars"`
		Temperature float64
		RPM         int     `yaml:"requests_per_minute"`
		RPH         int     `yaml:"requests_per_hour"`
		ChatRPM     int     `yaml:"chat_replies_per_minute"`
		UserRPM     int     `yaml:"chat_user_replies_per_minute"`
		ReplyAll    bool    `yaml:"chat_reply_all"`
		MinGap      float64 `yaml:"min_gap_seconds"`
		Batch       float64 `yaml:"chat_batch_seconds"`
		Queue       int     `yaml:"queue_size"`
		TTL         float64 `yaml:"topic_ttl_seconds"`
		Dedupe      float64 `yaml:"dedupe_seconds"`
		Input       int     `yaml:"input_chars"`
		Turns       int     `yaml:"context_turns"`
	}
	Music struct {
		Enabled  bool
		Dir      string
		Volume   float64
		MaxQueue int     `yaml:"max_queue"`
		UserGap  float64 `yaml:"user_gap_seconds"`
	}
	Audio struct {
		Grace      float64 `yaml:"playback_grace_seconds"`
		MaxSeconds float64 `yaml:"max_duration_seconds"`
		Retention  int     `yaml:"retention_seconds"`
		MaxFiles   int     `yaml:"max_files"`
		MaxBytes   int     `yaml:"max_bytes"`
	}
	Safety struct {
		Extra []string `yaml:"extra_blocked_words"`
	}
	Social struct {
		Enter  int `yaml:"enter_gap_seconds"`
		Follow int `yaml:"follow_gap_seconds"`
		Gift   int `yaml:"gift_gap_seconds"`
	}
}

func Load(root, custom string, port int) (*Config, error) {
	dir, err := filepath.Abs(filepath.Join(root, "dafeiyu-vtuber"))
	if err != nil {
		return nil, err
	}
	c := &Config{Dir: dir, Overlay: map[string]any{}, Env: map[string]string{}}
	c.Server.Host, c.Server.Port = "127.0.0.1", 8765
	c.Network.System = true
	c.Persona.Name = "大肥鱼"
	b := &c.Brain
	c.Diary.MinMinutes = 30
	c.Social.Enter, c.Social.Follow, c.Social.Gift = 60, 90, 10
	c.Game.TTL, c.Game.Interval = 15, 8
	b.GameText, b.GameRPM = 20, 4
	b.AdviceTTL, b.AdviceMax, b.AdviceGap, b.AdviceUser = 90, 3, 20, 60
	b.MaxTokens, b.MaxText, b.Temperature = 180, 110, .8
	b.RPM, b.RPH, b.ChatRPM, b.UserRPM, b.ReplyAll = 6, 300, 4, 3, true
	b.Queue, b.TTL, b.Input, b.Turns = 80, 50, 5000, 4
	a := &c.Audio
	a.MaxFiles, a.MaxBytes, a.MaxSeconds, a.Grace, a.Retention = 160, 100000000, 55, 12, 1800
	c.Music.Dir, c.Music.MaxQueue, c.Music.Volume = "music", 8, .7
	for _, name := range []string{filepath.Join(dir, "config.yaml"), custom} {
		if name == "" {
			continue
		}
		raw, err := os.ReadFile(name)
		if err != nil {
			return nil, err
		}
		if yaml.Unmarshal(raw, c) != nil {
			return nil, fmt.Errorf("%s 格式错误，请检查 YAML 字段和缩进", name)
		}
	}
	if c.Network.System {
		c.Network.Mode = "system"
	} else {
		c.Network.Mode = "direct"
	}
	data, err := os.ReadFile(filepath.Join(root, "launcher_settings.json"))
	c.LauncherRevision = fmt.Sprintf("%x", sha256.Sum256(data))
	if err == nil {
		var settings struct {
			Server  struct{ Port int }
			Network struct {
				Mode, Host string
				Port       int
			}
			Obs map[string]any
		}
		if json.Unmarshal(data, &settings) != nil {
			return nil, errors.New("launcher_settings.json 格式错误")
		}
		if p := settings.Server.Port; p != 0 {
			c.Server.Port = p
		}
		if n := settings.Network; n.Mode != "" {
			c.Network.Mode, c.Network.Host, c.Network.Port = n.Mode, n.Host, n.Port
		}
		if len(settings.Obs) > 0 {
			c.layout(settings.Obs)
		}
	} else if !os.IsNotExist(err) {
		return nil, err
	}
	if port != 0 {
		c.Server.Port = port
	}
	if err := c.validate(); err != nil {
		return nil, err
	}
	if err := c.readEnv(); err != nil {
		return nil, err
	}
	return c, nil
}

func (c *Config) layout(obs map[string]any) {
	if c.Overlay == nil {
		c.Overlay = map[string]any{}
	}
	if obs["preset"] == "portrait" {
		rect := func(x, y, w, h int) map[string]any {
			return map[string]any{"left": x, "top": y, "width": w, "height": h}
		}
		c.Overlay["canvas"] = map[string]any{"width": 1080, "height": 1920}
		c.Overlay["game"], c.Overlay["danmaku"] = rect(24, 270, 1032, 581), rect(590, 870, 466, 750)
		c.Overlay["components"] = map[string]any{"status": rect(24, 24, 520, 220), "subtitle": rect(24, 1750, 1032, 140), "avatar": rect(0, 860, 540, 870), "music": rect(568, 24, 488, 220)}
	}
	for _, k := range []string{"canvas", "game", "danmaku", "components", "preset", "delay"} {
		if v, ok := obs[k]; ok {
			if k == "delay" {
				k = "game_delay_seconds"
			}
			c.Overlay[k] = v
		}
	}
}
func (c *Config) validate() error {
	if (c.Server.Host != "127.0.0.1" && c.Server.Host != "localhost" && c.Server.Host != "::1") || c.Server.Port < 1024 || c.Server.Port > 65535 {
		return errors.New("仅支持本机回环地址和 1024–65535 端口")
	}
	if c.Network.Mode == "proxy" {
		if c.Network.Host == "" || strings.ContainsAny(c.Network.Host, "@/ ?#") || c.Network.Port < 1 || c.Network.Port > 65535 {
			return errors.New("代理配置无效")
		}
	} else if c.Network.Mode != "system" && c.Network.Mode != "direct" {
		return errors.New("网络模式无效")
	}
	if path := c.Persona.Card; path != "" && (!filepath.IsLocal(path) || !strings.EqualFold(filepath.Ext(path), ".md")) {
		return errors.New("角色卡须为项目内的 Markdown")
	}
	if !filepath.IsLocal(c.Music.Dir) || filepath.Clean(c.Music.Dir) == "." || c.Music.MaxQueue < 1 || c.Music.MaxQueue > 1000 || !(c.Music.Volume >= 0 && c.Music.Volume <= 1) {
		return errors.New("曲库目录、音量或队列长度无效")
	}
	b, a := c.Brain, c.Audio
	if c.Game.TTL < 1 || c.Game.TTL > 300 || c.Game.Interval < 1 || c.Game.Interval > 300 || b.GameText < 1 || b.GameText > 500 || b.GameRPM < 0 || b.GameRPM > 120 || c.Diary.MinMinutes < 0 || b.AdviceMax < 0 || b.AdviceMax > 100 || b.AdviceTTL < 0 || b.AdviceTTL > 86400 || b.AdviceGap < 0 || b.AdviceGap > 86400 || b.AdviceUser < 0 || b.AdviceUser > 86400 {
		return errors.New("游戏、建议或日记参数无效")
	}
	if b.Queue < 1 || b.Queue > 5000 || b.MaxTokens < 1 || b.MaxText < 1 || b.MaxText > 5000 || b.Turns < 0 || b.Turns > 100 || b.Input < 1 || b.Input > 100000 || b.RPH < 1 || b.RPM < 1 || b.ChatRPM < 0 || b.UserRPM < 0 {
		return errors.New("brain 队列长度、上下文或限额无效")
	}
	for _, s := range []float64{b.Batch, b.MinGap, b.Dedupe, a.Grace, c.Music.UserGap} {
		if !(s >= 0 && s <= 86400) {
			return errors.New("时间间隔无效")
		}
	}
	if !(b.TTL > 0 && b.TTL <= 86400 && a.MaxSeconds > 0 && a.MaxSeconds <= 600) || a.Retention < 1 || a.MaxBytes < 1 || a.MaxFiles < 1 {
		return errors.New("队列或音频缓存参数无效")
	}
	return nil
}

// Do not import cookies or unrelated environment variables into the Go process's config.
func (c *Config) readEnv() error {
	f, err := os.Open(filepath.Join(c.Dir, ".env"))
	if os.IsNotExist(err) {
		return nil
	}
	if err != nil {
		return err
	}
	defer f.Close()
	scan := bufio.NewScanner(f)
	for scan.Scan() {
		line := strings.TrimSpace(strings.TrimPrefix(scan.Text(), "\ufeff"))
		key, val, ok := strings.Cut(strings.TrimPrefix(line, "export "), "=")
		if !ok {
			continue
		}
		key = strings.TrimSpace(key)
		switch key {
		case "AGNES_API_KEY", "AGNES_BASE_URL", "AGNES_IMAGE_MODEL", "AGNES_VIDEO_MODEL":
		case "DEEPSEEK_ENDPOINTS", "DEEPSEEK_HOST_MODEL", "DEEPSEEK_BASE_URL", "DEEPSEEK_HOST_API_KEY", "ELEVENLABS_API_KEY", "ELEVENLABS_VOICE_ID", "ELEVENLABS_MODEL", "TTS_PROVIDER", "EDGE_TTS_VOICE", "EDGE_TTS_RATE", "EDGE_TTS_PROXY", "EDGE_TTS_PYTHON":
		default:
			continue
		}
		val = strings.TrimSpace(val)
		if len(val) > 1 && (val[0] == '\'' || val[0] == '"') {
			if i := strings.LastIndexByte(val, val[0]); i > 0 {
				val = val[:i+1]
				if str, err := strconv.Unquote(val); err == nil {
					val = str
				} else {
					val = val[1:i]
				}
			}
		} else if !strings.HasPrefix(val, "[") {
			val, _, _ = strings.Cut(val, " #")
		}
		c.Env[key] = strings.TrimSpace(val)
	}
	return scan.Err()
}
func (c *Config) Client() *http.Client {
	tr := http.DefaultTransport.(*http.Transport).Clone()
	switch c.Network.Mode {
	case "proxy":
		tr.Proxy = http.ProxyURL(&url.URL{Scheme: "http", Host: net.JoinHostPort(c.Network.Host, strconv.Itoa(c.Network.Port))})
	case "direct":
		tr.Proxy = nil
	}
	return &http.Client{Transport: tr, Timeout: 25 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
}
