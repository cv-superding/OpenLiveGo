package desktop

import (
	"bytes"
	"crypto/rand"
	"encoding/base64"
	"encoding/json"
	"errors"
	"image/png"
	"io"
	"maps"
	"os"
	"path/filepath"
	"strings"
	"unicode/utf8"

	"github.com/cv-superding/OpenLiveGo/internal/plugins"
)

func extensionError(message string) map[string]any {
	return map[string]any{"ok": false, "message": message}
}

// The launcher serializes calls. Only claim methods implemented by this bridge,
// even when a damaged Go record prevented plugins.Load from returning a manager.
func extensionCall(root string, manager *plugins.Manager, running bool, method string, args []json.RawMessage) map[string]any {
	const unavailable = "Go 插件记录不可用，请检查 runtime/go-plugins.json 后重启启动器"
	invalid := func() map[string]any { return extensionError("插件或游戏参数无效") }
	var id, revision string
	var flag bool
	switch method {
	case "list_plugins", "get_launcher_theme", "get_games", "get_game_environment":
		if len(args) != 0 {
			return invalid()
		}
	case "save_games":
		if len(args) != 1 {
			return invalid()
		}
	case "install_plugin", "uninstall_plugin", "set_plugin_enabled", "prepare_startup_plugin", "run_startup_plugin", "set_launcher_theme", "preview_launcher_theme":
		var pluginID *string
		if len(args) == 0 || json.Unmarshal(args[0], &pluginID) != nil || pluginID == nil {
			return invalid()
		}
		id = *pluginID
		switch method {
		case "set_plugin_enabled":
			var enabled *bool
			if len(args) != 2 || json.Unmarshal(args[1], &enabled) != nil || enabled == nil {
				return invalid()
			}
			flag = *enabled
		case "run_startup_plugin":
			if len(args) < 2 || len(args) > 3 || json.Unmarshal(args[1], &revision) != nil || revision == "" ||
				len(args) == 3 && json.Unmarshal(args[2], &flag) != nil {
				return invalid()
			}
		default:
			if len(args) != 1 {
				return invalid()
			}
		}
	default:
		return nil
	}
	if manager == nil {
		if method == "get_launcher_theme" {
			data := defaultLauncherTheme()
			data["fallback"], data["message"] = true, unavailable+"，已回退默认主题"
			return data
		}
		result := extensionError(unavailable)
		if method == "list_plugins" {
			result["items"] = []map[string]any{}
		}
		return result
	}
	switch method {
	case "list_plugins":
		return extensionCatalog(root, manager, running)
	case "get_launcher_theme", "preview_launcher_theme", "set_launcher_theme":
		return extensionTheme(manager, method, id)
	case "prepare_startup_plugin", "run_startup_plugin":
		return extensionPreset(manager, method, id, flag)
	case "get_games", "get_game_environment", "save_games":
		return extensionGames(root, manager, running, method, args)
	default:
		return extensionAction(manager, running, method, id, flag)
	}
}

// Fixed project-relative paths only. Reject links even if their target would
// still be inside the project (e.g. an icon pointing into a private directory).
func extensionDir(r *os.Root, path string, create bool) error {
	name := ""
	for _, part := range strings.Split(path, "/") {
		name = filepath.Join(name, part)
		info, err := r.Lstat(name)
		if create && errors.Is(err, os.ErrNotExist) {
			if err := r.Mkdir(name, 0700); err != nil {
				return err
			}
			continue
		}
		if err != nil {
			return err
		}
		if !info.IsDir() {
			return errors.New("目录无效")
		}
	}
	return nil
}

func extensionFile(r *os.Root, name string, limit int64) ([]byte, error) {
	info, err := r.Lstat(name)
	if err != nil {
		return nil, err
	}
	if !info.Mode().IsRegular() || info.Size() > limit {
		return nil, errors.New("文件无效或过大")
	}
	f, err := r.Open(name)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	data, err := io.ReadAll(io.LimitReader(f, limit+1))
	if err != nil || int64(len(data)) > limit {
		return nil, errors.New("无法读取文件或文件过大")
	}
	return data, nil
}

