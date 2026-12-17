package desktop

import (
	"context"
	"encoding/json"
	"strings"

	"github.com/cv-superding/OpenLiveGo/internal/plugins"
)

// Called with Launcher.mu held. Slow package work owns a separate manager and
// runs without that lock; the persisted revision detects concurrent mutations.
func (l *Launcher) pluginMarketCall(ctx context.Context, method string, args []json.RawMessage) map[string]any {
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
