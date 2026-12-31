// Package desktop connects the original OpenLive launcher to the Go host.
package desktop

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"
	"unicode/utf8"

	"github.com/cv-superding/OpenLiveGo/internal/config"
	"github.com/cv-superding/OpenLiveGo/internal/live"
	"github.com/cv-superding/OpenLiveGo/internal/plugins"
	"github.com/cv-superding/OpenLiveGo/internal/relay"
	"github.com/cv-superding/OpenLiveGo/internal/speech"
	"github.com/cv-superding/OpenLiveGo/internal/winvoice"
)

var errFilePickerCancelled = errors.New("file selection cancelled")

type pendingPluginUpload struct {
	token     string
	ref       plugins.PackageRef
	data      []byte
	expiresAt time.Time
	timer     *time.Timer
}

func (p *pendingPluginUpload) clear() {
	if p == nil {
		return
	}
	if p.timer != nil {
		p.timer.Stop()
	}
	for i := range p.data {
		p.data[i] = 0
	}
	p.data = nil
	p.token = ""
	p.ref = plugins.PackageRef{}
}

type Launcher struct {
	root, custom  string
	port          int
	options       live.Options
	callMu        sync.Mutex
	mu            sync.Mutex
	closed        bool
	host          *host
	plugins       *plugins.Manager
	relay         relayControl
	open          func(string) error
	pick          func(string) string
	pickFile      func(string) (string, error)
	previewSAPI   func(context.Context, string, float64) (speech.Audio, error)
	previewSpeech func(context.Context, *http.Client, map[string]string, string, bool, float64) (speech.Audio, error)
	pendingUpload *pendingPluginUpload
}

// hostRuntime keeps bridge requests in-process and makes the public HTTP
// boundary testable without a listener, providers, or an external process.
type hostRuntime interface {
	http.Handler
	Close()
	ReloadAvatar()
	PluginControl(context.Context, plugins.ControlRequest) map[string]any
	SyncPlugins() map[string]any
	PluginRuntimeSnapshot() map[string]any
}

type host struct {
	cfg    *config.Config
	app    hostRuntime
	server *http.Server
	base   string
	mode   string // Startup snapshot, independent of newly saved settings.
	done   chan struct{}
}

const previewGreeting = "你好，欢迎来到 OpenLive！"

func previewResult(audio speech.Audio, err error) map[string]any {
	if err != nil {
		return failure("无法试听：" + err.Error())
	}
	mime := "application/octet-stream"
	if audio.Ext == ".mp3" {
		mime = "audio/mpeg"
	} else if audio.Ext == ".wav" {
		mime = "audio/wav"
	}
	return map[string]any{"ok": true, "audioUrl": "data:" + mime + ";base64," + base64.StdEncoding.EncodeToString(audio.Data)}
}

// Read again at synthesis time: a save can happen while the user confirms Edge.
func (l *Launcher) savedPreviewEnv() (prefEnv, map[string]any) {
	// The editor rejects linked or malformed settings that config.Load may accept.
	const unreadable = "无法读取已保存的语音设置，请检查配置后重试"
	if preferencesCall(l.root, "get_env_form", nil)["ok"] != true {
		return nil, failure(unreadable)
	}
	cfg, err := config.Load(l.root, l.custom, l.port)
	if err != nil {
		return nil, failure(unreadable)
	}
	return cfg.Env, nil
}

func (l *Launcher) previewVoice(ctx context.Context, args []json.RawMessage) map[string]any {
	var input *string // Only an explicit empty string requests the greeting, not JSON null.
	if len(args) != 2 || !utf8.Valid(args[0]) || json.Unmarshal(args[0], &input) != nil || input == nil || strings.ContainsRune(*input, 0) {
		return failure("试听参数不正确，请重新发起试听")
	}
	text := *input
	if text == "" {
		text = previewGreeting
	}
	if utf8.RuneCountInString(text) > 150 {
		return failure("试听内容最多 150 字")
	}
	env, rejected := l.savedPreviewEnv()
	if rejected != nil {
		return rejected
	}
	saved := env.provider()
	if saved != arg(args, 1) {
		return failure("语音引擎与已保存的设置不一致，请保存或重新读取后再试听")
	}
	switch saved {
	case "windows":
		return previewResult(l.previewSAPI(ctx, text, 30))
	case "tone":
		return previewResult(l.previewSpeech(ctx, nil, env, text, true, 30))
	case "edge":
		return previewResult(l.previewSpeech(ctx, nil, env, text, false, 30))
	default:
		return failure("桌面版不支持试听该语音引擎，未发送文本")
	}
}

