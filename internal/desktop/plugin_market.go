package desktop

import (
	"context"
	"crypto/rand"
	"encoding/base64"
	"encoding/json"
	"errors"
	"io"
	"os"
	"strings"
	"time"

	"github.com/cv-superding/OpenLiveGo/internal/plugins"
)

const pluginUploadLifetime = 5 * time.Minute

func (l *Launcher) clearPendingPluginUpload() {
	l.pendingUpload.clear()
	l.pendingUpload = nil
}

func (l *Launcher) choosePluginPackage(ctx context.Context) map[string]any {
	l.clearPendingPluginUpload()
	if ctx.Err() != nil {
		return failure("插件选择已取消")
	}
	if l.pickFile == nil {
		return failure("当前桌面没有可用的文件选择器")
	}
	pick := l.pickFile
	l.mu.Unlock()
	path, err := pick("plugin")
	l.mu.Lock()
	if l.closed || ctx.Err() != nil {
		return failure("插件选择已取消")
	}
	if errors.Is(err, errFilePickerCancelled) {
		return map[string]any{"ok": true, "cancelled": true, "message": "已取消选择"}
	}
	if err != nil {
		return failure("无法选择插件 ZIP")
	}
	data, err := readPluginArchive(path)
	if err != nil {
		return failure(err.Error())
	}
	preview, err := plugins.InspectUpload(data)
	if err != nil {
		clearArchive(data)
		return failure(err.Error())
	}
	var tokenBytes [32]byte
	if _, err := rand.Read(tokenBytes[:]); err != nil {
		clearArchive(data)
		return failure("无法暂存插件包")
	}
	token := base64.RawURLEncoding.EncodeToString(tokenBytes[:])
	ref, ok := preview["ref"].(plugins.PackageRef)
	if !ok {
		clearArchive(data)
		return failure("插件包检查结果无效")
	}
	if ctx.Err() != nil {
		clearArchive(data)
		return failure("插件选择已取消")
	}
	pending := &pendingPluginUpload{token: token, ref: ref, data: data, expiresAt: time.Now().Add(pluginUploadLifetime)}
	l.pendingUpload = pending
	pending.timer = time.AfterFunc(pluginUploadLifetime, func() {
		l.mu.Lock()
		defer l.mu.Unlock()
		if l.pendingUpload == pending {
			l.clearPendingPluginUpload()
		}
	})
	preview["uploadToken"] = token
	return preview
}

func readPluginArchive(path string) ([]byte, error) {
	if path == "" {
		return nil, errors.New("未选择插件 ZIP")
	}
	file, err := os.Open(path)
	if err != nil {
		return nil, errors.New("无法读取所选插件 ZIP")
	}
	defer file.Close()
	info, err := file.Stat()
	if err != nil || !info.Mode().IsRegular() {
		return nil, errors.New("所选插件不是普通文件")
	}
	if info.Size() < 1 || info.Size() > plugins.MaxPackageBytes {
		return nil, errors.New("插件 ZIP 为空或超过 24 MiB 限额")
	}
	data, err := io.ReadAll(io.LimitReader(file, plugins.MaxPackageBytes+1))
	if err != nil || len(data) < 1 || len(data) > plugins.MaxPackageBytes {
		clearArchive(data)
		return nil, errors.New("插件 ZIP 为空或超过 24 MiB 限额")
	}
	return data, nil
}

func clearArchive(data []byte) {
	for i := range data {
		data[i] = 0
	}
}

func (l *Launcher) cancelPluginPackage(token string) map[string]any {
	pending := l.pendingUpload
	if pending == nil || token == "" || token != pending.token {
		return map[string]any{"ok": true, "cancelled": true}
	}
	l.clearPendingPluginUpload()
	return success("已取消导入")
}

func (l *Launcher) pluginMarketCall(ctx context.Context, method string, args []json.RawMessage) map[string]any {
	if method == "import_plugin_package" {
		return l.importPluginPackage(ctx, args)
	}
	if method == "list_plugins" {
		if len(args) != 0 {
			return failure("插件参数无效")
		}
		return l.pluginCatalog()
	}
	var req plugins.ControlRequest
	invalid := func() map[string]any { return failure("插件参数无效") }
	oneString := func() bool { return len(args) == 1 && json.Unmarshal(args[0], &req.ID) == nil && req.ID != "" }
	switch method {
	case "plugin_control":
		if len(args) != 1 || json.Unmarshal(args[0], &req) != nil {
			return invalid()
		}
	case "install_plugin", "update_plugin", "rollback_plugin", "uninstall_plugin", "reload_plugin":
		if !oneString() {
			return invalid()
		}
		req.Action = map[string]string{"install_plugin": "install", "update_plugin": "update", "rollback_plugin": "rollback", "uninstall_plugin": "remove", "reload_plugin": "reload"}[method]
	case "set_plugin_enabled":
		var on *bool
		if len(args) != 2 || json.Unmarshal(args[0], &req.ID) != nil || req.ID == "" || json.Unmarshal(args[1], &on) != nil || on == nil {
			return invalid()
		}
		req.Action = "disable"
		if *on {
			req.Action = "enable"
		}
	case "set_plugin_source":
		if len(args) != 1 || json.Unmarshal(args[0], &req.Source) != nil {
			return invalid()
		}
		req.Action = "browse"
	case "clear_plugin_source":
		if len(args) != 0 {
			return invalid()
		}
		req.Action = "clear-source"
	case "refresh_plugin_catalog", "refresh_local_plugin_source":
		if len(args) != 0 {
			return invalid()
		}
		req.Action = "browse"
		if l.plugins != nil {
			req.Source = l.plugins.Source()
		}
	case "choose_plugin_source":
		if len(args) != 0 || l.pick == nil {
			return invalid()
		}
		req.Source = l.pick("plugins")
		if req.Source == "" {
			return map[string]any{"ok": true, "cancelled": true, "message": "已取消选择"}
		}
		req.Action = "browse"
	default:
		return nil
	}
	return l.pluginMarketRequest(ctx, req)
}