func extensionIcon(r *os.Root, dir string) string {
	data, err := extensionFile(r, dir+"/icon.png", 128<<10)
	if err != nil {
		return ""
	}
	cfg, err := png.DecodeConfig(bytes.NewReader(data))
	if err != nil || cfg.Width > 512 || cfg.Height > 512 {
		return ""
	}
	reader := bytes.NewReader(data)
	if _, err := png.Decode(reader); err != nil || reader.Len() != 0 {
		return ""
	}
	return "data:image/png;base64," + base64.StdEncoding.EncodeToString(data)
}

// Manager owns identity, validity and state. Only supplement its allowlisted
// rows with presentation data; never follow filenames or URLs from a manifest.
func extensionDetails(r *os.Root, row map[string]any) {
	dir, ok := plugins.BuiltinDir(row["id"].(string))
	if !ok || r == nil || extensionDir(r, dir, false) != nil {
		return
	}
	var meta struct {
		ID, Type, Version, Author, Description, License, Icon string
		Tags, Permissions                                     []string
	}
	data, err := extensionFile(r, dir+"/plugin.json", 32<<10)
	if err != nil || json.Unmarshal(data, &meta) != nil || meta.ID != row["id"] || meta.Type != row["type"] || meta.Version != row["version"] {
		return
	}
	row["author"], row["description"], row["license"] = meta.Author, meta.Description, meta.License
	if meta.Tags != nil {
		row["tags"] = meta.Tags
	}
	if meta.Permissions != nil {
		row["permissions"] = meta.Permissions
	}
	if meta.Icon == "icon.png" {
		row["icon_data"] = extensionIcon(r, dir)
	}
	if readme, err := extensionFile(r, dir+"/README.md", 120000); err == nil && utf8.Valid(readme) {
		row["readme"] = string(readme)
	}
}

func extensionCatalog(root string, m *plugins.Manager, running bool) map[string]any {
	r, err := os.OpenRoot(root)
	if err == nil {
		defer r.Close()
	}
	items := m.List()
	for _, row := range items {
		installed := row["installed"] == true
		reason, _ := row["error"].(string)
		launcher := launcherPlugin(row["type"])
		row["apiVersion"], row["tags"], row["permissions"], row["requirements"] = 1, []string{}, []string{}, []string{}
		if reason == "" {
			extensionDetails(r, row)
			if row["type"] == "game" {
				row["game"] = extensionGamePlugin(row)
			}
		}
		if installed {
			manifest := maps.Clone(row)
			delete(manifest, "icon_data")
			delete(manifest, "readme")
			row["installedManifest"] = manifest
			row["installedType"], row["installedVersion"], row["installedApiVersion"] = row["type"], row["version"], row["apiVersion"]
			row["installedGame"] = row["game"]
			row["installedError"], row["installedCompatibilityReason"] = reason, reason
		}
		row["source"], row["builtin"] = "builtin", true
		row["compatible"], row["compatibilityReason"] = reason == "", reason
		row["installedCompatible"], row["installedBroken"] = installed && reason == "", installed && reason != ""
		row["updateAvailable"], row["rollbackAvailable"] = false, false
		row["consumer"] = "host"
		if launcher {
			row["consumer"] = "launcher"
		}
		switch {
		case !installed:
			row["runtimeStatus"] = "not-installed"
		case reason != "":
			row["runtimeStatus"], row["runtimeError"] = "failed", reason
		case launcher && row["enabled"] == true:
			row["runtimeStatus"] = "launcher"
		case launcher:
			row["runtimeStatus"] = "disabled"
		case !running:
			row["runtimeStatus"] = "stopped"
		default:
			row["runtimeStatus"] = "unknown"
		}
	}
	return map[string]any{"ok": true, "items": items, "sourceKind": "builtin", "localSource": "", "remoteSource": "",
		"hostRunning": running, "runtimeKnown": false, "restartRequired": false}
}

func launcherPlugin(kind any) bool {
	return kind == "theme" || kind == "startup" || kind == "relay"
}