func NewLauncher(root, custom string, port int, opt live.Options) *Launcher {
	if abs, err := filepath.Abs(root); err == nil {
		root = abs
	}
	manager, _ := plugins.Load(root)
	return &Launcher{root: root, custom: custom, port: port, options: opt, plugins: manager,
		previewSAPI: winvoice.Synthesize, previewSpeech: speech.Synthesize,
		relay: relayControl{service: relay.New(root)}}
}

func failure(message string) map[string]any { return map[string]any{"ok": false, "message": message} }
func success(message string) map[string]any { return map[string]any{"ok": true, "message": message} }

func (l *Launcher) Close() {
	l.mu.Lock()
	l.closed = true
	l.mu.Unlock()

	l.callMu.Lock()
	defer l.callMu.Unlock()
	l.mu.Lock()
	defer l.mu.Unlock()
	l.clearPendingPluginUpload()
	l.relay.stop()
	l.stop()
}

func (l *Launcher) stop() {
	if h := l.host; h != nil {
		l.host = nil
		h.server.Close()
		<-h.done
		h.app.Close()
	}
}

func hostStartFailure(reason, message string) map[string]any {
	return map[string]any{"ok": false, "reason": reason, "message": message}
}

func hostStartMode(args []json.RawMessage) (string, map[string]any) {
	if len(args) == 0 {
		return "preview", nil
	}
	var mode string
	if json.Unmarshal(args[0], &mode) != nil || (mode != "preview" && mode != "online") {
		return "", hostStartFailure("invalid_arguments", "请选择本地预览或显式确认的在线彩排")
	}
	if mode == "preview" {
		if len(args) != 1 {
			return "", hostStartFailure("invalid_arguments", "本地预览不接受在线选项")
		}
		return mode, nil
	}
	if len(args) == 1 {
		return "", hostStartFailure("online_confirmation_required", "在线彩排可能产生模型和语音费用，请显式确认")
	}
	if len(args) != 2 {
		return "", hostStartFailure("invalid_arguments", "在线彩排只接受 confirm_online 确认对象")
	}
	confirmation, valid := gameConfirmation(args[1])
	if !valid {
		return "", hostStartFailure("invalid_arguments", "在线彩排只接受 confirm_online 布尔选项")
	}
	if confirmation["confirm_online"] != true {
		return "", hostStartFailure("online_confirmation_required", "在线彩排可能产生模型和语音费用，请显式确认")
	}
	return mode, nil
}