func (l *Launcher) importPluginPackage(ctx context.Context, args []json.RawMessage) map[string]any {
	pending := l.pendingUpload
	l.pendingUpload = nil
	if pending == nil {
		return failure("所选插件已失效，请重新选择")
	}
	defer pending.clear()
	if len(args) != 2 {
		return failure("插件参数无效")
	}
	var token string
	var ref plugins.PackageRef
	if json.Unmarshal(args[0], &token) != nil || json.Unmarshal(args[1], &ref) != nil {
		return failure("插件参数无效")
	}
	if time.Now().After(pending.expiresAt) {
		return failure("所选插件已过期，请重新选择")
	}
	if token == "" || token != pending.token || ref != pending.ref {
		return failure("插件摘要确认不匹配，请重新选择")
	}
	return l.pluginMarketRequest(ctx, plugins.ControlRequest{ID: ref.ID, Action: "import", Ref: ref, UploadBytes: pending.data})
}

// Called with Launcher.mu held. Slow package work owns a separate manager and
// runs without that lock; the persisted revision detects concurrent mutations.
func (l *Launcher) pluginMarketRequest(ctx context.Context, req plugins.ControlRequest) map[string]any {
	if l.plugins == nil {
		return failure("Go 插件记录不可用")
	}
	if req.Action == "game-source" {
		if l.host == nil {
			return failure("请先启动本地预览")
		}
		return l.host.app.PluginControl(ctx, req)
	}
	// This special adapter never shares the guest execution or reload path.
	if req.ID == plugins.LiveGoID {
		if req.Action != "install" && req.Action != "enable" && req.Action != "disable" && req.Action != "remove" {
			return failure("LiveGo 由独立中转面板管理")
		}
		if _, err := l.plugins.Refresh(); err != nil {
			return failure(err.Error())
		}
		if err := l.plugins.Action(req.ID, req.Action); err != nil {
			return failure(err.Error())
		}
		if !l.plugins.Enabled(req.ID) {
			l.relay.stop()
		}
		return map[string]any{"ok": true, "pluginId": req.ID, "message": "LiveGo 选择已保存；前往 OBS 预设管理中转", "restartRequired": false}
	}
	m, err := plugins.Load(l.root)
	if err != nil {
		return failure("Go 插件记录不可读")
	}
	m.CopyMarketFrom(l.plugins)
	l.mu.Unlock()
	result, err := m.Control(ctx, req, true)
	l.mu.Lock()
	if l.closed || ctx.Err() != nil {
		return failure("插件操作已取消；重新读取列表可确认持久状态")
	}
	if err != nil {
		return failure(err.Error())
	}
	if _, err := l.plugins.Refresh(); err != nil {
		return failure(err.Error())
	}
	l.plugins.CopyMarketFrom(m)
	if req.Action == "inspect-upload" {
		return result
	}
	if l.host != nil {
		if req.Action == "reload" {
			result = l.host.app.PluginControl(ctx, plugins.ControlRequest{ID: req.ID, Action: "reload"})
		} else {
			result = l.host.app.SyncPlugins()
		}
		if result["ok"] != true {
			return result
		}
	}
	out := l.pluginCatalog()
	out["message"], out["pluginId"], out["restartRequired"] = "插件状态已保存，加载结果见运行状态", req.ID, false
	return out
}

func (l *Launcher) pluginCatalog() map[string]any {
	if l.plugins == nil {
		return failure("Go 插件记录不可用")
	}
	if _, err := l.plugins.Refresh(); err != nil {
		return failure(err.Error())
	}
	out := extensionCatalog(l.root, l.plugins, l.host != nil)
	if l.host != nil {
		runtime := l.host.app.SyncPlugins()
		if runtime["ok"] == true {
			rows := map[string]map[string]any{}
			for _, row := range runtime["items"].([]map[string]any) {
				rows[row["id"].(string)] = row
			}
			for _, row := range out["items"].([]map[string]any) {
				if actual := rows[row["id"].(string)]; actual != nil {
					for _, k := range []string{"runtimeStatus", "runtimeError", "loadedVersion", "runtimeGeneration", "droppedEvents"} {
						if v, ok := actual[k]; ok {
							row[k] = v
						}
					}
				}
			}
			out["runtimeKnown"] = true
		}
	}
	return out
}

func marketSourceFields(source string) map[string]any {
	kind, local, remote := "builtin", "", ""
	if strings.HasPrefix(source, "https://") {
		kind, remote = "remote", source
	} else if source != "" {
		kind, local = "local", source
	}
	return map[string]any{"sourceKind": kind, "localSource": local, "remoteSource": remote}
}
