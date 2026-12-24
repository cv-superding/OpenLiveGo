// Command openlive runs the Go host and serves the existing OBS overlays.
package main

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/exec"
	"os/signal"
	"runtime"
	"strconv"
	"strings"
	"time"

	"github.com/cv-superding/OpenLiveGo/internal/config"
	"github.com/cv-superding/OpenLiveGo/internal/desktop"
	"github.com/cv-superding/OpenLiveGo/internal/live"
	"github.com/cv-superding/OpenLiveGo/internal/startup"
)

type options struct {
	root, config                  string
	port                          int
	events, open, preset, desktop bool
	live                          live.Options
}

// A no-argument Windows launch should behave like double-clicking OpenLive-Go.bat.
func launchArgs(args []string, windows bool) []string {
	if windows && len(args) == 0 {
		return []string{"-desktop"}
	}
	return args
}

func parse(args []string) (options, error) {
	var o options
	flags := flag.NewFlagSet("openlive", flag.ContinueOnError)
	flags.StringVar(&o.root, "root", "", "OpenLive 项目根目录（默认自动定位）")
	flags.StringVar(&o.config, "config", "", "额外的 YAML 配置文件")
	flags.IntVar(&o.port, "port", 0, "覆盖监听端口（默认读取项目配置）")
	offline := flags.Bool("offline", false, "本地固定回复，无在线请求（默认）")
	flags.BoolVar(&o.live.Online, "dry-run", false, "真实模型彩排，可能产生费用，不连接平台")
	flags.Bool("manual-chat", true, "兼容旧命令，控制台始终支持模拟弹幕")
	flags.BoolVar(&o.events, "stdin", false, "从标准输入读取逐行 JSON 事件")
	flags.StringVar(&o.live.Platform, "platform", "", "本机桥接来源：bilibili / douyin")
	flags.StringVar(&o.live.Bridge, "bridge", "", "已授权采集器的本机 WebSocket 地址")
	flags.StringVar(&o.live.Game, "game", "", "只读游戏：ets2 / ats / minecraft")
	flags.StringVar(&o.live.GameURL, "game-url", "", "本机 HTTP JSON 地址或 demo（样例）")
	flags.BoolVar(&o.live.Memory, "memory", false, "本地记录参与场次及统计日记，不保留弹幕正文")
	flags.BoolVar(&o.live.PaidMedia, "paid-media", false, "允许控制室手动生成付费素材（须同时指定 -dry-run）")
	flags.BoolVar(&o.live.AllowUpdateCheck, "allow-update-check", false, "允许在控制室手动查询 GitHub 最新发布，不下载或安装")
	flags.BoolVar(&o.preset, "preset", false, "使用已启用预设的预览选项，不自动开启计费或 OBS")
	flags.BoolVar(&o.desktop, "desktop", false, "打开独立的 Windows 桌面启动器，不自动启动主播")
	flags.BoolVar(&o.open, "open", false, "服务启动后打开浏览器控制台（优先于预设）")
	flags.StringVar(&o.live.TTS, "tts", "", "语音引擎：tone / windows / edge / elevenlabs（离线默认 tone；edge 需要联网）")
	flags.IntVar(&o.live.MaxSpeeches, "max-speeches", 0, "最大播报条数，0 不限")
	if err := flags.Parse(args); err != nil {
		return o, err
	}
	if flags.NArg() != 0 {
		return o, errors.New("不接受位置参数，请用 -h 查看用法")
	}
	if *offline && o.live.Online {
		return o, errors.New("-offline 和 -dry-run 不能同时指定")
	}
	if o.desktop {
		if o.open || o.preset || o.events || o.live.Online || o.live.PaidMedia || o.live.AllowUpdateCheck {
			return o, errors.New("桌面启动器仅用于本地预览，请去掉 -desktop 再使用命令行服务选项")
		}
		if o.live.TTS == "" {
			o.live.TTS = "windows"
		}
	}
	return o, nil
}
func readEvents(in io.Reader, log io.Writer, ingest func(live.Event) error) error {
	scan := bufio.NewScanner(in)
	for n := 1; scan.Scan(); n++ {
		line := strings.TrimSpace(scan.Text())
		if line == "" {
			continue
		}
		var e live.Event
		if json.Unmarshal([]byte(line), &e) != nil || ingest(e) != nil {
			fmt.Fprintf(log, "跳过第 %d 行：事件无效或已过滤\n", n)
		}
	}
	return scan.Err()
}
func openBrowser(url string) error {
	var cmd *exec.Cmd
	switch runtime.GOOS {
	case "windows":
		cmd = exec.Command("rundll32.exe", "url.dll,FileProtocolHandler", url)
	case "darwin":
		cmd = exec.Command("open", url)
	default:
		cmd = exec.Command("xdg-open", url)
	}
	if err := cmd.Start(); err != nil {
		return err
	}
	return cmd.Process.Release()
}
func (o options) browserTarget(base string, preset map[string]any) string {
	if o.open {
		return base
	}
	if o.preset && preset["openPreview"] == true {
		return base + "overlay/preview/?avatar"
	}
	return ""
}