func (l *Launcher) start(mode string) map[string]any {
	if l.host != nil {
		if l.host.mode != mode {
			return hostStartFailure("mode_mismatch", "当前主播运行模式不同，请显式确认后重启切换")
		}
		return failure("主播已在运行")
	}
	if mode == "online" && preferencesCall(l.root, "get_env_form", nil)["ok"] != true {
		return failure("无法读取已保存的模型和语音设置，请检查配置后重试")
	}
	cfg, err := config.Load(l.root, l.custom, l.port)
	if err != nil {
		return failure(err.Error())
	}
	hostname := cfg.Server.Host
	if hostname == "localhost" {
		hostname = "127.0.0.1"
	}
	addr := net.JoinHostPort(hostname, strconv.Itoa(cfg.Server.Port))
	listener, err := net.Listen("tcp", addr)
	if err != nil {
		return failure("无法监听 " + addr + "，请在「环境 → 网络与端口」更换端口后重试")
	}
	opt := l.options
	// A desktop start never inherits platform connections, memory, updates, or
	// paid media from CLI options. The confirmed mode is local to this host.
	opt.Online = mode == "online"
	opt.Platform, opt.Bridge = "", ""
	opt.PaidMedia, opt.Memory, opt.AllowUpdateCheck = false, false, false
	if opt.Online {
		// -desktop supplies a Windows preview default even without --tts. Use
		// the freshly saved voice and game source, not that preview override.
		opt.TTS = ""
		opt.Game, opt.GameURL = selectedGame(l.root, l.plugins)
	} else if opt.Game == "" && opt.GameURL == "" {
		opt.Game, opt.GameURL = selectedGame(l.root, l.plugins)
	}
	app, err := live.New(cfg, opt)
	if err != nil {
		listener.Close()
		return failure(err.Error())
	}
	h := &host{cfg: cfg, app: app, mode: mode, base: "http://" + addr, done: make(chan struct{}), server: &http.Server{Handler: app, ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 15 * time.Second, IdleTimeout: 60 * time.Second, MaxHeaderBytes: 32 << 10}}
	l.host = h
	go func() { defer close(h.done); _ = h.server.Serve(listener) }()
	message := "本地预览已启动，不连接直播间、不推流"
	if mode == "online" {
		message = "在线 AI 彩排已启动，可能产生模型和语音费用；未开始场次、不连接直播间、不推流"
	}
	return map[string]any{"ok": true, "mode": mode, "message": message}
}

// Use the same handlers, validation and control protocol as the overlay service.
// Never send desktop commands to another process that may own a configured port.
func (h *host) call(ctx context.Context, path string, payload map[string]any) map[string]any {
	method := http.MethodGet
	var body []byte
	if payload != nil {
		method = http.MethodPost
		body, _ = json.Marshal(payload)
	}
	r := httptest.NewRequestWithContext(ctx, method, h.base+"/api/"+path, bytes.NewReader(body))
	r.Header.Set("Content-Type", "application/json")
	r.Header.Set("Origin", h.base)
	w := httptest.NewRecorder()
	h.app.ServeHTTP(w, r)
	var out map[string]any
	if json.Unmarshal(w.Body.Bytes(), &out) != nil || out == nil {
		return failure("读取主播程序响应失败")
	}
	if w.Code < http.StatusOK || w.Code >= http.StatusMultipleChoices {
		out["ok"] = false
	}
	return out
}

func (l *Launcher) check() map[string]any {
	cfg, err := config.Load(l.root, l.custom, l.port)
	run := success("Go 主播已就绪")
	if err != nil {
		run = failure(err.Error())
	} else if info, err := os.Stat(filepath.Join(cfg.Dir, "overlay/avatar/index.html")); err != nil || !info.Mode().IsRegular() {
		run = failure("找不到形象叠层，请保留完整项目")
	}
	form := preferencesCall(l.root, "get_env_form", nil)
	flags := make(map[string]any)
	for _, key := range []string{"hasDeepseek", "hasRoom", "hasDouyinRoom", "hasBiliRoom", "missing"} {
		flags[key] = form[key]
	}
	flags["ok"] = form["ok"] == true && form["hasDeepseek"] == true && form["hasRoom"] == true
	obs := layoutCall(l.root, cfg, l.host != nil, "get_obs_config", nil)
	return map[string]any{"ok": true, "items": map[string]any{
		"runtime": run, "config": flags, "host": map[string]any{"ok": l.host != nil},
		"obs":      map[string]any{"ok": obs["obsPath"] != nil && obs["obsPath"] != ""},
		"obsScene": map[string]any{"ok": false, "exported": obs["sceneExists"] == true},
	}}
}

func arg(args []json.RawMessage, i int) string {
	var value string
	if i < len(args) {
		_ = json.Unmarshal(args[i], &value)
	}
	return value
}

