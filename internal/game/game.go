// Package game reads a bounded, read-only local JSON feed or a bundled demonstration.
package game

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"time"
)

type State struct {
	Character string   `json:"character"`
	Location  string   `json:"location"`
	Demo      bool     `json:"demo"`
	Line      string   `json:"-"`
	Context   *Context `json:"-"`
}

type Reader struct {
	kind, addr, file string
	client           *http.Client
}

func New(root, kind, addr string) (*Reader, error) {
	if kind != "ets2" && kind != "ats" && kind != "minecraft" {
		return nil, errors.New("-game 仅支持 ets2、ats、minecraft")
	}
	r := &Reader{kind: kind, addr: addr}
	if addr == "demo" {
		name := "telemetry.json"
		if kind == "minecraft" {
			name = "status.json"
		}
		r.file = filepath.Join(root, "plugins", "builtin", "game-"+kind, "fixtures", name)
		return r, nil
	}
	u, err := url.Parse(addr)
	if err != nil || u.Scheme != "http" || !net.ParseIP(u.Hostname()).IsLoopback() || u.Port() == "" || u.User != nil || u.RawQuery != "" || u.Fragment != "" {
		return nil, errors.New("-game-url 只接受 demo 或带端口的本机 HTTP 数据地址")
	}
	r.client = &http.Client{Transport: &http.Transport{DisableKeepAlives: true}, Timeout: 3 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	return r, nil
}
func (r *Reader) Poll(ctx context.Context) (State, error) {
	var body io.ReadCloser
	if r.file != "" {
		f, err := os.Open(r.file)
		if err != nil {
			return State{}, err
		}
		body = f
	} else {
		req, err := http.NewRequestWithContext(ctx, http.MethodGet, r.addr, nil)
		if err != nil {
			return State{}, err
		}
		res, err := r.client.Do(req)
		if err != nil {
			return State{}, err
		}
		body = res.Body
		if res.StatusCode != 200 {
			body.Close()
			return State{}, fmt.Errorf("游戏数据 HTTP %d", res.StatusCode)
		}
	}
	defer body.Close()
	const limit = 256 << 10
	raw, err := io.ReadAll(io.LimitReader(body, limit+1))
	if err != nil || len(raw) > limit {
		return State{}, errors.New("游戏数据读取失败或过大")
	}
	// Project only typed numbers and known labels; never pass a player list or MOTD to a model.
	type counts struct{ Online, Max *int }
	var v struct {
		Demo     bool
		Players  *counts
		Response struct{ Players *counts }
		Game     struct {
			Connected, Paused bool
			GameName          string
		}
		Truck struct {
			Speed         *float64
			FuelWarningOn bool
		}
	}
	invalid := errors.New("游戏未连接或状态不匹配")
	if json.Unmarshal(raw, &v) != nil {
		return State{}, invalid
	}
	s := State{Demo: r.file != "" || v.Demo}
	if r.kind == "minecraft" {
		p := v.Players
		if p == nil {
			p = v.Response.Players
		}
		if p == nil || p.Max == nil || p.Online == nil || *p.Max < 0 || *p.Online < 0 {
			return State{}, invalid
		}
		s.Character = "Minecraft"
		s.Location = fmt.Sprintf("在线 %d / %d", *p.Online, *p.Max)
		s.Line = fmt.Sprintf("现在有%d位玩家在线。", *p.Online)
	} else {
		if !v.Game.Connected || !strings.EqualFold(v.Game.GameName, r.kind) || v.Truck.Speed == nil || *v.Truck.Speed < -100 || *v.Truck.Speed > 500 {
			return State{}, invalid
		}
		s.Character = strings.ToUpper(r.kind)
		s.Location = fmt.Sprintf("%.0f km/h", *v.Truck.Speed)
		switch {
		case v.Game.Paused:
			s.Location = "已暂停"
		case v.Truck.FuelWarningOn:
			s.Line = "燃油提醒亮了，留意一下油量。"
		default:
			s.Line = fmt.Sprintf("当前时速%.0f公里。", *v.Truck.Speed)
		}
	}
	if s.Demo {
		s.Character += " · 示例"
	}
	return s, nil
}