func run(args []string) error {
	opt, err := parse(args)
	if err != nil {
		return err
	}
	root, err := startup.Root(opt.root, "dafeiyu-vtuber/config.yaml")
	if err != nil {
		return err
	}
	if opt.desktop {
		return desktop.Run(desktop.NewLauncher(root, opt.config, opt.port, opt.live))
	}
	cfg, err := config.Load(root, opt.config, opt.port)
	if err != nil {
		return err
	}
	host := cfg.Server.Host
	if host == "localhost" {
		host = "127.0.0.1"
	}
	addr := net.JoinHostPort(host, strconv.Itoa(cfg.Server.Port))
	listener, err := net.Listen("tcp", addr)
	if err != nil {
		return fmt.Errorf("无法监听 %s，可尝试 -port 8766：%w", addr, err)
	}
	defer listener.Close()
	app, err := live.New(cfg, opt.live)
	if err != nil {
		return err
	}
	defer app.Close()
	server := &http.Server{Handler: app, ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 15 * time.Second, IdleTimeout: 60 * time.Second, MaxHeaderBytes: 32 << 10}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt)
	defer stop()
	done := make(chan error, 1)
	go func() { done <- server.Serve(listener) }()
	base := "http://" + addr + "/"
	fmt.Printf("OpenLive · %s\n控制台 %s\n预览 %soverlay/preview/?avatar\nCtrl+C 停止服务\n", app.Mode(), base, base)
	if opt.live.Online {
		fmt.Println("当前为真实模型彩排，API 调用可能计费。")
	}
	if opt.events {
		go func() {
			if readEvents(os.Stdin, os.Stderr, app.Ingest) != nil {
				fmt.Fprintln(os.Stderr, "弹幕输入流中断，请检查输入格式及单行长度。")
			}
		}()
	}
	preset := app.StartupPreset()
	if opt.preset && preset["openObs"] == true {
		fmt.Println("当前预设建议使用 OBS，请在检查场景后手动打开。")
	}
	if target := opt.browserTarget(base, preset); target != "" {
		if err := openBrowser(target); err != nil {
			fmt.Fprintln(os.Stderr, "请手动打开控制台链接。")
		}
	}
	select {
	case err := <-done:
		return err
	case <-ctx.Done():
	}
	shutdown, cancel := context.WithTimeout(context.Background(), 4*time.Second)
	defer cancel()
	return server.Shutdown(shutdown)
}
func main() {
	if len(os.Args) > 1 {
		attachConsole()
	}
	args := launchArgs(os.Args[1:], runtime.GOOS == "windows")
	if err := run(args); err != nil && !errors.Is(err, flag.ErrHelp) {
		startup.ReportError("OpenLive 启动失败", err)
		os.Exit(1)
	}
}