func (l *Launcher) Call(ctx context.Context, method string, args []json.RawMessage) map[string]any {
	// Keep bridge requests serialized even when a slow plugin operation
	// temporarily releases the state lock.
	l.callMu.Lock()
	defer l.callMu.Unlock()
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.closed || ctx.Err() != nil {
		return failure("启动器已关闭")
	}
	if l.host != nil {
		select {
		case <-l.host.done:
			l.stop()
		default:
		}
	}
	switch method {
	case "check":
		return l.check()
	case "get_relay_status", "get_relay_key", "download_relay", "start_relay", "stop_relay":
		return l.relayCall(ctx, method, args)
	case "narrate_current_game":
		if len(args) != 1 {
			return gameNarrationFailure("invalid_arguments", "游戏播报只接受确认选项对象")
		}
		payload, valid := gameConfirmation(args[0])
		if !valid {
			return gameNarrationFailure("invalid_arguments", "游戏播报只接受 confirm_online 布尔选项")
		}
		if l.host == nil {
			return gameNarrationFailure("host_not_running", "请先启动主播程序")
		}
		return publicGameNarration(l.host.call(ctx, "game/narrate", payload))
	case "start_host", "restart_host":
		mode, rejected := hostStartMode(args)
		if rejected != nil {
			return rejected
		}
		if method == "restart_host" {
			if l.host != nil && l.host.mode == "online" && mode != "online" {
				return hostStartFailure("online_confirmation_required", "在线彩排重启需要显式确认；返回离线预览请先停止主播")
			}
			l.stop()
		}
		return l.start(mode)
	case "stop_host":
		l.stop()
		return success("主播已停止")
	case "get_avatar_packs":
		return avatarPacks(l.root)
	case "switch_avatar_pack":
		out := switchAvatar(l.root, arg(args, 0))
		if out["ok"] == true && l.host != nil {
			l.host.app.ReloadAvatar()
			out["message"] = "已保存形象，已通知连接中的形象页刷新"
		}
		return out
	case "choose_folder":
		return l.chooseFolder(ctx, arg(args, 0))
	case "choose_plugin_package":
		if len(args) != 0 {
			return failure("插件参数无效")
		}
		return l.choosePluginPackage(ctx)
	case "cancel_plugin_package":
		if len(args) != 1 {
			return failure("插件参数无效")
		}
		return l.cancelPluginPackage(arg(args, 0))
	case "import_plugin_package":
		return l.pluginMarketCall(ctx, method, args)
	case "open_preview":
		if l.host == nil {
			return failure("请先启动本地预览")
		}
		if l.open == nil || l.open(l.host.base+"/overlay/preview/?avatar") != nil {
			return failure("无法打开预览")
		}
		return success("已打开形象预览")
	case "get_tts_provider":
		if len(args) != 0 {
			return failure("读取语音引擎无需参数")
		}
		env, rejected := l.savedPreviewEnv()
		if rejected != nil {
			return rejected
		}
		provider := env.provider()
		if !prefValid("TTS_PROVIDER", provider) {
			return failure("请选择支持的语音引擎并保存")
		}
		return map[string]any{"ok": true, "provider": provider}
	case "tts_check": // Legacy callers never confirm online synthesis. Keep SAPI only.
		if len(args) != 0 {
			return failure("本机语音测试无需参数")
		}
		return previewResult(l.previewSAPI(ctx, previewGreeting, 30))
	case "tts_preview":
		return l.previewVoice(ctx, args)
	case "get_runtime_config", "save_runtime_config", "get_obs_config", "save_obs_config", "detect_paths", "make_obs_scene":
		var cfg *config.Config
		if l.host != nil {
			cfg = l.host.cfg
		} else {
			cfg, _ = config.Load(l.root, l.custom, l.port)
		}
		return layoutCall(l.root, cfg, l.host != nil, method, args)
	}
	if data := preferencesCall(l.root, method, args); data != nil {
		return data
	}
	if data := l.pluginMarketCall(ctx, method, args); data != nil {
		return data
	}
	if data := extensionCall(l.root, l.plugins, l.host != nil, method, args); data != nil {
		if method == "get_game_environment" && data["ok"] == true && l.host != nil {
			status := l.host.control(ctx, "get_status", nil)
			if diagnostics, ok := status["game_diagnostics"].(map[string]any); ok && status["ok"] != false {
				data["diagnostics"], data["diagnosticsAvailable"] = diagnostics, true
				data["diagnosticsSource"], data["runtimeKnown"] = "host", true
			}
		}
		if data["ok"] == true && data["pluginId"] == plugins.LiveGoID && !l.plugins.Enabled(plugins.LiveGoID) {
			l.relay.stop()
		}
		return data
	}
	if l.host == nil {
		return failure("请先启动本地预览")
	}
	return l.host.control(ctx, method, args)
}

