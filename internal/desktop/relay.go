package desktop

import (
	"context"
	"encoding/json"

	"github.com/cv-superding/OpenLiveGo/internal/plugins"
	"github.com/cv-superding/OpenLiveGo/internal/relay"
)

type relayService interface {
	Prepared() bool
	Download(context.Context) error
	Start(context.Context) error
	Status(context.Context) relay.State
	Stop()
}

// Launcher.mu serializes the controls. Only the download runs outside the
// bridge worker. It writes a verified archive and sends one result back.
type relayControl struct {
	service relayService
	cancel  context.CancelFunc
	done    chan error
	problem string
}

func (r *relayControl) stop() {
	if r.cancel != nil {
		r.cancel()
		<-r.done
		r.cancel, r.done = nil, nil
	}
	if r.service != nil {
		r.service.Stop()
	}
	r.problem = ""
}

func (r *relayControl) checkDownload() {
	select {
	case err := <-r.done:
		r.cancel()
		r.cancel, r.done = nil, nil
		if err != nil {
			r.problem = err.Error()
		}
	default:
	}
}

func (l *Launcher) relayCall(ctx context.Context, method string, args []json.RawMessage) map[string]any {
	if len(args) != 0 {
		return failure("中转操作不接受额外参数")
	}
	r := &l.relay
	if method == "stop_relay" {
		r.stop()
	}
	if l.plugins == nil {
		r.stop()
		return failure("无法读取 Go 插件记录，请检查 runtime/go-plugins.json")
	}
	// Another launcher may have changed the record. Polling must stop an
	// unavailable adapter too, rather than keep reporting its cached state.
	current, err := plugins.Load(l.root)
	if err != nil {
		r.stop()
		return failure("无法读取 Go 插件记录，请检查 runtime/go-plugins.json")
	}
	var item map[string]any
	for _, row := range current.List() {
		if row["id"] == plugins.LiveGoID {
			item = row
			break
		}
	}
	if item == nil || item["error"] != nil {
		r.stop()
		return failure("找不到有效的 LiveGo 适配器，请检查 plugins/go/livego")
	}
	enabled := current.Enabled(plugins.LiveGoID)
	if !enabled {
		r.stop()
	}
	r.checkDownload()
	if method != "get_relay_status" && method != "stop_relay" {
		if !enabled {
			return failure("请先在插件市场安装并启用 LiveGo 本机中转")
		}
		if r.done != nil {
			return failure("正在下载 LiveGo 组件，请稍候")
		}
	}
	switch method {
	case "download_relay":
		if r.service.Status(ctx).Running {
			return failure("请先停止中转")
		}
		r.problem = ""
		if !r.service.Prepared() {
			ctx, cancel := context.WithCancel(ctx)
			done := make(chan error, 1)
			r.cancel, r.done = cancel, done
			go func() { done <- r.service.Download(ctx) }()
		}
	case "start_relay":
		r.problem = ""
		if err := r.service.Start(ctx); err != nil {
			return failure(err.Error())
		}
	case "get_relay_key":
		s := r.service.Status(ctx)
		if !s.Running || s.Key == "" {
			return failure("请先启动本机中转")
		}
		return map[string]any{"ok": true, "key": s.Key}
	}
	var s relay.State
	if enabled && r.done == nil {
		s = r.service.Status(ctx)
	}
	prepared := s.Running || enabled && r.done == nil && r.service.Prepared()
	if prepared {
		r.problem = ""
	} else if r.problem != "" {
		s.Message = r.problem
	}
	return map[string]any{
		"ok": true, "supported": relay.Supported(), "installed": item["installed"], "enabled": enabled,
		"downloading": r.done != nil, "prepared": prepared, "message": s.Message,
		"running": s.Running, "receiving": s.Receiving, "server": s.Server, "flv": s.FLV, "hls": s.HLS,
	}
}