func extensionAction(m *plugins.Manager, running bool, method, id string, enabled bool) map[string]any {
	var item map[string]any
	for _, row := range m.List() {
		if row["id"] == id {
			item = row
			break
		}
	}
	if item == nil {
		return extensionError("未知内置插件")
	}
	op, message := "install", "已安装内置插件，请手动启用"
	switch method {
	case "uninstall_plugin":
		op, message = "remove", "已卸载插件"
	case "set_plugin_enabled":
		if item["installed"] != true {
			return extensionError("请先安装插件")
		}
		op, message = "disable", "已停用插件"
		if enabled {
			op, message = "enable", "已启用插件"
			if item["type"] == "startup" {
				message = "已保存启动预设选择，未启动任何程序，不会自动付费或开播"
			}
		}
	}
	if err := m.Action(id, op); err != nil {
		return extensionError(err.Error())
	}
	if id == plugins.LiveGoID && op == "enable" {
		message = "已启用，前往「OBS 预设」管理中转"
	}
	restart := running && !launcherPlugin(item["type"])
	if restart {
		message += "，重启主播程序后生效"
	}
	return map[string]any{"ok": true, "message": message, "pluginId": id, "type": item["type"], "hostRunning": running, "restartRequired": restart}
}

func enabledExtension(m *plugins.Manager, kind string) map[string]any {
	for _, row := range m.List() {
		if row["type"] == kind && row["enabled"] == true {
			return row
		}
	}
	return nil
}

// The built-in fallback also works with a missing catalog or damaged record.
func defaultLauncherTheme() map[string]any {
	return map[string]any{"ok": true, "pluginId": "", "name": "默认主题", "restartRequired": false, "tokens": map[string]any{
		"bg": "#f4f5f7", "sidebar": "#fbfbfc", "surface": "#ffffff", "sunk": "#f3f4f6", "sunk-2": "#eceef2",
		"line": "#e3e5e9", "line-soft": "#edeef1", "line-strong": "#ccd0d7", "text": "#14161a", "text-2": "#4a505c", "text-3": "#626a79",
		"accent": "#2b5cd9", "accent-hover": "#2249b8", "accent-soft": "#edf1fd", "accent-line": "#c9d6f8",
		"ok": "#0d7a52", "ok-soft": "#e7f5ee", "ok-line": "#c6e6d6", "warn": "#8a5a00", "warn-soft": "#fbf2dd", "warn-line": "#eddcb6",
		"bad": "#b3261e", "bad-soft": "#fceceb", "bad-line": "#f2cdc9",
	}}
}

// The Go record already stores exactly one enabled theme. As in the launcher,
// only an installed and enabled theme can be previewed or applied.
func extensionTheme(m *plugins.Manager, method, id string) map[string]any {
	current := enabledExtension(m, "theme")
	if method == "get_launcher_theme" {
		id, _ = current["id"].(string)
	}
	if id == "" {
		if method == "set_launcher_theme" && current != nil {
			if err := m.Action(current["id"].(string), "disable"); err != nil {
				return extensionError(err.Error())
			}
		}
		return defaultLauncherTheme()
	}
	if current["id"] != id {
		return extensionError("主题未安装、已停用、损坏或不兼容")
	}
	return map[string]any{"ok": true, "pluginId": id, "name": current["name"], "tokens": m.Theme()["tokens"], "restartRequired": false}
}

// A revision is only a UI preview identifier, never permission to execute.
func extensionPreset(m *plugins.Manager, method, id string, confirmed bool) map[string]any {
	const notice = "Go 版仅保存预设选择，未启动任何程序，不会自动付费或开播。请按需手动操作。"
	if method == "run_startup_plugin" {
		return map[string]any{"ok": false, "cancelled": !confirmed, "completed": []any{}, "message": notice}
	}
	current := enabledExtension(m, "startup")
	if current["id"] != id {
		return extensionError("请先安装并启用该启动预设")
	}
	preset := m.Preset()
	var steps []map[string]string
	add := func(id, label string) {
		steps = append(steps, map[string]string{"id": id, "label": label + "（仅预览，不会自动执行）"})
	}
	switch preset["hostMode"] {
	case "preview":
		add("host", "离线预览主播")
	case "live":
		add("host", "正式主播，可能涉及付费和直播")
	}
	if preset["openObs"] == true {
		add("obs", "打开 OBS")
	}
	if preset["openPreview"] == true {
		add("preview", "打开本机画面预览")
	}
	return map[string]any{"ok": true, "pluginId": id, "name": current["name"], "hostMode": preset["hostMode"],
		"revision": rand.Text(), "steps": steps, "message": notice, "restartRequired": false, "previewOnly": true}
}