func (h *host) control(ctx context.Context, method string, args []json.RawMessage) map[string]any {
	switch method {
	case "get_status":
		data := h.call(ctx, "status", nil)
		data["linkReady"] = data["link_ready"]
		data["hostMode"] = h.mode
		diagnostics := publicGameDiagnostics(data["game_diagnostics"])
		data["game_diagnostics"] = nil
		if data["ok"] != false && diagnostics != nil {
			data["game_diagnostics"] = diagnostics
		}
		return data
	case "stream", "avatar_action":
		action := arg(args, 0)
		if method == "avatar_action" {
			return h.call(ctx, "avatar/action", map[string]any{"action": action})
		}
		out := h.call(ctx, "stream", map[string]any{"action": action})
		if out["ok"] == true {
			out["message"] = map[string]string{"start": "已开始本地彩排", "end": "已结束本地彩排"}[action]
		}
		return out
	case "test_chat":
		return h.call(ctx, "test-chat", map[string]any{"name": arg(args, 0), "text": arg(args, 1), "kind": arg(args, 2)})
	case "music_state":
		return h.call(ctx, "music/state", nil)
	case "music_action":
		var volume float64
		if len(args) > 2 {
			_ = json.Unmarshal(args[2], &volume)
		}
		return h.call(ctx, "music/action", map[string]any{"action": arg(args, 0), "query": arg(args, 1), "id": arg(args, 1), "volume": volume})
	case "media_list":
		out := h.call(ctx, "media/list", nil)
		items, _ := out["items"].([]any)
		for _, item := range items {
			if row, ok := item.(map[string]any); ok {
				if path, ok := row["url"].(string); ok {
					row["absUrl"] = h.base + path
				}
			}
		}
		return out
	case "media_show":
		var values map[string]any
		if len(args) != 2 || json.Unmarshal(args[1], &values) != nil || values == nil {
			return failure("请检查素材展示位置")
		}
		values["url"] = arg(args, 0)
		return h.call(ctx, "media/show", values)
	case "media_hide":
		return h.call(ctx, "media/hide", map[string]any{})
	default:
		return failure("Go 桌面版暂不支持此操作")
	}
}

func (l *Launcher) chooseFolder(ctx context.Context, kind string) map[string]any {
	if l.pick == nil || (kind != "obs" && kind != "companion") {
		return failure("不支持此程序路径")
	}
	view, err := config.ReadDesktopLayout(l.root, nil)
	if err != nil {
		return failure(err.Error())
	}
	pick := l.pick
	l.mu.Unlock()
	path := pick(kind)
	l.mu.Lock()
	if l.closed || ctx.Err() != nil {
		return failure("路径选择已取消")
	}
	if path == "" {
		return map[string]any{"ok": false, "cancelled": true}
	}
	// A picker must validate only the chosen folder, never another installation.
	item := detectProgram(l.root, kind, map[string]any{kind: path}, nil)
	if item["source"] != "saved" {
		return failure("所选目录未找到对应的程序")
	}
	if kind == "companion" {
		path = item["path"].(string)
	}
	if _, err := config.SaveDesktopPath(l.root, kind, path, view.Revision); err != nil {
		return failure(err.Error())
	}
	return map[string]any{"ok": true, "path": path}
}
